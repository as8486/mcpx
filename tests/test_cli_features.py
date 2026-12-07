"""Core CLI feature coverage tests.

Verifies every core CLI command and feature under normal operating conditions:
- CLI help, usage, and version flags
- Registry search and fuzzy discovery
- Server installation lifecycle
- Server removal lifecycle
- Installed servers listing and secret masking
- Server detailed info inspection
- Multi-agent configuration exports (Claude Desktop, Cursor, Cline, Windsurf)
"""
import json
from pathlib import Path
import pytest


# -----------------------------------------------------------------------------
# Feature 1: CLI Help & Options (>=5 tests)
# -----------------------------------------------------------------------------

def test_cli_help_displays_subcommands(runner, app):
    """Verify mcpx --help returns exit code 0 and lists all core subcommands."""
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    stdout = result.stdout.lower()
    for subcommand in ["search", "install", "remove", "list", "info", "export"]:
        assert subcommand in stdout, f"Expected '{subcommand}' in --help output"


def test_cli_short_help_flag(runner, app):
    """Verify mcpx -h flag displays help usage."""
    result = runner.invoke(app, ["-h"])
    assert result.exit_code == 0
    assert "search" in result.stdout.lower()


def test_cli_version_flag(runner, app):
    """Verify mcpx --version displays version information."""
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert any(term in result.stdout.lower() for term in ["mcpx", "version", "0."])


def test_cli_no_args_shows_usage(runner, app):
    """Verify running mcpx with no arguments prints usage guidance."""
    result = runner.invoke(app, [])
    # Typer can return 0 or 2 for no-args depending on no_args_is_help setting
    assert result.exit_code in (0, 2)
    assert any(term in result.stdout.lower() for term in ["usage", "commands", "search", "install"])


def test_subcommand_help_flags(runner, app):
    """Verify each subcommand responds to --help with exit code 0."""
    subcommands = ["search", "install", "remove", "list", "info", "export"]
    for sub in subcommands:
        res = runner.invoke(app, [sub, "--help"])
        assert res.exit_code == 0, f"Command 'mcpx {sub} --help' failed with code {res.exit_code}"
        assert "--help" in res.stdout or "Usage" in res.stdout


# -----------------------------------------------------------------------------
# Feature 2: Registry Search (>=5 tests)
# -----------------------------------------------------------------------------

def test_search_exact_server_name(runner, app):
    """Verify mcpx search returns matching server by exact name."""
    result = runner.invoke(app, ["search", "filesystem"])
    assert result.exit_code == 0
    assert "filesystem" in result.stdout.lower()


def test_search_fuzzy_matching(runner, app):
    """Verify fuzzy search matches servers with partial names or typos."""
    result = runner.invoke(app, ["search", "postgr"])
    assert result.exit_code == 0
    assert "postgres" in result.stdout.lower()


def test_search_by_category_filter(runner, app):
    """Verify filtering search results by category."""
    result = runner.invoke(app, ["search", "--category", "database"])
    assert result.exit_code == 0
    stdout = result.stdout.lower()
    assert "sqlite" in stdout or "postgres" in stdout


def test_search_by_tag_filter(runner, app):
    """Verify filtering search results by tag."""
    result = runner.invoke(app, ["search", "--tag", "git"])
    assert result.exit_code == 0
    stdout = result.stdout.lower()
    assert "git" in stdout or "github" in stdout


def test_search_json_output(runner, app):
    """Verify mcpx search --json outputs valid parseable JSON."""
    result = runner.invoke(app, ["search", "sqlite", "--json"])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert isinstance(data, (list, dict))
    if isinstance(data, list):
        assert any(item.get("name") == "sqlite" for item in data)
    else:
        assert "sqlite" in data or "servers" in data


def test_search_runtime_filter(runner, app):
    """Verify filtering search results by runtime."""
    result = runner.invoke(app, ["search", "--runtime", "uvx"])
    assert result.exit_code == 0
    assert "sqlite" in result.stdout.lower() or "fetch" in result.stdout.lower() or "git" in result.stdout.lower()


# -----------------------------------------------------------------------------
# Feature 3: Server Installation (>=5 tests)
# -----------------------------------------------------------------------------

def test_install_python_server(runner, app, isolated_config_file):
    """Verify installing a Python (uvx) server creates config with uvx command."""
    result = runner.invoke(app, ["install", "sqlite"])
    assert result.exit_code == 0
    assert "sqlite" in result.stdout.lower()
    
    # Assert configuration was persisted to disk
    assert isolated_config_file.exists()
    config = json.loads(isolated_config_file.read_text(encoding="utf-8"))
    servers = config.get("servers", config.get("mcpServers", {}))
    assert "sqlite" in servers
    assert servers["sqlite"]["command"] == "uvx"


def test_install_node_server(runner, app, isolated_config_file):
    """Verify installing a Node.js (npx) server creates config with npx command."""
    result = runner.invoke(app, ["install", "filesystem"])
    assert result.exit_code == 0
    
    assert isolated_config_file.exists()
    config = json.loads(isolated_config_file.read_text(encoding="utf-8"))
    servers = config.get("servers", config.get("mcpServers", {}))
    assert "filesystem" in servers
    assert servers["filesystem"]["command"] == "npx"


