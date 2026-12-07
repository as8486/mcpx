"""Tests for remote HTTP/SSE servers, unified proxy, scaffolding, keychain auth, and web catalog:
1. Remote HTTP / SSE Server Support (mcpx install --url)
2. mcpx proxy — Unified Gateway & Tool Filtering
3. mcpx create <name> — Server Scaffolding (Python FastMCP & TypeScript)
4. OS Keychain Secret Storage (mcpx auth) & Runtime Resolution
5. README demo.gif & GitHub Pages Web Catalog (docs/index.html)
"""

from __future__ import annotations

import ast
import http.server
import io
import json
import os
import socketserver
import sys
import threading
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
from typer.testing import CliRunner

from mcpx.cli import app
from mcpx.config import ConfigManager, InstalledServer
from mcpx.exceptions import McpxError
from mcpx.inspector import RemoteMcpClient, execute_tool, inspect_server
from mcpx.manager import ServerManager
from mcpx.proxy import McpProxy, is_tool_allowed, parse_tool_patterns
from mcpx.scaffold import scaffold_server
from mcpx.secrets import (
    FileSecretBackend,
    MemorySecretBackend,
    SecretStore,
    is_secret_ref,
    make_secret_ref,
    mask_secret,
    parse_secret_ref,
)


# ---------------------------------------------------------------------------
# Test Helpers: Local Mock Stdio & HTTP/SSE MCP Servers
# ---------------------------------------------------------------------------

def _write_stdio_calc_script(tmp_path: Path, filename: str = "calc_srv.py") -> Path:
    p = tmp_path / filename
    p.write_text(
        '''
import json, os, sys

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    req = json.loads(line)
    m = req.get("method")
    rid = req.get("id")
    if m == "initialize":
        resp = {
            "jsonrpc": "2.0",
            "id": rid,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "calc-stdio", "version": "1.0.0"},
            },
        }
        sys.stdout.write(json.dumps(resp) + "\\n")
        sys.stdout.flush()
    elif m == "notifications/initialized":
        continue
    elif m == "tools/list":
        resp = {
            "jsonrpc": "2.0",
            "id": rid,
            "result": {
                "tools": [
                    {
                        "name": "add",
                        "description": "Add two numbers",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
                            "required": ["a", "b"],
                        },
                    },
                    {
                        "name": "delete_all",
                        "description": "Dangerous delete tool",
                        "inputSchema": {"type": "object", "properties": {}},
                    },
                    {
                        "name": "get_secret_env",
                        "description": "Return SECRET_TOKEN env var",
                        "inputSchema": {"type": "object", "properties": {}},
                    },
                ]
            },
        }
        sys.stdout.write(json.dumps(resp) + "\\n")
        sys.stdout.flush()
    elif m == "tools/call":
        name = req["params"]["name"]
        args = req["params"].get("arguments", {})
        if name == "add":
            txt = str(int(args["a"]) + int(args["b"]))
        elif name == "get_secret_env":
            txt = os.environ.get("SECRET_TOKEN", "MISSING")
        else:
            txt = "deleted"
        resp = {
            "jsonrpc": "2.0",
            "id": rid,
            "result": {"content": [{"type": "text", "text": txt}], "isError": False},
        }
        sys.stdout.write(json.dumps(resp) + "\\n")
        sys.stdout.flush()
''',
        encoding="utf-8",
    )
    return p


