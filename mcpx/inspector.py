"""mcpx.inspector: Live MCP tool inspection and stdio JSON-RPC execution."""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import threading
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from rich import box
from rich.table import Table

from mcpx.config import ConfigManager, InstalledServer
from mcpx.exceptions import McpxError, ServerHandshakeError, ToolExecutionError
from mcpx.paths import resolve_runtime_executable
from mcpx.registry import Registry
from mcpx.runner import resolve_run_target
from mcpx.secrets import SecretStore


class McpClient:
    """Lightweight stdio JSON-RPC client for interacting with MCP servers."""

    def __init__(
        self,
        command: str,
        args: List[str],
        env: Optional[Dict[str, str]] = None,
        server_name: str = "server",
        default_timeout: float = 5.0,
    ):
        self.command = command
        self.args = list(args)
        self.env = env or {}
        self.server_name = server_name
        self.default_timeout = default_timeout
        self.proc: Optional[subprocess.Popen] = None
        self._msg_id = 1
        self._stdout_queue: queue.Queue[Optional[str]] = queue.Queue()
        self._reader_thread: Optional[threading.Thread] = None

    def _start_reader(self) -> None:
        def reader() -> None:
            if not self.proc or not self.proc.stdout:
                return
            try:
                for line in iter(self.proc.stdout.readline, ""):
                    if line:
                        self._stdout_queue.put(line)
                    else:
                        break
            except Exception:
                pass
            finally:
                self._stdout_queue.put(None)

        self._reader_thread = threading.Thread(target=reader, daemon=True)
        self._reader_thread.start()

    def _read_json_response(self, expected_id: Optional[int], timeout: float) -> Dict[str, Any]:
        """Read lines until a valid JSON-RPC message matching expected_id is received."""
        while True:
            try:
                line = self._stdout_queue.get(timeout=timeout)
            except queue.Empty:
                raise ServerHandshakeError(
                    server_name=self.server_name,
                    details=f"Timed out after {timeout}s waiting for JSON-RPC response (id={expected_id}).",
                )

            if line is None:
                stderr_text = ""
                if self.proc and self.proc.stderr:
                    try:
                        stderr_text = self.proc.stderr.read()[:300]
                    except Exception:
                        pass
                raise ServerHandshakeError(
                    server_name=self.server_name,
                    details=f"Server closed connection unexpectedly. Stderr: {stderr_text}",
                )

            line_clean = line.strip()
            if not line_clean:
                continue

            try:
                data = json.loads(line_clean)
                if isinstance(data, dict):
                    if expected_id is None or data.get("id") == expected_id:
                        return data
            except json.JSONDecodeError:
                continue

    def connect(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Spawn process and complete MCP initialize handshake."""
        t = timeout or self.default_timeout
        cmd_path = shutil.which(self.command) or resolve_runtime_executable(self.command) or self.command
        full_cmd = [cmd_path] + self.args

        env_vars = os.environ.copy()
        env_vars.update(self.env)

        try:
            self.proc = subprocess.Popen(
                full_cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env_vars,
                bufsize=1,
            )
        except Exception as exc:
            raise ServerHandshakeError(
                server_name=self.server_name,
                details=f"Failed to spawn '{self.command}': {exc}",
            ) from exc

        self._start_reader()

        init_req_id = self._msg_id
        self._msg_id += 1
        init_req = {
            "jsonrpc": "2.0",
            "id": init_req_id,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "mcpx", "version": "0.1.0"},
            },
        }

        try:
            assert self.proc.stdin is not None
            self.proc.stdin.write(json.dumps(init_req) + "\n")
            self.proc.stdin.flush()
        except Exception as exc:
            self.close()
            raise ServerHandshakeError(
                server_name=self.server_name,
                details=f"Failed to send initialize request: {exc}",
            ) from exc

        resp = self._read_json_response(expected_id=init_req_id, timeout=t)
        if "error" in resp:
            self.close()
            raise ServerHandshakeError(
                server_name=self.server_name,
                details=f"Initialize failed with error: {resp['error']}",
            )

        # Send notifications/initialized
        try:
            notif = {"jsonrpc": "2.0", "method": "notifications/initialized"}
            self.proc.stdin.write(json.dumps(notif) + "\n")
            self.proc.stdin.flush()
        except Exception:
            pass

        return resp.get("result", {})

    def list_tools(self, timeout: Optional[float] = None) -> List[Dict[str, Any]]:
        """Query available tools from server using tools/list."""
        t = timeout or self.default_timeout
        if not self.proc or not self.proc.stdin:
            raise ServerHandshakeError(server_name=self.server_name, details="Server connection not open.")

        req_id = self._msg_id
        self._msg_id += 1
        req = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/list",
            "params": {},
        }

        try:
            self.proc.stdin.write(json.dumps(req) + "\n")
            self.proc.stdin.flush()
        except Exception as exc:
            raise ServerHandshakeError(
                server_name=self.server_name,
                details=f"Failed to send tools/list request: {exc}",
            ) from exc

        resp = self._read_json_response(expected_id=req_id, timeout=t)
        if "error" in resp:
            raise ToolExecutionError(
                server_name=self.server_name,
                tool_name="tools/list",
                details=str(resp["error"]),
            )

        result = resp.get("result", {})
        return result.get("tools", [])

    def call_tool(
        self,
        name: str,
        arguments: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Execute a tool via tools/call and return response result."""
        t = timeout or (self.default_timeout * 3)
        if not self.proc or not self.proc.stdin:
            raise ServerHandshakeError(server_name=self.server_name, details="Server connection not open.")

        req_id = self._msg_id
        self._msg_id += 1
        req = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {
                "name": name,
                "arguments": arguments or {},
            },
        }

        try:
            self.proc.stdin.write(json.dumps(req) + "\n")
            self.proc.stdin.flush()
        except Exception as exc:
            raise ToolExecutionError(
                server_name=self.server_name,
                tool_name=name,
                details=f"Failed to send tools/call: {exc}",
            ) from exc

        resp = self._read_json_response(expected_id=req_id, timeout=t)
        if "error" in resp:
            raise ToolExecutionError(
                server_name=self.server_name,
                tool_name=name,
                details=str(resp["error"]),
            )

        return resp.get("result", {})

    def close(self) -> None:
        """Gracefully terminate server process."""
        if self.proc:
            try:
                if self.proc.stdin:
                    self.proc.stdin.close()
            except Exception:
                pass
            try:
                self.proc.terminate()
                self.proc.wait(timeout=1.0)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
            self.proc = None

    def __enter__(self) -> McpClient:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()


