"""Tests for live tool inspection, CLI invocation, workspace config, dashboard UI, and bundles:
1. mcpx ping / mcpx test (Live Tool Inspector)
2. mcpx call (CLI Tool Invocation)
3. Project-Level mcpx.json & Workspace Mode (mcpx install --save and mcpx restore)
4. Interactive TUI / Live Dashboard (mcpx ui)
5. mcpx bundle (Portable Stack Sharing)
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict
import pytest
from typer.testing import CliRunner

from mcpx.bundle import (
    BUILTIN_BUNDLES,
    export_bundle,
    get_bundles_dir,
    import_bundle,
    list_bundles,
    load_bundle_source,
)
from mcpx.cli import app
from mcpx.config import (
    ConfigManager,
    InstalledServer,
    load_project_config,
    restore_project_config,
    save_to_project_config,
)
from mcpx.dashboard import (
    build_dashboard_panel,
    build_dashboard_table,
    run_dashboard,
)
from mcpx.exceptions import BundleError, McpxError, ToolExecutionError
from mcpx.inspector import (
    McpClient,
    execute_tool,
    format_tools_table,
    inspect_server,
    parse_tool_args,
)
from mcpx.paths import find_project_config, get_project_config_path


@pytest.fixture
def mock_mcp_server_script(tmp_path) -> Path:
    """Create a real lightweight Python stdio MCP server for end-to-end integration tests."""
    script_path = tmp_path / "mock_mcp_server.py"
    code = """
import sys
import json

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        req = json.loads(line)
    except Exception:
        continue

    method = req.get("method")
    req_id = req.get("id")

    if method == "initialize":
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "mock-calc", "version": "1.2.3"}
            }
        }
        sys.stdout.write(json.dumps(resp) + "\\n")
        sys.stdout.flush()

    elif method == "notifications/initialized":
        pass

    elif method == "tools/list":
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "tools": [
                    {
                        "name": "calculate",
                        "description": "Evaluate math expressions",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "expr": {"type": "string"},
                                "precision": {"type": "integer"}
                            },
                            "required": ["expr"]
                        }
                    },
                    {
                        "name": "fail_tool",
                        "description": "Always triggers an error",
                        "inputSchema": {"type": "object", "properties": {}}
                    }
                ]
            }
        }
        sys.stdout.write(json.dumps(resp) + "\\n")
        sys.stdout.flush()

    elif method == "tools/call":
        params = req.get("params", {})
        tname = params.get("name")
        args = params.get("arguments", {})

        if tname == "calculate":
            expr = args.get("expr", "0")
            prec = args.get("precision", 2)
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Result: {expr} (precision: {prec})"}],
                    "isError": False
                }
            }
        elif tname == "fail_tool":
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": "Calculation error: division by zero"}],
                    "isError": True
                }
            }
        else:
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Unknown tool: {tname}"}
            }

        sys.stdout.write(json.dumps(resp) + "\\n")
        sys.stdout.flush()
"""
    script_path.write_text(code, encoding="utf-8")
    return script_path


@pytest.fixture
def installed_mock_server(mock_mcp_server_script) -> InstalledServer:
    """Install the mock MCP server into the test environment's ConfigManager."""
    cm = ConfigManager()
    server = InstalledServer(
        name="mock-calc",
        slug="mock-calc",
        runtime="uvx",
        command=sys.executable,
        args=[str(mock_mcp_server_script)],
        env={"TEST_MODE": "1"},
        enabled=True,
    )
    cm.add_server(server)
    return server


# =========================================================================
# FEATURE 1: mcpx ping / mcpx test (Live Tool Inspector)
# =========================================================================

def test_mcp_client_handshake_and_tools_list(mock_mcp_server_script):
    """Test McpClient connecting, performing handshake, and retrieving tool catalog."""
    client = McpClient(
        command=sys.executable,
        args=[str(mock_mcp_server_script)],
        server_name="test-server",
        default_timeout=5.0,
    )
    with client:
        init_res = client.connect()
        assert init_res["protocolVersion"] == "2024-11-05"
        assert init_res["serverInfo"]["name"] == "mock-calc"

        tools = client.list_tools()
        assert len(tools) == 2
        tool_names = [t["name"] for t in tools]
        assert "calculate" in tool_names
        assert "fail_tool" in tool_names


def test_inspect_server_function(installed_mock_server):
    """Test inspect_server helper function."""
    res = inspect_server("mock-calc", timeout=5.0)
    assert res["status"] == "connected"
    assert res["protocol_version"] == "2024-11-05"
    assert len(res["tools"]) == 2