class _MockRemoteMcpServer:
    """Thread-safe local HTTP + SSE MCP server for end-to-end testing."""

    def __init__(self, required_auth: Optional[str] = None, required_header: Optional[tuple[str, str]] = None, sse_stream_response: bool = False):
        self.required_auth = required_auth
        self.required_header = required_header
        self.sse_stream_response = sse_stream_response
        self.received_headers: List[Dict[str, str]] = []
        self._sse_clients: List[Any] = []
        self._server: Optional[socketserver.ThreadingMixIn] = None
        self._thread: Optional[threading.Thread] = None
        self.port = 0

    def start(self) -> None:
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                return

            def _authorized(self) -> bool:
                hdrs = {k.lower(): v for k, v in self.headers.items()}
                parent.received_headers.append(hdrs)
                if parent.required_auth and hdrs.get("authorization") != parent.required_auth:
                    self.send_response(401)
                    self.send_header("Content-Length", "12")
                    self.end_headers()
                    self.wfile.write(b"Unauthorized")
                    return False
                if parent.required_header:
                    hk, hv = parent.required_header
                    if hdrs.get(hk.lower()) != hv:
                        self.send_response(403)
                        self.send_header("Content-Length", "9")
                        self.end_headers()
                        self.wfile.write(b"Forbidden")
                        return False
                return True

            def do_GET(self) -> None:
                if not self._authorized():
                    return
                if self.path.startswith("/sse"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    import queue
                    q: queue.Queue[Optional[str]] = queue.Queue()
                    parent._sse_clients.append(q)
                    try:
                        self.wfile.write(b"event: endpoint\ndata: /messages?session=1\n\n")
                        self.wfile.flush()
                        while True:
                            item = q.get(timeout=5.0)
                            if item is None:
                                break
                            self.wfile.write(f"event: message\ndata: {item}\n\n".encode("utf-8"))
                            self.wfile.flush()
                    except Exception:
                        pass
                    finally:
                        if q in parent._sse_clients:
                            parent._sse_clients.remove(q)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:
                if not self._authorized():
                    return
                length = int(self.headers.get("Content-Length", "0") or 0)
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                method = body.get("method")
                rid = body.get("id")

                if method == "notifications/initialized":
                    self.send_response(202)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                if method == "initialize":
                    resp = {
                        "jsonrpc": "2.0",
                        "id": rid,
                        "result": {
                            "protocolVersion": "2024-11-05",
                            "capabilities": {"tools": {}},
                            "serverInfo": {"name": "remote-mock", "version": "2.0.0"},
                        },
                    }
                elif method == "tools/list":
                    resp = {
                        "jsonrpc": "2.0",
                        "id": rid,
                        "result": {
                            "tools": [
                                {
                                    "name": "search_docs",
                                    "description": "Search remote docs",
                                    "inputSchema": {
                                        "type": "object",
                                        "properties": {"query": {"type": "string"}},
                                        "required": ["query"],
                                    },
                                },
                                {
                                    "name": "ping_remote",
                                    "description": "Ping remote endpoint",
                                    "inputSchema": {"type": "object", "properties": {}},
                                },
                            ]
                        },
                    }
                elif method == "tools/call":
                    tname = body["params"]["name"]
                    targs = body["params"].get("arguments", {})
                    text = f"remote:{tname}:{targs.get('query', 'ok')}"
                    resp = {
                        "jsonrpc": "2.0",
                        "id": rid,
                        "result": {"content": [{"type": "text", "text": text}], "isError": False},
                    }
                else:
                    resp = {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "Unknown"}}

                if self.path.startswith("/messages") and parent._sse_clients:
                    encoded = json.dumps(resp)
                    for q in parent._sse_clients:
                        q.put(encoded)
                    self.send_response(202)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                if parent.sse_stream_response:
                    payload = f"event: message\ndata: {json.dumps(resp)}\n\n".encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(payload)))
                    self.send_header("Mcp-Session-Id", "sess-abc")
                    self.end_headers()
                    self.wfile.write(payload)
                    return

                payload = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Mcp-Session-Id", "sess-abc")
                self.end_headers()
                self.wfile.write(payload)

        class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True

        self._server = _Server(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        for q in list(self._sse_clients):
            q.put(None)
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def __enter__(self) -> _MockRemoteMcpServer:
        self.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self.stop()


# ===========================================================================
# 1. Remote HTTP / SSE Server Support (mcpx install --url)
# ===========================================================================

def test_install_remote_url_streamable_http_e2e(runner: CliRunner):
    with _MockRemoteMcpServer(
        required_auth="Bearer tok-secret-99",
        required_header=("X-Workspace", "team-alpha"),
    ) as srv:
        url = f"http://127.0.0.1:{srv.port}/mcp"
        res = runner.invoke(
            app,
            [
                "install",
                "docs-api",
                "--url",
                url,
                "--bearer-token",
                "tok-secret-99",
                "--header",
                "X-Workspace: team-alpha",
                "--handshake",
            ],
        )
        assert res.exit_code == 0, res.output
        assert "docs-api" in res.output

        # List & Info
        res_list = runner.invoke(app, ["list"])
        assert res_list.exit_code == 0
        assert "docs-api" in res_list.output
        assert "remote" in res_list.output

        res_info = runner.invoke(app, ["info", "docs-api"])
        assert res_info.exit_code == 0
        assert url in res_info.output

        # Ping & Call
        res_ping = runner.invoke(app, ["ping", "docs-api", "--json"])
        assert res_ping.exit_code == 0, res_ping.output
        ping_data = json.loads(res_ping.stdout)
        assert ping_data["status"] == "connected"
        assert ping_data["transport"] == "http"
        assert [t["name"] for t in ping_data["tools"]] == ["search_docs", "ping_remote"]

        res_call = runner.invoke(app, ["call", "docs-api", "search_docs", "query=oauth"])
        assert res_call.exit_code == 0, res_call.output
        assert "remote:search_docs:oauth" in res_call.stdout


def test_install_remote_url_sse_transport_and_stream_response(runner: CliRunner):
    # Legacy SSE endpoint (/sse)
    with _MockRemoteMcpServer(required_auth="Bearer sse-tok") as srv:
        url = f"http://127.0.0.1:{srv.port}/sse"
        res = runner.invoke(
            app,
            ["install", "--url", url, "--bearer-token", "sse-tok", "--handshake"],
        )
        assert res.exit_code == 0, res.output

        cfg = ConfigManager().load()
        assert "127-0-0-1" in cfg.servers
        inst = cfg.servers["127-0-0-1"]
        assert inst.transport == "sse"
        assert inst.runtime == "remote"

        ping_data = inspect_server("127-0-0-1", timeout=5.0)
        assert len(ping_data["tools"]) == 2
        call_res = execute_tool("127-0-0-1", "ping_remote", {}, timeout=5.0)
        assert call_res["content"][0]["text"] == "remote:ping_remote:ok"

    # Streamable HTTP responding with text/event-stream
    with _MockRemoteMcpServer(sse_stream_response=True) as srv2:
        with RemoteMcpClient(url=f"http://127.0.0.1:{srv2.port}/mcp", transport="streamable-http") as client:
            init = client.connect(timeout=5.0)
            assert init["serverInfo"]["name"] == "remote-mock"
            assert client._session_id == "sess-abc"
            tools = client.list_tools(timeout=5.0)
            assert len(tools) == 2


def test_install_remote_url_validation_and_run_error(runner: CliRunner):
    bad_url = runner.invoke(app, ["install", "bad", "--url", "ftp://example.com/mcp"])
    assert bad_url.exit_code != 0

    bad_tr = runner.invoke(app, ["install", "bad", "--url", "https://example.com/mcp", "--transport", "grpc"])
    assert bad_tr.exit_code != 0

    bad_hdr = runner.invoke(app, ["install", "bad", "--url", "https://example.com/mcp", "--header", "NO_SEPARATOR"])
    assert bad_hdr.exit_code != 0

    missing_arg = runner.invoke(app, ["install"])
    assert missing_arg.exit_code != 0

    # Remote server in run raises actionable error
    runner.invoke(app, ["install", "rem", "--url", "https://example.com/mcp"])
    res_run = runner.invoke(app, ["run", "rem"])
    assert res_run.exit_code != 0
    assert "remote" in res_run.output.lower()


def test_remote_export_import_project_save_and_doctor(runner: CliRunner, tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    res = runner.invoke(
        app,
        [
            "install",
            "github-http",
            "--url",
            "https://api.githubcopilot.com/mcp/",
            "--header",
            "Authorization=Bearer ghp_123",
            "--save",
        ],
    )
    assert res.exit_code == 0, res.output
    assert (tmp_path / "mcpx.json").is_file()

    # Export to cursor & cline
    exp_cursor = json.loads(runner.invoke(app, ["export", "cursor"]).stdout)
    assert exp_cursor["mcpServers"]["github-http"]["url"] == "https://api.githubcopilot.com/mcp/"
    assert exp_cursor["mcpServers"]["github-http"]["type"] == "http"
    assert exp_cursor["mcpServers"]["github-http"]["headers"]["Authorization"] == "Bearer ghp_123"

    exp_cline = json.loads(runner.invoke(app, ["export", "cline"]).stdout)
    assert exp_cline["mcpServers"]["github-http"]["disabled"] is False

    # Doctor --deep handles remote servers cleanly
    res_doc = runner.invoke(app, ["doctor", "--deep"])
    assert res_doc.exit_code == 0
    assert "remote http" in res_doc.output

    # Remove then restore from mcpx.json
    runner.invoke(app, ["remove", "github-http"])
    assert not ConfigManager().has_server("github-http")
    res_restore = runner.invoke(app, ["restore"])
    assert res_restore.exit_code == 0
    restored = ConfigManager().get_server("github-http")
    assert restored is not None and restored.url == "https://api.githubcopilot.com/mcp/"

    # Reverse import from exported file
    ext_file = tmp_path / "cursor_export.json"
    ext_file.write_text(json.dumps(exp_cursor), encoding="utf-8")
    runner.invoke(app, ["remove", "github-http"])
    res_imp = runner.invoke(app, ["import", "--file", str(ext_file)])
    assert res_imp.exit_code == 0
    reimported = ConfigManager().get_server("github-http")
    assert reimported is not None and reimported.is_remote


# ===========================================================================
# 2. mcpx proxy — Unified Gateway & Tool Filtering
# ===========================================================================

def test_proxy_filter_pattern_logic():
    allow = parse_tool_patterns(["read_*,add", "search_docs"])
    deny = parse_tool_patterns(["*delete*", "search_docs"])

    assert is_tool_allowed("fs", "read_file", "fs__read_file", allow, deny) is True
    assert is_tool_allowed("calc", "add", "calc__add", allow, deny) is True
    assert is_tool_allowed("fs", "write_file", "fs__write_file", allow, deny) is False
    # Deny overrides allow
    assert is_tool_allowed("docs", "search_docs", "docs__search_docs", allow, deny) is False
    assert is_tool_allowed("calc", "delete_all", "calc__delete_all", [], deny) is False


def test_proxy_aggregates_stdio_and_remote_with_filtering(runner: CliRunner, tmp_path: Path):
    script = _write_stdio_calc_script(tmp_path)
    cm = ConfigManager()
    cm.add_server(
        InstalledServer(
            name="calc",
            slug="calc",
            runtime="uvx",
            command=sys.executable,
            args=[str(script)],
        )
    )

    with _MockRemoteMcpServer(required_auth="Bearer p-tok") as rem:
        cm.add_server(
            InstalledServer(
                name="docs",
                slug="docs",
                runtime="remote",
                transport="http",
                url=f"http://127.0.0.1:{rem.port}/mcp",
                headers={"Authorization": "Bearer p-tok"},
            )
        )

        # CLI dry-run with filtering
        res_dry = runner.invoke(
            app,
            [
                "proxy",
                "--dry-run",
                "--json",
                "--allow-tools",
                "add,search_docs,delete_all",
                "--deny-tools",
                "delete_*",
            ],
        )
        assert res_dry.exit_code == 0, res_dry.output
        summary = json.loads(res_dry.stdout)
        tool_names = [t["name"] for t in summary["tools"]]
        assert "calc__add" in tool_names
        assert "docs__search_docs" in tool_names
        assert "calc__delete_all" not in tool_names
        assert "docs__ping_remote" not in tool_names

        # End-to-end stdio JSON-RPC proxy
        proxy = McpProxy(
            servers=cm.load().servers,
            allow_tools=["add", "search_docs"],
            deny_tools=["delete_*"],
        )
        with proxy:
            init = proxy.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            assert init is not None and init["result"]["serverInfo"]["name"] == "mcpx-proxy"

            listed = proxy.handle_jsonrpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            assert listed is not None
            assert {t["name"] for t in listed["result"]["tools"]} == {"calc__add", "docs__search_docs"}

            call_calc = proxy.handle_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "calc__add", "arguments": {"a": 10, "b": 32}},
                }
            )
            assert call_calc is not None
            assert call_calc["result"]["content"][0]["text"] == "42"

            call_remote = proxy.handle_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {"name": "docs__search_docs", "arguments": {"query": "proxy"}},
                }
            )
            assert call_remote is not None
            assert call_remote["result"]["content"][0]["text"] == "remote:search_docs:proxy"

            # Filtered-out tool cannot be called directly
            blocked = proxy.handle_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {"name": "calc__delete_all", "arguments": {}},
                }
            )
            assert blocked is not None and "error" in blocked