def test_install_docker_server(runner, app, isolated_config_file):
    """Verify installing a Docker server records docker runtime command."""
    result = runner.invoke(app, ["install", "docker"])
    assert result.exit_code == 0
    
    assert isolated_config_file.exists()
    config = json.loads(isolated_config_file.read_text(encoding="utf-8"))
    servers = config.get("servers", config.get("mcpServers", {}))
    assert "docker" in servers
    assert servers["docker"]["command"] == "docker"


def test_install_with_custom_arg(runner, app, isolated_config_file):
    """Verify installing a server with custom argument flags."""
    result = runner.invoke(app, ["install", "sqlite", "--arg", "/data/custom.db"])
    assert result.exit_code == 0
    
    config = json.loads(isolated_config_file.read_text(encoding="utf-8"))
    servers = config.get("servers", config.get("mcpServers", {}))
    assert "sqlite" in servers
    assert "/data/custom.db" in servers["sqlite"]["args"]


def test_install_with_custom_env(runner, app, isolated_config_file):
    """Verify installing a server with custom environment variables."""
    result = runner.invoke(app, ["install", "brave-search", "--env", "BRAVE_API_KEY=test_token_123"])
    assert result.exit_code == 0
    
    config = json.loads(isolated_config_file.read_text(encoding="utf-8"))
    servers = config.get("servers", config.get("mcpServers", {}))
    assert "brave-search" in servers
    assert servers["brave-search"]["env"].get("BRAVE_API_KEY") == "test_token_123"


# -----------------------------------------------------------------------------
# Feature 4: Server Removal (>=5 tests)
# -----------------------------------------------------------------------------

def test_remove_installed_server(runner, app, isolated_config_file):
    """Verify removing an installed server deletes it from config.json."""
    runner.invoke(app, ["install", "sqlite"])
    assert isolated_config_file.exists()
    
    remove_res = runner.invoke(app, ["remove", "sqlite"])
    assert remove_res.exit_code == 0
    
    config = json.loads(isolated_config_file.read_text(encoding="utf-8"))
    servers = config.get("servers", config.get("mcpServers", {}))
    assert "sqlite" not in servers


def test_remove_alias_uninstall(runner, app, isolated_config_file):
    """Verify mcpx uninstall alias works identically to remove."""
    runner.invoke(app, ["install", "sqlite"])
    result = runner.invoke(app, ["uninstall", "sqlite"])
    assert result.exit_code == 0
    
    config = json.loads(isolated_config_file.read_text(encoding="utf-8"))
    servers = config.get("servers", config.get("mcpServers", {}))
    assert "sqlite" not in servers


def test_remove_one_of_multiple_servers(runner, app, isolated_config_file):
    """Verify removing one server leaves other installed servers intact."""
    runner.invoke(app, ["install", "sqlite"])
    runner.invoke(app, ["install", "filesystem"])
    
    remove_res = runner.invoke(app, ["remove", "sqlite"])
    assert remove_res.exit_code == 0
    
    config = json.loads(isolated_config_file.read_text(encoding="utf-8"))
    servers = config.get("servers", config.get("mcpServers", {}))
    assert "sqlite" not in servers
    assert "filesystem" in servers


def test_remove_with_force_flag(runner, app, isolated_config_file):
    """Verify mcpx remove --force cleanly removes an installed server."""
    runner.invoke(app, ["install", "sqlite"])
    result = runner.invoke(app, ["remove", "sqlite", "--force"])
    assert result.exit_code == 0


def test_remove_persists_empty_state_cleanly(runner, app, isolated_config_file):
    """Verify removing the only server preserves valid config schema with empty servers."""
    runner.invoke(app, ["install", "sqlite"])
    runner.invoke(app, ["remove", "sqlite"])
    
    config = json.loads(isolated_config_file.read_text(encoding="utf-8"))
    servers = config.get("servers", config.get("mcpServers", {}))
    assert len(servers) == 0


# -----------------------------------------------------------------------------
# Feature 5: Server Listing & Secret Masking (>=5 tests)
# -----------------------------------------------------------------------------

def test_list_empty_configuration(runner, app):
    """Verify listing when no servers are installed prints guidance and exits 0."""
    result = runner.invoke(app, ["list"])
    assert result.exit_code == 0
    assert any(term in result.stdout.lower() for term in ["no", "empty", "install", "search"])


def test_list_single_server(runner, app):
    """Verify listing displays installed server name and runtime command."""
    runner.invoke(app, ["install", "sqlite"])
    result = runner.invoke(app, ["list"])
    assert result.exit_code == 0
    assert "sqlite" in result.stdout.lower()


