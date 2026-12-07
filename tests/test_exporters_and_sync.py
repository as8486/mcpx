"""Tests for multi-agent exporters, dry-run, registry sync, preflight checks, and error handling."""

import io
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from mcpx.cli import app
from mcpx.config import ConfigManager, InstalledServer
from mcpx.exceptions import (
    ConfigCorruptedError,
    PackageNotFoundError,
    RegistrySyncError,
    ServerHandshakeError,
    UnsupportedAgentError,
)
from mcpx.exporters import (
    SUPPORTED_AGENTS,
    AllExporter,
    AntigravityExporter,
    ClaudeCodeExporter,
    CopilotExporter,
    GeminiExporter,
    get_all_exporters,
    get_exporter,
)
from mcpx.manager import ServerManager, perform_stdio_handshake, verify_package_exists
from mcpx.paths import (
    get_agent_config_path,
    get_antigravity_config_path,
    get_claude_code_config_path,
    get_copilot_config_path,
    get_gemini_config_path,
)
from mcpx.registry import Registry, ServerModel


# =============================================================================
# Export all agents and --dry-run preview
# =============================================================================

def test_export_single_agent_dry_run_stdout(runner: CliRunner):
    """Verify --dry-run outputs serialized JSON and prominent info panel without writing files."""
    runner.invoke(app, ["install", "sqlite"])
    res = runner.invoke(app, ["export", "claude", "--dry-run"])

    assert res.exit_code == 0
    assert "[DRY RUN] Config preview (no changes written to disk)" in res.output
    assert '"mcpServers"' in res.output
    assert '"sqlite"' in res.output


def test_export_single_agent_dry_run_skips_file_writing(runner: CliRunner, tmp_path: Path):
    """Verify --dry-run with --output does not touch or create the target file on disk."""
    runner.invoke(app, ["install", "sqlite"])
    out_file = tmp_path / "should_not_exist.json"

    res = runner.invoke(app, ["export", "claude", "--output", str(out_file), "--dry-run"])
    assert res.exit_code == 0
    assert not out_file.exists()
    assert "[DRY RUN] Config preview (no changes written to disk)" in res.output


def test_export_single_agent_dry_run_skips_backup(runner: CliRunner, tmp_path: Path):
    """Verify --dry-run on an existing target file does not create a .bak file or mutate it."""
    runner.invoke(app, ["install", "sqlite"])
    target_file = tmp_path / "existing.json"
    original_content = json.dumps({"custom": "value"}, indent=2)
    target_file.write_text(original_content, encoding="utf-8")

    res = runner.invoke(app, ["export", "claude", "--output", str(target_file), "--dry-run"])
    assert res.exit_code == 0
    assert not target_file.with_suffix(".json.bak").exists()
    assert target_file.read_text(encoding="utf-8") == original_content


def test_export_all_stdout(runner: CliRunner):
    """Verify exporting 'all' agent outputs a JSON dictionary mapping all registered agent names."""
    runner.invoke(app, ["install", "sqlite"])
    res = runner.invoke(app, ["export", "all"])
    assert res.exit_code == 0

    data = json.loads(res.stdout)
    expected_agents = [
        "claude",
        "cursor",
        "cline",
        "windsurf",
        "claude-code",
        "gemini",
        "copilot",
        "antigravity",
    ]
    for agent_name in expected_agents:
        assert agent_name in data
        assert "mcpServers" in data[agent_name]
        assert "sqlite" in data[agent_name]["mcpServers"]


def test_export_all_dry_run(runner: CliRunner, tmp_path: Path):
    """Verify mcpx export all --dry-run previews all configurations without writing."""
    runner.invoke(app, ["install", "sqlite"])
    out_dir = tmp_path / "configs_dir"

    res = runner.invoke(app, ["export", "all", "--output", str(out_dir), "--dry-run"])
    assert res.exit_code == 0
    assert "[DRY RUN] Config preview (no changes written to disk)" in res.output
    assert not out_dir.exists()


def test_export_all_to_output_directory(runner: CliRunner, tmp_path: Path):
    """Verify mcpx export all --output writes each agent configuration to its own file in dir."""
    runner.invoke(app, ["install", "sqlite"])
    out_dir = tmp_path / "exports"

    res = runner.invoke(app, ["export", "all", "--output", str(out_dir)])
    assert res.exit_code == 0
    assert out_dir.is_dir()

    expected_files = [
        "claude.json",
        "cursor.json",
        "cline.json",
        "windsurf.json",
        "claude-code.json",
        "gemini.json",
        "copilot.json",
        "antigravity.json",
    ]
    for fname in expected_files:
        fpath = out_dir / fname
        assert fpath.exists(), f"Missing exported file: {fname}"
        cfg = json.loads(fpath.read_text(encoding="utf-8"))
        assert "mcpServers" in cfg
        assert "sqlite" in cfg["mcpServers"]


