#!/usr/bin/env python3
"""scripts/record_demo_svg.py: Generate high-resolution SVG terminal recording for mcpx README."""

from __future__ import annotations

import json
from pathlib import Path
from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from mcpx.config import InstalledServer
from mcpx.dashboard import build_dashboard_panel
from mcpx.inspector import format_tools_table
from mcpx.registry import Registry
from mcpx.ui import render_search_table, render_dry_run_panel


def generate_demo_svg(output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    console = Console(record=True, width=115, color_system="truecolor")

    prompt_prefix = "[bold green]$[/bold green] [bold white]"

    # Monkey-patch ui consoles
    import mcpx.ui
    import mcpx.dashboard
    mcpx.ui.console = console
    mcpx.dashboard.console = console

    # Header
    console.print("")
    
    # 1. Search database
    console.print(f"{prompt_prefix}mcpx search database[/bold white]")
    reg = Registry()
    results = reg.search(query="database", limit=3)
    render_search_table(results=results, query="database", installed_slugs={"sqlite"})
    console.print("")

    # 2. Install postgres --save
    console.print(f"{prompt_prefix}mcpx install postgres --save[/bold white]")
    success_panel = Panel(
        "Server '[bold cyan]postgres[/bold cyan]' installed successfully. Saved to project [bold green]mcpx.json[/bold green].",
        title="[bold green]OK: Success[/bold green]",
        border_style="green",
        box=box.ROUNDED,
    )
    console.print(success_panel)
    console.print("")

    # 3. Ping postgres
    console.print(f"{prompt_prefix}mcpx ping postgres[/bold white]")
    postgres_def = reg.get("postgres")
    tools = [
        {
            "name": "query_database",
            "description": "Execute a read-only or mutating SQL query against Postgres database.",
            "inputSchema": {
                "type": "object",
                "properties": {"sql": {"type": "string"}},
                "required": ["sql"],
            },
        },
        {
            "name": "list_tables",
            "description": "List all accessible tables, views, and schemas in database.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "inspect_schema",
            "description": "Inspect column names, data types, indexes, and primary keys for table.",
            "inputSchema": {
                "type": "object",
                "properties": {"table_name": {"type": "string"}},
                "required": ["table_name"],
            },
        },
    ]
    tools_table = format_tools_table("postgres", tools, {"name": "@modelcontextprotocol/server-postgres", "version": "0.6.2"})
    console.print(tools_table)
    console.print("")

    # 4. Export cursor --dry-run
    console.print(f"{prompt_prefix}mcpx export cursor --dry-run[/bold white]")
    dry_panel = Panel(
        "[bold cyan][DRY RUN][/bold cyan] Config preview (no changes written to disk)",
        title="[bold cyan]Dry Run[/bold cyan]",
        border_style="cyan",
        box=box.ROUNDED,
    )
    console.print(dry_panel)
    cursor_preview = {
        "mcpServers": {
            "postgres": {
                "command": "npx",
                "args": ["-y", "@modelcontextprotocol/server-postgres", "postgresql://user:pass@localhost:5432/db"],
                "env": {},
            },
            "sqlite": {
                "command": "uvx",
                "args": ["mcp-server-sqlite", "--db-path", "app.db"],
                "env": {},
            },
        }
    }
    console.print(json.dumps(cursor_preview, indent=2))
    console.print("")

    # 5. UI Dashboard
    console.print(f"{prompt_prefix}mcpx ui --once[/bold white]")
    mock_servers = {
        "postgres": InstalledServer(
            name="postgres",
            slug="postgres",
            runtime="npx",
            command="npx",
            args=["-y", "@modelcontextprotocol/server-postgres"],
            env={"POSTGRES_URL": "postgresql://..."},
            installed_at="2026-10-30 01:00:00",
            enabled=True,
        ),
        "sqlite": InstalledServer(
            name="sqlite",
            slug="sqlite",
            runtime="uvx",
            command="uvx",
            args=["mcp-server-sqlite", "--db-path", "app.db"],
            env={},
            installed_at="2026-10-30 01:05:00",
            enabled=True,
        ),
    }
    dash_panel = build_dashboard_panel(mock_servers)
    console.print(dash_panel)
    console.print("")

    # Export SVG
    console.save_svg(
        str(output_path),
        title="mcpx - Developer-First MCP Package Manager",
        theme=None,
    )
    print(f"Generated demo SVG at: {output_path}")


if __name__ == "__main__":
    dest = Path(__file__).resolve().parent.parent / "assets" / "demo.svg"
    generate_demo_svg(dest)
