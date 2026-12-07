"""mcpx.ui: Rich console visual formatting, tables, cards, and JSON output."""

from __future__ import annotations

import difflib
import json
import sys
from typing import Any, Dict, List, Optional, Sequence, Set
from rich import box
from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

console = Console(highlight=False)
error_console = console

RUNTIME_COLORS = {
    "npx": "bold green",
    "uvx": "bold cyan",
    "pipx": "bold blue",
    "docker": "bold magenta",
    "remote": "bold yellow",
    "http": "bold yellow",
    "sse": "bold yellow",
    "streamable-http": "bold yellow",
}


def get_runtime_badge(runtime: str) -> str:
    color = RUNTIME_COLORS.get(runtime.lower(), "white")
    return f"[{color}]{runtime}[/{color}]"


def render_search_table(
    results: Sequence[Any],
    query: Optional[str] = None,
    installed_slugs: Optional[Set[str]] = None,
    limit: Optional[int] = None,
) -> None:
    """Render search results in a responsive Rich table."""
    installed_slugs = installed_slugs or set()

    if not results:
        title = "No Servers Found"
        msg = f"No MCP servers found matching '{query}'." if query else "No MCP servers available."
        suggestion = "Try searching with broader terms or run 'mcpx search' without arguments."
        content = Text()
        content.append(msg, style="bold white")
        content.append("\n\n")
        content.append("Tip: ", style="bold yellow")
        content.append(suggestion, style="yellow")
        panel = Panel(
            content,
            title=f"[bold yellow]{title}[/bold yellow]",
            border_style="yellow",
            box=box.ROUNDED,
            padding=(1, 2),
        )
        console.print(panel)
        return

    table_title = f"MCP Servers matching [bold cyan]'{query}'[/bold cyan]" if query else "Available MCP Servers"
    table = Table(
        title=table_title,
        box=box.ROUNDED,
        border_style="cyan",
        header_style="bold cyan",
        expand=True,
    )

    table.add_column("Name", style="bold cyan", no_wrap=True, ratio=2)
    table.add_column("Category", style="magenta", no_wrap=True, ratio=2)
    table.add_column("Runtime", justify="center", no_wrap=True, ratio=1, min_width=7)
    table.add_column("Tools", style="dim", ratio=3)
    table.add_column("Description", style="white", ratio=5)
    table.add_column("Status", justify="center", no_wrap=True, ratio=1, min_width=6)

    for item in results:
        if isinstance(item, (tuple, list)) and len(item) == 2:
            server, score = item[0], item[1]
        else:
            server = getattr(item, "server", item)
            score = getattr(item, "score", None)
        name = server.name
        cat = server.category
        rt = get_runtime_badge(server.runtime)

        tools = getattr(server, "tools", [])
        if not tools:
            tools_str = "[dim]none[/dim]"
        elif len(tools) <= 3:
            tools_str = ", ".join(tools)
        else:
            tools_str = f"{', '.join(tools[:3])} [dim](+{len(tools) - 3} more)[/dim]"

        desc = server.description
        status = "[bold green]installed[/bold green]" if name.lower() in installed_slugs else "[dim]-[/dim]"

        table.add_row(name, cat, rt, tools_str, desc, status)

    caption = f"[dim]Showing {len(results)} servers. Run 'mcpx info <name>' for details, or 'mcpx install <name>' to install.[/dim]"
    table.caption = caption
    console.print(table)