def test_format_tools_table():
    """Test Rich Table formatting for tool list."""
    tools = [
        {
            "name": "query",
            "description": "Execute database query",
            "inputSchema": {
                "type": "object",
                "properties": {"sql": {"type": "string"}},
                "required": ["sql"],
            },
        }
    ]
    table = format_tools_table("db-server", tools, server_info={"name": "test-db", "version": "1.0"})
    assert table.title is not None
    assert "db-server" in table.title


def test_cli_ping_command(runner: CliRunner, installed_mock_server):
    """Test 'mcpx ping <server>' command."""
    res = runner.invoke(app, ["ping", "mock-calc", "--timeout", "5"])
    assert res.exit_code == 0
    assert "Connected to" in res.output
    assert "calculate" in res.output


def test_cli_ping_json_command(runner: CliRunner, installed_mock_server):
    """Test 'mcpx ping <server> --json' command."""
    res = runner.invoke(app, ["ping", "mock-calc", "--json", "--timeout", "5"])
    assert res.exit_code == 0
    data = json.loads(res.output)
    assert data["status"] == "connected"
    assert data["server"] == "mock-calc"
    assert any(t["name"] == "calculate" for t in data["tools"])


def test_cli_test_command_alias(runner: CliRunner, installed_mock_server):
    """Test 'mcpx test <server>' command alias."""
    res = runner.invoke(app, ["test", "mock-calc", "--timeout", "5"])
    assert res.exit_code == 0
    assert "Connected to" in res.output


def test_cli_ping_nonexistent_server(runner: CliRunner):
    """Test 'mcpx ping' on a server that does not exist."""
    res = runner.invoke(app, ["ping", "nonexistent-server-xyz"])
    assert res.exit_code != 0
    assert "not found" in res.output.lower() or "error" in res.output.lower()


# =========================================================================
# FEATURE 2: mcpx call <server> <tool> [params...] (CLI Tool Invocation)
# =========================================================================

def test_parse_tool_args_key_value():
    """Test parsing key=value arguments with type inferences."""
    args = parse_tool_args(["expr=1+1", "precision=4", "flag=true", "tags=[\"a\",\"b\"]"])
    assert args["expr"] == "1+1"  # string or expression
    assert args["precision"] == 4
    assert args["flag"] is True
    assert args["tags"] == ["a", "b"]


def test_parse_tool_args_with_json_params():
    """Test merging --params JSON dictionary with extra key=value arguments."""
    args = parse_tool_args(["extra=99"], json_params='{"base": 10, "mode": "fast"}')
    assert args["base"] == 10
    assert args["mode"] == "fast"
    assert args["extra"] == 99


def test_parse_tool_args_invalid_format():
    """Test error handling on invalid parameter format."""
    with pytest.raises(McpxError):
        parse_tool_args(["invalid_param_without_equals"])


def test_execute_tool_success(installed_mock_server):
    """Test execute_tool function for successful tool execution."""
    result = execute_tool("mock-calc", "calculate", {"expr": "100 / 4", "precision": 3})
    assert result.get("isError") is False
    assert "Result: 100 / 4" in result["content"][0]["text"]


def test_cli_call_command_text_output(runner: CliRunner, installed_mock_server):
    """Test 'mcpx call' returning formatted stdout."""
    res = runner.invoke(app, ["call", "mock-calc", "calculate", "expr=25 * 4", "precision=0"])
    assert res.exit_code == 0
    assert "Result: 25 * 4 (precision: 0)" in res.output


def test_cli_call_command_with_json_params(runner: CliRunner, installed_mock_server):
    """Test 'mcpx call' using --params JSON."""
    res = runner.invoke(app, ["call", "mock-calc", "calculate", "--params", '{"expr": "7 * 7", "precision": 1}'])
    assert res.exit_code == 0
    assert "Result: 7 * 7 (precision: 1)" in res.output


def test_cli_call_command_json_output(runner: CliRunner, installed_mock_server):
    """Test 'mcpx call' with --json flag."""
    res = runner.invoke(app, ["call", "mock-calc", "calculate", "expr=42", "--json"])
    assert res.exit_code == 0
    data = json.loads(res.output)
    assert "content" in data
    assert data["content"][0]["text"] == "Result: 42 (precision: 2)"


def test_cli_call_command_tool_failure(runner: CliRunner, installed_mock_server):
    """Test 'mcpx call' with a tool that returns isError: true."""
    res = runner.invoke(app, ["call", "mock-calc", "fail_tool"])
    assert res.exit_code == 1
    assert "division by zero" in res.output


