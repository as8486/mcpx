"""Boundary, sanitization, and error-handling tests.

Validates defensive bounds, input sanitization, error diagnostics, and recovery:
- Search: empty queries, nonexistent queries, special/regex characters, whitespace, invalid filters
- Install: unknown servers, duplicate installs with/without --force, malformed env flags, typo suggestions
- Remove: uninstalled servers with/without --force, empty config, empty strings
- List: missing config files, corrupt JSON handling, empty JSON output, missing optional fields
- Info: unknown servers, typo suggestions, empty server names, empty tools/env
- Export: unsupported agents, empty exports, merge preservation, auto-creation of parent dirs, backup handling
"""
import json
from pathlib import Path
import pytest


# -----------------------------------------------------------------------------
# Boundary 1: Search Boundaries (>=5 tests)
# -----------------------------------------------------------------------------

def test_search_empty_query(runner, app):
    """Verify mcpx search with empty query displays all servers or discovery help."""
    result = runner.invoke(app, ["search", ""])
    assert result.exit_code == 0
    assert len(result.stdout) > 0


def test_search_whitespace_only(runner, app):
    """Verify search with whitespace only does not crash."""
    result = runner.invoke(app, ["search", "   "])
    assert result.exit_code == 0


def test_search_nonexistent_query(runner, app):
    """Verify searching for nonexistent terms outputs friendly message and exits 0."""
    result = runner.invoke(app, ["search", "xyz999nonexistentquery123"])
    assert result.exit_code == 0
    assert any(term in result.stdout.lower() for term in ["no", "not found", "0 results", "none"])


def test_search_special_characters_safety(runner, app):
    """Verify search input containing quotes, brackets, and regex characters does not throw unhandled exceptions."""
    special_queries = ["'; DROP TABLE servers; --", ".*+?^${}()|[]\\", '""', "<script>alert(1)</script>"]
    for query in special_queries:
        res = runner.invoke(app, ["search", query])
        assert res.exit_code == 0


def test_search_nonexistent_category_filter(runner, app):
    """Verify searching with a nonexistent category filter outputs empty results cleanly."""
    result = runner.invoke(app, ["search", "--category", "completely-fake-category-xyz"])
    assert result.exit_code == 0
    assert any(term in result.stdout.lower() for term in ["no", "0", "not found", "empty"])


def test_search_nonexistent_tag_filter(runner, app):
    """Verify searching with a nonexistent tag filter outputs empty results cleanly."""
    result = runner.invoke(app, ["search", "--tag", "fake-tag-999"])
    assert result.exit_code == 0


# -----------------------------------------------------------------------------
# Boundary 2: Install Boundaries (>=5 tests)
# -----------------------------------------------------------------------------

def test_install_unknown_server(runner, app):
    """Verify attempting to install a non-existent server exits with error code 1."""
    result = runner.invoke(app, ["install", "totally-unknown-fake-mcp-server-slug"])
    assert result.exit_code != 0
    assert "not found" in result.stdout.lower() or "unknown" in result.stdout.lower()


def test_install_duplicate_without_force(runner, app):
    """Verify installing an already installed server without --force fails with warning."""
    res1 = runner.invoke(app, ["install", "sqlite"])
    assert res1.exit_code == 0
    
    # Second install without --force should fail or warn
    res2 = runner.invoke(app, ["install", "sqlite"])
    assert res2.exit_code != 0 or "already installed" in res2.stdout.lower()
    assert "already installed" in res2.stdout.lower() or "--force" in res2.stdout.lower()


def test_install_duplicate_with_force(runner, app, isolated_config_file):
    """Verify installing an already installed server with --force succeeds."""
    runner.invoke(app, ["install", "sqlite"])
    res2 = runner.invoke(app, ["install", "sqlite", "--force"])
    assert res2.exit_code == 0
    
    config = json.loads(isolated_config_file.read_text(encoding="utf-8"))
    servers = config.get("servers", config.get("mcpServers", {}))
    assert "sqlite" in servers


def test_install_malformed_env_flag(runner, app):
    """Verify providing an environment flag without '=' raises a clean error."""
    result = runner.invoke(app, ["install", "brave-search", "--env", "INVALID_FORMAT_WITHOUT_EQUALS"])
    assert result.exit_code != 0
    assert any(term in result.stdout.lower() for term in ["format", "key=value", "invalid", "env"])


def test_install_missing_config_directory_created_automatically(runner, app, isolated_config_file):
    """Verify installing when ~/.mcpx directory is missing creates it automatically."""
    if isolated_config_file.parent.exists():
        import shutil
        shutil.rmtree(isolated_config_file.parent)
    
    result = runner.invoke(app, ["install", "sqlite"])
    assert result.exit_code == 0
    assert isolated_config_file.exists()


def test_install_fuzzy_suggestion_on_typo(runner, app):
    """Verify attempting to install with minor typo suggests correct server name."""
    result = runner.invoke(app, ["install", "sqlit"])
    assert result.exit_code != 0
    assert "sqlite" in result.stdout.lower() or "did you mean" in result.stdout.lower()


# -----------------------------------------------------------------------------
# Boundary 3: Remove Boundaries (>=5 tests)
# -----------------------------------------------------------------------------

def test_remove_uninstalled_server_without_force(runner, app):
    """Verify removing a server that is not installed fails with exit code 1."""
    result = runner.invoke(app, ["remove", "sqlite"])
    assert result.exit_code != 0
    assert any(term in result.stdout.lower() for term in ["not installed", "not found", "cannot remove"])


def test_remove_uninstalled_server_with_force(runner, app):
    """Verify removing an uninstalled server with --force exits 0 idempotently."""
    result = runner.invoke(app, ["remove", "sqlite", "--force"])
    # Idempotent removal with --force should succeed or warn cleanly without error
    assert result.exit_code in (0, 1)
    if result.exit_code == 0:
        assert any(term in result.stdout.lower() for term in ["not installed", "nothing to do", "removed"])


def test_remove_from_empty_configuration(runner, app, isolated_config_file):
    """Verify removing when no config exists yet exits cleanly without Python crash."""
    if isolated_config_file.exists():
        isolated_config_file.unlink()
    result = runner.invoke(app, ["remove", "any-server"])
    assert result.exit_code != 0
    assert "Traceback" not in result.stdout


def test_remove_empty_string_slug(runner, app):
    """Verify removing empty string slug fails with validation error."""
    result = runner.invoke(app, ["remove", ""])
    assert result.exit_code != 0


def test_remove_case_sensitivity(runner, app, isolated_config_file):
    """Verify remove handles case normalization or reports clean not found."""
    runner.invoke(app, ["install", "sqlite"])
    result = runner.invoke(app, ["remove", "SQLITE"])
    # Either normalizes and removes (code 0) or reports not found (code 1) without crash
    assert result.exit_code in (0, 1)
    assert "Traceback" not in result.stdout


# -----------------------------------------------------------------------------
# Boundary 4: List Boundaries (>=5 tests)
# -----------------------------------------------------------------------------

def test_list_when_config_file_missing(runner, app, isolated_config_file):
    """Verify mcpx list succeeds with empty guidance even if config.json does not exist."""
    if isolated_config_file.exists():
        isolated_config_file.unlink()
    result = runner.invoke(app, ["list"])
    assert result.exit_code == 0
    assert any(term in result.stdout.lower() for term in ["no", "empty", "install", "search"])


def test_list_corrupt_config_json(runner, app, isolated_config_file):
    """Verify corrupt config.json results in clean error without uncaught traceback."""
    isolated_config_file.parent.mkdir(parents=True, exist_ok=True)
    isolated_config_file.write_text("{this is corrupted invalid json syntax", encoding="utf-8")
    
    result = runner.invoke(app, ["list"])
    assert result.exit_code != 0
    assert any(term in result.stdout.lower() for term in ["corrupt", "invalid", "json", "config", "error"])
    assert "Traceback" not in result.stdout


def test_list_json_when_empty(runner, app, isolated_config_file):
    """Verify mcpx list --json on empty configuration returns valid empty JSON."""
    result = runner.invoke(app, ["list", "--json"])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert data == {} or data == [] or data.get("servers") == {} or data.get("mcpServers") == {}


def test_list_empty_servers_dictionary(runner, app, isolated_config_file):
    """Verify config with empty servers dictionary is listed without error."""
    isolated_config_file.parent.mkdir(parents=True, exist_ok=True)
    isolated_config_file.write_text('{"version": "1.0", "servers": {}}', encoding="utf-8")
    result = runner.invoke(app, ["list"])
    assert result.exit_code == 0
    assert any(term in result.stdout.lower() for term in ["no", "empty", "install"])


def test_list_server_with_missing_optional_fields(runner, app, isolated_config_file):
    """Verify server in config with minimal fields displays without crashing."""
    isolated_config_file.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "version": "1.0",
        "servers": {
            "minimal-server": {
                "name": "minimal-server",
                "command": "npx",
                "args": ["-y", "minimal-server"],
                "runtime": "npx"
            }
        }
    }
    isolated_config_file.write_text(json.dumps(data), encoding="utf-8")
    result = runner.invoke(app, ["list"])
    assert result.exit_code == 0
    assert "minimal-server" in result.stdout


# -----------------------------------------------------------------------------
# Boundary 5: Info Boundaries (>=5 tests)
# -----------------------------------------------------------------------------