def render_server_info(server: Any, installed: Optional[Any] = None) -> None:
    """Render comprehensive server card panel."""
    name = server.name
    display_name = getattr(server, "display_name", "")
    author = getattr(server, "author", "Community")
    cat = server.category
    runtime = server.runtime
    rt_badge = get_runtime_badge(runtime)
    license_str = getattr(server, "license", "MIT")

    title_text = f"[bold cyan]{name}[/bold cyan]"
    if display_name and display_name.lower() != name.lower():
        title_text += f" [dim]({display_name})[/dim]"

    content: List[Any] = []

    # Metadata bar
    meta_line = f"[bold]Author:[/] {author}  |  [bold]Category:[/] [magenta]{cat}[/]  |  [bold]Runtime:[/] {rt_badge}  |  [bold]License:[/] {license_str}"
    content.append(meta_line)
    content.append("")

    # Description
    content.append("[bold]Description:[/]")
    content.append(f"  {server.description}")
    content.append("")

    # Execution Command
    args_preview = " ".join(getattr(server, "args", []))
    default_args = " ".join(getattr(server, "default_args", []))
    cmd_preview = f"{server.command} {args_preview}"
    if default_args:
        cmd_preview += f" {default_args}"
    content.append("[bold]Execution Command:[/] " + f"[green]{cmd_preview.strip()}[/green]")
    content.append("")

    # Tools catalog
    tools = getattr(server, "tools", [])
    if tools:
        content.append(f"[bold]Exposed Tools ({len(tools)}):[/]")
        tool_tags = [f"[cyan]- {t}[/cyan]" for t in tools]
        content.append("  " + "   ".join(tool_tags))
        content.append("")

    # Environment Variables
    required_env = getattr(server, "required_env", [])
    env = getattr(server, "env", {})
    env_descs = getattr(server, "env_descriptions", {})

    all_env_keys = sorted(set(list(required_env) + list(env.keys()) + list(env_descs.keys())))
    if all_env_keys:
        content.append("[bold]Environment Variables:[/]")
        for k in all_env_keys:
            desc = env_descs.get(k, "")
            if k in required_env:
                content.append(f"  [bold red]* {k}[/bold red] [red](required)[/red]" + (f": {desc}" if desc else ""))
            else:
                default_val = env.get(k, "")
                content.append(f"  [bold yellow]o {k}[/bold yellow] [dim](optional)[/dim]" + (f": {desc}" if desc else f" [dim](default: {default_val})[/dim]"))
        content.append("")

    # Tags & Links
    tags = getattr(server, "tags", [])
    if tags:
        content.append("[bold]Tags:[/] " + " ".join([f"[blue]#{t}[/blue]" for t in tags]))

    repo = getattr(server, "repository", None)
    if repo:
        content.append(f"[bold]Repository:[/] [link={repo}]{repo}[/link]")

    # Installation Status
    content.append("")
    content.append("-" * 50)
    if installed:
        content.append("[bold]Status:[/] [bold green]* Currently Installed[/bold green]")
        inst_url = getattr(installed, "url", None)
        if inst_url:
            inst_transport = getattr(installed, "transport", "http")
            content.append(f"  Endpoint: [green]{inst_url}[/green] [dim]({inst_transport})[/dim]")
            inst_headers = getattr(installed, "headers", {})
            if inst_headers:
                masked_hdrs = {k: (v if str(v).startswith("keychain://") else "********") for k, v in inst_headers.items()}
                content.append(f"  Headers: [dim]{json.dumps(masked_hdrs)}[/dim]")
        else:
            inst_cmd = f"{getattr(installed, 'command', server.command)} {' '.join(getattr(installed, 'args', []))}"
            content.append(f"  Command: [green]{inst_cmd}[/green]")
        inst_env = getattr(installed, "env", {})
        if inst_env:
            masked_env = {k: (v if str(v).startswith("keychain://") else "********") for k, v in inst_env.items()}
            content.append(f"  Active Env: [dim]{json.dumps(masked_env)}[/dim]")
        content.append(f"  Installed At: [dim]{getattr(installed, 'installed_at', 'unknown')}[/dim]")
    else:
        content.append("[bold]Status:[/] [dim]o Not Installed[/dim]")
        content.append(f"  Run [bold cyan]mcpx install {name}[/bold cyan] to install.")

    panel = Panel(
        Group(*content),
        title=f"MCP Server: {title_text}",
        border_style="cyan",
        box=box.ROUNDED,
        padding=(1, 2),
    )
    console.print(panel)


def render_search_json(results: Sequence[Any]) -> None:
    """Output machine-readable JSON search results on stdout."""
    payload = []
    for item in results:
        if isinstance(item, (tuple, list)) and len(item) == 2:
            server, score = item[0], item[1]
        else:
            server = getattr(item, "server", item)
            score = getattr(item, "score", None)
        entry: Dict[str, Any] = {
            "name": server.name,
            "display_name": getattr(server, "display_name", server.name),
            "description": server.description,
            "category": server.category,
            "runtime": server.runtime,
            "command": server.command,
            "args": getattr(server, "args", []),
            "default_args": getattr(server, "default_args", []),
            "tags": getattr(server, "tags", []),
            "tools": getattr(server, "tools", []),
            "required_env": getattr(server, "required_env", []),
        }
        if score is not None:
            entry["score"] = round(float(score), 2)
        payload.append(entry)

    sys.stdout.write(json.dumps(payload, indent=2) + "\n")


def render_info_json(server: Any, installed: Optional[Any] = None) -> None:
    """Output machine-readable JSON server details on stdout."""
    payload = {
        "name": server.name,
        "display_name": getattr(server, "display_name", server.name),
        "description": server.description,
        "author": getattr(server, "author", "Community"),
        "category": server.category,
        "tags": getattr(server, "tags", []),
        "runtime": server.runtime,
        "package": getattr(server, "package", ""),
        "command": server.command,
        "args": getattr(server, "args", []),
        "default_args": getattr(server, "default_args", []),
        "env": getattr(server, "env", {}),
        "env_descriptions": getattr(server, "env_descriptions", {}),
        "required_env": getattr(server, "required_env", []),
        "tools": getattr(server, "tools", []),
        "repository": getattr(server, "repository", None),
        "homepage": getattr(server, "homepage", None),
        "license": getattr(server, "license", "MIT"),
        "installed": installed is not None,
        "installed_config": installed.model_dump() if hasattr(installed, "model_dump") else installed,
    }
    sys.stdout.write(json.dumps(payload, indent=2) + "\n")