def test_proxy_stdio_loop_and_http_gateway_server(tmp_path: Path):
    script = _write_stdio_calc_script(tmp_path)
    servers = {
        "calc": InstalledServer(
            name="calc",
            slug="calc",
            runtime="uvx",
            command=sys.executable,
            args=[str(script)],
        )
    }

    # Test serve_stdio with StringIO
    proxy_stdio = McpProxy(servers=servers, allow_tools=["add"], prefix=False)
    in_buf = io.StringIO(
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}) + "\n"
        + json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
        + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}) + "\n"
        + json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "add", "arguments": {"a": 3, "b": 4}}}) + "\n"
    )
    out_buf = io.StringIO()
    proxy_stdio.serve_stdio(stdin=in_buf, stdout=out_buf)
    lines = [json.loads(l) for l in out_buf.getvalue().strip().splitlines()]
    assert len(lines) == 3
    assert lines[1]["result"]["tools"][0]["name"] == "add"
    assert lines[2]["result"]["content"][0]["text"] == "7"

    # Test HTTP gateway with RemoteMcpClient
    proxy_http = McpProxy(servers=servers, allow_tools=["add"])
    http_srv = proxy_http.create_http_server(host="127.0.0.1", port=0)
    port = http_srv.server_address[1]
    t = threading.Thread(target=http_srv.serve_forever, daemon=True)
    t.start()
    try:
        with RemoteMcpClient(url=f"http://127.0.0.1:{port}/mcp", transport="http") as client:
            client.connect(timeout=5.0)
            tools = client.list_tools(timeout=5.0)
            assert [tool["name"] for tool in tools] == ["calc__add"]
            res = client.call_tool("calc__add", {"a": 19, "b": 23}, timeout=5.0)
            assert res["content"][0]["text"] == "42"

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3.0) as hresp:
            hdata = json.loads(hresp.read().decode("utf-8"))
            assert hdata["status"] == "ok"
            assert hdata["tools_count"] == 1
    finally:
        http_srv.shutdown()
        http_srv.server_close()
        proxy_http.close()