# =========================================================================
# FEATURE 3: Project-Level mcpx.json & Workspace Mode
# =========================================================================

def test_save_to_project_config(tmp_path):
    """Test writing a server definition into project-level mcpx.json."""
    project_dir = tmp_path / "my_project"
    project_dir.mkdir()
    target_file = project_dir / "mcpx.json"

    server = InstalledServer(
        name="test-server",
        slug="test-server",
        runtime="npx",
        command="npx",
        args=["-y", "test-pkg"],
        env={"ENV_VAR": "value"},
    )
    p = save_to_project_config(server, path=target_file)
    assert p == target_file
    assert target_file.is_file()

    data = load_project_config(target_file)
    assert "test-server" in data["servers"]
    assert data["servers"]["test-server"]["command"] == "npx"


def test_restore_project_config(tmp_path):
    """Test restoring servers from project mcpx.json into ConfigManager."""
    project_file = tmp_path / "mcpx.json"
    project_file.write_text(
        json.dumps({
            "version": "1.0",
            "servers": {
                "proj-server": {
                    "command": "uvx",
                    "runtime": "uvx",
                    "args": ["proj-pkg"],
                    "env": {"FOO": "BAR"},
                }
            }
        }),
        encoding="utf-8"
    )

    cm = ConfigManager()
    restored = restore_project_config(path=project_file, config_mgr=cm)
    assert len(restored) == 1
    assert restored[0].slug == "proj-server"

    cfg = cm.load()
    assert "proj-server" in cfg.servers
    assert cfg.servers["proj-server"].env["FOO"] == "BAR"


def test_cli_install_save_flag(runner: CliRunner, monkeypatch, tmp_path):
    """Test 'mcpx install <server> --save' saves to current directory mcpx.json."""
    monkeypatch.chdir(tmp_path)
    res = runner.invoke(app, ["install", "sqlite", "--save", "--no-preflight"])
    assert res.exit_code == 0
    assert "Saved to project mcpx.json" in res.output

    project_file = tmp_path / "mcpx.json"
    assert project_file.is_file()
    data = json.loads(project_file.read_text(encoding="utf-8"))
    assert "sqlite" in data.get("servers", {})


def test_cli_restore_command(runner: CliRunner, tmp_path):
    """Test 'mcpx restore --file <path>' installs servers from file."""
    proj_json = tmp_path / "proj.json"
    proj_json.write_text(
        json.dumps({
            "servers": {
                "restored-sqlite": {
                    "command": "uvx",
                    "runtime": "uvx",
                    "args": ["mcp-server-sqlite"],
                    "env": {},
                }
            }
        }),
        encoding="utf-8"
    )

    res = runner.invoke(app, ["restore", "--file", str(proj_json)])
    assert res.exit_code == 0
    assert "Restored 1 servers" in res.output
    assert "restored-sqlite" in res.output

    cm = ConfigManager()
    assert "restored-sqlite" in cm.load().servers


def test_cli_workspace_subcommands(runner: CliRunner, monkeypatch, tmp_path):
    """Test 'mcpx workspace init' and 'mcpx workspace list'."""
    monkeypatch.chdir(tmp_path)

    # workspace init
    res_init = runner.invoke(app, ["workspace", "init"])
    assert res_init.exit_code == 0
    assert (tmp_path / "mcpx.json").is_file()

    # Add a mock server to it
    proj_file = tmp_path / "mcpx.json"
    proj_file.write_text(
        json.dumps({
            "servers": {
                "workspace-srv": {
                    "command": "npx",
                    "args": ["test"],
                }
            }
        }),
        encoding="utf-8"
    )

    # workspace list
    res_list = runner.invoke(app, ["workspace", "list"])
    assert res_list.exit_code == 0
    assert "workspace-srv" in res_list.output


# =========================================================================
# FEATURE 4: Interactive TUI / Live Dashboard (mcpx ui)
# =========================================================================

def test_build_dashboard_components():
    """Test dashboard components rendering table and panel."""
    servers = {
        "alpha": InstalledServer(name="alpha", slug="alpha", command="npx", args=["alpha-pkg"], enabled=True),
        "beta": InstalledServer(name="beta", slug="beta", command="uvx", args=["beta-pkg"], enabled=False),
    }
    table = build_dashboard_table(servers)
    assert len(table.rows) == 2

    panel = build_dashboard_panel(servers, active_profile="work")
    assert panel.title is not None


