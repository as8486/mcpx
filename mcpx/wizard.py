"""mcpx.wizard: Project setup wizard and configuration presets."""

from __future__ import annotations

from typing import Any, Dict, List, Optional
import typer
from rich import box
from rich.panel import Panel
from rich.table import Table

from mcpx.config import ConfigManager
from mcpx.exceptions import McpxError
from mcpx.manager import ServerManager
from mcpx.registry import Registry
from mcpx.ui import console, render_error, render_success

PRESETS: Dict[str, Dict[str, Any]] = {
    "fullstack": {
        "title": "Full-Stack Web Development",
        "description": "Filesystem, Git, GitHub, PostgreSQL, Brave Search, and Puppeteer automation.",
        "servers": ["filesystem", "git", "github", "postgres", "brave-search", "puppeteer"],
    },
    "data-eng": {
        "title": "Data Engineering & Analytics",
        "description": "PostgreSQL, DuckDB, Redis, and local Filesystem access.",
        "servers": ["postgres", "duckdb", "redis", "filesystem"],
    },
    "devops": {
        "title": "DevOps, SRE & Observability",
        "description": "Docker container management, GitHub, GitLab, and Sentry issue tracking.",
        "servers": ["docker", "github", "gitlab", "sentry"],
    },
    "minimal": {
        "title": "Minimal Setup",
        "description": "Essential core development tools: Filesystem and local Git operations.",
        "servers": ["filesystem", "git"],
    },
}


def display_presets_table() -> None:
    """Render presets options table in terminal."""
    table = Table(
        title="Available mcpx Project Presets",
        box=box.ROUNDED,
        border_style="cyan",
        header_style="bold cyan",
        expand=True,
    )
    table.add_column("Preset", style="bold cyan", no_wrap=True)
    table.add_column("Servers", style="green")
    table.add_column("Description", style="white")

    for key, data in PRESETS.items():
        servers_str = ", ".join(data["servers"])
        table.add_row(key, servers_str, data["description"])

    console.print(table)


def run_init_wizard(
    preset: Optional[str] = None,
    agent: Optional[str] = None,
    force: bool = False,
    interactive: bool = True,
    config_mgr: Optional[ConfigManager] = None,
    registry: Optional[Registry] = None,
) -> List[str]:
    """Execute project initialization wizard to batch install preset servers."""
    cm = config_mgr or ConfigManager()
    reg = registry or Registry()
    mgr = ServerManager(config_mgr=cm, registry=reg)

    chosen_preset = preset.strip().lower() if preset else None

    if not chosen_preset:
        if interactive:
            console.print("\n[bold cyan]Welcome to mcpx Project Setup Wizard![/bold cyan]")
            console.print("Quickly configure essential MCP servers for your development environment.\n")
            display_presets_table()

            prompt_text = "Select preset ([bold green]fullstack[/bold green]/[bold green]data-eng[/bold green]/[bold green]devops[/bold green]/[bold green]minimal[/bold green])"
            chosen_preset = typer.prompt(prompt_text, default="minimal").strip().lower()
        else:
            chosen_preset = "minimal"

    if chosen_preset not in PRESETS:
        avail = ", ".join(PRESETS.keys())
        raise McpxError(
            f"Unknown preset '{chosen_preset}'.",
            suggestion=f"Available presets: {avail}.",
            title="Invalid Preset",
        )

    preset_data = PRESETS[chosen_preset]
    servers_to_install = preset_data["servers"]

    installed: List[str] = []
    already_installed: List[str] = []
    failed: List[str] = []

    console.print(f"\n[bold]Initializing preset '[cyan]{chosen_preset}[/cyan]' ({len(servers_to_install)} servers)...[/bold]\n")

    for slug in servers_to_install:
        try:
            if cm.has_server(slug) and not force:
                already_installed.append(slug)
                console.print(f"  [dim]- {slug}: already installed (skipped)[/dim]")
                continue

            mgr.install(slug=slug, force=force, preflight=False)
            installed.append(slug)
            console.print(f"  [bold green][+][/bold green] {slug}: installed successfully")
        except Exception as exc:
            failed.append(slug)
            console.print(f"  [bold red][!][/bold red] {slug}: failed ({exc})")

    # Handle agent export
    chosen_agent = agent.strip().lower() if agent else None
    if not chosen_agent and interactive:
        export_ans = typer.confirm("\nExport installed servers to an AI agent configuration?", default=True)
        if export_ans:
            chosen_agent = typer.prompt("Agent identifier (claude, cursor, cline, windsurf, gemini, copilot, antigravity, all)", default="claude")

    if chosen_agent:
        from mcpx.exporters import get_all_exporters, get_exporter
        cfg = cm.load()
        if chosen_agent == "all":
            for exp in get_all_exporters():
                exp.export(cfg.servers, target_file=exp.get_default_path())
            console.print("  [bold green][+][/bold green] Exported configuration to all supported agents.")
        else:
            try:
                exp = get_exporter(chosen_agent)
            except Exception:
                if not interactive:
                    raise
                console.print(f"  [bold red][!][/bold red] Unsupported agent '{chosen_agent}'.")
                exp = None

            if exp:
                try:
                    exp.export(cfg.servers, target_file=exp.get_default_path())
                    console.print(f"  [bold green][+][/bold green] Exported configuration to {chosen_agent}.")
                except Exception as e:
                    console.print(f"  [bold yellow][!][/bold yellow] Agent export warning: {e}")

    summary_msg = f"Project setup complete for preset '{chosen_preset}': {len(installed)} installed"
    if already_installed:
        summary_msg += f", {len(already_installed)} already present"
    if failed:
        summary_msg += f", {len(failed)} failed"
    render_success(summary_msg, title="Setup Complete")

    return installed
