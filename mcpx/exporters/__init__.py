"""mcpx.exporters: Exporter registry and resolution."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Type

from mcpx.config import InstalledServer
from mcpx.exceptions import UnsupportedAgentError
from mcpx.exporters.antigravity import AntigravityExporter
from mcpx.exporters.base import BaseExporter
from mcpx.exporters.claude import ClaudeExporter
from mcpx.exporters.claude_code import ClaudeCodeExporter
from mcpx.exporters.cline import ClineExporter
from mcpx.exporters.copilot import CopilotExporter
from mcpx.exporters.cursor import CursorExporter
from mcpx.exporters.gemini import GeminiExporter
from mcpx.exporters.windsurf import WindsurfExporter


def get_all_exporters() -> List[BaseExporter]:
    """Return distinct instances of all registered agent exporters."""
    return [
        ClaudeExporter(),
        CursorExporter(),
        ClineExporter(),
        WindsurfExporter(),
        ClaudeCodeExporter(),
        GeminiExporter(),
        CopilotExporter(),
        AntigravityExporter(),
    ]


class AllExporter(BaseExporter):
    """Composite exporter that aggregates all registered agent configurations."""

    @property
    def agent_name(self) -> str:
        return "all"

    def get_default_path(self, workspace: Optional[Path] = None) -> Path:
        return Path.cwd()

    def format_server(self, server: InstalledServer) -> Dict[str, Any]:
        return {
            "command": server.command,
            "args": list(server.args),
            **({"env": dict(server.env)} if server.env else {}),
        }

    def format_config(self, servers: Dict[str, InstalledServer]) -> Dict[str, Any]:
        return {exp.agent_name: exp.format_config(servers) for exp in get_all_exporters()}

    def export(
        self,
        servers: Dict[str, InstalledServer],
        target_file: Optional[Path] = None,
        workspace: Optional[Path] = None,
    ) -> str:
        all_configs = self.format_config(servers)
        if target_file is not None:
            target_path = Path(target_file).resolve()
            if target_path.suffix and not target_path.is_dir():
                target_dir = target_path.parent
            else:
                target_dir = target_path
            target_dir.mkdir(parents=True, exist_ok=True)
            for exp in get_all_exporters():
                dest_file = target_dir / f"{exp.agent_name}.json"
                exp.export(servers, target_file=dest_file, workspace=workspace)
        return json.dumps(all_configs, indent=2)


_EXPORTERS: Dict[str, Type[BaseExporter]] = {
    "claude": ClaudeExporter,
    "claude-desktop": ClaudeExporter,
    "cursor": CursorExporter,
    "cline": ClineExporter,
    "roo": ClineExporter,
    "roo-code": ClineExporter,
    "vscode": ClineExporter,
    "windsurf": WindsurfExporter,
    "claude-code": ClaudeCodeExporter,
    "claudecode": ClaudeCodeExporter,
    "gemini": GeminiExporter,
    "gemini-cli": GeminiExporter,
    "copilot": CopilotExporter,
    "github-copilot": CopilotExporter,
    "antigravity": AntigravityExporter,
    "all": AllExporter,
}

SUPPORTED_AGENTS: List[str] = [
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
]


def get_exporter(agent: str) -> BaseExporter:
    """Resolve an exporter instance for the given agent identifier."""
    agent_key = agent.strip().lower().replace("_", "-")
    cls = _EXPORTERS.get(agent_key)
    if not cls:
        raise UnsupportedAgentError(agent=agent, supported=SUPPORTED_AGENTS)
    return cls()