# ===========================================================================
# 3. mcpx create <name> — Server Scaffolding
# ===========================================================================

def test_create_python_and_typescript_scaffolding(runner: CliRunner, tmp_path: Path):
    # Python FastMCP scaffold
    res_py = runner.invoke(
        app,
        ["create", "WeatherBot", "--lang", "python", "--dir", str(tmp_path), "--json"],
    )
    assert res_py.exit_code == 0, res_py.output
    data_py = json.loads(res_py.stdout)
    assert data_py["slug"] == "weatherbot"
    assert data_py["language"] == "python"
    py_dir = Path(data_py["project_dir"])
    assert (py_dir / "server.py").is_file()
    assert (py_dir / "pyproject.toml").is_file()
    assert (py_dir / "mcpx.json").is_file()
    assert (py_dir / "README.md").is_file()
    # Verify generated Python code is syntactically valid and uses FastMCP
    server_src = (py_dir / "server.py").read_text(encoding="utf-8")
    ast.parse(server_src)
    assert "FastMCP" in server_src
    assert ConfigManager().has_server("weatherbot")

    # Duplicate without --force fails
    dup = runner.invoke(app, ["create", "weatherbot", "--dir", str(tmp_path)])
    assert dup.exit_code != 0

    # Overwrite with --force succeeds
    res_force = runner.invoke(app, ["create", "weatherbot", "--dir", str(tmp_path), "--force"])
    assert res_force.exit_code == 0

    # TypeScript scaffold (--no-install)
    res_ts = runner.invoke(
        app,
        ["create", "slack-helper", "--lang", "ts", "--dir", str(tmp_path), "--no-install", "--json"],
    )
    assert res_ts.exit_code == 0, res_ts.output
    data_ts = json.loads(res_ts.stdout)
    ts_dir = Path(data_ts["project_dir"])
    assert (ts_dir / "package.json").is_file()
    assert (ts_dir / "tsconfig.json").is_file()
    assert (ts_dir / "src" / "index.ts").is_file()
    pkg = json.loads((ts_dir / "package.json").read_text(encoding="utf-8"))
    assert "@modelcontextprotocol/sdk" in pkg["dependencies"]
    assert not ConfigManager().has_server("slack-helper")

    # Invalid language & invalid name
    assert runner.invoke(app, ["create", "bad", "--lang", "cobol", "--dir", str(tmp_path)]).exit_code != 0
    assert runner.invoke(app, ["create", "../escape", "--dir", str(tmp_path)]).exit_code != 0