def test_export_all_with_write_flag(runner: CliRunner):
    """Verify mcpx export all --write writes each agent to its respective default path."""
    runner.invoke(app, ["install", "sqlite"])
    res = runner.invoke(app, ["export", "all", "--write"])
    assert res.exit_code == 0
    assert "Exported 1 servers to all 8 agent configurations" in res.output


# =============================================================================
# Multi-agent exporters
# =============================================================================

def test_supported_agents_registry():
    """Verify all 8 agents plus 'all' are registered in SUPPORTED_AGENTS."""
    assert "all" in SUPPORTED_AGENTS
    assert "claude-code" in SUPPORTED_AGENTS
    assert "gemini" in SUPPORTED_AGENTS
    assert "copilot" in SUPPORTED_AGENTS
    assert "antigravity" in SUPPORTED_AGENTS
    assert len(get_all_exporters()) == 8


def test_claude_code_exporter(tmp_path: Path):
    """Verify ClaudeCodeExporter default path and formatting."""
    exporter = get_exporter("claude-code")
    assert isinstance(exporter, ClaudeCodeExporter)
    assert exporter.agent_name == "claude-code"

    default_path = exporter.get_default_path()
    assert default_path.name == ".claude.json"

    ws_path = exporter.get_default_path(workspace=tmp_path)
    assert ws_path == tmp_path / ".mcp.json"

    server = InstalledServer(
        name="test-server",
        slug="test-server",
        runtime="npx",
        command="npx",
        args=["-y", "test-pkg"],
        env={"API_KEY": "secret"},
    )
    formatted = exporter.format_server(server)
    assert formatted["command"] == "npx"
    assert formatted["args"] == ["-y", "test-pkg"]
    assert formatted["env"] == {"API_KEY": "secret"}


def test_gemini_exporter(tmp_path: Path):
    """Verify GeminiExporter default path and formatting."""
    exporter = get_exporter("gemini")
    assert isinstance(exporter, GeminiExporter)
    assert exporter.agent_name == "gemini"

    default_path = exporter.get_default_path()
    assert default_path.name == "settings.json"
    assert ".gemini" in str(default_path)

    ws_path = exporter.get_default_path(workspace=tmp_path)
    assert ws_path == tmp_path / ".gemini" / "settings.json"


def test_copilot_exporter(tmp_path: Path):
    """Verify CopilotExporter default path and formatting."""
    exporter = get_exporter("copilot")
    assert isinstance(exporter, CopilotExporter)
    assert exporter.agent_name == "copilot"

    default_path = exporter.get_default_path()
    assert ".vscode" in str(default_path)
    assert default_path.name == "mcp.json"

    ws_path = exporter.get_default_path(workspace=tmp_path)
    assert ws_path == tmp_path / ".vscode" / "mcp.json"


def test_antigravity_exporter(tmp_path: Path):
    """Verify AntigravityExporter default path and formatting."""
    exporter = get_exporter("antigravity")
    assert isinstance(exporter, AntigravityExporter)
    assert exporter.agent_name == "antigravity"

    default_path = exporter.get_default_path()
    assert "antigravity" in str(default_path)

    ws_path = exporter.get_default_path(workspace=tmp_path)
    assert ws_path == tmp_path / ".antigravity" / "mcp.json"


def test_paths_resolution_new_agents(tmp_path: Path):
    """Verify get_agent_config_path resolves the 4 new agent names and aliases."""
    cc_path = get_agent_config_path("claude-code")
    assert cc_path.name == ".claude.json"

    gemini_path = get_agent_config_path("gemini-cli")
    assert gemini_path.name == "settings.json"

    copilot_path = get_agent_config_path("github-copilot")
    assert copilot_path.name == "mcp.json"

    antigravity_path = get_agent_config_path("antigravity")
    assert "antigravity" in str(antigravity_path)


# =============================================================================
# Registry sync and remote fallback
# =============================================================================

def test_update_and_sync_commands_with_custom_catalog(runner: CliRunner, tmp_path: Path):
    """Verify mcpx update caches fetched payload into ~/.mcpx/servers.json."""
    custom_servers = [
        {
            "slug": "custom-synced-server",
            "name": "custom-synced-server",
            "description": "Synced from remote registry",
            "category": "utilities",
            "runtime": "uvx",
            "command": "uvx",
            "args": ["custom-pkg"],
            "tools": ["custom_tool"],
        }
    ]
    remote_file = tmp_path / "remote_servers.json"
    remote_file.write_text(json.dumps(custom_servers), encoding="utf-8")
    file_url = remote_file.as_uri()

    res = runner.invoke(app, ["update", "--url", file_url])
    assert res.exit_code == 0
    assert "Successfully synchronized 1 servers" in res.output

    # Verify Registry can now find the synced server immediately
    reg = Registry()
    found = reg.get("custom-synced-server")
    assert found is not None
    assert found.name == "custom-synced-server"

    # Test sync alias
    res_sync = runner.invoke(app, ["sync", "--url", file_url])
    assert res_sync.exit_code == 0


