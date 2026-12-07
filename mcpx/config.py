"""mcpx.config: Configuration storage, models, and atomic persistence."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from mcpx.exceptions import ConfigCorruptedError, McpxError, ServerNotInstalledError
from mcpx.paths import find_project_config, get_config_file, get_project_config_path


class InstalledServer(BaseModel):
    """Specification of a locally installed MCP server."""

    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(default="", description="Server name")
    slug: str = Field(default="", description="Canonical lowercase server slug")
    runtime: str = Field(default="npx", description="Execution runtime (npx, uvx, pipx, docker, remote)")
    transport: str = Field(default="stdio", description="Transport protocol (stdio, http, streamable-http, sse)")
    command: str = Field(default="", description="Launch executable")
    args: List[str] = Field(default_factory=list, description="Launcher arguments")
    env: Dict[str, str] = Field(default_factory=dict, description="Environment variables")
    url: Optional[str] = Field(default=None, description="Remote MCP server endpoint URL")
    headers: Dict[str, str] = Field(default_factory=dict, description="HTTP headers for remote MCP servers")
    installed_at: str = Field(default="", description="ISO-8601 installation timestamp")
    enabled: bool = Field(default=True, description="Whether server is active in exported configs")

    @field_validator("args", mode="before")
    @classmethod
    def _validate_args(cls, v: Any) -> List[str]:
        if v is None:
            return []
        if isinstance(v, (list, tuple)):
            return [str(x) for x in v]
        return [str(v)]

    @field_validator("env", "headers", mode="before")
    @classmethod
    def _validate_env(cls, v: Any) -> Dict[str, str]:
        if v is None:
            return {}
        if isinstance(v, dict):
            return {str(k): str(val) for k, val in v.items()}
        return {}

    @field_validator("command", mode="before")
    @classmethod
    def _validate_command(cls, v: Any) -> str:
        if v is None:
            return ""
        return str(v)

    @field_validator("transport", mode="before")
    @classmethod
    def _validate_transport(cls, v: Any) -> str:
        if not v:
            return "stdio"
        t = str(v).strip().lower().replace("_", "-")
        return t or "stdio"

    @field_validator("url", mode="before")
    @classmethod
    def _validate_url(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        s = str(v).strip()
        return s if s else None

    @property
    def is_remote(self) -> bool:
        """Return True if this server uses a remote HTTP/SSE transport."""
        return bool(self.url) or self.transport in ("http", "streamable-http", "sse")

    @model_validator(mode="after")
    def _sync_identifiers(self) -> InstalledServer:
        if not self.slug and self.name:
            self.slug = self.name.lower().replace(" ", "-")
        elif not self.name and self.slug:
            self.name = self.slug
        if self.url and not self.command:
            if self.transport == "stdio":
                self.transport = "sse" if self.url.rstrip("/").lower().endswith("/sse") else "http"
            if self.runtime in ("", "npx"):
                self.runtime = "remote"
        return self


class McpxConfig(BaseModel):
    """Root configuration model with dual 'servers' and 'mcpServers' support."""

    model_config = ConfigDict(populate_by_name=True)

    version: str = Field(default="1.0", description="Configuration schema version")
    servers: Dict[str, InstalledServer] = Field(
        default_factory=dict,
        alias="mcpServers",
        description="Dictionary of installed servers keyed by slug",
    )
    profiles: Dict[str, List[str]] = Field(
        default_factory=dict,
        description="Dictionary of named profiles mapping profile names to lists of server slugs",
    )
    active_profile: Optional[str] = Field(
        default=None,
        description="Currently active profile name",
    )

    @model_validator(mode="before")
    @classmethod
    def _normalize_servers(cls, data: Any) -> Any:
        if isinstance(data, dict):
            if "servers" not in data and "mcpServers" in data:
                data = dict(data)
                data["servers"] = data.pop("mcpServers")
            elif "servers" in data and "mcpServers" in data:
                data = dict(data)
                merged = dict(data.pop("mcpServers") or {})
                merged.update(data.get("servers") or {})
                data["servers"] = merged
        return data

    @property
    def mcpServers(self) -> Dict[str, InstalledServer]:
        """Convenience alias for MCP client compatibility."""
        return self.servers

    def __getitem__(self, item: str) -> Any:
        if item in ("servers", "mcpServers"):
            return self.servers
        elif item == "version":
            return self.version
        elif item == "profiles":
            return self.profiles
        elif item == "active_profile":
            return self.active_profile
        raise KeyError(item)

    def __contains__(self, item: str) -> bool:
        return item in ("version", "servers", "mcpServers", "profiles", "active_profile")

    def get(self, key: str, default: Any = None) -> Any:
        if key in ("servers", "mcpServers"):
            return self.servers
        if key == "version":
            return self.version
        if key == "profiles":
            return self.profiles
        if key == "active_profile":
            return self.active_profile
        return default

    def to_dict(self) -> Dict[str, Any]:
        """Convert to canonical dictionary format for JSON serialization."""
        data: Dict[str, Any] = {
            "version": self.version,
            "servers": {k: v.model_dump() for k, v in self.servers.items()},
        }
        if self.profiles:
            data["profiles"] = self.profiles
        if self.active_profile:
            data["active_profile"] = self.active_profile
        return data


class ConfigManager:
    """Manages ~/.mcpx/config.json with atomic writes, backups, and schema resilience."""

    def __init__(self, config_file: Optional[Path] = None):
        self._config_file = config_file

    def get_config_path(self) -> Path:
        """Resolve config file path."""
        if self._config_file is not None:
            return self._config_file.resolve()
        return get_config_file()

    def load(self) -> McpxConfig:
        """Load configuration from disk, validating schema and handling corruption."""
        path = self.get_config_path()
        if not path.is_file():
            return McpxConfig(version="1.0", servers={})

        try:
            raw_text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            if isinstance(e, UnicodeDecodeError):
                raise ConfigCorruptedError(
                    config_path=path,
                    details=f"File contains invalid non-UTF-8 binary data: {e}",
                    suggestion=f"Ensure '{path}' is a valid UTF-8 JSON text file or reset/delete it.",
                )
            raise ConfigCorruptedError(
                config_path=path,
                details=f"Could not read config file: {e}",
                suggestion=f"Check read permissions for '{path}'.",
            )

        if not raw_text.strip():
            return McpxConfig(version="1.0", servers={})

        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError as e:
            raise ConfigCorruptedError(
                config_path=path,
                details=f"Malformed JSON syntax: {e}",
                suggestion=f"Fix the JSON syntax in '{path}' or remove the file to reset.",
            )

        if not isinstance(data, dict):
            raise ConfigCorruptedError(
                config_path=path,
                details="Configuration root must be a JSON object.",
                suggestion=f"Ensure '{path}' contains a JSON object (dictionary) at the root level.",
            )

        raw_servers = data.get("servers") or data.get("mcpServers") or {}
        servers_map: Dict[str, InstalledServer] = {}

        if isinstance(raw_servers, dict):
            for key, val in raw_servers.items():
                if isinstance(val, dict):
                    server_data = dict(val)
                    slug = key.lower()
                    server_data.setdefault("slug", slug)
                    server_data.setdefault("name", key)
                    cmd = server_data.get("command", "")
                    if "runtime" not in server_data or not server_data["runtime"]:
                        if server_data.get("url"):
                            server_data["runtime"] = "remote"
                        elif cmd in ("uvx", "pipx", "python", "python3"):
                            server_data["runtime"] = cmd if cmd in ("uvx", "pipx") else "uvx"
                        elif cmd in ("docker", "podman"):
                            server_data["runtime"] = "docker"
                        else:
                            server_data["runtime"] = "npx"
                    try:
                        servers_map[slug] = InstalledServer(**server_data)
                    except Exception:
                        pass
        elif isinstance(raw_servers, list):
            for item in raw_servers:
                if isinstance(item, dict) and "name" in item:
                    slug = item.get("slug", item["name"]).lower()
                    server_data = dict(item)
                    server_data.setdefault("slug", slug)
                    server_data.setdefault("name", item["name"])
                    cmd = server_data.get("command", "")
                    if "runtime" not in server_data or not server_data["runtime"]:
                        if server_data.get("url"):
                            server_data["runtime"] = "remote"
                        elif cmd in ("uvx", "pipx", "python", "python3"):
                            server_data["runtime"] = cmd if cmd in ("uvx", "pipx") else "uvx"
                        elif cmd in ("docker", "podman"):
                            server_data["runtime"] = "docker"
                        else:
                            server_data["runtime"] = "npx"
                    try:
                        servers_map[slug] = InstalledServer(**server_data)
                    except Exception:
                        pass

        version = str(data.get("version", "1.0"))
        raw_profiles = data.get("profiles", {})
        profiles: Dict[str, List[str]] = {}
        if isinstance(raw_profiles, dict):
            for k, v in raw_profiles.items():
                if isinstance(v, (list, tuple)):
                    profiles[str(k)] = [str(x).lower() for x in v]
        active_profile = data.get("active_profile")
        if active_profile is not None:
            active_profile = str(active_profile)

        return McpxConfig(
            version=version,
            servers=servers_map,
            profiles=profiles,
            active_profile=active_profile,
        )

    def save(self, config: McpxConfig) -> None:
        """Atomically persist configuration to disk with durable backup copy."""
        path = self.get_config_path()
        path.parent.mkdir(parents=True, exist_ok=True)

        content = json.dumps(config.to_dict(), indent=2) + "\n"
        temp_dir = path.parent
        temp_fd, temp_path_str = tempfile.mkstemp(dir=temp_dir, prefix="config_", suffix=".tmp")
        try:
            with open(temp_fd, "w", encoding="utf-8") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())

            # Create backup if original exists and non-empty
            if path.is_file() and path.stat().st_size > 0:
                bak_path = path.with_suffix(".json.bak")
                try:
                    shutil.copy2(path, bak_path)
                except Exception:
                    pass

            os.replace(temp_path_str, path)
        except Exception:
            if os.path.exists(temp_path_str):
                try:
                    os.unlink(temp_path_str)
                except Exception:
                    pass
            raise

    def add_server(self, server: InstalledServer) -> None:
        """Add or update an installed server."""
        cfg = self.load()
        cfg.servers[server.slug.lower()] = server
        self.save(cfg)

    def remove_server(self, slug: str) -> bool:
        """Remove an installed server by slug."""
        cfg = self.load()
        slug_clean = slug.strip().lower()
        if slug_clean in cfg.servers:
            del cfg.servers[slug_clean]
            # Also clean up slug from profiles
            for profile_slugs in cfg.profiles.values():
                while slug_clean in profile_slugs:
                    profile_slugs.remove(slug_clean)
            self.save(cfg)
            return True
        return False

    def get_server(self, slug: str) -> Optional[InstalledServer]:
        """Retrieve single installed server by slug."""
        cfg = self.load()
        return cfg.servers.get(slug.strip().lower())

    def has_server(self, slug: str) -> bool:
        """Check if server is installed."""
        return self.get_server(slug) is not None

    def stash(self, slug: str) -> bool:
        """Temporarily disable a server without removing its configuration."""
        cfg = self.load()
        slug_clean = slug.strip().lower()
        if slug_clean not in cfg.servers:
            raise ServerNotInstalledError(server_name=slug)
        cfg.servers[slug_clean].enabled = False
        self.save(cfg)
        return True

    def pop(self, slug: str) -> bool:
        """Re-enable a previously stashed server."""
        cfg = self.load()
        slug_clean = slug.strip().lower()
        if slug_clean not in cfg.servers:
            raise ServerNotInstalledError(server_name=slug)
        cfg.servers[slug_clean].enabled = True
        self.save(cfg)
        return True

    def update_server(
        self,
        slug: str,
        set_env: Optional[Dict[str, str]] = None,
        remove_env: Optional[List[str]] = None,
        add_args: Optional[List[str]] = None,
        remove_args: Optional[List[str]] = None,
        set_headers: Optional[Dict[str, str]] = None,
        remove_headers: Optional[List[str]] = None,
        url: Optional[str] = None,
        transport: Optional[str] = None,
    ) -> InstalledServer:
        """Modify configuration of an installed server in place."""
        cfg = self.load()
        slug_clean = slug.strip().lower()
        if slug_clean not in cfg.servers:
            raise ServerNotInstalledError(server_name=slug)
        server = cfg.servers[slug_clean]
        if set_env:
            server.env.update(set_env)
        if remove_env:
            for k in remove_env:
                server.env.pop(k, None)
        if add_args:
            for a in add_args:
                if a not in server.args:
                    server.args.append(a)
        if remove_args:
            rem_set = set(remove_args)
            server.args = [a for a in server.args if a not in rem_set]
        if set_headers:
            server.headers.update(set_headers)
        if remove_headers:
            for k in remove_headers:
                server.headers.pop(k, None)
        if url is not None:
            server.url = url.strip() or None
        if transport is not None:
            server.transport = transport.strip().lower().replace("_", "-")
        self.save(cfg)
        return server

    def create_profile(self, name: str) -> None:
        """Create a new named profile."""
        name_clean = name.strip()
        if not name_clean:
            raise McpxError("Profile name cannot be empty.", title="Invalid Profile")
        cfg = self.load()
        if name_clean not in cfg.profiles:
            cfg.profiles[name_clean] = []
            self.save(cfg)

    def add_to_profile(self, name: str, slugs: List[str]) -> List[str]:
        """Add server slugs to a named profile."""
        name_clean = name.strip()
        if not name_clean:
            raise McpxError("Profile name cannot be empty.", title="Invalid Profile")
        cfg = self.load()
        if name_clean not in cfg.profiles:
            cfg.profiles[name_clean] = []
        added = []
        for s in slugs:
            s_clean = s.strip().lower()
            if s_clean and s_clean not in cfg.profiles[name_clean]:
                cfg.profiles[name_clean].append(s_clean)
                added.append(s_clean)
        self.save(cfg)
        return added

    def remove_from_profile(self, name: str, slugs: List[str]) -> List[str]:
        """Remove server slugs from a named profile."""
        name_clean = name.strip()
        cfg = self.load()
        if name_clean not in cfg.profiles:
            raise McpxError(f"Profile '{name}' does not exist.", title="Profile Not Found")
        removed = []
        for s in slugs:
            s_clean = s.strip().lower()
            if s_clean in cfg.profiles[name_clean]:
                while s_clean in cfg.profiles[name_clean]:
                    cfg.profiles[name_clean].remove(s_clean)
                removed.append(s_clean)
        self.save(cfg)
        return removed

    def delete_profile(self, name: str) -> bool:
        """Delete an existing profile."""
        name_clean = name.strip()
        cfg = self.load()
        if name_clean in cfg.profiles:
            del cfg.profiles[name_clean]
            if cfg.active_profile == name_clean:
                cfg.active_profile = None
            self.save(cfg)
            return True
        return False

    def set_active_profile(self, name: Optional[str]) -> None:
        """Set the active profile or deactivate if None/empty/default."""
        cfg = self.load()
        if name is None or name.strip().lower() in ("none", "default", "all", ""):
            cfg.active_profile = None
            self.save(cfg)
            return
        name_clean = name.strip()
        if name_clean not in cfg.profiles:
            avail = ", ".join(cfg.profiles.keys()) if cfg.profiles else "none"
            raise McpxError(
                f"Profile '{name_clean}' does not exist.",
                suggestion=f"Available profiles: {avail}. Create it with 'mcpx profile create {name_clean}'.",
                title="Profile Not Found",
            )
        cfg.active_profile = name_clean
        self.save(cfg)

    def list_profiles(self) -> Dict[str, List[str]]:
        """Return all profiles and their server lists."""
        return self.load().profiles

    def get_active_profile(self) -> Optional[str]:
        """Return the currently active profile name or None."""
        return self.load().active_profile


def load_project_config(path: Optional[Path] = None) -> Dict[str, Any]:
    """Load project-level mcpx.json or .mcpx.json configuration."""
    resolved_path = path or find_project_config()
    if not resolved_path or not resolved_path.is_file():
        return {}

    try:
        content = resolved_path.read_text(encoding="utf-8")
        if not content.strip():
            return {}
        data = json.loads(content)
        if not isinstance(data, dict):
            return {}
        return data
    except Exception as exc:
        raise ConfigCorruptedError(
            config_path=resolved_path,
            details=str(exc),
            suggestion="Verify JSON syntax in project configuration file.",
        ) from exc


def save_to_project_config(server: InstalledServer, path: Optional[Path] = None) -> Path:
    """Save or update a server definition in project-level mcpx.json."""
    target_path = path or find_project_config() or get_project_config_path()

    existing_data: Dict[str, Any] = {}
    if target_path.is_file():
        try:
            existing_data = json.loads(target_path.read_text(encoding="utf-8"))
            if not isinstance(existing_data, dict):
                existing_data = {}
        except Exception:
            existing_data = {}

    if not existing_data:
        existing_data = {
            "$schema": "https://raw.githubusercontent.com/evalstate/mcpx/main/schema.json",
            "version": "1.0",
            "servers": {},
        }

    servers_dict = existing_data.setdefault("servers", existing_data.get("mcpServers", {}))
    if not isinstance(servers_dict, dict):
        servers_dict = {}
        existing_data["servers"] = servers_dict

    slug = server.slug or server.name.lower()
    if server.url:
        entry: Dict[str, Any] = {
            "url": server.url,
            "transport": server.transport,
            "runtime": server.runtime,
        }
        if server.headers:
            entry["headers"] = dict(server.headers)
        if server.env:
            entry["env"] = dict(server.env)
    else:
        entry = {
            "command": server.command,
            "runtime": server.runtime,
            "args": list(server.args),
        }
        if server.env:
            entry["env"] = dict(server.env)

    servers_dict[slug] = entry

    # Atomic write
    target_path.parent.mkdir(parents=True, exist_ok=True)
    temp_fd, temp_file = tempfile.mkstemp(dir=target_path.parent, prefix="mcpx_project_", suffix=".tmp")
    with os.fdopen(temp_fd, "w", encoding="utf-8") as f:
        json.dump(existing_data, f, indent=2)
        f.write("\n")
    shutil.move(temp_file, target_path)

    return target_path


def restore_project_config(
    path: Optional[Path] = None,
    config_mgr: Optional[ConfigManager] = None,
) -> List[InstalledServer]:
    """Restore/install all servers defined in project-level mcpx.json."""
    resolved_path = path or find_project_config()
    if not resolved_path or not resolved_path.is_file():
        raise McpxError(
            "No project mcpx.json or .mcpx.json configuration found.",
            suggestion="Create one with 'mcpx workspace init' or run 'mcpx install <server> --save'.",
            title="Project Config Not Found",
        )

    data = load_project_config(resolved_path)
    servers_dict = data.get("servers") or data.get("mcpServers") or {}
    if not isinstance(servers_dict, dict) or not servers_dict:
        return []

    cm = config_mgr or ConfigManager()
    restored: List[InstalledServer] = []

    for slug, s_data in servers_dict.items():
        if not isinstance(s_data, dict):
            continue
        slug_clean = str(slug).lower()
        cmd = s_data.get("command", "")
        url = s_data.get("url")
        transport = s_data.get("transport", "sse" if (url and str(url).rstrip("/").lower().endswith("/sse")) else ("http" if url else "stdio"))
        rt = s_data.get("runtime", "remote" if url else "npx")
        args = s_data.get("args", [])
        env = s_data.get("env", {})
        headers = s_data.get("headers", {})
        server_obj = InstalledServer(
            name=slug_clean,
            slug=slug_clean,
            command=cmd,
            runtime=rt,
            transport=transport,
            url=url,
            headers=headers,
            args=args,
            env=env,
        )
        cm.add_server(server_obj)
        restored.append(server_obj)

    return restored