def test_create_python_server_prewired_ping_and_call(runner: CliRunner, tmp_path: Path, monkeypatch):
    """Verify scaffolded FastMCP server.py works end-to-end with mcpx ping and mcpx call."""
    # Provide a minimal FastMCP stdio shim on PYTHONPATH so test executes without network/pip
    shim_dir = tmp_path / "shim"
    fastmcp_pkg = shim_dir / "mcp" / "server"
    fastmcp_pkg.mkdir(parents=True)
    (shim_dir / "mcp" / "__init__.py").write_text("", encoding="utf-8")
    (shim_dir / "mcp" / "server" / "__init__.py").write_text("", encoding="utf-8")
    (fastmcp_pkg / "fastmcp.py").write_text(
        '''
import inspect, json, sys

class FastMCP:
    def __init__(self, name):
        self.name = name
        self._tools = {}

    def tool(self):
        def deco(fn):
            self._tools[fn.__name__] = fn
            return fn
        return deco

    def run(self, transport="stdio"):
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            req = json.loads(line)
            m = req.get("method")
            rid = req.get("id")
            if m == "initialize":
                out = {"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": self.name, "version": "0.1.0"}}}
            elif m == "notifications/initialized":
                continue
            elif m == "tools/list":
                tools = [{"name": n, "description": (fn.__doc__ or "").strip(), "inputSchema": {"type": "object", "properties": {k: {"type": "string"} for k in inspect.signature(fn).parameters}}} for n, fn in self._tools.items()]
                out = {"jsonrpc": "2.0", "id": rid, "result": {"tools": tools}}
            elif m == "tools/call":
                fn = self._tools[req["params"]["name"]]
                res = fn(**req["params"].get("arguments", {}))
                out = {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": str(res)}], "isError": False}}
            else:
                continue
            sys.stdout.write(json.dumps(out) + "\\n")
            sys.stdout.flush()
''',
        encoding="utf-8",
    )

    monkeypatch.setenv("PYTHONPATH", str(shim_dir))
    proj_parent = tmp_path / "projects"
    proj_parent.mkdir()
    res = scaffold_server("demo-fast", lang="python", base_dir=proj_parent, install=True)
    # Force python executable pointing to current venv python so PYTHONPATH shim is picked up
    cm = ConfigManager()
    srv = cm.get_server("demo-fast")
    assert srv is not None
    srv.command = sys.executable
    srv.args = [str(proj_parent / "demo-fast" / "server.py")]
    cm.add_server(srv)

    ping_res = runner.invoke(app, ["ping", "demo-fast", "--json"])
    assert ping_res.exit_code == 0, ping_res.output
    tools = [t["name"] for t in json.loads(ping_res.stdout)["tools"]]
    assert "hello" in tools and "add" in tools

    call_res = runner.invoke(app, ["call", "demo-fast", "hello", "name=Antigravity"])
    assert call_res.exit_code == 0, call_res.output
    assert "Hello, Antigravity! Welcome to demo-fast." in call_res.stdout

    add_res = runner.invoke(app, ["call", "demo-fast", "add", "a=7", "b=8"])
    assert add_res.exit_code == 0, add_res.output
    assert "15" in add_res.stdout


# ===========================================================================
# 4. OS Keychain Secret Storage (mcpx auth) & Runtime Resolution
# ===========================================================================

def test_secret_store_refs_and_backends(tmp_path: Path):
    ref = make_secret_ref("GitHub", "TOKEN")
    assert ref == "keychain://github/TOKEN"
    assert is_secret_ref(ref)
    assert parse_secret_ref(ref) == ("github", "TOKEN")
    assert parse_secret_ref("keychain://mcpx/github/TOKEN") == ("github", "TOKEN")
    assert parse_secret_ref("plain-value") is None
    assert mask_secret("sk_1234567890") == "sk_****90"
    assert mask_secret(ref) == ref

    mem = MemorySecretBackend()
    store = SecretStore(backend=mem)
    assert store.set("github", "TOKEN", "ghp_super_secret") == "keychain://github/TOKEN"
    assert store.get("github", "TOKEN") == "ghp_super_secret"
    assert store.list_keys() == [("github", "TOKEN")]
    assert store.resolve_value("keychain://github/TOKEN") == "ghp_super_secret"
    assert store.resolve_value("literal") == "literal"
    assert store.delete("github", "TOKEN") is True
    assert store.get("github", "TOKEN") is None

    with pytest.raises(McpxError):
        store.resolve_value("keychain://github/TOKEN")

    fb = FileSecretBackend(secrets_file=tmp_path / ".secrets.json")
    fb.set_secret("brave/API_KEY", "bsa_999")
    assert fb.get_secret("brave/API_KEY") == "bsa_999"
    assert fb.list_accounts() == ["brave/API_KEY"]
    assert fb.delete_secret("brave/API_KEY") is True


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Credential Manager only on win32")
def test_windows_credential_manager_native_roundtrip():
    from mcpx.secrets import WindowsCredentialBackend

    prefix = f"mcpx-pytest-{uuid.uuid4().hex[:8]}:"
    backend = WindowsCredentialBackend(target_prefix=prefix)
    acct = "testserver/API_KEY"
    try:
        backend.set_secret(acct, "win-cred-secret-xyz")
        assert backend.get_secret(acct) == "win-cred-secret-xyz"
        assert acct in backend.list_accounts()
        assert backend.delete_secret(acct) is True
        assert backend.get_secret(acct) is None
    finally:
        backend.delete_secret(acct)


