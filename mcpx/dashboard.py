"""mcpx.dashboard: Interactive Rich TUI and server management dashboard."""

from __future__ import annotations

import sys
from typing import Any, Dict, List, Optional
import typer
from rich import box
from rich.align import Align
from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from mcpx.config import ConfigManager, InstalledServer
from mcpx.inspector import format_tools_table, inspect_server
from mcpx.manager import ServerManager
from mcpx.registry import Registry
from mcpx.ui import console


def build_dashboard_table(
    servers: Dict[str, InstalledServer],
) -> Table:
    """Construct Rich table of installed MCP servers."""
    table = Table(
        box=box.ROUNDED,
        border_style="cyan",
        header_style="bold cyan",
        expand=True,
    )
    table.add_column("#", style="dim", width=4, justify="right")
    table.add_column("Status", justify="center", width=12)
    table.add_column("Server", style="bold white", width=18)
    table.add_column("Runtime", style="magenta", width=10)
    table.add_column("Command & Args", style="cyan")
    table.add_column("Env Keys", style="dim green", width=16)

    if not servers:
        table.add_row("-", "[dim]none[/dim]", "No servers installed", "-", "Run 'mcpx search' or 'mcpx init'", "-")
        return table

    for idx, (slug, s) in enumerate(servers.items(), start=1):
        status_badge = "[bold green][+] active[/bold green]" if s.enabled else "[bold yellow][o] stashed[/bold yellow]"
        if getattr(s, "url", None):
            cmd_preview = f"[{s.transport}] {s.url}".strip()
        else:
            cmd_preview = f"{s.command} {' '.join(s.args)}".strip()
        if len(cmd_preview) > 45:
            cmd_preview = cmd_preview[:42] + "..."
        env_keys = ", ".join(s.env.keys()) if s.env else "[dim]none[/dim]"
        if len(env_keys) > 16:
            env_keys = env_keys[:13] + "..."

        table.add_row(
            str(idx),
            status_badge,
            slug,
            s.runtime,
            cmd_preview,
            env_keys,
        )

    return table


def build_dashboard_panel(
    servers: Dict[str, InstalledServer],
    active_profile: Optional[str] = None,
) -> Panel:
    """Build full dashboard display panel with status cards and server table."""
    total = len(servers)
    active = sum(1 for s in servers.values() if s.enabled)
    stashed = total - active
    profile_str = active_profile or "all servers (default)"

    header_text = Text()
    header_text.append("MCPX SERVER DASHBOARD\n", style="bold cyan")
    header_text.append(f"Active Profile: ", style="dim")
    header_text.append(f"{profile_str}   ", style="bold green" if active_profile else "dim white")
    header_text.append(f"Total: ", style="dim")
    header_text.append(f"{total}   ", style="bold white")
    header_text.append(f"Active: ", style="dim")
    header_text.append(f"{active}   ", style="bold green")
    header_text.append(f"Stashed: ", style="dim")
    header_text.append(f"{stashed}", style="bold yellow")

    table = build_dashboard_table(servers)

    footer = Text(
        "\nControls: [1-N] Toggle Active/Stash  |  [p] Ping Tools  |  [e] Export Agent  |  [r] Refresh  |  [q] Quit",
        style="dim cyan",
    )

    group = Group(
        Align.center(header_text),
        Text(""),
        table,
        footer,
    )

    return Panel(
        group,
        border_style="bright_blue",
        title="[bold bright_white] mcpx v0.1.0 [/bold bright_white]",
        subtitle="[dim]Model Context Protocol Manager[/dim]",
        padding=(1, 2),
    )


def run_dashboard(
    interactive: bool = True,
    once: bool = False,
    config_mgr: Optional[ConfigManager] = None,
    registry: Optional[Registry] = None,
) -> None:
    """Run interactive or single-render dashboard loop."""
    cm = config_mgr or ConfigManager()
    reg = registry or Registry()
    mgr = ServerManager(config_mgr=cm, registry=reg)

    if once or not interactive:
        cfg = cm.load()
        panel = build_dashboard_panel(cfg.servers, active_profile=cfg.active_profile)
        console.print(panel)
        return

    while True:
        cfg = cm.load()
        server_items = list(cfg.servers.items())
        panel = build_dashboard_panel(cfg.servers, active_profile=cfg.active_profile)
        console.clear()
        console.print(panel)

        try:
            choice = typer.prompt("\nEnter action", default="r").strip().lower()
        except (KeyboardInterrupt, EOFError):
            break

        if choice in ("q", "quit", "exit"):
            break

        if choice == "r":
            continue

        # Toggle by server number
        if choice.isdigit():
            idx = int(choice)
            if 1 <= idx <= len(server_items):
                target_slug, s_obj = server_items[idx - 1]
                if s_obj.enabled:
                    mgr.stash(target_slug)
                else:
                    mgr.pop(target_slug)
            continue

        # Ping / inspect tools
        if choice == "p" or choice.startswith("p "):
            parts = choice.split(None, 1)
            target = parts[1] if len(parts) > 1 else ""
            if not target and server_items:
                target_num = typer.prompt("Enter server # or slug to inspect", default=server_items[0][0])
                if target_num.isdigit() and 1 <= int(target_num) <= len(server_items):
                    target = server_items[int(target_num) - 1][0]
                else:
                    target = target_num.strip().lower()

            if target:
                try:
                    console.print(f"\n[cyan]Connecting to '{target}' and querying tools...[/cyan]")
                    res = inspect_server(target, timeout=5.0, config_mgr=cm, registry=reg)
                    tools_table = format_tools_table(target, res.get("tools", []), res.get("server_info"))
                    console.print(tools_table)
                except Exception as exc:
                    console.print(f"[bold red]Ping failed: {exc}[/bold red]")
                typer.prompt("\nPress Enter to return to dashboard", default="")
            continue

        # Export agent
        if choice == "e" or choice.startswith("e "):
            from mcpx.exporters import get_all_exporters, get_exporter
            agent_choice = typer.prompt(
                "Export to agent (claude, cursor, cline, windsurf, gemini, copilot, antigravity, all)",
                default="all",
            ).strip().lower()

            try:
                if agent_choice == "all":
                    for exp in get_all_exporters():
                        exp.export(cfg.servers, target_file=exp.get_default_path())
                    console.print(f"[bold green]Successfully exported to all agents![/bold green]")
                else:
                    exporter = get_exporter(agent_choice)
                    dest = exporter.get_default_path()
                    exporter.export(cfg.servers, target_file=dest)
                    console.print(f"[bold green]Successfully exported to '{dest}'![/bold green]")
            except Exception as exc:
                console.print(f"[bold red]Export failed: {exc}[/bold red]")
            typer.prompt("\nPress Enter to return to dashboard", default="")
            continue