def render_error(
    message: str,
    title: str = "Error",
    suggestion: Optional[str] = None,
) -> None:
    """Render actionable error panel on stderr."""
    content = Text()
    content.append(message, style="bold white")
    if suggestion:
        content.append("\n\n")
        content.append("Tip: ", style="bold yellow")
        content.append(suggestion, style="yellow")

    panel = Panel(
        content,
        title=f"[bold red]x {title}[/bold red]",
        border_style="red",
        box=box.ROUNDED,
        padding=(1, 2),
    )
    error_console.print(panel)


def render_success(message: str, title: str = "Success") -> None:
    """Render success panel on stdout."""
    panel = Panel(
        Text(message, style="bold green"),
        title=f"[bold green]OK: {title}[/bold green]",
        border_style="green",
        box=box.ROUNDED,
        padding=(0, 2),
    )
    console.print(panel)


def render_dry_run_panel(message: str = "[DRY RUN] Config preview (no changes written to disk)") -> None:
    """Render prominent dry run info panel on stdout."""
    panel = Panel(
        Text(message, style="bold yellow"),
        title="[bold yellow]Dry Run[/bold yellow]",
        border_style="yellow",
        box=box.ROUNDED,
        padding=(0, 2),
    )
    console.print(panel)


def render_warning(message: str, suggestion: Optional[str] = None) -> None:
    """Render warning notice on stdout/stderr."""
    content = Text(f"[!] {message}", style="bold yellow")
    if suggestion:
        content.append(f"\n   Tip: {suggestion}", style="yellow")
    console.print(content)


def get_did_you_mean(query: str, candidates: Sequence[str], cutoff: float = 0.5) -> Optional[str]:
    """Calculate closest match for typo resolution."""
    matches = difflib.get_close_matches(query.lower(), [c.lower() for c in candidates], n=1, cutoff=cutoff)
    return matches[0] if matches else None


def render_installed_table(servers: Sequence[Any]) -> None:
    """Render list of installed servers with masked environment variables."""
    if not servers:
        console.print("[yellow]No MCP servers are currently installed.[/yellow]")
        console.print("[dim]Run 'mcpx search' to discover servers, or 'mcpx install <name>' to install.[/dim]")
        return

    table = Table(
        title="Installed MCP Servers",
        box=box.ROUNDED,
        border_style="green",
        header_style="bold green",
        expand=True,
    )
    table.add_column("Name", style="bold cyan", no_wrap=True)
    table.add_column("Runtime", justify="center", no_wrap=True)
    table.add_column("Command", style="green")
    table.add_column("Args", style="dim")
    table.add_column("Env", style="dim", overflow="fold")
    table.add_column("Status", justify="center", no_wrap=True)
    table.add_column("Installed At", style="dim", no_wrap=True)

    for s in servers:
        name = getattr(s, "name", getattr(s, "slug", "unknown"))
        runtime = getattr(s, "runtime", "npx")
        rt_badge = get_runtime_badge(runtime)
        url = getattr(s, "url", None)
        if url:
            command = url
            transport = getattr(s, "transport", "http")
            hdrs = getattr(s, "headers", {}) or {}
            args = f"transport={transport}" + (f" ({len(hdrs)} headers)" if hdrs else "")
        else:
            command = getattr(s, "command", "")
            args = " ".join(getattr(s, "args", []))
        env_dict = getattr(s, "env", {})
        if env_dict:
            masked_env = ", ".join(
                f"{k}={v if str(v).startswith('keychain://') else '****'}" for k, v in env_dict.items()
            )
        else:
            masked_env = "[dim]none[/dim]"
        enabled = getattr(s, "enabled", True)
        status = "[bold green]active[/bold green]" if enabled else "[bold yellow]stashed[/bold yellow]"
        installed_at = getattr(s, "installed_at", "")
        if "T" in installed_at:
            installed_at = installed_at.replace("T", " ")[:19]
        table.add_row(name, rt_badge, command, args, masked_env, status, installed_at)

    console.print(table)


def render_installed_json(servers: Sequence[Any]) -> None:
    """Output machine-readable JSON for installed servers."""
    payload = {}
    for s in servers:
        name = getattr(s, "slug", getattr(s, "name", ""))
        payload[name] = s.model_dump() if hasattr(s, "model_dump") else s
    sys.stdout.write(json.dumps({"servers": payload}, indent=2) + "\n")
