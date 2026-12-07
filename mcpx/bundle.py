"""mcpx.bundle: Portable MCP server stack sharing, export, and import."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from mcpx.config import ConfigManager, InstalledServer
from mcpx.exceptions import BundleError, McpxError
from mcpx.paths import get_config_dir

BUILTIN_BUNDLES: Dict[str, Dict[str, Any]] = {
    "fullstack": {
        "name": "fullstack",
        "description": "Full-Stack Web Development Stack (filesystem, git, github, postgres, brave-search, puppeteer)",
        "servers": {
            "filesystem": {
                "command": "npx",
                "runtime": "npx",
                "args": ["-y", "@modelcontextprotocol/server-filesystem", "."],
                "env": {},
            },
            "git": {
                "command": "uvx",
                "runtime": "uvx",
                "args": ["mcp-server-git"],
                "env": {},
            },
            "github": {
                "command": "npx",
                "runtime": "npx",
                "args": ["-y", "@modelcontextprotocol/server-github"],
                "env": {},
                "required_env": ["GITHUB_PERSONAL_ACCESS_TOKEN"],
            },
            "postgres": {
                "command": "npx",
                "runtime": "npx",
                "args": ["-y", "@modelcontextprotocol/server-postgres", "postgresql://localhost/mydb"],
                "env": {},
                "required_env": ["POSTGRES_URL"],
            },
            "brave-search": {
                "command": "npx",
                "runtime": "npx",
                "args": ["-y", "@modelcontextprotocol/server-brave-search"],
                "env": {},
                "required_env": ["BRAVE_API_KEY"],
            },
            "puppeteer": {
                "command": "npx",
                "runtime": "npx",
                "args": ["-y", "@modelcontextprotocol/server-puppeteer"],
                "env": {},
            },
        },
    },
    "data-eng": {
        "name": "data-eng",
        "description": "Data Engineering & Analytics Stack (postgres, duckdb, redis, filesystem)",
        "servers": {
            "postgres": {
                "command": "npx",
                "runtime": "npx",
                "args": ["-y", "@modelcontextprotocol/server-postgres", "postgresql://localhost/mydb"],
                "env": {},
                "required_env": ["POSTGRES_URL"],
            },
            "duckdb": {
                "command": "uvx",
                "runtime": "uvx",
                "args": ["mcp-server-duckdb"],
                "env": {},
            },
            "redis": {
                "command": "uvx",
                "runtime": "uvx",
                "args": ["mcp-server-redis"],
                "env": {},
                "required_env": ["REDIS_URL"],
            },
            "filesystem": {
                "command": "npx",
                "runtime": "npx",
                "args": ["-y", "@modelcontextprotocol/server-filesystem", "."],
                "env": {},
            },
        },
    },
    "devops": {
        "name": "devops",
        "description": "DevOps, SRE & Observability Stack (docker, github, gitlab, sentry)",
        "servers": {
            "docker": {
                "command": "docker",
                "runtime": "docker",
                "args": ["run", "-i", "--rm", "mcp/docker"],
                "env": {},
            },
            "github": {
                "command": "npx",
                "runtime": "npx",
                "args": ["-y", "@modelcontextprotocol/server-github"],
                "env": {},
                "required_env": ["GITHUB_PERSONAL_ACCESS_TOKEN"],
            },
            "gitlab": {
                "command": "npx",
                "runtime": "npx",
                "args": ["-y", "@modelcontextprotocol/server-gitlab"],
                "env": {},
                "required_env": ["GITLAB_PERSONAL_ACCESS_TOKEN"],
            },
            "sentry": {
                "command": "uvx",
                "runtime": "uvx",
                "args": ["mcp-server-sentry"],
                "env": {},
                "required_env": ["SENTRY_AUTH_TOKEN"],
            },
        },
    },
    "minimal": {
        "name": "minimal",
        "description": "Essential core development tools (filesystem, git)",
        "servers": {
            "filesystem": {
                "command": "npx",
                "runtime": "npx",
                "args": ["-y", "@modelcontextprotocol/server-filesystem", "."],
                "env": {},
            },
            "git": {
                "command": "uvx",
                "runtime": "uvx",
                "args": ["mcp-server-git"],
                "env": {},
            },
        },
    },
}


def get_bundles_dir() -> Path:
    """Return directory where local custom bundles are stored (~/.mcpx/bundles)."""
    p = (get_config_dir() / "bundles").resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def list_bundles() -> List[Dict[str, Any]]:
    """Return all available bundles, both built-in presets and saved local files."""
    results: List[Dict[str, Any]] = []

    # Built-in presets
    for slug, b in BUILTIN_BUNDLES.items():
        results.append({
            "name": slug,
            "type": "builtin",
            "description": b.get("description", ""),
            "server_count": len(b.get("servers", {})),
            "servers": list(b.get("servers", {}).keys()),
            "path": None,
        })

    # Local saved bundles
    bundle_dir = get_bundles_dir()
    if bundle_dir.is_dir():
        for file in sorted(bundle_dir.glob("*.json")):
            try:
                data = json.loads(file.read_text(encoding="utf-8"))
                name = data.get("name", file.stem)
                desc = data.get("description", "Custom user bundle")
                srvs = list(data.get("servers", {}).keys())
                results.append({
                    "name": name,
                    "type": "local",
                    "description": desc,
                    "server_count": len(srvs),
                    "servers": srvs,
                    "path": str(file),
                })
            except Exception:
                pass

    return results


def export_bundle(
    target: str,
    name: Optional[str] = None,
    description: Optional[str] = None,
    servers: Optional[List[str]] = None,
    config_mgr: Optional[ConfigManager] = None,
) -> Path:
    """Export installed servers to a shareable bundle JSON file."""
    cm = config_mgr or ConfigManager()
    cfg = cm.load()

    installed = cfg.servers
    if servers:
        selected_slugs = {s.strip().lower() for s in servers}
        installed = {k: v for k, v in installed.items() if k.lower() in selected_slugs}

    if not installed:
        raise BundleError("No installed servers found to export into bundle.")

    bundle_name = name or Path(target).stem or "custom-bundle"
    bundle_desc = description or f"mcpx bundle exported at {datetime.now(timezone.utc).isoformat()}"

    bundle_servers: Dict[str, Any] = {}
    for slug, s in installed.items():
        if getattr(s, "url", None):
            server_entry: Dict[str, Any] = {
                "url": s.url,
                "transport": getattr(s, "transport", "http"),
                "runtime": s.runtime,
                "headers": dict(getattr(s, "headers", {}) or {}),
                "env": dict(s.env),
            }
        else:
            server_entry = {
                "command": s.command,
                "runtime": s.runtime,
                "args": list(s.args),
                "env": dict(s.env),
            }
        # Mark required env vars if env contains placeholder or empty keys
        req_env = [k for k, v in s.env.items() if not v or "<" in v or "YOUR_" in v.upper()]
        if req_env:
            server_entry["required_env"] = req_env
        bundle_servers[slug] = server_entry

    bundle_data: Dict[str, Any] = {
        "version": "1.0",
        "name": bundle_name,
        "description": bundle_desc,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "servers": bundle_servers,
    }

    target_path = Path(target)
    if not (str(target).endswith(".json") or target_path.is_absolute() or "/" in target or "\\" in target):
        dest_file = get_bundles_dir() / f"{target}.json"
    else:
        dest_file = target_path.resolve()

    dest_file.parent.mkdir(parents=True, exist_ok=True)
    temp_fd, temp_file = tempfile.mkstemp(dir=dest_file.parent, prefix="bundle_", suffix=".tmp")
    with os.fdopen(temp_fd, "w", encoding="utf-8") as f:
        json.dump(bundle_data, f, indent=2)
        f.write("\n")
    shutil.move(temp_file, dest_file)

    return dest_file


def load_bundle_source(source: str) -> Dict[str, Any]:
    """Resolve and load bundle JSON from URL, local file path, or built-in preset."""
    if not source or not source.strip():
        raise BundleError("Bundle source cannot be empty.")

    src_clean = source.strip()

    # Remote URL
    if src_clean.startswith("http://") or src_clean.startswith("https://"):
        req = urllib.request.Request(src_clean, headers={"User-Agent": "mcpx/0.1.0"})
        try:
            with urllib.request.urlopen(req, timeout=10.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if not isinstance(data, dict):
                    raise BundleError("Remote bundle content must be a JSON object.")
                return data
        except Exception as exc:
            raise BundleError(f"Failed to fetch remote bundle from '{src_clean}': {exc}") from exc

    # Local file path
    local_path = Path(src_clean).resolve()
    if local_path.is_file():
        try:
            data = json.loads(local_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise BundleError("Bundle file must contain a JSON object.")
            return data
        except Exception as exc:
            raise BundleError(f"Failed to read bundle file '{local_path}': {exc}") from exc

    # Built-in preset
    if src_clean.lower() in BUILTIN_BUNDLES:
        return dict(BUILTIN_BUNDLES[src_clean.lower()])

    # Check local bundles directory
    named_bundle = get_bundles_dir() / f"{src_clean}.json"
    if named_bundle.is_file():
        try:
            return json.loads(named_bundle.read_text(encoding="utf-8"))
        except Exception as exc:
            raise BundleError(f"Failed to read stored bundle '{named_bundle}': {exc}") from exc

    available = ", ".join(list(BUILTIN_BUNDLES.keys()))
    raise BundleError(
        f"Bundle '{source}' could not be resolved as a file, URL, or built-in preset.",
        suggestion=f"Available built-in bundles: {available}. Or provide a valid path/URL.",
    )


def import_bundle(
    source: str,
    force: bool = False,
    dry_run: bool = False,
    config_mgr: Optional[ConfigManager] = None,
) -> Tuple[Dict[str, Any], List[str], List[str]]:
    """Import and install servers from a bundle source into config.

    Returns:
        (bundle_data, installed_slugs, missing_env_vars)
    """
    bundle_data = load_bundle_source(source)
    servers_dict = bundle_data.get("servers", {})
    if not isinstance(servers_dict, dict) or not servers_dict:
        raise BundleError(f"Bundle '{source}' contains no servers.")

    cm = config_mgr or ConfigManager()
    cfg = cm.load()

    installed_slugs: List[str] = []
    missing_env_vars: List[str] = []

    for slug, s_data in servers_dict.items():
        if not isinstance(s_data, dict):
            continue
        slug_clean = str(slug).lower()
        if slug_clean in cfg.servers and not force:
            continue

        cmd = s_data.get("command", "")
        url = s_data.get("url")
        transport = s_data.get("transport", "sse" if (url and str(url).rstrip("/").lower().endswith("/sse")) else ("http" if url else "stdio"))
        rt = s_data.get("runtime", "remote" if url else "npx")
        args = s_data.get("args", [])
        env = dict(s_data.get("env", {}))
        headers = dict(s_data.get("headers", {}))

        # Check required environment variables
        req_env = list(s_data.get("required_env", []))
        for rk in req_env:
            if not os.environ.get(rk) and (rk not in env or not env[rk]):
                missing_env_vars.append(f"{slug_clean}: {rk}")

        server_obj = InstalledServer(
            name=slug_clean,
            slug=slug_clean,
            runtime=rt,
            transport=transport,
            command=cmd,
            args=args,
            env=env,
            url=url,
            headers=headers,
        )

        if not dry_run:
            cm.add_server(server_obj)

        installed_slugs.append(slug_clean)

    return bundle_data, installed_slugs, missing_env_vars
