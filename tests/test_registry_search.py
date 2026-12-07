"""Unit tests for MCP registry loading and fuzzy search."""

import json
from pathlib import Path
import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from mcpx import __version__
from mcpx.cli import app
from mcpx.exceptions import (
    ConfigCorruptedError,
    ExporterError,
    McpxError,
    RegistryLoadError,
    RuntimeNotAvailableError,
    ServerAlreadyInstalledError,
    ServerNotFoundError,
    ServerNotInstalledError,
    UnsupportedAgentError,
)
from mcpx.paths import (
    get_agent_config_path,
    get_bundled_registry_path,
    get_config_dir,
    get_config_file,
    get_registry_file,
    get_user_registry_path,
    resolve_runtime_executable,
)
from mcpx.registry import (
    EnvVarModel,
    Registry,
    SearchResult,
    ServerModel,
    ToolModel,
    compute_string_similarity,
)
from mcpx.ui import (
    get_did_you_mean,
    render_error,
    render_info_json,
    render_search_json,
    render_search_table,
    render_server_info,
)


# =============================================================================
# 1. Registry Catalog Verification (registry/servers.json)
# =============================================================================

def test_bundled_servers_json_catalog():
    """Verify registry/servers.json has at least 20 curated servers and validates cleanly."""
    path = get_bundled_registry_path()
    assert path.is_file(), f"Catalog file not found at {path}"

    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    assert isinstance(data, list)
    assert len(data) >= 20

    slugs = set()
    required_names = {
        "filesystem", "brave-search", "fetch", "postgres", "sqlite",
        "git", "github", "slack", "puppeteer", "google-maps",
        "memory", "everything", "time", "sequential-thinking", "sentry",
        "docker", "duckdb", "redis", "gitlab", "obsidian"
    }

    for item in data:
        server = ServerModel.model_validate(item)
        assert server.slug
        assert server.command
        assert server.runtime in ("npx", "uvx", "pipx", "docker")
        assert server.description
        assert server.category
        slugs.add(server.slug)

    for req in required_names:
        assert req in slugs, f"Mandatory server '{req}' missing from registry"


# =============================================================================
# 2. Pydantic Models & Data Contracts
# =============================================================================

def test_server_model_sync_env_vars_and_tools():
    """Verify bidirectional model synchronization for env_vars and tool_models."""
    raw = {
        "slug": "custom-server",
        "description": "A custom test server",
        "runtime": "uvx",
        "command": "uvx",
        "args": ["custom-pkg"],
        "env": {"API_TOKEN": "${API_TOKEN}"},
        "required_env": ["API_TOKEN"],
        "env_descriptions": {"API_TOKEN": "User API Token"},
        "tools": ["query_custom", "update_custom"],
    }
    s = ServerModel.model_validate(raw)
    assert s.name == "custom-server"
    assert len(s.env_vars) == 1
    assert s.env_vars[0].name == "API_TOKEN"
    assert s.env_vars[0].required is True
    assert s.env_vars[0].description == "User API Token"
    assert len(s.tool_models) == 2
    assert s.tool_models[0].name == "query_custom"
    assert s.tool_models[1].name == "update_custom"


def test_server_model_invalid_runtime_raises():
    """Verify unsupported runtime raises validation error."""
    with pytest.raises(ValidationError):
        ServerModel(slug="bad", command="bad", runtime="unsupported_runtime")


def test_search_result_unpacking_and_indexing():
    """Verify SearchResult supports transparent 2-tuple unpacking and indexing."""
    server = ServerModel(
        slug="test-unpack",
        description="test",
        runtime="npx",
        command="npx",
    )
    res = SearchResult(server=server, score=95.5, matched_fields=["name"])

    # Unpack as tuple
    s, score = res
    assert s.slug == "test-unpack"
    assert score == 95.5

    # Index access
    assert res[0].slug == "test-unpack"
    assert res[1] == 95.5
    assert res.matched_fields == ["name"]


# =============================================================================
# 3. Path Resolution & Hermetic Test Isolation
# =============================================================================

def test_paths_config_isolation(tmp_path, monkeypatch):
    """Verify MCPX_CONFIG_DIR and MCPX_CONFIG_PATH overrides are honored."""
    custom_dir = tmp_path / "custom_mcpx"
    custom_file = custom_dir / "custom_config.json"
    monkeypatch.setenv("MCPX_CONFIG_DIR", str(custom_dir))
    monkeypatch.setenv("MCPX_CONFIG_PATH", str(custom_file))

    assert get_config_dir() == custom_dir.resolve()
    assert get_config_file() == custom_file.resolve()
    assert get_user_registry_path() == (custom_dir / "servers.json").resolve()


def test_paths_agent_resolution(tmp_path):
    """Verify agent configuration paths resolution."""
    ws = tmp_path / "workspace"
    ws.mkdir()

    cursor_ws = get_agent_config_path("cursor", workspace=ws)
    assert cursor_ws == (ws / ".cursor" / "mcp.json").resolve()

    vscode_ws = get_agent_config_path("vscode", workspace=ws)
    assert vscode_ws == (ws / ".vscode" / "mcp.json").resolve()

    claude_path = get_agent_config_path("claude")
    assert "claude_desktop_config.json" in claude_path.name

    windsurf_path = get_agent_config_path("windsurf")
    assert windsurf_path.name == "mcp_config.json"

    with pytest.raises(UnsupportedAgentError):
        get_agent_config_path("unknown_assistant")


