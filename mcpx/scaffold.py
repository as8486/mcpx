"""mcpx.scaffold: Bootstrap ready-to-run Python (FastMCP) and TypeScript MCP servers."""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from mcpx.config import ConfigManager, InstalledServer
from mcpx.exceptions import McpxError


def normalize_server_slug(name: str) -> str:
    """Validate and normalize scaffold project name into a clean lowercase slug."""
    raw = (name or "").strip()
    if not raw or "/" in raw or "\\" in raw or raw in (".", ".."):
        raise McpxError(
            f"Invalid server name '{name}'. Use a simple name like 'my-mcp-server'.",
            title="Invalid Server Name",
        )
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", raw).strip("-").lower()
    if not slug:
        raise McpxError(
            f"Invalid server name '{name}'. Must contain alphanumeric characters.",
            title="Invalid Server Name",
        )
    return slug


def normalize_language(lang: str) -> str:
    """Normalize language alias to 'python' or 'typescript'."""
    val = (lang or "python").strip().lower()
    if val in ("python", "py", "fastmcp"):
        return "python"
    if val in ("typescript", "ts", "node", "js"):
        return "typescript"
    raise McpxError(
        f"Unsupported language '{lang}'. Choose 'python' or 'typescript'.",
        suggestion="Example: mcpx create my-server --lang python",
        title="Unsupported Language",
    )


def _render_python_files(slug: str, description: str) -> Dict[str, str]:
    server_py = f'''"""{slug}: MCP server built with FastMCP."""

try:
    from mcp.server.fastmcp import FastMCP
except ImportError:
    from mcp.server.mcpserver import MCPServer as FastMCP

mcp = FastMCP("{slug}")


@mcp.tool()
def hello(name: str = "world") -> str:
    """Return a friendly greeting from {slug}."""
    return f"Hello, {{name}}! Welcome to {slug}."


@mcp.tool()
def add(a: int, b: int) -> int:
    """Add two integers together."""
    return a + b


if __name__ == "__main__":
    mcp.run(transport="stdio")
'''

    desc_toml = json.dumps(description)
    pyproject_toml = f'''[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[project]
name = "{slug}"
version = "0.1.0"
description = {desc_toml}
readme = "README.md"
requires-python = ">=3.10"
dependencies = [
    "mcp>=1.2.0",
]

[project.scripts]
{slug} = "server:mcp.run"

[tool.hatch.build.targets.wheel]
only-include = ["server.py"]
'''

    readme_md = f'''# {slug}

{description}

Built with **FastMCP** and scaffolded by `mcpx create`.

## Quick Start

```bash
# Install dependencies with uv (or pip)
uv sync

# Inspect advertised tools with mcpx
mcpx ping {slug}

# Call tools directly from your terminal
mcpx call {slug} hello name=World
mcpx call {slug} add a=2 b=3

# Export to Claude Desktop, Cursor, or other AI coding agents
mcpx export cursor -w
```
'''

    gitignore = '''__pycache__/
*.py[cod]
.venv/
dist/
build/
*.egg-info/
'''
    return {
        "server.py": server_py,
        "pyproject.toml": pyproject_toml,
        "README.md": readme_md,
        ".gitignore": gitignore,
    }


def _render_typescript_files(slug: str, description: str) -> Dict[str, str]:
    package_json = json.dumps(
        {
            "name": slug,
            "version": "0.1.0",
            "description": description,
            "type": "module",
            "main": "dist/index.js",
            "scripts": {
                "build": "tsc",
                "start": "node dist/index.js",
                "dev": "npx tsx src/index.ts",
            },
            "dependencies": {
                "@modelcontextprotocol/sdk": "^1.0.0",
                "zod": "^3.23.0",
            },
            "devDependencies": {
                "@types/node": "^22.0.0",
                "tsx": "^4.19.0",
                "typescript": "^5.6.0",
            },
        },
        indent=2,
    ) + "\n"

    tsconfig_json = json.dumps(
        {
            "compilerOptions": {
                "target": "ES2022",
                "module": "Node16",
                "moduleResolution": "Node16",
                "outDir": "./dist",
                "rootDir": "./src",
                "strict": True,
                "esModuleInterop": True,
                "skipLibCheck": True,
                "forceConsistentCasingInFileNames": True,
            },
            "include": ["src/**/*"],
        },
        indent=2,
    ) + "\n"

    index_ts = f'''import {{ McpServer }} from "@modelcontextprotocol/sdk/server/mcp.js";
import {{ StdioServerTransport }} from "@modelcontextprotocol/sdk/server/stdio.js";
import {{ z }} from "zod";

const server = new McpServer({{
  name: "{slug}",
  version: "0.1.0",
}});

server.tool(
  "hello",
  "Return a friendly greeting from {slug}.",
  {{ name: z.string().default("world") }},
  async ({{ name }}) => ({{
    content: [{{ type: "text", text: `Hello, ${{name}}! Welcome to {slug}.` }}],
  }})
);

server.tool(
  "add",
  "Add two numbers together.",
  {{ a: z.number(), b: z.number() }},
  async ({{ a, b }}) => ({{
    content: [{{ type: "text", text: String(a + b) }}],
  }})
);

async function main() {{
  const transport = new StdioServerTransport();
  await server.connect(transport);
}}

main().catch((err) => {{
  console.error("Fatal error:", err);
  process.exit(1);
}});
'''

    readme_md = f'''# {slug}

{description}

Built with **@modelcontextprotocol/sdk** (TypeScript) and scaffolded by `mcpx create`.

## Quick Start

```bash
# Install dependencies and build
npm install
npm run build

# Inspect advertised tools with mcpx
mcpx ping {slug}

# Call tools directly from your terminal
mcpx call {slug} hello name=World
mcpx call {slug} add a=2 b=3

# Export to Claude Desktop, Cursor, or other AI coding agents
mcpx export cursor -w
```
'''

    gitignore = '''node_modules/
dist/
*.log
'''
    return {
        "package.json": package_json,
        "tsconfig.json": tsconfig_json,
        "src/index.ts": index_ts,
        "README.md": readme_md,
        ".gitignore": gitignore,
    }


