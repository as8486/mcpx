"""mcpx.proxy: Unified MCP gateway aggregating multiple servers with tool filtering."""

from __future__ import annotations

import fnmatch
import http.server
import json
import queue
import socketserver
import sys
import threading
import uuid
from typing import Any, Dict, List, Optional, Sequence, TextIO, Tuple

from mcpx import __version__
from mcpx.config import ConfigManager, InstalledServer
from mcpx.exceptions import McpxError
from mcpx.inspector import McpClient, RemoteMcpClient
from mcpx.secrets import SecretStore


def parse_tool_patterns(patterns: Optional[Sequence[str]]) -> List[str]:
    """Parse repeatable or comma-separated tool filter patterns."""
    if not patterns:
        return []
    result: List[str] = []
    for item in patterns:
        for part in str(item).split(","):
            cleaned = part.strip()
            if cleaned:
                result.append(cleaned)
    return result


def tool_matches_pattern(
    tool_name: str,
    exposed_name: str,
    server_slug: str,
    pattern: str,
) -> bool:
    """Match a tool against exact name, glob pattern, or server-qualified pattern."""
    candidates = (
        tool_name,
        exposed_name,
        f"{server_slug}__{tool_name}",
        f"{server_slug}:{tool_name}",
        f"{server_slug}.{tool_name}",
    )
    return any(fnmatch.fnmatchcase(cand, pattern) for cand in candidates)


def is_tool_allowed(
    server_slug: str,
    tool_name: str,
    exposed_name: str,
    allow_patterns: List[str],
    deny_patterns: List[str],
) -> bool:
    """Evaluate allow/deny tool filter rules (deny overrides allow)."""
    if allow_patterns:
        if not any(tool_matches_pattern(tool_name, exposed_name, server_slug, pat) for pat in allow_patterns):
            return False
    if deny_patterns:
        if any(tool_matches_pattern(tool_name, exposed_name, server_slug, pat) for pat in deny_patterns):
            return False
    return True


def select_proxy_servers(
    server_slugs: Optional[Sequence[str]] = None,
    all_servers: bool = False,
    config_mgr: Optional[ConfigManager] = None,
) -> Dict[str, InstalledServer]:
    """Select active installed servers to aggregate behind the proxy."""
    cm = config_mgr or ConfigManager()
    cfg = cm.load()

    if server_slugs:
        requested = [s.strip().lower() for s in server_slugs if s.strip()]
        selected: Dict[str, InstalledServer] = {}
        missing = []
        for slug in requested:
            srv = cfg.servers.get(slug)
            if not srv:
                missing.append(slug)
            else:
                selected[slug] = srv
        if missing:
            raise McpxError(
                f"Server(s) not installed: {', '.join(missing)}",
                suggestion="Run 'mcpx list' to view installed servers.",
                title="Server Not Installed",
            )
        return selected

    servers = {
        slug: srv
        for slug, srv in cfg.servers.items()
        if getattr(srv, "enabled", True)
    }
    if not all_servers and cfg.active_profile and cfg.active_profile in cfg.profiles:
        allowed = set(cfg.profiles[cfg.active_profile])
        servers = {k: v for k, v in servers.items() if k.lower() in allowed}
    return servers