def test_update_command_handles_network_error(runner: CliRunner):
    """Verify mcpx update handles invalid URLs or network errors gracefully."""
    res = runner.invoke(app, ["update", "--url", "http://127.0.0.1:59999/nonexistent.json"])
    assert res.exit_code == 1
    assert "Registry Sync Error" in res.output or "Failed" in res.output


def test_runtime_api_fallback_slugs():
    """Verify Registry.get() resolves playwright, supabase, and linear via fallback."""
    reg = Registry()

    playwright_srv = reg.get("playwright")
    assert playwright_srv is not None
    assert playwright_srv.slug == "playwright"
    assert "@executeautomation/playwright-mcp-server" in playwright_srv.args

    supabase_srv = reg.get("supabase")
    assert supabase_srv is not None
    assert supabase_srv.slug == "supabase"

    linear_srv = reg.get("linear")
    assert linear_srv is not None
    assert linear_srv.slug == "linear"


def test_runtime_api_fallback_search():
    """Verify Registry.search() finds playwright and linear via fallback index."""
    reg = Registry()

    results_pw = reg.search(query="playwright")
    assert len(results_pw) > 0
    assert any(r.server.slug == "playwright" for r in results_pw)

    results_lin = reg.search(query="linear")
    assert len(results_lin) > 0
    assert any(r.server.slug == "linear" for r in results_lin)


# =============================================================================
# Pre-flight package validation and stdio handshake
# =============================================================================

def test_preflight_package_existence_npm():
    """Verify package existence check against npm for bundled servers."""
    assert verify_package_exists("npx", "@modelcontextprotocol/server-filesystem") is True


def test_preflight_package_existence_pypi():
    """Verify package existence check against PyPI for bundled servers."""
    assert verify_package_exists("uvx", "mcp-server-sqlite") is True


def test_preflight_package_not_found_raises():
    """Verify non-existent package raises PackageNotFoundError."""
    nonexistent = "pkg-definitely-does-not-exist-xyz-987654321"
    with pytest.raises(PackageNotFoundError):
        verify_package_exists("npx", nonexistent)


def test_install_preflight_flag_can_skip(runner: CliRunner):
    """Verify --no-preflight bypasses package existence verification."""
    res = runner.invoke(app, ["install", "sqlite", "--no-preflight"])
    assert res.exit_code == 0
    assert "installed successfully" in res.output


def test_stdio_handshake_success():
    """Verify perform_stdio_handshake correctly executes JSON-RPC initialize handshake."""
    # Run a lightweight python process mimicking an MCP server responding to initialize
    py_server_code = (
        "import sys, json; line = sys.stdin.readline(); "
        "req = json.loads(line); "
        "resp = {'jsonrpc': '2.0', 'id': req.get('id'), 'result': {'protocolVersion': '2024-11-05', 'capabilities': {}, 'serverInfo': {'name': 'test-server', 'version': '1.0'}}}; "
        "sys.stdout.write(json.dumps(resp) + '\\n'); sys.stdout.flush();"
    )
    result = perform_stdio_handshake(
        command=sys.executable,
        args=["-c", py_server_code],
        timeout=3.0,
        server_name="test-mcp",
    )
    assert result.get("serverInfo", {}).get("name") == "test-server"


def test_stdio_handshake_timeout():
    """Verify perform_stdio_handshake raises ServerHandshakeError on timeout."""
    # Process that sleeps without responding
    sleep_code = "import time; time.sleep(5)"
    with pytest.raises(ServerHandshakeError) as exc_info:
        perform_stdio_handshake(
            command=sys.executable,
            args=["-c", sleep_code],
            timeout=0.3,
            server_name="sleeping-server",
        )
    assert "Timed out" in str(exc_info.value)


# =============================================================================
# Config error handling
# =============================================================================

def test_binary_garbage_raises_clean_config_corrupted_error(tmp_path: Path):
    """Verify non-UTF-8 binary bytes trigger ConfigCorruptedError instead of UnicodeDecodeError."""
    bin_file = tmp_path / "binary_garbage.json"
    bin_file.write_bytes(b"\xff\xfe\x00\x80\xaa\xbb\xcc")

    cm = ConfigManager(config_file=bin_file)
    with pytest.raises(ConfigCorruptedError) as exc_info:
        cm.load()

    assert "non-utf-8" in str(exc_info.value).lower()
    assert exc_info.value.suggestion is not None


def test_cli_list_on_binary_garbage_renders_config_corrupted(runner: CliRunner, tmp_path: Path, monkeypatch):
    """Verify CLI list on non-UTF-8 binary bytes displays Config Corrupted panel (exit code 1)."""
    garbage_file = tmp_path / ".mcpx" / "config.json"
    garbage_file.parent.mkdir(parents=True, exist_ok=True)
    garbage_file.write_bytes(b"\xff\xfe\x00\x80\xaa\xbb\xcc")
    monkeypatch.setenv("MCPX_CONFIG_PATH", str(garbage_file))

    res = runner.invoke(app, ["list"])
    assert res.exit_code == 1
    assert "Config Corrupted" in res.output
    assert "Internal Error" not in res.output