def _resolve_python_launch(project_dir: Path) -> tuple[str, List[str]]:
    resolved_dir = project_dir.resolve()
    server_py = str((resolved_dir / "server.py").resolve())
    for venv_py in (
        resolved_dir / ".venv" / "Scripts" / "python.exe",
        resolved_dir / ".venv" / "bin" / "python",
    ):
        if venv_py.is_file():
            return (str(venv_py), [server_py])
    if importlib.util.find_spec("mcp") is not None:
        return (sys.executable, [server_py])
    if shutil.which("uv"):
        return ("uv", ["run", "--project", str(resolved_dir), "python", server_py])
    return (sys.executable, [server_py])


def _resolve_typescript_launch(project_dir: Path) -> tuple[str, List[str]]:
    resolved_dir = project_dir.resolve()
    dist_js = resolved_dir / "dist" / "index.js"
    if dist_js.is_file():
        return ("node", [str(dist_js)])
    local_tsx = resolved_dir / "node_modules" / "tsx" / "dist" / "cli.mjs"
    index_ts = resolved_dir / "src" / "index.ts"
    if local_tsx.is_file():
        return ("node", [str(local_tsx), str(index_ts)])
    return ("npx", ["--prefix", str(resolved_dir), "-y", "tsx", str(index_ts)])


def scaffold_server(
    name: str,
    lang: str = "python",
    base_dir: Optional[Path] = None,
    description: Optional[str] = None,
    install: bool = True,
    force: bool = False,
    config_mgr: Optional[ConfigManager] = None,
) -> Dict[str, Any]:
    """Generate a ready-to-run MCP server project and optionally register it with mcpx."""
    slug = normalize_server_slug(name)
    language = normalize_language(lang)
    desc = (description or f"Custom {language} MCP server '{slug}'").strip()

    parent = (base_dir or Path.cwd()).resolve()
    project_dir = (parent / slug).resolve()

    if project_dir.exists() and any(project_dir.iterdir()) and not force:
        raise McpxError(
            f"Target directory '{project_dir}' already exists and is not empty.",
            suggestion="Use '--force' to overwrite existing files or choose a different name.",
            title="Directory Exists",
        )

    if language == "python":
        files = _render_python_files(slug, desc)
        cmd, args = _resolve_python_launch(project_dir)
        runtime = "uvx"
    else:
        files = _render_typescript_files(slug, desc)
        cmd, args = _resolve_typescript_launch(project_dir)
        runtime = "npx"

    mcpx_json = json.dumps(
        {
            "$schema": "https://raw.githubusercontent.com/evalstate/mcpx/main/schema.json",
            "version": "1.0",
            "servers": {
                slug: {
                    "command": cmd,
                    "runtime": runtime,
                    "args": args,
                }
            },
        },
        indent=2,
    ) + "\n"
    files["mcpx.json"] = mcpx_json

    project_dir.mkdir(parents=True, exist_ok=True)
    written_files: List[str] = []
    for rel_path, content in files.items():
        dest = project_dir / rel_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")
        written_files.append(rel_path)

    installed_server: Optional[InstalledServer] = None
    if install:
        cm = config_mgr or ConfigManager()
        installed_server = InstalledServer(
            name=slug,
            slug=slug,
            runtime=runtime,
            transport="stdio",
            command=cmd,
            args=args,
            env={},
            installed_at=datetime.now(timezone.utc).isoformat(),
            enabled=True,
        )
        cm.add_server(installed_server)

    return {
        "slug": slug,
        "language": language,
        "project_dir": str(project_dir),
        "files": sorted(written_files),
        "installed": install,
        "command": cmd,
        "args": args,
    }