class McpProxy:
    """Aggregates multiple MCP servers behind a single filtered JSON-RPC endpoint."""

    def __init__(
        self,
        servers: Dict[str, InstalledServer],
        allow_tools: Optional[Sequence[str]] = None,
        deny_tools: Optional[Sequence[str]] = None,
        prefix: bool = True,
        timeout: float = 10.0,
        secret_store: Optional[SecretStore] = None,
    ):
        self.servers = dict(servers)
        self.allow_patterns = parse_tool_patterns(allow_tools)
        self.deny_patterns = parse_tool_patterns(deny_tools)
        self.prefix = prefix
        self.timeout = timeout
        self.secret_store = secret_store or SecretStore()

        self._lock = threading.Lock()
        self._server_locks: Dict[str, threading.Lock] = {}
        self._clients: Dict[str, Any] = {}
        self._routes: Dict[str, Tuple[str, str]] = {}
        self._exposed_tools: List[Dict[str, Any]] = []
        self._errors: Dict[str, str] = {}
        self._connected = False

    def _build_client(self, slug: str, server: InstalledServer) -> Any:
        if server.is_remote and server.url:
            resolved_headers = self.secret_store.resolve_mapping(server.headers)
            return RemoteMcpClient(
                url=server.url,
                transport=server.transport,
                headers=resolved_headers,
                server_name=slug,
                default_timeout=self.timeout,
            )
        resolved_env = self.secret_store.resolve_mapping(server.env)
        return McpClient(
            command=server.command,
            args=list(server.args),
            env=resolved_env,
            server_name=slug,
            default_timeout=self.timeout,
        )

    def connect_all(self, force_refresh: bool = False) -> Dict[str, Any]:
        """Connect to all configured downstream servers and aggregate filtered tools."""
        with self._lock:
            if self._connected and not force_refresh:
                return self.summary()

            self._close_clients_unlocked()
            self._routes.clear()
            self._exposed_tools.clear()
            self._errors.clear()

            for slug, server in self.servers.items():
                if not getattr(server, "enabled", True):
                    continue
                try:
                    client = self._build_client(slug, server)
                    client.connect(timeout=self.timeout)
                    tools = client.list_tools(timeout=self.timeout)
                    self._clients[slug] = client

                    for tool in tools:
                        orig_name = str(tool.get("name", "")).strip()
                        if not orig_name:
                            continue
                        exposed_name = f"{slug}__{orig_name}" if self.prefix else orig_name
                        if exposed_name in self._routes:
                            exposed_name = f"{slug}__{orig_name}"

                        if not is_tool_allowed(
                            server_slug=slug,
                            tool_name=orig_name,
                            exposed_name=exposed_name,
                            allow_patterns=self.allow_patterns,
                            deny_patterns=self.deny_patterns,
                        ):
                            continue

                        tool_copy = dict(tool)
                        tool_copy["name"] = exposed_name
                        orig_desc = (tool_copy.get("description") or "").strip()
                        if self.prefix and f"[{slug}]" not in orig_desc:
                            tool_copy["description"] = f"[{slug}] {orig_desc}".strip()

                        self._routes[exposed_name] = (slug, orig_name)
                        self._exposed_tools.append(tool_copy)
                except Exception as exc:
                    self._errors[slug] = str(exc)

            self._connected = True
            return self.summary()

    def summary(self) -> Dict[str, Any]:
        """Return diagnostic summary of connected servers, exposed tools, and errors."""
        return {
            "servers_connected": sorted(self._clients.keys()),
            "servers_failed": dict(self._errors),
            "tools_count": len(self._exposed_tools),
            "tools": [
                {
                    "name": t["name"],
                    "server": self._routes[t["name"]][0],
                    "original_name": self._routes[t["name"]][1],
                    "description": t.get("description", ""),
                    "inputSchema": t.get("inputSchema", {}),
                }
                for t in self._exposed_tools
            ],
        }

    def handle_jsonrpc(self, request: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Process a single JSON-RPC 2.0 request and return response (or None for notifications)."""
        req_id = request.get("id")
        method = request.get("method", "")
        params = request.get("params") or {}

        if method == "notifications/initialized" or (req_id is None and method.startswith("notifications/")):
            return None

        if method == "initialize":
            if not self._connected:
                self.connect_all()
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {
                        "name": "mcpx-proxy",
                        "version": __version__,
                    },
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if not self._connected:
            self.connect_all()

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": list(self._exposed_tools)},
            }

        if method == "tools/call":
            tool_name = params.get("name", "")
            arguments = params.get("arguments") or {}
            route = self._routes.get(tool_name)
            if not route:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {
                        "code": -32602,
                        "message": f"Tool '{tool_name}' is not registered or blocked by proxy filter.",
                    },
                }

            slug, orig_name = route
            with self._lock:
                client = self._clients.get(slug)
                srv_lock = self._server_locks.setdefault(slug, threading.Lock())
            if not client:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {
                        "code": -32000,
                        "message": f"Downstream server '{slug}' is disconnected.",
                    },
                }

            try:
                with srv_lock:
                    res = client.call_tool(orig_name, arguments=arguments, timeout=self.timeout * 3)
                return {"jsonrpc": "2.0", "id": req_id, "result": res}
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {
                        "code": -32000,
                        "message": f"Error executing '{orig_name}' on '{slug}': {exc}",
                    },
                }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method '{method}' not found"},
        }

    def serve_stdio(
        self,
        stdin: Optional[TextIO] = None,
        stdout: Optional[TextIO] = None,
    ) -> None:
        """Run blocking stdio JSON-RPC proxy loop."""
        in_stream = stdin or sys.stdin
        out_stream = stdout or sys.stdout
        try:
            for line in in_stream:
                raw = line.strip()
                if not raw:
                    continue
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    err = {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": "Parse error"},
                    }
                    out_stream.write(json.dumps(err) + "\n")
                    out_stream.flush()
                    continue

                if isinstance(msg, dict):
                    resp = self.handle_jsonrpc(msg)
                    if resp is not None:
                        out_stream.write(json.dumps(resp) + "\n")
                        out_stream.flush()
        finally:
            self.close()

    def create_http_server(
        self,
        host: str = "127.0.0.1",
        port: int = 8765,
    ) -> socketserver.ThreadingMixIn:
        """Create a local Streamable HTTP + SSE MCP gateway server."""
        proxy = self
        session_id = str(uuid.uuid4())
        sse_queues: List[queue.Queue[Optional[str]]] = []
        sse_lock = threading.Lock()

        class ProxyHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                return

            def _send_json(self, code: int, payload: Any) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Mcp-Session-Id", session_id)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                path = self.path.split("?", 1)[0]
                if path == "/health":
                    if not proxy._connected:
                        proxy.connect_all()
                    self._send_json(200, {"status": "ok", **proxy.summary()})
                    return

                if path == "/sse":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "keep-alive")
                    self.end_headers()
                    q: queue.Queue[Optional[str]] = queue.Queue()
                    with sse_lock:
                        sse_queues.append(q)
                    try:
                        self.wfile.write(b"event: endpoint\ndata: /messages\n\n")
                        self.wfile.flush()
                        while True:
                            try:
                                item = q.get(timeout=15.0)
                            except queue.Empty:
                                self.wfile.write(b": keepalive\n\n")
                                self.wfile.flush()
                                continue
                            if item is None:
                                break
                            self.wfile.write(f"event: message\ndata: {item}\n\n".encode("utf-8"))
                            self.wfile.flush()
                    except Exception:
                        pass
                    finally:
                        with sse_lock:
                            if q in sse_queues:
                                sse_queues.remove(q)
                    return

                self._send_json(404, {"error": "Not found"})

            def do_POST(self) -> None:
                path = self.path.split("?", 1)[0]
                if path not in ("/", "/mcp", "/messages"):
                    self._send_json(404, {"error": "Not found"})
                    return

                raw_len = self.headers.get("Content-Length", "0") or "0"
                try:
                    length = int(raw_len)
                    if length < 0:
                        raise ValueError("Negative Content-Length")
                except ValueError:
                    self._send_json(
                        400,
                        {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Content-Length"}},
                    )
                    return

                raw = self.rfile.read(length) if length > 0 else b""
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except Exception:
                    self._send_json(
                        400,
                        {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
                    )
                    return

                if isinstance(payload, list):
                    responses = []
                    for item in payload:
                        if isinstance(item, dict):
                            r = proxy.handle_jsonrpc(item)
                            if r is not None:
                                responses.append(r)
                    if path == "/messages":
                        with sse_lock:
                            targets = list(sse_queues)
                        if targets and responses:
                            encoded = json.dumps(responses)
                            for q in targets:
                                q.put(encoded)
                            self.send_response(202)
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return
                    self._send_json(200, responses)
                    return

                if isinstance(payload, dict):
                    resp = proxy.handle_jsonrpc(payload)
                    if resp is None:
                        self.send_response(202)
                        self.send_header("Content-Length", "0")
                        self.send_header("Mcp-Session-Id", session_id)
                        self.end_headers()
                        return
                    if path == "/messages":
                        with sse_lock:
                            targets = list(sse_queues)
                        if targets:
                            encoded = json.dumps(resp)
                            for q in targets:
                                q.put(encoded)
                            self.send_response(202)
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return
                    self._send_json(200, resp)
                    return

                self._send_json(400, {"error": "Invalid JSON-RPC payload"})

        class ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            allow_reuse_address = True

            def server_close(self) -> None:
                with sse_lock:
                    for q in sse_queues:
                        q.put(None)
                super().server_close()

        return ThreadingHTTPServer((host, port), ProxyHandler)

    def serve_http(self, host: str = "127.0.0.1", port: int = 8765) -> None:
        """Run blocking HTTP / SSE MCP gateway server."""
        server = None
        try:
            if not self._connected:
                self.connect_all()
            server = self.create_http_server(host=host, port=port)
            server.serve_forever()
        finally:
            if server is not None:
                server.server_close()
            self.close()

    def _close_clients_unlocked(self) -> None:
        for client in self._clients.values():
            try:
                client.close()
            except Exception:
                pass
        self._clients.clear()
        self._connected = False

    def close(self) -> None:
        """Terminate all downstream server connections."""
        with self._lock:
            self._close_clients_unlocked()

    def __enter__(self) -> McpProxy:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()
