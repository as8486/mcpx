"""mcpx.exporters.claude_code: Claude Code configuration exporter."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from mcpx.config import InstalledServer
from mcpx.exporters.base import BaseExporter
from mcpx.paths import get_claude_code_config_path


class ClaudeCodeExporter(BaseExporter):
    @property
    def agent_name(self) -> str:
        return "claude-code"

    def get_default_path(self, workspace: Optional[Path] = None) -> Path:
        return get_claude_code_config_path(workspace=workspace)

    def format_server(self, server: InstalledServer) -> Dict[str, Any]:
        if server.is_remote:
            spec: Dict[str, Any] = {
                "type": "sse" if server.transport == "sse" else "http",
                "url": server.url,
            }
            if server.headers:
                spec["headers"] = dict(server.headers)
            return spec
        spec = {
            "command": server.command,
            "args": list(server.args),
        }
        if server.env:
            spec["env"] = dict(server.env)
        return spec
