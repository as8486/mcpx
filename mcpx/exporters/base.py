"""mcpx.exporters.base: BaseExporter interface and configuration merge engine."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, Optional

from mcpx.config import InstalledServer
from mcpx.exceptions import ExporterError
from mcpx.secrets import SecretStore, is_secret_ref


class BaseExporter(ABC):
    """Abstract base class for all agent configuration exporters."""

    @property
    @abstractmethod
    def agent_name(self) -> str:
        """Target agent identifier."""
        ...

    @abstractmethod
    def get_default_path(self, workspace: Optional[Path] = None) -> Path:
        """Resolve default configuration file path on host system."""
        ...

    @abstractmethod
    def format_server(self, server: InstalledServer) -> Dict[str, Any]:
        """Convert an InstalledServer model into agent-specific server dictionary."""
        ...

    @staticmethod
    def _maybe_resolve_secrets(server: InstalledServer, resolve_secrets: bool) -> InstalledServer:
        if not resolve_secrets:
            return server
        has_refs = any(is_secret_ref(v) for v in server.env.values()) or any(
            is_secret_ref(v) for v in getattr(server, "headers", {}).values()
        )
        if not has_refs:
            return server
        store = SecretStore()
        return server.model_copy(
            update={
                "env": store.resolve_mapping(server.env),
                "headers": store.resolve_mapping(getattr(server, "headers", {})),
            }
        )

    def format_config(
        self,
        servers: Dict[str, InstalledServer],
        resolve_secrets: bool = True,
    ) -> Dict[str, Any]:
        """Generate complete configuration dictionary from installed servers."""
        formatted: Dict[str, Any] = {}
        for slug, server in servers.items():
            if not getattr(server, "enabled", True):
                continue
            resolved = self._maybe_resolve_secrets(server, resolve_secrets)
            formatted[slug] = self.format_server(resolved)
        return {"mcpServers": formatted}

    def merge_config(
        self,
        existing_data: Dict[str, Any],
        servers: Dict[str, InstalledServer],
        resolve_secrets: bool = True,
    ) -> Dict[str, Any]:
        """Merge mcpx servers into existing agent configuration preserving custom settings."""
        from mcpx.registry import Registry
        try:
            registry = Registry()
            known_registry_slugs = {s.slug.lower() for s in registry.load()}
        except Exception:
            known_registry_slugs = set()

        merged = dict(existing_data)
        existing_servers = dict(merged.get("mcpServers", {}))

        cleaned_servers: Dict[str, Any] = {}
        for k, v in existing_servers.items():
            k_lower = k.lower()
            if k_lower in known_registry_slugs and k_lower not in servers:
                continue
            if k_lower in servers and not getattr(servers[k_lower], "enabled", True):
                continue
            cleaned_servers[k] = v

        for slug, server in servers.items():
            if not getattr(server, "enabled", True):
                continue
            resolved = self._maybe_resolve_secrets(server, resolve_secrets)
            cleaned_servers[slug] = self.format_server(resolved)

        merged["mcpServers"] = cleaned_servers
        return merged

    def export(
        self,
        servers: Dict[str, InstalledServer],
        target_file: Optional[Path] = None,
        workspace: Optional[Path] = None,
        resolve_secrets: bool = True,
    ) -> str:
        """Export configuration. If target_file is provided, write to disk with backups.
        
        Returns JSON string representation.
        """
        config_data = self.format_config(servers, resolve_secrets=resolve_secrets)

        if target_file is not None:
            target_path = Path(target_file).resolve()
            target_path.parent.mkdir(parents=True, exist_ok=True)

            if target_path.is_file():
                try:
                    raw = target_path.read_text(encoding="utf-8")
                    if raw.strip():
                        existing = json.loads(raw)
                        if isinstance(existing, dict):
                            config_data = self.merge_config(existing, servers, resolve_secrets=resolve_secrets)
                except Exception as e:
                    raise ExporterError(
                        f"Target configuration file '{target_path}' is corrupted: {e}",
                        agent=self.agent_name,
                        target_path=target_path,
                    )

                # Create backup
                try:
                    bak_path = target_path.with_suffix(".json.bak")
                    shutil.copy2(target_path, bak_path)
                except Exception:
                    pass

            # Atomic file write
            content = json.dumps(config_data, indent=2) + "\n"
            temp_fd, temp_path_str = tempfile.mkstemp(
                dir=target_path.parent, prefix="export_", suffix=".tmp"
            )
            try:
                with open(temp_fd, "w", encoding="utf-8") as f:
                    f.write(content)
                os.replace(temp_path_str, target_path)
            except Exception:
                if os.path.exists(temp_path_str):
                    try:
                        os.unlink(temp_path_str)
                    except Exception:
                        pass
                raise

        return json.dumps(config_data, indent=2)