def test_auth_cli_and_runtime_resolution_stdio_and_remote(runner: CliRunner, tmp_path: Path):
    # Install stdio server with --secret
    script = _write_stdio_calc_script(tmp_path)
    cm = ConfigManager()
    cm.add_server(
        InstalledServer(
            name="calc",
            slug="calc",
            runtime="uvx",
            command=sys.executable,
            args=[str(script)],
        )
    )

    # Store secret via mcpx auth set
    res_set = runner.invoke(app, ["auth", "set", "calc", "SECRET_TOKEN=top_secret_value_42"])
    assert res_set.exit_code == 0, res_set.output

    # Verify config.json stores keychain:// reference, NOT plaintext!
    raw_cfg = cm.get_config_path().read_text(encoding="utf-8")
    assert "top_secret_value_42" not in raw_cfg
    assert "keychain://calc/SECRET_TOKEN" in raw_cfg

    # mcpx auth list / get / status
    res_list = runner.invoke(app, ["auth", "list", "--json"])
    assert res_list.exit_code == 0
    assert json.loads(res_list.stdout)["secrets"][0]["key"] == "SECRET_TOKEN"

    res_get_masked = runner.invoke(app, ["auth", "get", "calc", "SECRET_TOKEN"])
    assert res_get_masked.exit_code == 0
    assert "top_secret_value_42" not in res_get_masked.output

    res_get_rev = runner.invoke(app, ["auth", "get", "calc", "SECRET_TOKEN", "--reveal"])
    assert res_get_rev.exit_code == 0
    assert "top_secret_value_42" in res_get_rev.stdout

    # Verify runtime resolution when calling tool on stdio server
    call_res = runner.invoke(app, ["call", "calc", "get_secret_env"])
    assert call_res.exit_code == 0, call_res.output
    assert "top_secret_value_42" in call_res.stdout

    # Export --dry-run keeps keychain:// masked, while real export resolves secret
    res_dry = runner.invoke(app, ["export", "cursor", "--dry-run"])
    assert "top_secret_value_42" not in res_dry.stdout
    assert "keychain://calc/SECRET_TOKEN" in res_dry.stdout

    res_exp = runner.invoke(app, ["export", "cursor"])
    assert json.loads(res_exp.stdout)["mcpServers"]["calc"]["env"]["SECRET_TOKEN"] == "top_secret_value_42"

    # Remote server with --bearer-token --keychain
    with _MockRemoteMcpServer(required_auth="Bearer remote-keychain-77") as rem:
        res_rem = runner.invoke(
            app,
            [
                "install",
                "sec-remote",
                "--url",
                f"http://127.0.0.1:{rem.port}/mcp",
                "--bearer-token",
                "remote-keychain-77",
                "--keychain",
                "--handshake",
            ],
        )
        assert res_rem.exit_code == 0, res_rem.output
        raw_cfg2 = cm.get_config_path().read_text(encoding="utf-8")
        assert "remote-keychain-77" not in raw_cfg2
        assert "keychain://sec-remote/" in raw_cfg2

        ping_res = runner.invoke(app, ["ping", "sec-remote", "--json"])
        assert ping_res.exit_code == 0, ping_res.output
        assert json.loads(ping_res.stdout)["status"] == "connected"

    # Remove secret
    res_rm = runner.invoke(app, ["auth", "remove", "calc", "SECRET_TOKEN"])
    assert res_rm.exit_code == 0
    assert SecretStore().get("calc", "SECRET_TOKEN") is None
    assert "SECRET_TOKEN" not in (cm.get_server("calc").env or {})


# ===========================================================================
# 5. README demo.gif & GitHub Pages Web Catalog (docs/index.html)
# ===========================================================================

def test_readme_embeds_demo_gif_and_web_catalog_exists():
    root = Path(__file__).resolve().parent.parent
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert "assets/demo.gif" in readme
    assert "assets/demo.svg" not in readme

    gif_path = root / "assets" / "demo.gif"
    assert gif_path.is_file()
    header = gif_path.read_bytes()[:6]
    assert header in (b"GIF89a", b"GIF87a")

    docs_html = root / "docs" / "index.html"
    assert docs_html.is_file()
    assert (root / "docs" / ".nojekyll").is_file()
    html_text = docs_html.read_text(encoding="utf-8")
    assert 'id="registry-data"' in html_text
    assert 'id="search-input"' in html_text

    # Verify all bundled registry servers are embedded in docs/index.html
    registry_servers = json.loads((root / "registry" / "servers.json").read_text(encoding="utf-8"))
    for s in registry_servers:
        assert s["slug"] in html_text


