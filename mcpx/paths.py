"""mcpx.paths: Cross-platform directory, file, and client configuration resolution."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Optional


def get_config_dir() -> Path:
    """Return the base configuration directory for mcpx.
    
    Priority:
    1. MCPX_CONFIG_DIR environment variable (used for hermetic test isolation)
    2. ~/.mcpx in the user's home directory
    """
    if custom_dir := os.environ.get("MCPX_CONFIG_DIR"):
        return Path(custom_dir).expanduser().resolve()
    return (Path.home() / ".mcpx").resolve()


def get_config_file() -> Path:
    """Return the absolute path to the main configuration file (config.json).
    
    Priority:
    1. MCPX_CONFIG_PATH or MCPX_CONFIG_FILE environment variable
    2. <config_dir>/config.json
    """
    if custom_path := os.environ.get("MCPX_CONFIG_PATH") or os.environ.get("MCPX_CONFIG_FILE"):
        return Path(custom_path).expanduser().resolve()
    return (get_config_dir() / "config.json").resolve()


def get_bundled_registry_path() -> Path:
    """Return the path to the bundled servers.json catalog.
    
    Priority:
    1. MCPX_REGISTRY_PATH environment variable override (if set and file exists)
    2. Repository root registry: <repo_root>/registry/servers.json
    3. Package data directory: <mcpx_package_dir>/data/servers.json
    """
    if custom_registry := os.environ.get("MCPX_REGISTRY_PATH"):
        custom_path = Path(custom_registry).expanduser().resolve()
        if custom_path.is_file():
            return custom_path

    candidates = [
        # When running from source repo:
        Path(__file__).resolve().parent.parent / "registry" / "servers.json",
        # When installed as wheel package data:
        Path(__file__).resolve().parent / "data" / "servers.json",
        Path(__file__).resolve().parent / "registry" / "servers.json",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()

    return candidates[0].resolve()


def get_user_registry_path() -> Path:
    """Return the path to user-defined server overrides/additions (~/.mcpx/servers.json)."""
    return (get_config_dir() / "servers.json").resolve()


def get_user_registry_file() -> Path:
    """Compatibility alias for get_user_registry_path."""
    return get_user_registry_path()


def get_registry_file() -> Path:
    """Return the primary registry file to load.
    
    If a user-defined servers.json exists in ~/.mcpx, it takes precedence.
    Otherwise, falls back to the bundled registry.
    """
    user_file = get_user_registry_path()
    if user_file.is_file():
        return user_file
    return get_bundled_registry_path()


def get_claude_desktop_config_path() -> Path:
    """Return the absolute path to Claude Desktop configuration file.
    
    Locations by OS:
    - Windows: %APPDATA%/Claude/claude_desktop_config.json
    - macOS: ~/Library/Application Support/Claude/claude_desktop_config.json
    - Linux: $XDG_CONFIG_HOME/Claude/claude_desktop_config.json (or ~/.config/Claude/...)
    """
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return (Path(appdata) / "Claude" / "claude_desktop_config.json").resolve()
    elif sys.platform == "darwin":
        return (Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json").resolve()
    else:
        xdg_config = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        return (Path(xdg_config) / "Claude" / "claude_desktop_config.json").resolve()


def get_cursor_config_path(workspace: Optional[Path] = None) -> Path:
    """Return the absolute path to Cursor MCP configuration file.
    
    If workspace is provided: <workspace>/.cursor/mcp.json
    Otherwise global user path: ~/.cursor/mcp.json
    """
    if workspace is not None:
        return (Path(workspace).resolve() / ".cursor" / "mcp.json").resolve()
    return (Path.home() / ".cursor" / "mcp.json").resolve()


def get_vscode_cline_config_path(workspace: Optional[Path] = None) -> Path:
    """Return the absolute path to VS Code Cline / Roo Code MCP settings.
    
    If workspace is provided: <workspace>/.vscode/mcp.json
    Otherwise global storage settings:
    - Windows: %APPDATA%/Code/User/globalStorage/saoudrizwan.claude-dev/settings/cline_mcp_settings.json
    - macOS: ~/Library/Application Support/Code/User/globalStorage/saoudrizwan.claude-dev/settings/cline_mcp_settings.json
    - Linux: ~/.config/Code/User/globalStorage/saoudrizwan.claude-dev/settings/cline_mcp_settings.json
    """
    if workspace is not None:
        return (Path(workspace).resolve() / ".vscode" / "mcp.json").resolve()

    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        base = Path(appdata) / "Code"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "Code"
    else:
        xdg_config = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        base = Path(xdg_config) / "Code"

    return (base / "User" / "globalStorage" / "saoudrizwan.claude-dev" / "settings" / "cline_mcp_settings.json").resolve()


def get_windsurf_config_path() -> Path:
    """Return the absolute path to Codeium Windsurf MCP configuration."""
    return (Path.home() / ".codeium" / "windsurf" / "mcp_config.json").resolve()


def get_claude_code_config_path(workspace: Optional[Path] = None) -> Path:
    """Return the absolute path to Claude Code MCP configuration file.
    
    If workspace is provided: <workspace>/.mcp.json
    Otherwise global user path: ~/.claude.json
    """
    if workspace is not None:
        return (Path(workspace).resolve() / ".mcp.json").resolve()
    return (Path.home() / ".claude.json").resolve()


def get_gemini_config_path(workspace: Optional[Path] = None) -> Path:
    """Return the absolute path to Gemini CLI settings.json configuration file.
    
    If workspace is provided: <workspace>/.gemini/settings.json
    Otherwise global user path: ~/.gemini/settings.json
    """
    if workspace is not None:
        return (Path(workspace).resolve() / ".gemini" / "settings.json").resolve()
    return (Path.home() / ".gemini" / "settings.json").resolve()


def get_copilot_config_path(workspace: Optional[Path] = None) -> Path:
    """Return the absolute path to GitHub Copilot MCP configuration file.
    
    If workspace is provided: <workspace>/.vscode/mcp.json
    Otherwise user global path: ~/.vscode/mcp.json
    """
    if workspace is not None:
        return (Path(workspace).resolve() / ".vscode" / "mcp.json").resolve()
    return (Path.home() / ".vscode" / "mcp.json").resolve()


def get_antigravity_config_path(workspace: Optional[Path] = None) -> Path:
    """Return the absolute path to Google Antigravity developer environment configuration file.
    
    If workspace is provided: <workspace>/.antigravity/mcp.json
    Otherwise global path: ~/.gemini/antigravity/mcp_config.json
    """
    if workspace is not None:
        return (Path(workspace).resolve() / ".antigravity" / "mcp.json").resolve()
    return (Path.home() / ".gemini" / "antigravity" / "mcp_config.json").resolve()


def get_agent_config_path(agent: str, workspace: Optional[Path] = None) -> Path:
    """Resolve destination configuration file path for a given agent identifier."""
    agent_clean = agent.strip().lower().replace("_", "-")
    if agent_clean in ("claude", "claude-desktop"):
        return get_claude_desktop_config_path()
    elif agent_clean == "cursor":
        return get_cursor_config_path(workspace=workspace)
    elif agent_clean in ("cline", "roo", "roo-code", "vscode"):
        return get_vscode_cline_config_path(workspace=workspace)
    elif agent_clean == "windsurf":
        return get_windsurf_config_path()
    elif agent_clean in ("claude-code", "claudecode"):
        return get_claude_code_config_path(workspace=workspace)
    elif agent_clean in ("gemini", "gemini-cli"):
        return get_gemini_config_path(workspace=workspace)
    elif agent_clean in ("copilot", "github-copilot"):
        return get_copilot_config_path(workspace=workspace)
    elif agent_clean == "antigravity":
        return get_antigravity_config_path(workspace=workspace)
    else:
        from mcpx.exceptions import UnsupportedAgentError
        raise UnsupportedAgentError(
            agent=agent,
            supported=[
                "claude",
                "cursor",
                "cline",
                "roo",
                "windsurf",
                "claude-code",
                "gemini",
                "copilot",
                "antigravity",
                "all",
            ],
        )


def resolve_runtime_executable(name: str) -> Optional[str]:
    """Find the path of a runtime executable on system PATH."""
    return shutil.which(name)


def find_project_config(start_dir: Optional[Path] = None) -> Optional[Path]:
    """Search current working directory and ancestors for mcpx.json or .mcpx.json."""
    curr = (start_dir or Path.cwd()).resolve()
    for directory in [curr, *curr.parents]:
        for candidate in ["mcpx.json", ".mcpx.json"]:
            p = directory / candidate
            if p.is_file():
                return p
    return None


def get_project_config_path(target_dir: Optional[Path] = None) -> Path:
    """Return project config path in target_dir, preferring existing file or defaulting to mcpx.json."""
    curr = (target_dir or Path.cwd()).resolve()
    for candidate in ["mcpx.json", ".mcpx.json"]:
        p = curr / candidate
        if p.is_file():
            return p
    return curr / "mcpx.json"


