"""mcpx.manager: Server lifecycle management (install, remove, list, info)."""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import threading
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from mcpx.config import ConfigManager, InstalledServer
from mcpx.exceptions import (
    McpxError,
    PackageNotFoundError,
    ServerAlreadyInstalledError,
    ServerHandshakeError,
    ServerNotFoundError,
    ServerNotInstalledError,
)
from mcpx.registry import Registry, ServerModel
from mcpx.secrets import SecretStore, is_secret_ref
from mcpx.ui import get_did_you_mean

_VERIFIED_PACKAGES: Set[str] = set()


def verify_package_exists(runtime: str, package: str) -> bool:
    """Verify package existence against official npm or PyPI registry."""
    if not package or not package.strip():
        return True

    pkg = package.strip()
    cache_key = f"{runtime.lower()}:{pkg.lower()}"
    if cache_key in _VERIFIED_PACKAGES:
        return True

    if os.environ.get("MCPX_SKIP_PREFLIGHT") or os.environ.get("MCPX_OFFLINE"):
        return True

    import urllib.error
    import urllib.request
    from urllib.parse import quote

    rt = runtime.lower()
    if rt == "npx":
        quoted_pkg = quote(pkg, safe="@")
        url = f"https://registry.npmjs.org/{quoted_pkg}"
        req = urllib.request.Request(url, headers={"User-Agent": "mcpx/0.1.0"})
        try:
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                if resp.status == 200:
                    _VERIFIED_PACKAGES.add(cache_key)
                    return True
        except urllib.error.HTTPError as err:
            if err.code == 404:
                raise PackageNotFoundError(package_name=pkg, runtime="npm") from err
            return True
        except (urllib.error.URLError, TimeoutError, OSError):
            return True

    elif rt in ("uvx", "pipx", "python", "python3"):
        url = f"https://pypi.org/pypi/{pkg}/json"
        req = urllib.request.Request(url, headers={"User-Agent": "mcpx/0.1.0"})
        try:
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                if resp.status == 200:
                    _VERIFIED_PACKAGES.add(cache_key)
                    return True
        except urllib.error.HTTPError as err:
            if err.code == 404:
                raise PackageNotFoundError(package_name=pkg, runtime="PyPI") from err
            return True
        except (urllib.error.URLError, TimeoutError, OSError):
            return True

    return True


def perform_stdio_handshake(
    command: str,
    args: List[str],
    env: Optional[Dict[str, str]] = None,
    timeout: float = 2.0,
    server_name: str = "",
) -> Dict[str, Any]:
    """Spawn server process for brief timeout, perform JSON-RPC initialize handshake, and terminate."""
    if not command:
        raise ServerHandshakeError(server_name=server_name, details="No command specified.")

    cmd_path = shutil.which(command) or command
    full_cmd = [cmd_path] + args

    env_vars = os.environ.copy()
    if env:
        env_vars.update(env)

    try:
        proc = subprocess.Popen(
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
            server_name=server_name,
            details=f"Failed to spawn process '{command}': {exc}",
        ) from exc

    init_request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "mcpx", "version": "0.1.0"},
        },
    }

    try:
        req_line = json.dumps(init_request) + "\n"
        assert proc.stdin is not None
        proc.stdin.write(req_line)
        proc.stdin.flush()

        line_queue: queue.Queue[Optional[str]] = queue.Queue()

        def reader_thread():
            try:
                line = proc.stdout.readline() if proc.stdout else None
                line_queue.put(line)
            except Exception:
                line_queue.put(None)

        t = threading.Thread(target=reader_thread, daemon=True)
        t.start()

        try:
            resp_line = line_queue.get(timeout=timeout)
        except queue.Empty:
            proc.kill()
            raise ServerHandshakeError(
                server_name=server_name,
                details=f"Timed out after {timeout}s waiting for JSON-RPC initialize response.",
            )

        if not resp_line:
            stderr_out = proc.stderr.read() if proc.stderr else ""
            proc.kill()
            raise ServerHandshakeError(
                server_name=server_name,
                details=f"Server closed stdio without handshake response. Stderr: {stderr_out[:200]}",
            )

        try:
            resp_data = json.loads(resp_line.strip())
        except Exception as exc:
            proc.kill()
            raise ServerHandshakeError(
                server_name=server_name,
                details=f"Malformed JSON-RPC response: {resp_line.strip()}",
            ) from exc

        if "error" in resp_data:
            proc.kill()
            raise ServerHandshakeError(
                server_name=server_name,
                details=f"Server returned JSON-RPC error: {resp_data['error']}",
            )

        try:
            init_notif = {"jsonrpc": "2.0", "method": "notifications/initialized"}
            proc.stdin.write(json.dumps(init_notif) + "\n")
            proc.stdin.flush()
        except Exception:
            pass

        try:
            proc.terminate()
            proc.wait(timeout=1.0)
        except Exception:
            proc.kill()

        return resp_data.get("result", {})

    except ServerHandshakeError:
        raise
    except Exception as exc:
        try:
            proc.kill()
        except Exception:
            pass
        raise ServerHandshakeError(
            server_name=server_name,
            details=f"Unexpected error during handshake: {exc}",
        ) from exc


