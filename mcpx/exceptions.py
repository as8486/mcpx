"""mcpx.exceptions: Strongly typed domain exception hierarchy."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Sequence


class McpxError(Exception):
    """Base exception for all mcpx domain errors."""

    def __init__(
        self,
        message: str,
        suggestion: Optional[str] = None,
        title: str = "Error",
        exit_code: int = 1,
    ):
        super().__init__(message)
        self.message = message
        self.suggestion = suggestion
        self.title = title
        self.exit_code = exit_code

    def __str__(self) -> str:
        if self.suggestion:
            return f"{self.message}\nTip: {self.suggestion}"
        return self.message


class ServerNotFoundError(McpxError):
    """Raised when an MCP server is not found in the registry or installed list."""

    def __init__(
        self,
        server_name: str,
        suggestion: Optional[str] = None,
        available_servers: Optional[Sequence[str]] = None,
    ):
        msg = f"Server '{server_name}' was not found in the registry or installed servers."
        if not suggestion and available_servers:
            matches = [s for s in available_servers if server_name.lower() in s.lower()]
            if matches:
                suggestion = f"Did you mean: {', '.join(matches[:3])}? Run 'mcpx search {server_name}' to find matching servers."
            else:
                suggestion = f"Run 'mcpx search {server_name}' or 'mcpx search --help' to explore available servers."
        elif not suggestion:
            suggestion = "Run 'mcpx search' to browse available servers."

        super().__init__(msg, suggestion=suggestion, title="Server Not Found", exit_code=1)
        self.server_name = server_name
        self.available_servers = list(available_servers or [])


class ConfigCorruptedError(McpxError):
    """Raised when the configuration file contains invalid JSON or schema errors."""

    def __init__(
        self,
        config_path: Path,
        details: Optional[str] = None,
        suggestion: Optional[str] = None,
    ):
        msg = f"Configuration file at '{config_path}' is corrupted or contains invalid JSON."
        if details:
            msg += f" Details: {details}"

        if not suggestion:
            suggestion = (
                f"You can back up '{config_path}' and run 'mcpx list' or reinstall a server to reinitialize a clean configuration."
            )

        super().__init__(msg, suggestion=suggestion, title="Config Corrupted", exit_code=1)
        self.config_path = config_path
        self.details = details


class ExporterError(McpxError):
    """Base exception for client configuration export failures."""

    def __init__(
        self,
        message: str,
        agent: Optional[str] = None,
        target_path: Optional[Path] = None,
        suggestion: Optional[str] = None,
    ):
        super().__init__(message, suggestion=suggestion, title="Export Error", exit_code=1)
        self.agent = agent
        self.target_path = target_path


class UnsupportedAgentError(ExporterError):
    """Raised when an unsupported agent name is passed to export."""

    def __init__(
        self,
        agent: str,
        supported: Sequence[str],
        suggestion: Optional[str] = None,
    ):
        supported_str = ", ".join(f"'{a}'" for a in supported)
        msg = f"Unsupported agent '{agent}'."
        if not suggestion:
            suggestion = f"Supported agents: {supported_str}. Example: 'mcpx export claude' or 'mcpx export cursor'."

        super().__init__(msg, agent=agent, suggestion=suggestion)
        self.title = "Unsupported Agent"
        self.supported = list(supported)


class RuntimeNotAvailableError(McpxError):
    """Raised when a required execution runtime (npx, uvx, docker) is missing from PATH."""

    def __init__(
        self,
        runtime: str,
        command: str,
        suggestion: Optional[str] = None,
    ):
        msg = f"Required runtime executable '{command}' for '{runtime}' was not found in your system PATH."
        if not suggestion:
            if runtime in ("uvx", "pipx", "python"):
                suggestion = (
                    "Install uv (recommended: https://github.com/astral-sh/uv) or pipx. "
                    "For uv: 'curl -LsSf https://astral.sh/uv/install.sh | sh' or 'powershell -c \"irm https://astral.sh/uv/install.ps1 | iex\"'."
                )
            elif runtime in ("npx", "node"):
                suggestion = "Install Node.js and npm from https://nodejs.org/ to enable npx."
            elif runtime == "docker":
                suggestion = "Install and start Docker Desktop or Docker Engine from https://www.docker.com/."
            else:
                suggestion = f"Ensure '{command}' is installed and present in your system PATH."

        super().__init__(msg, suggestion=suggestion, title="Runtime Not Available", exit_code=1)
        self.runtime = runtime
        self.command = command


class ServerAlreadyInstalledError(McpxError):
    """Raised when attempting to install an MCP server that is already installed without --force."""

    def __init__(self, server_name: str, suggestion: Optional[str] = None):
        msg = f"Server '{server_name}' is already installed."
        if not suggestion:
            suggestion = f"Use 'mcpx install {server_name} --force' to overwrite or reconfigure the existing installation."
        super().__init__(msg, suggestion=suggestion, title="Server Already Installed", exit_code=1)
        self.server_name = server_name


class ServerNotInstalledError(McpxError):
    """Raised when attempting to remove or configure a server that is not installed."""

    def __init__(self, server_name: str, suggestion: Optional[str] = None):
        msg = f"Server '{server_name}' is not currently installed."
        if not suggestion:
            suggestion = f"Run 'mcpx list' to view installed servers, or 'mcpx install {server_name}' to install it."
        super().__init__(msg, suggestion=suggestion, title="Server Not Installed", exit_code=1)
        self.server_name = server_name


class RegistryLoadError(McpxError):
    """Raised when the registry file cannot be found, loaded, or parsed."""

    def __init__(
        self,
        registry_path: Path,
        details: Optional[str] = None,
        suggestion: Optional[str] = None,
    ):
        msg = f"Failed to load MCP server registry from '{registry_path}'."
        if details:
            msg += f" Details: {details}"
        if not suggestion:
            suggestion = "Verify the registry file exists and contains valid JSON."
        super().__init__(msg, suggestion=suggestion, title="Registry Load Error", exit_code=1)
        self.registry_path = registry_path
        self.details = details


class PackageNotFoundError(McpxError):
    """Raised when an MCP package is not found in the upstream package registry (npm/PyPI)."""

    def __init__(
        self,
        package_name: str,
        runtime: str,
        suggestion: Optional[str] = None,
    ):
        msg = f"Package '{package_name}' was not found on the upstream {runtime} package registry."
        if not suggestion:
            suggestion = f"Verify that '{package_name}' is published and spelled correctly on {runtime}."
        super().__init__(msg, suggestion=suggestion, title="Package Not Found", exit_code=1)
        self.package_name = package_name
        self.runtime = runtime


class ServerHandshakeError(McpxError):
    """Raised when JSON-RPC initialization handshake over stdio fails."""

    def __init__(
        self,
        server_name: str,
        details: Optional[str] = None,
        suggestion: Optional[str] = None,
    ):
        msg = f"Stdio JSON-RPC initialization handshake failed for server '{server_name}'."
        if details:
            msg += f" Details: {details}"
        if not suggestion:
            suggestion = "Verify the server executable runs cleanly and implements the MCP stdio protocol."
        super().__init__(msg, suggestion=suggestion, title="Handshake Failed", exit_code=1)
        self.server_name = server_name
        self.details = details


class RegistrySyncError(McpxError):
    """Raised when syncing registry from remote catalog fails."""

    def __init__(
        self,
        details: Optional[str] = None,
        suggestion: Optional[str] = None,
    ):
        msg = "Failed to synchronize MCP server registry from remote repository."
        if details:
            msg += f" Details: {details}"
        if not suggestion:
            suggestion = "Check your internet connection or verify the remote registry URL."
        super().__init__(msg, suggestion=suggestion, title="Registry Sync Error", exit_code=1)
        self.details = details


class ToolExecutionError(McpxError):
    """Raised when invocation of an MCP tool via JSON-RPC fails."""

    def __init__(
        self,
        server_name: str,
        tool_name: str,
        details: Optional[str] = None,
        suggestion: Optional[str] = None,
    ):
        msg = f"Failed to execute tool '{tool_name}' on server '{server_name}'."
        if details:
            msg += f" Details: {details}"
        if not suggestion:
            suggestion = f"Verify parameters with 'mcpx ping {server_name}'."
        super().__init__(msg, suggestion=suggestion, title="Tool Execution Error", exit_code=1)
        self.server_name = server_name
        self.tool_name = tool_name
        self.details = details


class BundleError(McpxError):
    """Raised when bundle export, import, or parsing fails."""

    def __init__(
        self,
        message: str,
        details: Optional[str] = None,
        suggestion: Optional[str] = None,
    ):
        msg = message
        if details:
            msg += f" Details: {details}"
        super().__init__(msg, suggestion=suggestion, title="Bundle Error", exit_code=1)
        self.details = details