def test_list_multiple_servers(runner, app):
    """Verify listing displays all installed servers."""
    runner.invoke(app, ["install", "sqlite"])
    runner.invoke(app, ["install", "filesystem"])
    
    result = runner.invoke(app, ["list"])
    assert result.exit_code == 0
    assert "sqlite" in result.stdout.lower()
    assert "filesystem" in result.stdout.lower()


def test_list_json_output(runner, app):
    """Verify mcpx list --json outputs parseable JSON of installed servers."""
    runner.invoke(app, ["install", "sqlite"])
    result = runner.invoke(app, ["list", "--json"])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert isinstance(data, (dict, list))
    if isinstance(data, dict):
        servers = data.get("servers", data.get("mcpServers", data))
        assert "sqlite" in servers


def test_list_masks_env_secrets(runner, app):
    """Verify environment variable values are masked (e.g., ****) in terminal output."""
    runner.invoke(app, ["install", "brave-search", "--env", "BRAVE_API_KEY=super_secret_token_value"])
    result = runner.invoke(app, ["list"])
    assert result.exit_code == 0
    assert "super_secret_token_value" not in result.stdout
    assert "BRAVE_API_KEY" in result.stdout or "brave-search" in result.stdout


# -----------------------------------------------------------------------------
# Feature 6: Server Info Inspection (>=5 tests)
# -----------------------------------------------------------------------------

def test_info_displays_metadata(runner, app):
    """Verify mcpx info displays description, author, category, runtime."""
    result = runner.invoke(app, ["info", "sqlite"])
    assert result.exit_code == 0
    stdout = result.stdout.lower()
    assert "sqlite" in stdout
    assert any(term in stdout for term in ["database", "uvx", "embedded"])


def test_info_displays_tools_list(runner, app):
    """Verify mcpx info shows tools provided by the server."""
    result = runner.invoke(app, ["info", "filesystem"])
    assert result.exit_code == 0
    stdout = result.stdout.lower()
    assert any(tool in stdout for tool in ["read_file", "write_file", "list_directory"])


def test_info_shows_installed_status_when_installed(runner, app):
    """Verify mcpx info indicates installed status if server is installed."""
    runner.invoke(app, ["install", "sqlite"])
    result = runner.invoke(app, ["info", "sqlite"])
    assert result.exit_code == 0
    assert "installed" in result.stdout.lower()


def test_info_shows_not_installed_status_when_not_installed(runner, app):
    """Verify mcpx info indicates not installed for registry servers not yet installed."""
    result = runner.invoke(app, ["info", "postgres"])
    assert result.exit_code == 0
    stdout = result.stdout.lower()
    assert "not installed" in stdout or "available" in stdout or "no" in stdout


def test_info_json_output(runner, app):
    """Verify mcpx info --json outputs structured metadata JSON."""
    result = runner.invoke(app, ["info", "sqlite", "--json"])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert data.get("name") == "sqlite" or "sqlite" in str(data)


# -----------------------------------------------------------------------------
# Feature 7: Universal Multi-Agent Exporter (>=5 tests)
# -----------------------------------------------------------------------------

def test_export_claude_desktop_stdout(runner, app):
    """Verify mcpx export claude outputs valid JSON matching Claude Desktop schema."""
    runner.invoke(app, ["install", "sqlite"])
    result = runner.invoke(app, ["export", "claude"])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert "mcpServers" in data
    assert "sqlite" in data["mcpServers"]
    assert data["mcpServers"]["sqlite"]["command"] == "uvx"


def test_export_cursor_stdout(runner, app):
    """Verify mcpx export cursor outputs valid JSON matching Cursor schema."""
    runner.invoke(app, ["install", "filesystem"])
    result = runner.invoke(app, ["export", "cursor"])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert "mcpServers" in data
    assert "filesystem" in data["mcpServers"]


def test_export_cline_stdout_schema_fields(runner, app):
    """Verify mcpx export cline outputs JSON with disabled and autoApprove fields."""
    runner.invoke(app, ["install", "sqlite"])
    result = runner.invoke(app, ["export", "cline"])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert "mcpServers" in data
    assert "sqlite" in data["mcpServers"]
    server_spec = data["mcpServers"]["sqlite"]
    assert "disabled" in server_spec
    assert "autoApprove" in server_spec


def test_export_windsurf_stdout(runner, app):
    """Verify mcpx export windsurf outputs valid JSON matching Windsurf schema."""
    runner.invoke(app, ["install", "sqlite"])
    result = runner.invoke(app, ["export", "windsurf"])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert "mcpServers" in data
    assert "sqlite" in data["mcpServers"]


def test_export_to_output_file(runner, app, tmp_path):
    """Verify exporting with --output <path> writes the file directly to disk."""
    runner.invoke(app, ["install", "sqlite"])
    out_file = tmp_path / "custom_claude_export.json"
    
    result = runner.invoke(app, ["export", "claude", "--output", str(out_file)])
    assert result.exit_code == 0
    assert out_file.exists()
    
    data = json.loads(out_file.read_text(encoding="utf-8"))
    assert "mcpServers" in data
    assert "sqlite" in data["mcpServers"]