def test_proxy_partial_failure_isolation_and_sse_gateway(runner: CliRunner, tmp_path: Path):
    """If one downstream server fails to connect, proxy still serves healthy servers and supports /sse."""
    script = _write_stdio_calc_script(tmp_path)
    servers = {
        "calc": InstalledServer(
            name="calc",
            slug="calc",
            runtime="uvx",
            command=sys.executable,
            args=[str(script)],
        ),
        "broken": InstalledServer(
            name="broken",
            slug="broken",
            runtime="remote",
            transport="http",
            url="http://127.0.0.1:1/unreachable",
        ),
    }
    proxy = McpProxy(servers=servers, allow_tools=["add"], timeout=1.5)
    summary = proxy.connect_all()
    assert summary["servers_connected"] == ["calc"]
    assert "broken" in summary["servers_failed"]
    assert summary["tools_count"] == 1

    # Also verify /sse + /messages proxy gateway works with RemoteMcpClient(transport="sse")
    http_srv = proxy.create_http_server(host="127.0.0.1", port=0)
    port = http_srv.server_address[1]
    t = threading.Thread(target=http_srv.serve_forever, daemon=True)
    t.start()
    try:
        with RemoteMcpClient(url=f"http://127.0.0.1:{port}/sse", transport="sse") as sse_client:
            sse_client.connect(timeout=5.0)
            tools = sse_client.list_tools(timeout=5.0)
            assert [tl["name"] for tl in tools] == ["calc__add"]
            res = sse_client.call_tool("calc__add", {"a": 5, "b": 6}, timeout=5.0)
            assert res["content"][0]["text"] == "11"
    finally:
        http_srv.shutdown()
        http_srv.server_close()
        proxy.close()

    # CLI proxy errors when no active servers
    res_empty = runner.invoke(app, ["proxy", "--dry-run"])
    assert res_empty.exit_code != 0


def test_auth_edge_cases_and_remote_bundle_roundtrip(runner: CliRunner, tmp_path: Path):
    """Test auth error paths, --header binding, interactive prompt, and remote bundle export/import."""
    # Missing secret error
    res_missing = runner.invoke(app, ["auth", "get", "nonexistent", "TOKEN"])
    assert res_missing.exit_code != 0

    res_status = runner.invoke(app, ["auth", "status", "--json"])
    assert res_status.exit_code == 0
    assert "backend" in json.loads(res_status.stdout)

    # Install remote server then bind header via auth set --header with stdin prompt
    runner.invoke(app, ["install", "api-srv", "--url", "https://api.example.com/mcp"])
    res_hdr = runner.invoke(
        app,
        ["auth", "set", "api-srv", "X-Api-Key", "--header"],
        input="hdr-secret-999\n",
    )
    assert res_hdr.exit_code == 0, res_hdr.output
    srv = ConfigManager().get_server("api-srv")
    assert srv is not None
    assert srv.headers["X-Api-Key"] == "keychain://api-srv/X-Api-Key"

    # Bundle export & re-import preserves remote server url, transport, and headers
    bundle_file = tmp_path / "remote_bundle.json"
    res_bexp = runner.invoke(app, ["bundle", "export", str(bundle_file)])
    assert res_bexp.exit_code == 0, res_bexp.output
    runner.invoke(app, ["remove", "api-srv"])
    assert not ConfigManager().has_server("api-srv")
    res_bimp = runner.invoke(app, ["bundle", "import", str(bundle_file)])
    assert res_bimp.exit_code == 0, res_bimp.output
    srv2 = ConfigManager().get_server("api-srv")
    assert srv2 is not None
    assert srv2.url == "https://api.example.com/mcp"
    assert srv2.headers["X-Api-Key"] == "keychain://api-srv/X-Api-Key"


def test_review_fixes_scaffold_v2_and_ts_launch(runner: CliRunner, tmp_path: Path, monkeypatch):
    """Verify hatchling wheel config, mcp v2 MCPServer fallback, and TypeScript launcher resolution."""
    from mcpx.scaffold import _resolve_typescript_launch

    # 1. Python pyproject.toml includes hatchling wheel only-include & escapes quotes in description
    res_py = runner.invoke(
        app,
        ["create", "v2srv", "--lang", "python", "--dir", str(tmp_path), "--description", 'Server with "quotes"'],
    )
    assert res_py.exit_code == 0, res_py.output
    py_dir = tmp_path / "v2srv"
    pyproject_txt = (py_dir / "pyproject.toml").read_text(encoding="utf-8")
    assert 'only-include = ["server.py"]' in pyproject_txt
    assert 'description = "Server with \\"quotes\\""' in pyproject_txt

    # 2. server.py works when only mcp.server.mcpserver.MCPServer (mcp 2.x) exists
    shim_v2 = tmp_path / "shim_v2"
    pkg_dir = shim_v2 / "mcp" / "server"
    pkg_dir.mkdir(parents=True)
    (shim_v2 / "mcp" / "__init__.py").write_text("", encoding="utf-8")
    (shim_v2 / "mcp" / "server" / "__init__.py").write_text("", encoding="utf-8")
    (pkg_dir / "mcpserver.py").write_text(
        '''
import inspect, json, sys

class MCPServer:
    def __init__(self, name):
        self.name = name
        self._tools = {}

    def tool(self):
        def deco(fn):
            self._tools[fn.__name__] = fn
            return fn
        return deco

    def run(self, transport="stdio"):
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            req = json.loads(line)
            m, rid = req.get("method"), req.get("id")
            if m == "initialize":
                out = {"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": self.name, "version": "2.0"}}}
            elif m == "notifications/initialized":
                continue
            elif m == "tools/list":
                out = {"jsonrpc": "2.0", "id": rid, "result": {"tools": [{"name": n, "description": "", "inputSchema": {"type": "object", "properties": {k: {"type": "string"} for k in inspect.signature(fn).parameters}}} for n, fn in self._tools.items()]}}
            elif m == "tools/call":
                fn = self._tools[req["params"]["name"]]
                out = {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": str(fn(**req["params"].get("arguments", {})))}], "isError": False}}
            else:
                continue
            sys.stdout.write(json.dumps(out) + "\\n")
            sys.stdout.flush()
''',
        encoding="utf-8",
    )
    monkeypatch.setenv("PYTHONPATH", str(shim_v2))
    cm = ConfigManager()
    srv = cm.get_server("v2srv")
    assert srv is not None
    srv.command = sys.executable
    srv.args = [str(py_dir / "server.py")]
    cm.add_server(srv)

    call_res = runner.invoke(app, ["call", "v2srv", "add", "a=20", "b=22"])
    assert call_res.exit_code == 0, call_res.output
    assert "42" in call_res.stdout

    # 3. TypeScript launcher resolution priority: dist/index.js > node_modules/tsx/dist/cli.mjs > npx --prefix
    ts_dir = tmp_path / "ts-proj"
    (ts_dir / "src").mkdir(parents=True)
    (ts_dir / "src" / "index.ts").write_text("", encoding="utf-8")
    cmd0, args0 = _resolve_typescript_launch(ts_dir)
    assert cmd0 == "npx" and "--prefix" in args0 and str(ts_dir.resolve()) in args0

    tsx_cli = ts_dir / "node_modules" / "tsx" / "dist" / "cli.mjs"
    tsx_cli.parent.mkdir(parents=True)
    tsx_cli.write_text("", encoding="utf-8")
    cmd1, args1 = _resolve_typescript_launch(ts_dir)
    assert cmd1 == "node" and str(tsx_cli.resolve()) == args1[0]

    dist_js = ts_dir / "dist" / "index.js"
    dist_js.parent.mkdir(parents=True)
    dist_js.write_text("", encoding="utf-8")
    cmd2, args2 = _resolve_typescript_launch(ts_dir)
    assert cmd2 == "node" and args2 == [str(dist_js.resolve())]