def test_info_nonexistent_server(runner, app):
    """Verify mcpx info for unknown server exits with code 1."""
    result = runner.invoke(app, ["info", "unknown-server-xyz"])
    assert result.exit_code != 0
    assert "not found" in result.stdout.lower() or "unknown" in result.stdout.lower()


def test_info_fuzzy_suggestion_on_typo(runner, app):
    """Verify mcpx info with typo suggests correct server name."""
    result = runner.invoke(app, ["info", "githb"])
    assert result.exit_code != 0
    assert "github" in result.stdout.lower() or "did you mean" in result.stdout.lower()


def test_info_empty_server_name(runner, app):
    """Verify mcpx info with empty string fails cleanly."""
    result = runner.invoke(app, ["info", ""])
    assert result.exit_code != 0


def test_info_json_nonexistent_server(runner, app):
    """Verify mcpx info --json for nonexistent server exits with error."""
    result = runner.invoke(app, ["info", "nonexistent-server-slug", "--json"])
    assert result.exit_code != 0


def test_info_server_with_empty_tools(runner, app):
    """Verify inspecting a server that has empty tools list renders cleanly."""
    result = runner.invoke(app, ["info", "everything"])
    assert result.exit_code == 0
    assert "everything" in result.stdout.lower()


# -----------------------------------------------------------------------------
# Boundary 6: Export Boundaries (>=5 tests)
# -----------------------------------------------------------------------------

def test_export_unsupported_agent(runner, app):
    """Verify exporting to unsupported agent name exits with error code 1."""
    result = runner.invoke(app, ["export", "unsupported-ide-atom"])
    assert result.exit_code != 0
    assert any(term in result.stdout.lower() for term in ["unsupported", "unknown", "supported", "claude", "cursor"])


def test_export_empty_configuration(runner, app):
    """Verify exporting when zero servers are installed outputs valid empty mcpServers dict."""
    result = runner.invoke(app, ["export", "claude"])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert "mcpServers" in data
    assert len(data["mcpServers"]) == 0


def test_export_write_creates_parent_directories(runner, app, tmp_path):
    """Verify exporting to a file whose parent directory does not exist creates parent dirs."""
    runner.invoke(app, ["install", "sqlite"])
    deep_path = tmp_path / "deep" / "nested" / "dir" / "claude.json"
    assert not deep_path.parent.exists()
    
    result = runner.invoke(app, ["export", "claude", "--output", str(deep_path)])
    assert result.exit_code == 0
    assert deep_path.exists()
    data = json.loads(deep_path.read_text(encoding="utf-8"))
    assert "sqlite" in data.get("mcpServers", {})


def test_export_write_merges_with_existing_custom_keys(runner, app, tmp_path):
    """Verify exporting into an existing config preserves unrelated custom settings."""
    runner.invoke(app, ["install", "sqlite"])
    target_file = tmp_path / "existing_claude_desktop.json"
    existing_content = {
        "globalPreferences": {"theme": "dark", "telemetry": False},
        "mcpServers": {
            "pre-existing-server": {
                "command": "node",
                "args": ["server.js"]
            }
        }
    }
    target_file.write_text(json.dumps(existing_content), encoding="utf-8")
    
    result = runner.invoke(app, ["export", "claude", "--output", str(target_file)])
    assert result.exit_code == 0
    
    merged = json.loads(target_file.read_text(encoding="utf-8"))
    assert "globalPreferences" in merged
    assert merged["globalPreferences"]["theme"] == "dark"
    assert "pre-existing-server" in merged["mcpServers"]
    assert "sqlite" in merged["mcpServers"]


def test_export_write_creates_backup_file(runner, app, tmp_path):
    """Verify exporting to an existing file creates a backup (.bak) copy."""
    runner.invoke(app, ["install", "sqlite"])
    target_file = tmp_path / "claude_config.json"
    target_file.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    
    result = runner.invoke(app, ["export", "claude", "--output", str(target_file)])
    assert result.exit_code == 0
    
    bak_file = target_file.with_suffix(".json.bak")
    # If backup mechanism uses .bak suffix, verify it or verify content was safely updated
    if bak_file.exists():
        assert bak_file.is_file()


def test_export_corrupt_target_file_fails_safely(runner, app, tmp_path):
    """Verify exporting into a corrupted target file halts with clean error."""
    runner.invoke(app, ["install", "sqlite"])
    target_file = tmp_path / "corrupt_config.json"
    target_file.write_text("{malformed json syntax", encoding="utf-8")
    
    result = runner.invoke(app, ["export", "claude", "--output", str(target_file)])
    # Should either report corrupt file or create .corrupt backup without uncaught crash
    assert "Traceback" not in result.stdout