def _derive_slug_from_url(url: str) -> str:
    """Derive a clean lowercase slug from a remote MCP server URL."""
    parsed = urllib.parse.urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    if not host:
        return "remote-mcp"
    slug = re.sub(r"[^a-z0-9]+", "-", host).strip("-")
    return slug or "remote-mcp"


def _validate_remote_url(url: str) -> str:
    """Validate remote HTTP/HTTPS URL and return normalized string."""
    clean = (url or "").strip()
    parsed = urllib.parse.urlparse(clean)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise McpxError(
            f"Invalid remote server URL: '{url}'. Must start with http:// or https:// and include a host.",
            title="Invalid URL",
        )
    return clean


def _normalize_remote_transport(url: str, transport: Optional[str] = None) -> str:
    if transport:
        t = transport.strip().lower().replace("_", "-")
        if t not in ("http", "streamable-http", "sse"):
            raise McpxError(
                f"Unsupported remote transport '{transport}'. Use 'http', 'streamable-http', or 'sse'.",
                title="Invalid Transport",
            )
        return t
    path = urllib.parse.urlparse(url).path.rstrip("/").lower()
    return "sse" if path.endswith("/sse") else "http"


class ServerManager:
    """Coordinates server installation, uninstallation, inspection, and state queries."""

    def __init__(
        self,
        config_mgr: Optional[ConfigManager] = None,
        registry: Optional[Registry] = None,
        secret_store: Optional[SecretStore] = None,
    ):
        self.config_mgr = config_mgr or ConfigManager()
        self.registry = registry or Registry()
        self.secret_store = secret_store or SecretStore()

    def install(
        self,
        slug: Optional[str] = None,
        custom_args: Optional[List[str]] = None,
        custom_env: Optional[Dict[str, str]] = None,
        force: bool = False,
        preflight: bool = True,
        handshake: bool = False,
        save_project: bool = False,
        project_path: Optional[Path] = None,
        url: Optional[str] = None,
        transport: Optional[str] = None,
        headers: Optional[Dict[str, str]] = None,
        bearer_token: Optional[str] = None,
        use_keychain: bool = False,
        secret_env: Optional[Dict[str, str]] = None,
    ) -> InstalledServer:
        # Remote HTTP / SSE server install
        if url is not None:
            clean_url = _validate_remote_url(url)
            slug_clean = slug.strip().lower() if (slug and slug.strip()) else _derive_slug_from_url(clean_url)
            if not slug_clean:
                raise McpxError("Server name cannot be empty.", title="Invalid Argument")

            cfg = self.config_mgr.load()
            if slug_clean in cfg.servers and not force:
                raise ServerAlreadyInstalledError(
                    server_name=slug_clean,
                    suggestion=f"Server '{slug_clean}' is already installed. Use 'mcpx install {slug_clean} --url {clean_url} --force' to reconfigure.",
                )

            transport_val = _normalize_remote_transport(clean_url, transport)
            final_headers: Dict[str, str] = dict(headers or {})
            if bearer_token is not None and bearer_token.strip():
                tok = bearer_token.strip()
                auth_val = tok if (tok.lower().startswith("bearer ") or is_secret_ref(tok)) else f"Bearer {tok}"
                final_headers["Authorization"] = auth_val

            env: Dict[str, str] = dict(custom_env or {})
            if secret_env:
                env.update(secret_env)

            if handshake:
                from mcpx.inspector import RemoteMcpClient
                resolved_headers = self.secret_store.resolve_mapping(final_headers)
                with RemoteMcpClient(
                    url=clean_url,
                    transport=transport_val,
                    headers=resolved_headers,
                    server_name=slug_clean,
                    default_timeout=5.0,
                ) as client:
                    client.connect(timeout=5.0)

            if use_keychain:
                for hk, hv in list(final_headers.items()):
                    if hv and not is_secret_ref(hv):
                        final_headers[hk] = self.secret_store.set(slug_clean, f"header_{hk}", hv)
                for ek, ev in list(env.items()):
                    if ev and not is_secret_ref(ev):
                        env[ek] = self.secret_store.set(slug_clean, ek, ev)

            if secret_env:
                for sk, sv in secret_env.items():
                    env[sk] = sv if is_secret_ref(sv) else self.secret_store.set(slug_clean, sk, sv)

            installed_at = datetime.now(timezone.utc).isoformat()
            installed_server = InstalledServer(
                name=slug_clean,
                slug=slug_clean,
                runtime="remote",
                transport=transport_val,
                command="",
                args=[],
                env=env,
                url=clean_url,
                headers=final_headers,
                installed_at=installed_at,
            )
            self.config_mgr.add_server(installed_server)

            if save_project:
                from mcpx.config import save_to_project_config
                save_to_project_config(installed_server, path=project_path)

            return installed_server

        if transport or headers or bearer_token:
            raise McpxError(
                "Options '--transport', '--header', and '--bearer-token' require '--url <endpoint>'.",
                suggestion="Example: mcpx install my-api --url https://mcp.example.com/mcp --bearer-token <token>",
                title="Invalid Argument",
            )

        if not slug or not slug.strip():
            raise McpxError("Server name cannot be empty.", title="Invalid Argument")

        slug_clean = slug.strip().lower()

        # Check registry
        server_def = self.registry.get(slug_clean)
        if not server_def:
            all_slugs = [s.slug for s in self.registry.load()]
            match = get_did_you_mean(slug_clean, all_slugs)
            suggestion = f"Did you mean '{match}'?" if match else "Run 'mcpx search' to explore available servers."
            raise ServerNotFoundError(server_name=slug, suggestion=suggestion)

        # Check existing config
        cfg = self.config_mgr.load()
        if slug_clean in cfg.servers and not force:
            raise ServerAlreadyInstalledError(
                server_name=slug,
                suggestion=f"Server '{slug}' is already installed. Use 'mcpx install {slug} --force' to reconfigure.",
            )

        runtime = server_def.runtime
        command = server_def.command

        args = list(server_def.args)
        if custom_args:
            args.extend(custom_args)
        elif server_def.default_args:
            args.extend(server_def.default_args)

        env = dict(server_def.env)
        if custom_env:
            env.update(custom_env)
        if secret_env:
            env.update(secret_env)

        # Pre-flight package existence check
        if preflight:
            package_name = (
                server_def.package
                or (server_def.args[0] if server_def.args else slug_clean)
            )
            verify_package_exists(runtime=runtime, package=package_name)

        # Stdio JSON-RPC handshake check (before persisting secrets to keychain)
        if handshake:
            resolved_env = self.secret_store.resolve_mapping(env)
            perform_stdio_handshake(
                command=command,
                args=args,
                env=resolved_env,
                timeout=2.0,
                server_name=slug_clean,
            )

        if use_keychain and custom_env:
            for ek, ev in custom_env.items():
                env[ek] = ev if is_secret_ref(ev) else self.secret_store.set(slug_clean, ek, ev)
        if secret_env:
            for sk, sv in secret_env.items():
                env[sk] = sv if is_secret_ref(sv) else self.secret_store.set(slug_clean, sk, sv)

        installed_at = datetime.now(timezone.utc).isoformat()
        installed_server = InstalledServer(
            name=server_def.name,
            slug=slug_clean,
            runtime=runtime,
            transport="stdio",
            command=command,
            args=args,
            env=env,
            installed_at=installed_at,
        )

        self.config_mgr.add_server(installed_server)

        if save_project:
            from mcpx.config import save_to_project_config
            save_to_project_config(installed_server, path=project_path)

        return installed_server

    def restore_project(self, project_path: Optional[Path] = None) -> List[InstalledServer]:
        """Restore all servers defined in project mcpx.json into current configuration."""
        from mcpx.config import restore_project_config
        return restore_project_config(path=project_path, config_mgr=self.config_mgr)


    def remove(self, slug: str, force: bool = False) -> bool:
        if not slug or not slug.strip():
            raise McpxError("Server name cannot be empty.", title="Invalid Argument")

        slug_clean = slug.strip().lower()
        cfg = self.config_mgr.load()

        if slug_clean not in cfg.servers:
            if force:
                return False
            raise ServerNotInstalledError(server_name=slug)

        return self.config_mgr.remove_server(slug_clean)

    # Alias for programmatic parity with CLI 'uninstall'
    uninstall = remove

    def stash(self, slug: str) -> bool:
        """Temporarily disable a server without removing its configuration."""
        if not slug or not slug.strip():
            raise McpxError("Server name cannot be empty.", title="Invalid Argument")
        return self.config_mgr.stash(slug.strip().lower())

    def pop(self, slug: str) -> bool:
        """Re-enable a previously stashed server."""
        if not slug or not slug.strip():
            raise McpxError("Server name cannot be empty.", title="Invalid Argument")
        return self.config_mgr.pop(slug.strip().lower())

    def list_installed(self, all_servers: bool = False) -> List[InstalledServer]:
        """List installed servers, optionally filtered by the active profile."""
        cfg = self.config_mgr.load()
        servers = list(cfg.servers.values())
        if not all_servers and cfg.active_profile and cfg.active_profile in cfg.profiles:
            allowed = set(cfg.profiles[cfg.active_profile])
            return [s for s in servers if s.slug.lower() in allowed]
        return servers

    def get_info(self, slug: str) -> Tuple[Optional[ServerModel], Optional[InstalledServer]]:
        slug_clean = slug.strip().lower()
        server_def = self.registry.get(slug_clean)
        cfg = self.config_mgr.load()
        installed_server = cfg.servers.get(slug_clean)
        return (server_def, installed_server)