def test_resolve_runtime_executable():
    """Verify system executable lookup."""
    python_exec = resolve_runtime_executable("python")
    assert python_exec is not None


# =============================================================================
# 4. Exception Hierarchy & Remediation Suggestions
# =============================================================================

def test_exceptions_hierarchy():
    """Verify McpxError domain exception hierarchy and formatting."""
    err = McpxError("General failure", suggestion="Try re-running with --verbose")
    assert "General failure" in str(err)
    assert "Tip: Try re-running" in str(err)
    assert err.exit_code == 1

    snf = ServerNotFoundError("nonexistent", available_servers=["sqlite", "postgres"])
    assert "nonexistent" in snf.message
    assert "Did you mean" in snf.suggestion or "Run 'mcpx search" in snf.suggestion

    corrupt = ConfigCorruptedError(Path("/dummy/config.json"), details="Unexpected token")
    assert "corrupted" in corrupt.message
    assert corrupt.details == "Unexpected token"

    rna = RuntimeNotAvailableError("uvx", "uvx")
    assert "uvx" in rna.message
    assert "astral-sh/uv" in rna.suggestion


# =============================================================================
# 5. Search Engine & Multi-Field Fuzzy Match
# =============================================================================

def test_search_exact_and_prefix_ranking():
    """Verify exact match scores highest, followed by prefix and fuzzy."""
    reg = Registry()
    results = reg.search(query="sqlite")
    assert len(results) > 0
    assert results[0].server.slug == "sqlite"
    assert results[0].score >= 100.0


def test_search_by_tool_name():
    """Verify searching for an exposed tool finds the hosting server."""
    reg = Registry()
    results = reg.search(query="read_file")
    assert any(r.server.slug == "filesystem" for r in results)


def test_search_by_tag_and_category():
    """Verify searching by category and tag combinations."""
    reg = Registry()
    db_results = reg.search(category="database")
    db_slugs = {r.server.slug for r in db_results}
    assert "sqlite" in db_slugs
    assert "postgres" in db_slugs

    git_results = reg.search(tag="git")
    git_slugs = {r.server.slug for r in git_results}
    assert "git" in git_slugs or "github" in git_slugs


def test_search_runtime_filter():
    """Verify filtering by runtime returns only matching servers."""
    reg = Registry()
    docker_results = reg.search(runtime="docker")
    assert all(r.server.runtime == "docker" for r in docker_results)
    assert any(r.server.slug == "docker" for r in docker_results)


def test_search_empty_query_returns_all_matching_filters():
    """Verify empty search query returns full catalog with score 1.0."""
    reg = Registry()
    all_servers = reg.search(query="")
    assert len(all_servers) >= 20
    assert all(r.score == 1.0 for r in all_servers)


def test_user_registry_override(tmp_path, monkeypatch):
    """Verify user overrides in ~/.mcpx/servers.json take precedence or append."""
    user_dir = tmp_path / ".mcpx"
    user_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("MCPX_CONFIG_DIR", str(user_dir))

    user_servers = [
        {
            "slug": "sqlite",
            "name": "sqlite",
            "display_name": "Custom Overridden SQLite",
            "description": "User custom description",
            "runtime": "uvx",
            "command": "uvx",
        },
        {
            "slug": "brand-new-server",
            "name": "brand-new-server",
            "description": "User added server",
            "runtime": "npx",
            "command": "npx",
        }
    ]
    (user_dir / "servers.json").write_text(json.dumps(user_servers), encoding="utf-8")

    reg = Registry(user_registry_file=user_dir / "servers.json")
    sqlite_server = reg.get("sqlite")
    assert sqlite_server is not None
    assert sqlite_server.display_name == "Custom Overridden SQLite"

    new_server = reg.get("brand-new-server")
    assert new_server is not None
    assert new_server.slug == "brand-new-server"


def test_registry_corrupted_json_raises(tmp_path):
    """Verify malformed JSON in registry raises RegistryLoadError."""
    bad_file = tmp_path / "bad_servers.json"
    bad_file.write_text("{ unclosed json: ...", encoding="utf-8")

    reg = Registry(registry_file=bad_file)
    with pytest.raises(RegistryLoadError):
        reg.load()


# =============================================================================
# 6. UI Formatting & JSON Output
# =============================================================================

def test_ui_table_rendering(capsys):
    """Verify render_search_table renders without exception."""
    reg = Registry()
    results = reg.search(query="git", limit=5)
    render_search_table(results, query="git")
    captured = capsys.readouterr()
    assert "git" in captured.out.lower()


def test_ui_server_info_rendering(capsys):
    """Verify render_server_info renders card details."""
    reg = Registry()
    server = reg.get("sqlite")
    assert server is not None
    render_server_info(server)
    captured = capsys.readouterr()
    assert "sqlite" in captured.out.lower()
    assert "database" in captured.out.lower()


def test_ui_search_json_output(capsys):
    """Verify render_search_json emits valid, parseable JSON."""
    reg = Registry()
    results = reg.search(query="sqlite")
    render_search_json(results)
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert isinstance(data, list)
    assert data[0]["name"] == "sqlite"


def test_did_you_mean_resolution():
    """Verify typo matching suggestions."""
    match = get_did_you_mean("githb", ["github", "gitlab", "filesystem"])
    assert match == "github"

    match2 = get_did_you_mean("postgre", ["postgres", "sqlite", "redis"])
    assert match2 == "postgres"