def test_cli_ui_command_once(runner: CliRunner, installed_mock_server):
    """Test 'mcpx ui --once' runs without hanging and prints dashboard panel."""
    res = runner.invoke(app, ["ui", "--once"])
    assert res.exit_code == 0
    assert "MCPX SERVER DASHBOARD" in res.output
    assert "mock-calc" in res.output


def test_run_dashboard_interactive_simulation(monkeypatch):
    """Test interactive dashboard loop handling toggle action and quitting cleanly."""
    cm = ConfigManager()
    server = InstalledServer(name="srv1", slug="srv1", command="npx", enabled=True)
    cm.add_server(server)

    inputs = iter(["1", "q"])
    monkeypatch.setattr("typer.prompt", lambda prompt_text, default="": next(inputs))

    run_dashboard(interactive=True, once=False, config_mgr=cm)

    # Server 1 should have been toggled to disabled (stashed)
    cfg = cm.load()
    assert cfg.servers["srv1"].enabled is False


# =========================================================================
# FEATURE 5: mcpx bundle (Portable Stack Sharing)
# =========================================================================

def test_list_bundles():
    """Test list_bundles includes builtin presets."""
    bundles = list_bundles()
    names = [b["name"] for b in bundles]
    assert "fullstack" in names
    assert "data-eng" in names
    assert "devops" in names
    assert "minimal" in names


def test_cli_bundle_list_command(runner: CliRunner):
    """Test 'mcpx bundle list' and 'mcpx bundle list --json'."""
    res = runner.invoke(app, ["bundle", "list"])
    assert res.exit_code == 0
    assert "fullstack" in res.output
    assert "data-eng" in res.output

    res_json = runner.invoke(app, ["bundle", "list", "--json"])
    assert res_json.exit_code == 0
    b_data = json.loads(res_json.output)
    assert any(b["name"] == "fullstack" for b in b_data)


def test_export_bundle(tmp_path):
    """Test export_bundle function creates valid bundle JSON."""
    cm = ConfigManager()
    cm.add_server(InstalledServer(name="s1", slug="s1", command="uvx", args=["arg1"]))
    cm.add_server(InstalledServer(name="s2", slug="s2", command="npx", args=["arg2"]))

    bundle_dest = tmp_path / "my_custom_bundle.json"
    p = export_bundle(
        target=str(bundle_dest),
        name="test-stack",
        description="A great test stack",
        config_mgr=cm,
    )
    assert p == bundle_dest
    assert bundle_dest.is_file()

    content = json.loads(bundle_dest.read_text(encoding="utf-8"))
    assert content["name"] == "test-stack"
    assert "s1" in content["servers"]
    assert "s2" in content["servers"]


def test_cli_bundle_export_command(runner: CliRunner, installed_mock_server, tmp_path):
    """Test 'mcpx bundle export <path>' command."""
    out_file = tmp_path / "cli_bundle.json"
    res = runner.invoke(app, ["bundle", "export", str(out_file), "--name", "cli-stack"])
    assert res.exit_code == 0
    assert "Bundle successfully exported" in res.output
    assert out_file.is_file()


def test_import_bundle_builtin_preset():
    """Test importing a built-in bundle with dry-run and write."""
    cm = ConfigManager()
    bdata, installed, missing_env = import_bundle("minimal", dry_run=True, config_mgr=cm)
    assert "filesystem" in installed
    assert "git" in installed
    assert len(cm.load().servers) == 0  # dry-run didn't save

    bdata, installed, missing_env = import_bundle("minimal", dry_run=False, config_mgr=cm)
    assert len(cm.load().servers) == 2
    assert "filesystem" in cm.load().servers


def test_import_bundle_missing_env_warning():
    """Test that importing a bundle requiring environment variables detects missing keys."""
    cm = ConfigManager()
    bdata, installed, missing_env = import_bundle("fullstack", dry_run=True, config_mgr=cm)
    # github, postgres, brave-search have required env vars
    assert any("github" in item for item in missing_env)
    assert any("postgres" in item for item in missing_env)


def test_cli_bundle_import_command(runner: CliRunner):
    """Test 'mcpx bundle import <preset>' CLI command."""
    res = runner.invoke(app, ["bundle", "import", "minimal"])
    assert res.exit_code == 0
    assert "Imported 2 servers from bundle 'minimal'" in res.output

    cm = ConfigManager()
    assert "filesystem" in cm.load().servers


def test_load_bundle_source_invalid():
    """Test error handling when bundle source does not exist."""
    with pytest.raises(BundleError):
        load_bundle_source("nonexistent-bundle-definitely-missing")