def _parse_sse_events(lines_iter, stop_event: Optional[threading.Event] = None):
    """Yield (event_name, data_str) tuples from an SSE byte/text line iterator."""
    event_name = "message"
    data_lines: List[str] = []
    for raw_line in lines_iter:
        if stop_event and stop_event.is_set():
            break
        line = raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, (bytes, bytearray)) else raw_line
        line = line.rstrip("\r\n")
        if line == "":
            if data_lines:
                yield (event_name, "\n".join(data_lines))
            event_name = "message"
            data_lines = []
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event_name = line[6:].strip() or "message"
        elif line.startswith("data:"):
            data_lines.append(line[6:] if line.startswith("data: ") else line[5:])
    if data_lines:
        yield (event_name, "\n".join(data_lines))


class RemoteMcpClient:
    """HTTP (Streamable HTTP) and SSE JSON-RPC client for remote MCP servers."""

    def __init__(
        self,
        url: str,
        transport: str = "http",
        headers: Optional[Dict[str, str]] = None,
        server_name: str = "remote-server",
        default_timeout: float = 10.0,
    ):
        self.url = url.strip()
        self.transport = (transport or "http").strip().lower().replace("_", "-")
        self.headers = dict(headers or {})
        self.server_name = server_name
        self.default_timeout = default_timeout
        self._msg_id = 1
        self._session_id: Optional[str] = None
        self._post_url: str = self.url
        self._sse_resp: Any = None
        self._sse_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._endpoint_queue: queue.Queue[Optional[str]] = queue.Queue()
        self._msg_queue: queue.Queue[Optional[Dict[str, Any]]] = queue.Queue()

    def _build_headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        hdrs = {
            "User-Agent": "mcpx/0.2.0",
            "Accept": "application/json, text/event-stream",
        }
        hdrs.update(self.headers)
        if self._session_id:
            hdrs["Mcp-Session-Id"] = self._session_id
        if extra:
            hdrs.update(extra)
        return hdrs

    def _start_sse_listener(self, timeout: float) -> None:
        req = urllib.request.Request(
            self.url,
            headers=self._build_headers({"Accept": "text/event-stream"}),
            method="GET",
        )
        try:
            self._sse_resp = urllib.request.urlopen(req, timeout=timeout)
        except Exception as exc:
            raise ServerHandshakeError(
                server_name=self.server_name,
                details=f"Failed to open SSE stream at '{self.url}': {exc}",
            ) from exc

        def reader() -> None:
            try:
                line_iter = iter(self._sse_resp.readline, b"")
                for evt, data in _parse_sse_events(line_iter, self._stop_event):
                    if evt == "endpoint":
                        endpoint_url = urllib.parse.urljoin(self.url, data.strip())
                        self._endpoint_queue.put(endpoint_url)
                    else:
                        try:
                            payload = json.loads(data)
                            if isinstance(payload, dict):
                                self._msg_queue.put(payload)
                        except json.JSONDecodeError:
                            continue
            except Exception:
                pass
            finally:
                self._endpoint_queue.put(None)
                self._msg_queue.put(None)

        self._sse_thread = threading.Thread(target=reader, daemon=True)
        self._sse_thread.start()

        try:
            endpoint = self._endpoint_queue.get(timeout=timeout)
        except queue.Empty:
            self.close()
            raise ServerHandshakeError(
                server_name=self.server_name,
                details=f"Timed out waiting for SSE endpoint event from '{self.url}'.",
            )
        if not endpoint:
            self.close()
            raise ServerHandshakeError(
                server_name=self.server_name,
                details=f"SSE stream closed before providing endpoint URL.",
            )
        self._post_url = endpoint
        try:
            fp = getattr(self._sse_resp, "fp", None)
            raw = getattr(fp, "raw", None) if fp else None
            sock = getattr(raw, "_sock", None) if raw else None
            if sock is not None:
                sock.settimeout(None)
        except Exception:
            pass

    def _post_jsonrpc(
        self,
        payload: Dict[str, Any],
        timeout: float,
        expect_response: bool = True,
    ) -> Optional[Dict[str, Any]]:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self._post_url,
            data=body,
            headers=self._build_headers({"Content-Type": "application/json"}),
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                sess = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
                if sess:
                    self._session_id = sess
                ctype = (resp.headers.get("Content-Type") or "").lower()
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                pass
            raise ServerHandshakeError(
                server_name=self.server_name,
                details=f"HTTP {exc.code} from '{self._post_url}': {err_body or exc.reason}",
            ) from exc
        except Exception as exc:
            raise ServerHandshakeError(
                server_name=self.server_name,
                details=f"HTTP request to '{self._post_url}' failed: {exc}",
            ) from exc

        if not expect_response:
            return None

        expected_id = payload.get("id")

        if "text/event-stream" in ctype:
            lines = raw.decode("utf-8", errors="replace").splitlines()
            for _, data in _parse_sse_events(lines):
                try:
                    msg = json.loads(data)
                    if isinstance(msg, dict) and (expected_id is None or msg.get("id") == expected_id):
                        return msg
                except json.JSONDecodeError:
                    continue

        text = raw.decode("utf-8", errors="replace").strip()
        if text:
            try:
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    for item in parsed:
                        if isinstance(item, dict) and (expected_id is None or item.get("id") == expected_id):
                            return item
                elif isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                pass

        # In legacy SSE mode, POST returns 202 Accepted and response comes over GET SSE stream
        if self.transport == "sse":
            while True:
                try:
                    msg = self._msg_queue.get(timeout=timeout)
                except queue.Empty:
                    raise ServerHandshakeError(
                        server_name=self.server_name,
                        details=f"Timed out after {timeout}s waiting for SSE JSON-RPC response (id={expected_id}).",
                    )
                if msg is None:
                    raise ServerHandshakeError(
                        server_name=self.server_name,
                        details="Remote SSE stream closed unexpectedly.",
                    )
                if expected_id is None or msg.get("id") == expected_id:
                    return msg

        raise ServerHandshakeError(
            server_name=self.server_name,
            details=f"Empty or invalid JSON-RPC response from '{self._post_url}'.",
        )

    def connect(self, timeout: Optional[float] = None) -> Dict[str, Any]:
        """Connect to remote MCP server and perform JSON-RPC initialize handshake."""
        t = timeout or self.default_timeout
        if self.transport == "sse":
            self._start_sse_listener(timeout=t)

        init_req_id = self._msg_id
        self._msg_id += 1
        init_req = {
            "jsonrpc": "2.0",
            "id": init_req_id,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "mcpx", "version": "0.2.0"},
            },
        }
        resp = self._post_jsonrpc(init_req, timeout=t, expect_response=True)
        assert resp is not None
        if "error" in resp:
            self.close()
            raise ServerHandshakeError(
                server_name=self.server_name,
                details=f"Initialize failed with error: {resp['error']}",
            )

        try:
            self._post_jsonrpc(
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                timeout=t,
                expect_response=False,
            )
        except Exception:
            pass

        return resp.get("result", {})

    def list_tools(self, timeout: Optional[float] = None) -> List[Dict[str, Any]]:
        """Query available tools from remote server via tools/list."""
        t = timeout or self.default_timeout
        req_id = self._msg_id
        self._msg_id += 1
        resp = self._post_jsonrpc(
            {"jsonrpc": "2.0", "id": req_id, "method": "tools/list", "params": {}},
            timeout=t,
            expect_response=True,
        )
        assert resp is not None
        if "error" in resp:
            raise ToolExecutionError(
                server_name=self.server_name,
                tool_name="tools/list",
                details=str(resp["error"]),
            )
        return resp.get("result", {}).get("tools", [])

    def call_tool(
        self,
        name: str,
        arguments: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Execute a tool on remote server via tools/call."""
        t = timeout or (self.default_timeout * 3)
        req_id = self._msg_id
        self._msg_id += 1
        try:
            resp = self._post_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": arguments or {}},
                },
                timeout=t,
                expect_response=True,
            )
        except ServerHandshakeError as exc:
            raise ToolExecutionError(
                server_name=self.server_name,
                tool_name=name,
                details=exc.details or str(exc),
            ) from exc
        assert resp is not None
        if "error" in resp:
            raise ToolExecutionError(
                server_name=self.server_name,
                tool_name=name,
                details=str(resp["error"]),
            )
        return resp.get("result", {})

    def close(self) -> None:
        self._stop_event.set()
        if self._sse_resp is not None:
            try:
                fp = getattr(self._sse_resp, "fp", None)
                raw = getattr(fp, "raw", None) if fp else None
                sock = getattr(raw, "_sock", None) if raw else None
                if sock is not None:
                    try:
                        sock.shutdown(2)
                    except Exception:
                        pass
                    sock.close()
                self._sse_resp.close()
            except Exception:
                pass
            self._sse_resp = None

    def __enter__(self) -> RemoteMcpClient:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()


def _resolve_installed_remote(
    server_name: str,
    config_mgr: Optional[ConfigManager] = None,
) -> Optional[InstalledServer]:
    cm = config_mgr or ConfigManager()
    inst = cm.get_server(server_name.strip().lower())
    if inst and inst.is_remote:
        return inst
    return None


def create_client_for_server(
    server_name: str,
    timeout: float = 5.0,
    config_mgr: Optional[ConfigManager] = None,
    registry: Optional[Registry] = None,
    store: Optional[SecretStore] = None,
) -> Any:
    """Create either McpClient (stdio) or RemoteMcpClient (http/sse) with resolved secrets."""
    secret_store = store or SecretStore()
    remote_inst = _resolve_installed_remote(server_name, config_mgr=config_mgr)
    if remote_inst and remote_inst.url:
        resolved_headers = secret_store.resolve_mapping(remote_inst.headers)
        return RemoteMcpClient(
            url=remote_inst.url,
            transport=remote_inst.transport,
            headers=resolved_headers,
            server_name=server_name,
            default_timeout=timeout,
        )

    cmd, runtime, args, env = resolve_run_target(
        server_name=server_name,
        config_mgr=config_mgr,
        registry=registry,
    )
    resolved_env = secret_store.resolve_mapping(env)
    return McpClient(
        command=cmd,
        args=args,
        env=resolved_env,
        server_name=server_name,
        default_timeout=timeout,
    )


def inspect_server(
    server_name: str,
    timeout: float = 5.0,
    config_mgr: Optional[ConfigManager] = None,
    registry: Optional[Registry] = None,
) -> Dict[str, Any]:
    """Spawn or connect to server, handshake, and query available tools."""
    remote_inst = _resolve_installed_remote(server_name, config_mgr=config_mgr)
    if remote_inst and remote_inst.url:
        client = create_client_for_server(
            server_name=server_name,
            timeout=timeout,
            config_mgr=config_mgr,
            registry=registry,
        )
        with client:
            init_res = client.connect(timeout=timeout)
            tools = client.list_tools(timeout=timeout)
            return {
                "server": server_name,
                "runtime": remote_inst.runtime,
                "transport": remote_inst.transport,
                "url": remote_inst.url,
                "command": "",
                "args": [],
                "status": "connected",
                "protocol_version": init_res.get("protocolVersion", "unknown"),
                "server_info": init_res.get("serverInfo", {}),
                "capabilities": init_res.get("capabilities", {}),
                "tools": tools,
            }

    cmd, runtime, args, env = resolve_run_target(
        server_name=server_name,
        config_mgr=config_mgr,
        registry=registry,
    )
    resolved_env = SecretStore().resolve_mapping(env)

    client = McpClient(
        command=cmd,
        args=args,
        env=resolved_env,
        server_name=server_name,
        default_timeout=timeout,
    )
    with client:
        init_res = client.connect(timeout=timeout)
        tools = client.list_tools(timeout=timeout)
        return {
            "server": server_name,
            "runtime": runtime,
            "transport": "stdio",
            "command": cmd,
            "args": args,
            "status": "connected",
            "protocol_version": init_res.get("protocolVersion", "unknown"),
            "server_info": init_res.get("serverInfo", {}),
            "capabilities": init_res.get("capabilities", {}),
            "tools": tools,
        }


def execute_tool(
    server_name: str,
    tool_name: str,
    arguments: Dict[str, Any],
    timeout: float = 15.0,
    config_mgr: Optional[ConfigManager] = None,
    registry: Optional[Registry] = None,
) -> Dict[str, Any]:
    """Execute a single tool on an MCP server (stdio or remote)."""
    client = create_client_for_server(
        server_name=server_name,
        timeout=timeout,
        config_mgr=config_mgr,
        registry=registry,
    )
    with client:
        client.connect(timeout=min(5.0, timeout))
        return client.call_tool(tool_name, arguments=arguments, timeout=timeout)


def format_tools_table(
    server_name: str,
    tools: List[Dict[str, Any]],
    server_info: Optional[Dict[str, Any]] = None,
) -> Table:
    """Format tools list as a clean Rich table."""
    title = f"Tools: {server_name}"
    if server_info and "name" in server_info:
        v = server_info.get("version", "")
        title += f" ({server_info['name']} {v})".rstrip()

    table = Table(title=title, box=box.ROUNDED, border_style="cyan")
    table.add_column("Tool", style="bold cyan", no_wrap=True)
    table.add_column("Description", style="white")
    table.add_column("Parameters / Schema", style="green")

    if not tools:
        table.add_row("[dim]none[/dim]", "Server advertised 0 tools.", "[dim]-[/dim]")
        return table

    for tool in tools:
        tname = tool.get("name", "unknown")
        tdesc = tool.get("description", "").strip() or "[dim]No description[/dim]"
        schema = tool.get("inputSchema", {})
        props = schema.get("properties", {}) if isinstance(schema, dict) else {}
        required = set(schema.get("required", [])) if isinstance(schema, dict) else set()

        param_parts = []
        for pname, pinfo in props.items():
            ptype = pinfo.get("type", "any") if isinstance(pinfo, dict) else "any"
            if pname in required:
                param_parts.append(f"[bold yellow]{pname}[/bold yellow]: {ptype}")
            else:
                param_parts.append(f"{pname}?: {ptype}")

        param_str = ", ".join(param_parts) if param_parts else "[dim]none[/dim]"
        table.add_row(tname, tdesc, param_str)

    return table


def parse_tool_args(param_args: List[str], json_params: Optional[str] = None) -> Dict[str, Any]:
    """Parse key=value pairs and optional JSON parameters into dictionary."""
    result: Dict[str, Any] = {}
    if json_params:
        try:
            parsed = json.loads(json_params)
            if not isinstance(parsed, dict):
                raise ValueError("JSON parameters must evaluate to a dictionary.")
            result.update(parsed)
        except Exception as exc:
            raise McpxError(f"Invalid JSON provided in --params: {exc}", title="Invalid Argument") from exc

    for item in param_args:
        if "=" not in item:
            raise McpxError(
                f"Parameter '{item}' is not in KEY=VALUE format (e.g. path=file.txt).",
                title="Invalid Argument",
            )
        k, v = item.split("=", 1)
        k = k.strip()
        v = v.strip()
        try:
            val = json.loads(v)
        except Exception:
            val = v
        result[k] = val

    return result
