"""mcpx.runner: Direct server execution and interactive process runner."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
from typing import Dict, List, Optional

from mcpx.config import ConfigManager, InstalledServer
from mcpx.exceptions import McpxError, RuntimeNotAvailableError, ServerNotFoundError
from mcpx.paths import resolve_runtime_executable
from mcpx.registry import Registry, ServerModel
from mcpx.ui import get_did_you_mean


def resolve_run_target(
    server_name: str,
    custom_args: Optional[List[str]] = None,
    config_mgr: Optional[ConfigManager] = None,
    registry: Optional[Registry] = None,
) -> tuple[str, str, List[str], Dict[str, str]]:
    """Resolve command, runtime, args, and default env for a target server slug.

    Checks installed configuration first, then falls back to registry definition.
    """
    if not server_name or not server_name.strip():
        raise McpxError("Server name cannot be empty.", title="Invalid Argument")

    slug_clean = server_name.strip().lower()
    cm = config_mgr or ConfigManager()
    reg = registry or Registry()

    installed = cm.get_server(slug_clean)
    if installed:
        if installed.is_remote:
            raise McpxError(
                f"Server '{server_name}' is a remote {installed.transport.upper()} server ({installed.url}).",
                suggestion=f"Use 'mcpx ping {slug_clean}' or 'mcpx call {slug_clean} <tool>' to interact with remote servers.",
                title="Remote Server",
            )
        args = list(installed.args)
        if custom_args:
            args.extend(custom_args)
        return (
            installed.command,
            installed.runtime,
            args,
            dict(installed.env),
        )

    server_def = reg.get(slug_clean)
    if server_def:
        base_args = list(server_def.args or [])
        if custom_args:
            args = base_args + list(custom_args)
        elif server_def.default_args:
            args = base_args + list(server_def.default_args)
        else:
            args = base_args
        return (
            server_def.command,
            server_def.runtime,
            args,
            dict(server_def.env or {}),
        )

    # Neither installed nor in registry: calculate suggestion
    all_known = list({s.slug for s in reg.load()} | set(cm.load().servers.keys()))
    match = get_did_you_mean(slug_clean, all_known)
    suggestion = f"Did you mean '{match}'?" if match else "Run 'mcpx search' to discover available servers."
    raise ServerNotFoundError(server_name=server_name, suggestion=suggestion)


def run_server(
    server_name: str,
    custom_args: Optional[List[str]] = None,
    custom_env: Optional[Dict[str, str]] = None,
    timeout: Optional[float] = None,
    config_mgr: Optional[ConfigManager] = None,
    registry: Optional[Registry] = None,
    stdin: Optional[int] = None,
    stdout: Optional[int] = None,
    stderr: Optional[int] = None,
) -> int:
    """Execute an MCP server directly in the foreground with stdio passthrough.

    Args:
        server_name: Slug or name of installed or registry server.
        custom_args: Additional command line arguments to append.
        custom_env: Additional environment variables to merge/override.
        timeout: Optional execution timeout in seconds.
        config_mgr: Optional ConfigManager instance.
        registry: Optional Registry instance.
        stdin, stdout, stderr: Optional file descriptors or None for terminal inheritance.

    Returns:
        Process exit code.
    """
    command, runtime, final_args, base_env = resolve_run_target(
        server_name=server_name,
        custom_args=custom_args,
        config_mgr=config_mgr,
        registry=registry,
    )

    cmd_path = shutil.which(command) or resolve_runtime_executable(command) or command

    from mcpx.secrets import SecretStore
    store = SecretStore()
    resolved_base_env = store.resolve_mapping(base_env)

    final_env = os.environ.copy()
    final_env.update(resolved_base_env)
    if custom_env:
        final_env.update(store.resolve_mapping(custom_env))

    full_cmd = [cmd_path] + final_args

    try:
        proc = subprocess.Popen(
            full_cmd,
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
            env=final_env,
        )
    except FileNotFoundError as exc:
        raise RuntimeNotAvailableError(
            runtime=runtime,
            command=command,
            suggestion=f"Make sure '{command}' is installed and present in your system PATH.",
        ) from exc
    except OSError as exc:
        raise McpxError(
            f"Failed to launch server '{server_name}': {exc}",
            title="Execution Failed",
        ) from exc

    def _sig_cleanup(signum, frame):
        try:
            proc.terminate()
            proc.wait(timeout=2.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        sys.exit(128 + signum)

    prev_handlers = {}
    signals_to_catch = [signal.SIGINT, signal.SIGTERM]
    if hasattr(signal, "SIGHUP"):
        signals_to_catch.append(signal.SIGHUP)

    for sig in signals_to_catch:
        try:
            prev_handlers[sig] = signal.signal(sig, _sig_cleanup)
        except (ValueError, OSError):
            pass

    try:
        if timeout is not None and timeout > 0:
            try:
                ret = proc.wait(timeout=timeout)
                return ret
            except subprocess.TimeoutExpired:
                try:
                    proc.terminate()
                    proc.wait(timeout=2.0)
                except Exception:
                    try:
                        proc.kill()
                        proc.wait(timeout=1.0)
                    except Exception:
                        pass
                raise McpxError(
                    f"Server '{server_name}' timed out after {timeout} seconds.",
                    title="Execution Timeout",
                )
        else:
            return proc.wait()
    except KeyboardInterrupt:
        try:
            proc.terminate()
            proc.wait(timeout=2.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        return 130
    finally:
        for sig, handler in prev_handlers.items():
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass
