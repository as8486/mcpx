"""mcpx.importer: Reverse import MCP server definitions from agent IDE configs."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from mcpx.config import ConfigManager, InstalledServer
from mcpx.exceptions import McpxError
from mcpx.paths import get_agent_config_path
from mcpx.registry import Registry

SUPPORTED_IMPORT_AGENTS = [
    "claude",
    "cursor",
    "cline",
    "roo",
    "windsurf",
    "claude-code",
    "gemini",
    "copilot",
    "antigravity",
]


@dataclass
class ImportResult:
    """Outcome of importing from a configuration file or agent."""

    source: str
    file_path: Path
    imported: List[str] = field(default_factory=list)
    updated: List[str] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)

    @property
    def total_count(self) -> int:
        return len(self.imported) + len(self.updated)


def _detect_runtime(command: str) -> str:
    cmd_lower = command.lower()
    if cmd_lower in ("uvx", "pipx") or "python" in cmd_lower:
        return "uvx"
    elif cmd_lower in ("docker", "podman"):
        return "docker"
    return "npx"


def _match_registry_slug(name: str, args: List[str], registry: Registry) -> Optional[str]:
    """Attempt to correlate an imported server with a known registry entry."""
    name_clean = name.strip().lower()
    all_defs = registry.load()

    # 1. Exact match on slug, name, or display_name
    for s in all_defs:
        if s.slug.lower() == name_clean:
            return s.slug
        if s.name and s.name.lower() == name_clean:
            return s.slug
        if getattr(s, "display_name", "") and s.display_name.lower() == name_clean:
            return s.slug

    # 2. Match package in args
    for s in all_defs:
        pkg = (s.package or "").strip().lower()
        if pkg:
            for a in args:
                if pkg in a.lower():
                    return s.slug

    return None


def import_from_file(
    file_path: Path,
    config_mgr: Optional[ConfigManager] = None,
    registry: Optional[Registry] = None,
    source_label: str = "file",
) -> ImportResult:
    """Import MCP server configurations from a specific JSON file."""
    path = Path(file_path).resolve()
    cm = config_mgr or ConfigManager()
    reg = registry or Registry()

    if not path.is_file():
        raise McpxError(f"Configuration file not found: '{path}'", title="File Not Found")

    try:
        raw_text = path.read_text(encoding="utf-8")
        if not raw_text.strip():
            return ImportResult(source=source_label, file_path=path)
        data = json.loads(raw_text)
    except Exception as exc:
        raise McpxError(
            f"Failed to read or parse configuration file '{path}': {exc}",
            title="Import Error",
        ) from exc

    if not isinstance(data, dict):
        raise McpxError(f"Invalid configuration format in '{path}': expected JSON object.", title="Import Error")

    raw_servers = data.get("mcpServers") or data.get("servers") or {}
    if not isinstance(raw_servers, dict):
        return ImportResult(source=source_label, file_path=path)

    result = ImportResult(source=source_label, file_path=path)
    current_cfg = cm.load()

    for raw_name, spec in raw_servers.items():
        if not isinstance(spec, dict):
            continue

        raw_url = spec.get("url") or spec.get("serverUrl")
        raw_env = {str(k): str(v) for k, v in spec.get("env", {}).items()} if isinstance(spec.get("env"), dict) else {}
        now_ts = datetime.now(timezone.utc).isoformat()

        if raw_url:
            url_str = str(raw_url).strip()
            raw_transport = str(
                spec.get("type")
                or spec.get("transport")
                or ("sse" if url_str.rstrip("/").lower().endswith("/sse") else "http")
            ).strip().lower()
            raw_headers = {str(k): str(v) for k, v in spec.get("headers", {}).items()} if isinstance(spec.get("headers"), dict) else {}
            slug = raw_name.strip().lower().replace(" ", "-")
            is_update = slug in current_cfg.servers
            installed = InstalledServer(
                name=raw_name.strip(),
                slug=slug,
                runtime="remote",
                transport=raw_transport,
                command="",
                args=[],
                env=raw_env,
                url=url_str,
                headers=raw_headers,
                installed_at=now_ts,
                enabled=True,
            )
            cm.add_server(installed)
            if is_update:
                result.updated.append(slug)
            else:
                result.imported.append(slug)
            continue

        raw_cmd = str(spec.get("command", ""))
        raw_args = [str(a) for a in spec.get("args", [])]

        matched_slug = _match_registry_slug(raw_name, raw_args, reg)
        slug = matched_slug if matched_slug else raw_name.strip().lower().replace(" ", "-")

        # Resolve display name and runtime
        reg_entry = reg.get(slug) if matched_slug else None
        display_name = reg_entry.name if reg_entry else raw_name.strip()
        runtime = reg_entry.runtime if reg_entry else _detect_runtime(raw_cmd)
        command = raw_cmd or (reg_entry.command if reg_entry else "")

        is_update = slug in current_cfg.servers

        installed = InstalledServer(
            name=display_name,
            slug=slug,
            runtime=runtime,
            command=command,
            args=raw_args,
            env=raw_env,
            installed_at=now_ts,
            enabled=True,
        )

        cm.add_server(installed)
        if is_update:
            result.updated.append(slug)
        else:
            result.imported.append(slug)

    return result


def import_from_agent(
    agent: str,
    workspace: Optional[Path] = None,
    config_mgr: Optional[ConfigManager] = None,
    registry: Optional[Registry] = None,
) -> List[ImportResult]:
    """Import MCP server configurations from one or all supported agents."""
    agent_clean = agent.strip().lower().replace("_", "-")
    results: List[ImportResult] = []

    if agent_clean == "all":
        for a in SUPPORTED_IMPORT_AGENTS:
            try:
                cfg_path = get_agent_config_path(a, workspace=workspace)
                if cfg_path.is_file():
                    res = import_from_file(
                        cfg_path,
                        config_mgr=config_mgr,
                        registry=registry,
                        source_label=a,
                    )
                    results.append(res)
            except Exception:
                continue
        return results

    cfg_path = get_agent_config_path(agent_clean, workspace=workspace)
    if not cfg_path.is_file():
        raise McpxError(
            f"No configuration file found for agent '{agent_clean}' at '{cfg_path}'.",
            suggestion=f"Make sure {agent_clean} is installed or specify a custom file with '--file'.",
            title="Agent Config Not Found",
        )

    res = import_from_file(
        cfg_path,
        config_mgr=config_mgr,
        registry=registry,
        source_label=agent_clean,
    )
    return [res]