def test_review_fixes_config_masking_workspace_remote_and_install_guards(runner: CliRunner, tmp_path: Path, monkeypatch):
    """Verify config env masking, remote config mutation, workspace list, and install validation guards."""
    monkeypatch.chdir(tmp_path)

    # Reject remote-only flags without --url
    res_bad = runner.invoke(app, ["install", "sqlite", "--bearer-token", "tok123", "--no-preflight"])
    assert res_bad.exit_code != 0
    assert "--url" in res_bad.output

    # Failed handshake with --keychain must NOT leave orphaned secrets in SecretStore
    res_fail = runner.invoke(
        app,
        ["install", "dead-remote", "--url", "http://127.0.0.1:1/mcp", "--bearer-token", "orphan-tok", "--keychain", "--handshake"],
    )
    assert res_fail.exit_code != 0
    assert SecretStore().list_keys("dead-remote") == []

    # Install remote server with --save and verify workspace list displays URL/transport
    res_ok = runner.invoke(
        app,
        ["install", "my-remote", "--url", "https://mcp.example.com/mcp", "--env", "API_SECRET=plain_secret_999", "--save"],
    )
    assert res_ok.exit_code == 0, res_ok.output

    res_ws = runner.invoke(app, ["workspace", "list"])
    assert res_ws.exit_code == 0, res_ws.output
    assert "https://mcp.example.com/mcp" in res_ws.output
    assert "transport=http" in res_ws.output

    # mcpx config masks plaintext env values in table output and supports remote header/url updates
    res_cfg = runner.invoke(app, ["config", "my-remote"])
    assert res_cfg.exit_code == 0
    assert "plain_secret_999" not in res_cfg.output
    assert "****" in res_cfg.output

    res_mut = runner.invoke(
        app,
        ["config", "my-remote", "--set-header", "X-Custom: abc", "--url", "https://mcp.example.com/sse", "--transport", "sse"],
    )
    assert res_mut.exit_code == 0, res_mut.output
    updated = ConfigManager().get_server("my-remote")
    assert updated is not None
    assert updated.url == "https://mcp.example.com/sse"
    assert updated.transport == "sse"
    assert updated.headers["X-Custom"] == "abc"


def test_review_fixes_proxy_bad_content_length_and_runner_keychain_env(tmp_path: Path):
    """Verify proxy returns HTTP 400 on malformed Content-Length and runner resolves keychain:// in custom_env."""
    from mcpx.runner import run_server

    script = _write_stdio_calc_script(tmp_path)
    cm = ConfigManager()
    cm.add_server(
        InstalledServer(
            name="calc",
            slug="calc",
            runtime="uvx",
            command=sys.executable,
            args=[str(script)],
        )
    )

    # Proxy malformed Content-Length check
    proxy = McpProxy(servers=cm.load().servers)
    srv = proxy.create_http_server(host="127.0.0.1", port=0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
        conn.request("POST", "/mcp", body=b"{}", headers={"Content-Length": "not-a-number"})
        resp = conn.getresponse()
        assert resp.status == 400
        conn.close()
    finally:
        srv.shutdown()
        srv.server_close()
        proxy.close()

    # Runner resolves keychain:// in custom_env
    store = SecretStore()
    ref = store.set("calc", "CUSTOM_KEY", "resolved_from_custom_env")
    probe = tmp_path / "env_probe.py"
    probe.write_text(
        "import os, sys\nsys.exit(0 if os.environ.get('PROBE_VAR') == 'resolved_from_custom_env' else 2)\n",
        encoding="utf-8",
    )
    cm.add_server(
        InstalledServer(
            name="probe",
            slug="probe",
            runtime="uvx",
            command=sys.executable,
            args=[str(probe)],
        )
    )
    rc = run_server("probe", custom_env={"PROBE_VAR": ref}, config_mgr=cm)
    assert rc == 0


