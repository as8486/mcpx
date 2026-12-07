"""mcpx.cli: Typer CLI entrypoint, command handlers, and exception boundary."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional
import typer
from rich import box
from rich.table import Table

from mcpx import __version__
from mcpx.exceptions import McpxError, ServerNotFoundError, ServerNotInstalledError
from mcpx.paths import get_config_dir, get_config_file, resolve_runtime_executable
from mcpx.registry import Registry
from mcpx.ui import (
    console,
    get_did_you_mean,
    render_dry_run_panel,
    render_error,
    render_info_json,
    render_installed_json,
    render_installed_table,
    render_search_json,
    render_search_table,
    render_server_info,
    render_success,
)

app = typer.Typer(
    name="mcpx",
    help="Fast, developer-first CLI package manager and discovery tool for Model Context Protocol (MCP) servers.",
    no_args_is_help=True,
    add_completion=True,
    rich_markup_mode="rich",
    context_settings={"help_option_names": ["-h", "--help"]},
)


def version_callback(value: bool) -> None:
    if value:
        typer.echo(f"mcpx version {__version__}")
        raise typer.Exit(code=0)


def skill_callback(value: bool) -> None:
    if value:
        from mcpx.skill import get_skill_doc
        typer.echo(get_skill_doc())
        raise typer.Exit(code=0)


@app.callback()
def main(
    version: Optional[bool] = typer.Option(
        None,
        "--version",
        "-v",
        help="Show mcpx version and exit.",
        callback=version_callback,
        is_eager=True,
    ),
    skill: Optional[bool] = typer.Option(
        None,
        "--skill",
        help="Output machine-readable skill doc for AI coding agents.",
        callback=skill_callback,
        is_eager=True,
    ),
) -> None:
    """mcpx: Fast, developer-first CLI package manager for MCP servers."""
    pass


def _load_installed_map() -> Dict[str, Any]:
    """Load installed servers map from config.json or ConfigManager."""
    try:
        from mcpx.config import ConfigManager
        cfg = ConfigManager().load()
        return getattr(cfg, "servers", {})
    except Exception:
        config_file = get_config_file()
        if config_file.is_file():
            try:
                data = json.loads(config_file.read_text(encoding="utf-8"))
                return data.get("servers", data.get("mcpServers", {}))
            except Exception:
                return {}
        return {}


@app.command(name="search")
def search_command(
    query: Optional[str] = typer.Argument(
        None,
        help="Search query to match against server name, tags, tools, description, or category.",
    ),
    category: Optional[str] = typer.Option(
        None,
        "--category",
        "-c",
        help="Filter servers by category (e.g. database, developer-tools, storage, web).",
    ),
    tag: Optional[str] = typer.Option(
        None,
        "--tag",
        "-t",
        help="Filter servers by tag keyword (e.g. official, sql, git).",
    ),
    runtime: Optional[str] = typer.Option(
        None,
        "--runtime",
        "-r",
        help="Filter servers by execution runtime (npx, uvx, pipx, docker).",
    ),
    limit: int = typer.Option(
        20,
        "--limit",
        "-n",
        help="Maximum number of search results to return.",
    ),
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Output search results as machine-readable JSON array.",
    ),
) -> None:
    """Search curated MCP servers by keyword, category, tag, or runtime."""
    try:
        registry = Registry()
        results = registry.search(
            query=query or "",
            category=category,
            tag=tag,
            runtime=runtime,
            limit=limit,
        )

        if json_output:
            render_search_json(results)
            return

        installed_map = _load_installed_map()
        installed_slugs = set(installed_map.keys())

        render_search_table(
            results=results,
            query=query,
            installed_slugs=installed_slugs,
            limit=limit,
        )
    except McpxError as e:
        render_error(message=getattr(e, "message", str(e)), title=e.title, suggestion=e.suggestion)
        raise typer.Exit(code=e.exit_code)
    except typer.Exit:
        raise
    except Exception as e:
        render_error(message=f"An unexpected error occurred: {e}", title="Internal Error")
        raise typer.Exit(code=1)


@app.command(name="info")
def info_command(
    server: str = typer.Argument(
        ...,
        help="Name or slug of the MCP server to inspect.",
    ),
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Output detailed server information as machine-readable JSON.",
    ),
) -> None:
    """Display detailed metadata, tools, and execution configuration for a server."""
    try:
        if not server or not server.strip():
            raise McpxError("Server name cannot be empty.", title="Invalid Argument")

        registry = Registry()
        server_def = registry.get(server)

        installed_map = _load_installed_map()
        installed_cfg = installed_map.get(server.lower())

        if not server_def and not installed_cfg:
            all_names = [s.slug for s in registry.load()]
            match = get_did_you_mean(server, all_names)
            suggestion = f"Did you mean '{match}'?" if match else "Run 'mcpx search' to explore available servers."

            if json_output:
                err_data = {"error": f"Server '{server}' not found", "suggestion": match}
                sys.stdout.write(json.dumps(err_data, indent=2) + "\n")
                raise typer.Exit(code=1)

            raise ServerNotFoundError(
                server_name=server,
                suggestion=suggestion,
            )

        if not server_def and installed_cfg:
            from mcpx.registry import ServerModel
            cfg_dict = installed_cfg if isinstance(installed_cfg, dict) else installed_cfg.model_dump()
            is_remote = bool(cfg_dict.get("url"))
            server_def = ServerModel(
                slug=server.lower(),
                name=server.lower(),
                description="Remote HTTP/SSE MCP server" if is_remote else "Custom or locally installed MCP server",
                runtime=cfg_dict.get("runtime", "remote" if is_remote else "npx"),
                command=cfg_dict.get("url") or cfg_dict.get("command", ""),
                args=cfg_dict.get("args", []),
                env=cfg_dict.get("env", {}),
            )

        if json_output:
            render_info_json(server_def, installed_cfg)
            return

        render_server_info(server_def, installed_cfg)

    except McpxError as e:
        render_error(message=getattr(e, "message", str(e)), title=e.title, suggestion=e.suggestion)
        raise typer.Exit(code=e.exit_code)
    except typer.Exit:
        raise
    except Exception as e:
        render_error(message=f"An unexpected error occurred: {e}", title="Internal Error")
        raise typer.Exit(code=1)


@app.command(name="install")
def install_command(
    server: Optional[str] = typer.Argument(None, help="Name or slug of the MCP server to install (or alias when using --url)."),
    env: Optional[List[str]] = typer.Option(None, "--env", "-e", help="Set environment variable (KEY=VALUE)."),
    arg: Optional[List[str]] = typer.Option(None, "--arg", "-a", help="Pass additional launcher argument."),
    force: bool = typer.Option(False, "--force", "-f", help="Overwrite if already installed."),
    preflight: bool = typer.Option(True, "--preflight/--no-preflight", help="Validate package existence on npm/PyPI."),
    handshake: bool = typer.Option(False, "--handshake", help="Perform JSON-RPC handshake before installing."),
    save: bool = typer.Option(False, "--save", "-s", help="Save server definition to project-level mcpx.json."),
    url: Optional[str] = typer.Option(None, "--url", "-u", help="Install a remote MCP server via Streamable HTTP or SSE URL."),
    transport: Optional[str] = typer.Option(None, "--transport", help="Remote transport protocol (http, streamable-http, sse)."),
    header: Optional[List[str]] = typer.Option(None, "--header", "-H", help="Custom HTTP header for remote server (KEY: VALUE or KEY=VALUE)."),
    bearer_token: Optional[str] = typer.Option(None, "--bearer-token", "--token", help="Bearer token for Authorization header."),
    keychain: bool = typer.Option(False, "--keychain", "-k", help="Store credentials in OS Keychain instead of plaintext config.json."),
    secret: Optional[List[str]] = typer.Option(None, "--secret", help="Store env variable (KEY=VALUE) in OS Keychain."),
) -> None:
    """Install an MCP server (local stdio or remote HTTP/SSE) into local configuration (~/.mcpx/config.json)."""
    try:
        if server is None and not url:
            raise McpxError(
                "Please specify a server name or '--url <endpoint>'.",
                suggestion="Example: mcpx install sqlite  OR  mcpx install my-api --url https://mcp.example.com/mcp",
                title="Missing Argument",
            )

        from mcpx.manager import ServerManager
        mgr = ServerManager()
        parsed_env: Dict[str, str] = {}
        if env:
            for item in env:
                if "=" not in item or not item.split("=", 1)[0].strip():
                    raise McpxError(f"Environment variable must be in KEY=VALUE format: '{item}'", title="Invalid Argument")
                k, v = item.split("=", 1)
                parsed_env[k.strip()] = v.strip()

        parsed_secrets: Dict[str, str] = {}
        if secret:
            for item in secret:
                if "=" not in item or not item.split("=", 1)[0].strip():
                    raise McpxError(f"Secret must be in KEY=VALUE format: '{item}'", title="Invalid Argument")
                k, v = item.split("=", 1)
                parsed_secrets[k.strip()] = v.strip()

        parsed_headers: Dict[str, str] = {}
        if header:
            for item in header:
                if ":" in item and ("=" not in item or item.index(":") < item.index("=")):
                    hk, hv = item.split(":", 1)
                elif "=" in item:
                    hk, hv = item.split("=", 1)
                else:
                    raise McpxError(f"Header must be in 'KEY: VALUE' or 'KEY=VALUE' format: '{item}'", title="Invalid Argument")
                if not hk.strip():
                    raise McpxError(f"Header name cannot be empty: '{item}'", title="Invalid Argument")
                parsed_headers[hk.strip()] = hv.strip()

        installed_srv = mgr.install(
            slug=server,
            custom_args=arg,
            custom_env=parsed_env,
            force=force,
            preflight=preflight,
            handshake=handshake,
            save_project=save,
            url=url,
            transport=transport,
            headers=parsed_headers or None,
            bearer_token=bearer_token,
            use_keychain=keychain,
            secret_env=parsed_secrets or None,
        )
        msg = f"Server '{installed_srv.slug}' installed successfully."
        if installed_srv.url:
            msg += f" ({installed_srv.transport.upper()}: {installed_srv.url})"
        if save:
            msg += " Saved to project mcpx.json."
        render_success(msg)
    except McpxError as e:
        render_error(message=getattr(e, "message", str(e)), title=e.title, suggestion=e.suggestion)
        raise typer.Exit(code=e.exit_code)
    except typer.Exit:
        raise
    except Exception as e:
        render_error(message=f"An unexpected error occurred: {e}", title="Internal Error")
        raise typer.Exit(code=1)


@app.command(name="remove")
def remove_command(
    server: str = typer.Argument(..., help="Name or slug of the MCP server to remove."),
    force: bool = typer.Option(False, "--force", "-f", help="Do not fail if server is not installed."),
) -> None:
    """Remove an installed MCP server from local configuration."""
    try:
        from mcpx.manager import ServerManager
        mgr = ServerManager()
        removed = mgr.remove(slug=server, force=force)
        if removed:
            render_success(f"Server '{server}' removed successfully.")
        else:
            typer.echo(f"Server '{server}' was not installed (nothing to do).")
    except McpxError as e:
        render_error(message=getattr(e, "message", str(e)), title=e.title, suggestion=e.suggestion)
        raise typer.Exit(code=e.exit_code)
    except typer.Exit:
        raise
    except Exception as e:
        render_error(message=f"An unexpected error occurred: {e}", title="Internal Error")
        raise typer.Exit(code=1)


@app.command(name="uninstall")
def uninstall_command(
    server: str = typer.Argument(..., help="Name or slug of the MCP server to uninstall."),
    force: bool = typer.Option(False, "--force", "-f", help="Do not fail if server is not installed."),
) -> None:
    """Alias for remove: remove an installed MCP server."""
    remove_command(server=server, force=force)


@app.command(name="list")
def list_command(
    json_output: bool = typer.Option(False, "--json", help="Output installed servers as JSON."),
    all_servers: bool = typer.Option(False, "--all", "-a", help="List all installed servers regardless of active profile."),
) -> None:
    """List all currently installed MCP servers."""
    try:
        from mcpx.manager import ServerManager
        mgr = ServerManager()
        servers = mgr.list_installed(all_servers=all_servers)
        if json_output:
            render_installed_json(servers)
        else:
            render_installed_table(servers)
    except McpxError as e:
        render_error(message=getattr(e, "message", str(e)), title=e.title, suggestion=e.suggestion)
        raise typer.Exit(code=e.exit_code)
    except typer.Exit:
        raise
    except Exception as e:
        render_error(message=f"An unexpected error occurred: {e}", title="Internal Error")
        raise typer.Exit(code=1)


@app.command(name="export")
def export_command(
    agent: str = typer.Argument(
        ...,
        help="Target agent (claude, cursor, cline, roo, windsurf, claude-code, gemini, copilot, antigravity, all).",
    ),
    write: bool = typer.Option(False, "--write", "-w", help="Directly write/merge into agent config file."),
    output: Optional[Path] = typer.Option(None, "--output", "-o", help="Custom target file path."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview config diff without writing."),
) -> None:
    """Export installed MCP servers to AI coding assistant configuration files."""
    try:
        from mcpx.config import ConfigManager
        from mcpx.exporters import get_all_exporters, get_exporter

        cfg = ConfigManager().load()
        servers = cfg.servers
        if cfg.active_profile and cfg.active_profile in cfg.profiles:
            allowed = set(cfg.profiles[cfg.active_profile])
            servers = {k: v for k, v in cfg.servers.items() if k.lower() in allowed}

        agent_clean = agent.strip().lower().replace("_", "-")

        if agent_clean == "all":
            exporters = get_all_exporters()
            all_configs = {
                exp.agent_name: exp.format_config(servers, resolve_secrets=not dry_run)
                for exp in exporters
            }
            out_json = json.dumps(all_configs, indent=2)

            if dry_run:
                render_dry_run_panel("[DRY RUN] Config preview (no changes written to disk)")
                sys.stdout.write(out_json + "\n")
                return

            if output is not None:
                output_path = Path(output).resolve()
                if output_path.suffix and not output_path.is_dir():
                    output_dir = output_path.parent
                else:
                    output_dir = output_path
                output_dir.mkdir(parents=True, exist_ok=True)
                for exp in exporters:
                    dest = output_dir / f"{exp.agent_name}.json"
                    exp.export(servers, target_file=dest)
                render_success(f"Exported {len(servers)} servers for all agents to '{output_dir}'.")
                return

            if write:
                for exp in exporters:
                    dest = exp.get_default_path()
                    exp.export(servers, target_file=dest)
                render_success(f"Exported {len(servers)} servers to all {len(exporters)} agent configurations.")
                return

            sys.stdout.write(out_json + "\n")
            return

        exporter = get_exporter(agent)
        if dry_run:
            config_data = exporter.format_config(servers, resolve_secrets=False)
            out_json = json.dumps(config_data, indent=2)
            render_dry_run_panel("[DRY RUN] Config preview (no changes written to disk)")
            sys.stdout.write(out_json + "\n")
            return

        target_path = output if output is not None else (exporter.get_default_path() if write else None)
        out_json = exporter.export(servers, target_file=target_path)
        if target_path is None:
            sys.stdout.write(out_json + "\n")
        elif not output:
            render_success(f"Exported {len(servers)} servers to '{target_path}'.")
    except McpxError as e:
        render_error(message=getattr(e, "message", str(e)), title=e.title, suggestion=e.suggestion)
        raise typer.Exit(code=e.exit_code)
    except typer.Exit:
        raise
    except Exception as e:
        render_error(message=f"An unexpected error occurred: {e}", title="Internal Error")
        raise typer.Exit(code=1)


@app.command(name="update")
def update_command(
    url: Optional[str] = typer.Option(None, "--url", "-u", help="Custom remote registry URL to sync from."),
) -> None:
    """Fetch and synchronize the latest MCP server registry catalog from upstream."""
    try:
        registry = Registry()
        servers = registry.sync_from_remote(url=url)
        render_success(f"Successfully synchronized {len(servers)} servers from remote registry.")
    except McpxError as e:
        render_error(message=getattr(e, "message", str(e)), title=e.title, suggestion=e.suggestion)
        raise typer.Exit(code=e.exit_code)
    except typer.Exit:
        raise
    except Exception as e:
        render_error(message=f"An unexpected error occurred during sync: {e}", title="Sync Error")
        raise typer.Exit(code=1)


@app.command(name="sync")
def sync_command(
    url: Optional[str] = typer.Option(None, "--url", "-u", help="Custom remote registry URL to sync from."),
) -> None:
    """Alias for update: fetch and synchronize registry catalog from remote repository."""
    update_command(url=url)


@app.command(name="run")
def run_command(
    server: str = typer.Argument(..., help="Name or slug of the MCP server to run."),
    env: Optional[List[str]] = typer.Option(None, "--env", "-e", help="Set environment variable (KEY=VALUE)."),
    arg: Optional[List[str]] = typer.Option(None, "--arg", "-a", help="Pass launcher argument."),
    timeout: Optional[float] = typer.Option(None, "--timeout", help="Execution timeout in seconds."),
) -> None:
    """Run an MCP server directly in the foreground with stdio passthrough."""
    try:
        from mcpx.runner import run_server
        parsed_env = {}
        if env:
            for item in env:
                if "=" not in item or not item.split("=", 1)[0].strip():
                    raise McpxError(f"Environment variable must be in KEY=VALUE format: '{item}'", title="Invalid Argument")
                k, v = item.split("=", 1)
                parsed_env[k.strip()] = v.strip()
        code = run_server(
            server_name=server,
            custom_args=arg,
            custom_env=parsed_env,
            timeout=timeout,
        )
        raise typer.Exit(code=code)
    except McpxError as e:
        render_error(message=getattr(e, "message", str(e)), title=e.title, suggestion=e.suggestion)
        raise typer.Exit(code=e.exit_code)
    except typer.Exit:
        raise
    except Exception as e:
        render_error(message=f"An unexpected error occurred: {e}", title="Internal Error")
        raise typer.Exit(code=1)


@app.command(name="ping")
def ping_command(
    server: str = typer.Argument(..., help="Name or slug of the MCP server to inspect."),
    json_output: bool = typer.Option(False, "--json", help="Output raw tools schema as JSON."),
    timeout: float = typer.Option(5.0, "--timeout", help="Execution and tool inspection timeout in seconds."),
) -> None:
    """Ping an MCP server, complete stdio handshake, and inspect available tools."""
    try:
        from mcpx.inspector import format_tools_table, inspect_server
        res = inspect_server(server_name=server, timeout=timeout)
        if json_output:
            sys.stdout.write(json.dumps(res, indent=2) + "\n")
            return
        tools = res.get("tools", [])
        server_info = res.get("server_info", {})
        console.print(f"[bold green][+][/bold green] Connected to [bold cyan]{server}[/bold cyan] (protocol {res.get('protocol_version', 'unknown')})")
        table = format_tools_table(server_name=server, tools=tools, server_info=server_info)
        console.print(table)
    except McpxError as e:
        render_error(message=getattr(e, "message", str(e)), title=e.title, suggestion=e.suggestion)
        raise typer.Exit(code=e.exit_code)
    except typer.Exit:
        raise
    except Exception as e:
        render_error(message=f"An unexpected error occurred during ping: {e}", title="Ping Error")
        raise typer.Exit(code=1)


@app.command(name="test")
def test_command(
    server: str = typer.Argument(..., help="Name or slug of the MCP server to test."),
    json_output: bool = typer.Option(False, "--json", help="Output raw tools schema as JSON."),
    timeout: float = typer.Option(5.0, "--timeout", help="Execution and tool inspection timeout in seconds."),
) -> None:
    """Alias for ping: test server connectivity, handshake, and tools."""
    ping_command(server=server, json_output=json_output, timeout=timeout)


@app.command(name="call", context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def call_command(
    ctx: typer.Context,
    server: str = typer.Argument(..., help="Name or slug of the MCP server."),
    tool: str = typer.Argument(..., help="Name of tool to execute."),
    params: Optional[str] = typer.Option(None, "--params", "-p", help="JSON dictionary of parameters."),
    json_output: bool = typer.Option(False, "--json", help="Output tool execution result as JSON."),
    timeout: float = typer.Option(15.0, "--timeout", help="Tool execution timeout in seconds."),
) -> None:
    """Execute a single MCP tool via JSON-RPC stdio."""
    try:
        from mcpx.inspector import execute_tool, parse_tool_args
        raw_extra = ctx.args or []
        arguments = parse_tool_args(param_args=raw_extra, json_params=params)
        result = execute_tool(
            server_name=server,
            tool_name=tool,
            arguments=arguments,
            timeout=timeout,
        )
        if json_output:
            sys.stdout.write(json.dumps(result, indent=2) + "\n")
            return

        is_error = result.get("isError", False)
        content_items = result.get("content", [])
        if content_items:
            for item in content_items:
                if isinstance(item, dict):
                    if item.get("type") == "text":
                        text = item.get("text", "")
                        if is_error:
                            console.print(f"[bold red]{text}[/bold red]")
                        else:
                            sys.stdout.write(text + "\n")
                    else:
                        sys.stdout.write(json.dumps(item, indent=2) + "\n")
                else:
                    sys.stdout.write(str(item) + "\n")
        else:
            sys.stdout.write(json.dumps(result, indent=2) + "\n")

        if is_error:
            raise typer.Exit(code=1)

    except McpxError as e:
        render_error(message=getattr(e, "message", str(e)), title=e.title, suggestion=e.suggestion)
        raise typer.Exit(code=e.exit_code)
    except typer.Exit:
        raise
    except Exception as e:
        render_error(message=f"An unexpected error occurred during tool call: {e}", title="Execution Error")
        raise typer.Exit(code=1)


@app.command(name="restore")
def restore_command(
    file: Optional[Path] = typer.Option(None, "--file", "-f", help="Path to project mcpx.json file."),
    json_output: bool = typer.Option(False, "--json", help="Output restored servers as JSON."),
) -> None:
    """Restore and install all servers defined in project-level mcpx.json."""
    try:
        from mcpx.config import restore_project_config
        restored = restore_project_config(path=file)
        if json_output:
            sys.stdout.write(json.dumps([s.model_dump() for s in restored], indent=2) + "\n")
            return
        if not restored:
            console.print("[dim]No servers found in project configuration to restore.[/dim]")
            return
        render_success(f"Restored {len(restored)} servers from project configuration: {', '.join(s.slug for s in restored)}")
    except McpxError as e:
        render_error(message=getattr(e, "message", str(e)), title=e.title, suggestion=e.suggestion)
        raise typer.Exit(code=e.exit_code)
    except typer.Exit:
        raise
    except Exception as e:
        render_error(message=f"An unexpected error occurred during restore: {e}", title="Restore Error")
        raise typer.Exit(code=1)


workspace_app = typer.Typer(
    name="workspace",
    help="Manage project-level mcpx.json and workspace environment.",
    no_args_is_help=True,
)
app.add_typer(workspace_app, name="workspace")


@workspace_app.command(name="init")
def workspace_init(
    force: bool = typer.Option(False, "--force", "-f", help="Overwrite existing mcpx.json file."),
) -> None:
    """Initialize a new mcpx.json configuration in the current directory."""
    from mcpx.paths import get_project_config_path
    p = get_project_config_path()
    if p.is_file() and not force:
        render_error(f"Project config already exists at '{p}'. Use --force to overwrite.", title="File Exists")
        raise typer.Exit(code=1)
    template = {
        "$schema": "https://raw.githubusercontent.com/evalstate/mcpx/main/schema.json",
        "version": "1.0",
        "servers": {},
    }
    p.write_text(json.dumps(template, indent=2) + "\n", encoding="utf-8")
    render_success(f"Initialized project configuration at '{p}'.")


@workspace_app.command(name="list")
def workspace_list(
    json_output: bool = typer.Option(False, "--json", help="Output workspace servers as JSON."),
) -> None:
    """List servers defined in current project's mcpx.json."""
    from mcpx.config import load_project_config
    from mcpx.paths import find_project_config
    p = find_project_config()
    if not p:
        console.print("[dim]No project mcpx.json found in current directory or parents.[/dim]")
        return
    data = load_project_config(p)
    srvs = data.get("servers", data.get("mcpServers", {}))
    if json_output:
        sys.stdout.write(json.dumps(srvs, indent=2) + "\n")
        return
    table = Table(title=f"Project Workspace Servers ({p.name})", box=box.ROUNDED, border_style="cyan")
    table.add_column("Server", style="bold cyan")
    table.add_column("Command", style="white")
    table.add_column("Args", style="green")
    for slug, s_data in srvs.items():
        if s_data.get("url"):
            table.add_row(slug, str(s_data.get("url")), f"transport={s_data.get('transport', 'http')}")
        else:
            table.add_row(slug, s_data.get("command", ""), " ".join(s_data.get("args", [])))
    console.print(table)


@workspace_app.command(name="restore")
def workspace_restore_alias(
    file: Optional[Path] = typer.Option(None, "--file", "-f", help="Path to project mcpx.json file."),
    json_output: bool = typer.Option(False, "--json", help="Output restored servers as JSON."),
) -> None:
    """Alias for restore: restore servers from project configuration."""
    restore_command(file=file, json_output=json_output)


@app.command(name="stash")
def stash_command(
    server: str = typer.Argument(..., help="Name or slug of the MCP server to stash (disable)."),
) -> None:
    """Temporarily disable an installed MCP server without losing its configuration."""
    try:
        from mcpx.manager import ServerManager
        mgr = ServerManager()
        mgr.stash(server)
        render_success(f"Server '{server}' stashed (disabled).")
    except McpxError as e:
        render_error(message=getattr(e, "message", str(e)), title=e.title, suggestion=e.suggestion)
        raise typer.Exit(code=e.exit_code)
    except typer.Exit:
        raise
    except Exception as e:
        render_error(message=f"An unexpected error occurred: {e}", title="Internal Error")
        raise typer.Exit(code=1)


@app.command(name="pop")
def pop_command(
    server: str = typer.Argument(..., help="Name or slug of the MCP server to pop (re-enable)."),
) -> None:
    """Re-enable a previously stashed MCP server."""
    try:
        from mcpx.manager import ServerManager
        mgr = ServerManager()
        mgr.pop(server)
        render_success(f"Server '{server}' popped (enabled).")
    except McpxError as e:
        render_error(message=getattr(e, "message", str(e)), title=e.title, suggestion=e.suggestion)
        raise typer.Exit(code=e.exit_code)
    except typer.Exit:
        raise
    except Exception as e:
        render_error(message=f"An unexpected error occurred: {e}", title="Internal Error")
        raise typer.Exit(code=1)


@app.command(name="import")
def import_command(
    agent: Optional[str] = typer.Argument(None, help="Agent to import from (claude, cursor, cline, windsurf, gemini, copilot, antigravity, all)."),
    file: Optional[Path] = typer.Option(None, "--file", "-f", help="Direct path to configuration JSON file."),
) -> None:
    """Import MCP server configurations from existing IDE or file."""
    try:
        from mcpx.importer import import_from_agent, import_from_file
        if file is not None:
            res = import_from_file(file)
            results = [res]
        elif agent:
            results = import_from_agent(agent)
        else:
            raise McpxError("Please specify an agent name (e.g. 'claude', 'cursor', 'all') or pass a file with '--file'.", title="Missing Argument")

        total_imported = sum(len(r.imported) for r in results)
        total_updated = sum(len(r.updated) for r in results)

        for r in results:
            if r.imported:
                console.print(f"  [bold green][+][/bold green] [{r.source}] Imported: {', '.join(r.imported)}")
            if r.updated:
                console.print(f"  [bold cyan][~][/bold cyan] [{r.source}] Updated: {', '.join(r.updated)}")

        if total_imported == 0 and total_updated == 0:
            console.print("[dim]No MCP servers were found to import.[/dim]")
        else:
            render_success(f"Import complete: {total_imported} imported, {total_updated} updated.")
    except McpxError as e:
        render_error(message=getattr(e, "message", str(e)), title=e.title, suggestion=e.suggestion)
        raise typer.Exit(code=e.exit_code)
    except typer.Exit:
        raise
    except Exception as e:
        render_error(message=f"An unexpected error occurred: {e}", title="Internal Error")
        raise typer.Exit(code=1)


profile_app = typer.Typer(
    name="profile",
    help="Manage server profiles and active contexts.",
    no_args_is_help=True,
)
app.add_typer(profile_app, name="profile")


@profile_app.command(name="create")
def profile_create(name: str = typer.Argument(..., help="Name of profile to create.")) -> None:
    """Create a new profile."""
    from mcpx.config import ConfigManager
    cm = ConfigManager()
    cm.create_profile(name)
    render_success(f"Profile '{name}' created.")


@profile_app.command(name="add")
def profile_add(
    name: str = typer.Argument(..., help="Profile name."),
    servers: List[str] = typer.Argument(..., help="Server slugs to add to profile."),
) -> None:
    """Add server slugs to a profile."""
    from mcpx.config import ConfigManager
    cm = ConfigManager()
    added = cm.add_to_profile(name, servers)
    render_success(f"Added {len(added)} servers to profile '{name}': {', '.join(added)}")


@profile_app.command(name="remove")
def profile_remove(
    name: str = typer.Argument(..., help="Profile name."),
    servers: Optional[List[str]] = typer.Argument(None, help="Optional server slugs to remove from profile. If omitted, deletes the profile."),
) -> None:
    """Remove server slugs from a profile or delete the profile."""
    from mcpx.config import ConfigManager
    cm = ConfigManager()
    if servers:
        removed = cm.remove_from_profile(name, servers)
        render_success(f"Removed {len(removed)} servers from profile '{name}'.")
    else:
        deleted = cm.delete_profile(name)
        if deleted:
            render_success(f"Profile '{name}' deleted.")
        else:
            raise McpxError(f"Profile '{name}' does not exist.", title="Profile Not Found")


@profile_app.command(name="use")
def profile_use(
    name: str = typer.Argument(..., help="Profile name to activate ('default' or 'none' to deactivate)."),
) -> None:
    """Switch active profile context."""
    from mcpx.config import ConfigManager
    cm = ConfigManager()
    cm.set_active_profile(name)
    if name.lower() in ("none", "default", "all", ""):
        render_success("Active profile cleared (all servers active).")
    else:
        render_success(f"Switched to profile '{name}'.")


@profile_app.command(name="list")
def profile_list() -> None:
    """List all profiles and the currently active profile."""
    from mcpx.config import ConfigManager
    cm = ConfigManager()
    cfg = cm.load()
    if not cfg.profiles:
        console.print("[dim]No profiles configured yet. Create one with 'mcpx profile create <name>'.[/dim]")
        return
    table = Table(title="mcpx Profiles", box=box.ROUNDED, border_style="cyan")
    table.add_column("Profile", style="bold cyan")
    table.add_column("Servers", style="green")
    table.add_column("Active", justify="center")

    for pname, pslugs in cfg.profiles.items():
        is_active = "[bold green]active[/bold green]" if cfg.active_profile == pname else "[dim]-[/dim]"
        table.add_row(pname, ", ".join(pslugs) if pslugs else "[dim]empty[/dim]", is_active)
    console.print(table)


@profile_app.command(name="current")
def profile_current() -> None:
    """Display the currently active profile."""
    from mcpx.config import ConfigManager
    cm = ConfigManager()
    curr = cm.get_active_profile()
    if curr:
        console.print(f"Current active profile: [bold green]{curr}[/bold green]")
    else:
        console.print("Current active profile: [dim]none (default - all servers)[/dim]")


@app.command(name="init")
def init_command(
    preset: Optional[str] = typer.Option(None, "--preset", "-p", help="Project setup preset (fullstack, data-eng, devops, minimal)."),
    agent: Optional[str] = typer.Option(None, "--agent", help="Auto-export to target agent after setup."),
    force: bool = typer.Option(False, "--force", "-f", help="Force overwrite existing server configurations."),
    non_interactive: bool = typer.Option(False, "--yes", "-y", "--non-interactive", help="Run without interactive prompts."),
) -> None:
    """Interactive project setup wizard and server presets."""
    try:
        from mcpx.wizard import run_init_wizard
        run_init_wizard(
            preset=preset,
            agent=agent,
            force=force,
            interactive=not non_interactive,
        )
    except McpxError as e:
        render_error(message=getattr(e, "message", str(e)), title=e.title, suggestion=e.suggestion)
        raise typer.Exit(code=e.exit_code)
    except typer.Exit:
        raise
    except Exception as e:
        render_error(message=f"An unexpected error occurred during init: {e}", title="Init Error")
        raise typer.Exit(code=1)


@app.command(name="config")
def config_command(
    server: str = typer.Argument(..., help="Name or slug of the installed MCP server to view or configure."),
    set_env: Optional[List[str]] = typer.Option(None, "--set-env", "-s", help="Set environment variable (KEY=VALUE)."),
    remove_env: Optional[List[str]] = typer.Option(None, "--remove-env", help="Remove an environment variable."),
    add_arg: Optional[List[str]] = typer.Option(None, "--add-arg", "-a", help="Append launcher argument."),
    remove_arg: Optional[List[str]] = typer.Option(None, "--remove-arg", help="Remove a launcher argument."),
    set_header: Optional[List[str]] = typer.Option(None, "--set-header", "-H", help="Set HTTP header on remote server (KEY: VALUE or KEY=VALUE)."),
    remove_header: Optional[List[str]] = typer.Option(None, "--remove-header", help="Remove an HTTP header from remote server."),
    url: Optional[str] = typer.Option(None, "--url", "-u", help="Update remote server endpoint URL."),
    transport: Optional[str] = typer.Option(None, "--transport", help="Update remote server transport (http, streamable-http, sse)."),
    json_output: bool = typer.Option(False, "--json", help="Output configuration as JSON."),
) -> None:
    """Inspect and modify an installed server's configuration inline."""
    try:
        from mcpx.config import ConfigManager
        from mcpx.secrets import is_secret_ref
        cm = ConfigManager()
        parsed_set_env = {}
        if set_env:
            for item in set_env:
                if "=" not in item or not item.split("=", 1)[0].strip():
                    raise McpxError(f"Environment variable must be in KEY=VALUE format: '{item}'", title="Invalid Argument")
                k, v = item.split("=", 1)
                parsed_set_env[k.strip()] = v.strip()

        parsed_set_headers = {}
        if set_header:
            for item in set_header:
                if ":" in item and ("=" not in item or item.index(":") < item.index("=")):
                    hk, hv = item.split(":", 1)
                elif "=" in item:
                    hk, hv = item.split("=", 1)
                else:
                    raise McpxError(f"Header must be in 'KEY: VALUE' or 'KEY=VALUE' format: '{item}'", title="Invalid Argument")
                if not hk.strip():
                    raise McpxError(f"Header name cannot be empty: '{item}'", title="Invalid Argument")
                parsed_set_headers[hk.strip()] = hv.strip()

        if url is not None:
            from mcpx.manager import _validate_remote_url
            url = _validate_remote_url(url)
        if transport is not None:
            from mcpx.manager import _normalize_remote_transport
            transport = _normalize_remote_transport(url or "https://example.com/mcp", transport)

        has_mutations = bool(
            parsed_set_env
            or remove_env
            or add_arg
            or remove_arg
            or parsed_set_headers
            or remove_header
            or url is not None
            or transport is not None
        )

        if has_mutations:
            server_obj = cm.update_server(
                slug=server,
                set_env=parsed_set_env or None,
                remove_env=remove_env,
                add_args=add_arg,
                remove_args=remove_arg,
                set_headers=parsed_set_headers or None,
                remove_headers=remove_header,
                url=url,
                transport=transport,
            )
            if not json_output:
                render_success(f"Updated configuration for '{server}'.")
        else:
            server_obj = cm.get_server(server)
            if not server_obj:
                raise ServerNotInstalledError(server_name=server)

        if json_output:
            sys.stdout.write(json.dumps(server_obj.model_dump(), indent=2) + "\n")
        elif not has_mutations:
            table = Table(title=f"Configuration: {server_obj.name}", box=box.ROUNDED, border_style="cyan")
            table.add_column("Property", style="bold cyan")
            table.add_column("Value", style="white")
            table.add_row("Slug", server_obj.slug)
            table.add_row("Runtime", server_obj.runtime)
            if getattr(server_obj, "url", None):
                table.add_row("Transport", server_obj.transport)
                table.add_row("URL", server_obj.url)
                hdr_str = (
                    ", ".join(
                        f"{k}={v if is_secret_ref(v) else '****'}"
                        for k, v in server_obj.headers.items()
                    )
                    if server_obj.headers
                    else "[dim]none[/dim]"
                )
                table.add_row("Headers", hdr_str)
            else:
                table.add_row("Command", server_obj.command)
                table.add_row("Args", " ".join(server_obj.args) if server_obj.args else "[dim]none[/dim]")
            env_str = (
                ", ".join(
                    f"{k}={v if is_secret_ref(v) else '****'}"
                    for k, v in server_obj.env.items()
                )
                if server_obj.env
                else "[dim]none[/dim]"
            )
            table.add_row("Env", env_str)
            table.add_row("Status", "[green]active[/green]" if server_obj.enabled else "[yellow]stashed[/yellow]")
            console.print(table)
    except McpxError as e:
        render_error(message=getattr(e, "message", str(e)), title=e.title, suggestion=e.suggestion)
        raise typer.Exit(code=e.exit_code)
    except typer.Exit:
        raise
    except Exception as e:
        render_error(message=f"An unexpected error occurred: {e}", title="Internal Error")
        raise typer.Exit(code=1)


@app.command(name="doctor")
def doctor_command(
    deep: bool = typer.Option(False, "--deep", help="Deep health check for all installed servers."),
) -> None:
    """Inspect system prerequisites and environment health."""
    console.print("[bold cyan]mcpx System Health & Diagnostics[/bold cyan]\n")
    npx_path = resolve_runtime_executable("npx")
    if npx_path:
        console.print(f"  [bold green][+][/bold green] Node.js / npx: {npx_path}")
    else:
        console.print("  [bold yellow][!][/bold yellow] Node.js / npx: Not found on PATH (required for Node MCP servers)")

    uvx_path = resolve_runtime_executable("uvx")
    if uvx_path:
        console.print(f"  [bold green][+][/bold green] uv / uvx: {uvx_path}")
    else:
        console.print("  [bold yellow][!][/bold yellow] uv / uvx: Not found on PATH (recommended for Python MCP servers)")

    docker_path = resolve_runtime_executable("docker")
    if docker_path:
        console.print(f"  [bold green][+][/bold green] Docker: {docker_path}")
    else:
        console.print("  [dim][o][/dim] Docker: Not found on PATH (optional for Docker MCP servers)")

    cfg_file = get_config_file()
    console.print(f"  [bold green][+][/bold green] Config file: {cfg_file}")

    if deep:
        console.print("\n[bold cyan]Installed Server Health Diagnostics:[/bold cyan]")
        import shutil
        from mcpx.config import ConfigManager
        from mcpx.exceptions import PackageNotFoundError
        from mcpx.manager import verify_package_exists
        from mcpx.registry import Registry

        cm = ConfigManager()
        cfg = cm.load()
        if not cfg.servers:
            console.print("  [dim]No installed servers to inspect.[/dim]")
            return

        reg = Registry()
        for slug, s in cfg.servers.items():
            if getattr(s, "url", None):
                console.print(f"  [bold green][+][/bold green] {slug:<14} [green]{s.url:<40}[/green] OK (remote {s.transport})")
                continue

            cmd_ok = bool(shutil.which(s.command) or resolve_runtime_executable(s.command))

            # Resolve actual package name: check catalog metadata first
            reg_def = reg.get(slug)
            if reg_def and reg_def.package:
                pkg_name = reg_def.package
            else:
                # Skip launcher flags like -y, --yes, -q, --from
                non_flags = [a for a in s.args if not a.startswith("-")]
                pkg_name = non_flags[0] if non_flags else s.slug

            try:
                pkg_ok = verify_package_exists(s.runtime, pkg_name)
            except PackageNotFoundError:
                pkg_ok = False
            except Exception:
                pkg_ok = True

            cmd_preview = f"{s.command} {' '.join(s.args)}".strip()
            if cmd_ok and pkg_ok:
                console.print(f"  [bold green][+][/bold green] {slug:<14} [green]{cmd_preview:<40}[/green] OK (verified)")
            elif not cmd_ok:
                console.print(f"  [bold red][!][/bold red] {slug:<14} [yellow]{cmd_preview:<40}[/yellow] WARN (binary '{s.command}' not found on PATH)")
            else:
                console.print(f"  [bold yellow][!][/bold yellow] {slug:<14} [yellow]{cmd_preview:<40}[/yellow] WARN (package check failed)")


@app.command(name="ui")
def ui_command(
    once: bool = typer.Option(False, "--once", help="Render dashboard once without interactive loop."),
) -> None:
    """Launch interactive TUI dashboard for inspecting and managing MCP servers."""
    try:
        from mcpx.dashboard import run_dashboard
        run_dashboard(interactive=not once, once=once)
    except McpxError as e:
        render_error(message=getattr(e, "message", str(e)), title=e.title, suggestion=e.suggestion)
        raise typer.Exit(code=e.exit_code)
    except typer.Exit:
        raise
    except Exception as e:
        render_error(message=f"An unexpected error occurred in UI: {e}", title="UI Error")
        raise typer.Exit(code=1)


bundle_app = typer.Typer(
    name="bundle",
    help="Share, export, and import portable MCP server stacks.",
    no_args_is_help=True,
)
app.add_typer(bundle_app, name="bundle")


@bundle_app.command(name="list")
def bundle_list_cmd(
    json_output: bool = typer.Option(False, "--json", help="Output bundles as JSON."),
) -> None:
    """List available built-in presets and saved local bundles."""
    try:
        from mcpx.bundle import list_bundles
        bundles = list_bundles()
        if json_output:
            sys.stdout.write(json.dumps(bundles, indent=2) + "\n")
            return
        table = Table(title="Available MCP Bundles", box=box.ROUNDED, border_style="cyan")
        table.add_column("Bundle", style="bold cyan")
        table.add_column("Type", style="magenta")
        table.add_column("Servers", style="green")
        table.add_column("Description", style="white")
        for b in bundles:
            srv_str = ", ".join(b["servers"])
            table.add_row(b["name"], b["type"], srv_str, b["description"])
        console.print(table)
    except Exception as e:
        render_error(message=f"Failed to list bundles: {e}", title="Bundle Error")
        raise typer.Exit(code=1)


@bundle_app.command(name="export")
def bundle_export_cmd(
    target: str = typer.Argument(..., help="Destination file path or bundle name."),
    name: Optional[str] = typer.Option(None, "--name", help="Custom name for the bundle."),
    desc: Optional[str] = typer.Option(None, "--desc", help="Description of bundle stack."),
    server: Optional[List[str]] = typer.Option(None, "--server", "-s", help="Specific server slugs to include."),
) -> None:
    """Export installed MCP servers into a shareable bundle JSON file."""
    try:
        from mcpx.bundle import export_bundle
        dest = export_bundle(target=target, name=name, description=desc, servers=server)
        render_success(f"Bundle successfully exported to '{dest}'.")
    except McpxError as e:
        render_error(message=getattr(e, "message", str(e)), title=e.title, suggestion=e.suggestion)
        raise typer.Exit(code=e.exit_code)
    except typer.Exit:
        raise
    except Exception as e:
        render_error(message=f"Failed to export bundle: {e}", title="Bundle Export Error")
        raise typer.Exit(code=1)


@bundle_app.command(name="import")
def bundle_import_cmd(
    source: str = typer.Argument(..., help="Bundle file path, URL, or built-in preset name."),
    force: bool = typer.Option(False, "--force", "-f", help="Overwrite already installed servers."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview servers to import without saving."),
) -> None:
    """Import and install MCP servers from a bundle file, URL, or preset."""
    try:
        from mcpx.bundle import import_bundle
        bdata, installed, missing_env = import_bundle(source=source, force=force, dry_run=dry_run)
        bname = bdata.get("name", source)
        if dry_run:
            console.print(f"[bold cyan][DRY RUN][/bold cyan] Bundle '{bname}' would install: {', '.join(installed)}")
        else:
            render_success(f"Imported {len(installed)} servers from bundle '{bname}': {', '.join(installed)}")
        if missing_env:
            console.print("\n[bold yellow]Notice: Missing environment variables for imported servers:[/bold yellow]")
            for item in missing_env:
                console.print(f"  [yellow]•[/yellow] {item}")
    except McpxError as e:
        render_error(message=getattr(e, "message", str(e)), title=e.title, suggestion=e.suggestion)
        raise typer.Exit(code=e.exit_code)
    except typer.Exit:
        raise
    except Exception as e:
        render_error(message=f"Failed to import bundle: {e}", title="Bundle Import Error")
        raise typer.Exit(code=1)


@app.command(name="proxy")
def proxy_command(
    server: Optional[List[str]] = typer.Option(None, "--server", "-s", help="Include specific server slug(s)."),
    allow_tools: Optional[List[str]] = typer.Option(None, "--allow-tools", help="Allow only tools matching glob/name (comma-separated or repeatable)."),
    deny_tools: Optional[List[str]] = typer.Option(None, "--deny-tools", help="Exclude tools matching glob/name (comma-separated or repeatable)."),
    transport: str = typer.Option("stdio", "--transport", "-t", help="Gateway transport mode (stdio or http)."),
    host: str = typer.Option("127.0.0.1", "--host", help="Bind host for HTTP/SSE gateway mode."),
    port: int = typer.Option(8765, "--port", "-p", help="Bind port for HTTP/SSE gateway mode."),
    prefix: bool = typer.Option(True, "--prefix/--no-prefix", help="Namespace aggregated tools as <server>__<tool>."),
    all_servers: bool = typer.Option(False, "--all", "-a", help="Include all enabled servers regardless of active profile."),
    timeout: float = typer.Option(10.0, "--timeout", help="Downstream server connection/tool timeout in seconds."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Connect, aggregate, and list filtered tools without starting server."),
    json_output: bool = typer.Option(False, "--json", help="Output proxy summary as JSON (used with --dry-run)."),
) -> None:
    """Aggregate multiple installed MCP servers behind a single filtered endpoint."""
    try:
        from mcpx.proxy import McpProxy, select_proxy_servers

        tr = transport.strip().lower()
        if tr not in ("stdio", "http", "sse"):
            raise McpxError(f"Unsupported proxy transport '{transport}'. Use 'stdio' or 'http'.", title="Invalid Transport")

        servers = select_proxy_servers(server_slugs=server, all_servers=all_servers)
        if not servers:
            raise McpxError(
                "No active installed servers available to proxy.",
                suggestion="Install a server with 'mcpx install <name>' or pop a stashed server.",
                title="No Active Servers",
            )

        proxy = McpProxy(
            servers=servers,
            allow_tools=allow_tools,
            deny_tools=deny_tools,
            prefix=prefix,
            timeout=timeout,
        )

        if dry_run:
            with proxy:
                summary = proxy.connect_all()
                if json_output:
                    sys.stdout.write(json.dumps(summary, indent=2) + "\n")
                    return
                table = Table(
                    title=f"mcpx Proxy Gateway ({summary['tools_count']} tools from {len(summary['servers_connected'])} servers)",
                    box=box.ROUNDED,
                    border_style="cyan",
                )
                table.add_column("Exposed Tool", style="bold cyan", no_wrap=True)
                table.add_column("Source Server", style="magenta", no_wrap=True)
                table.add_column("Original Tool", style="green")
                table.add_column("Description", style="white")
                for t in summary["tools"]:
                    table.add_row(t["name"], t["server"], t["original_name"], t.get("description", ""))
                console.print(table)
                if summary["servers_failed"]:
                    for sname, err in summary["servers_failed"].items():
                        console.print(f"[yellow][!] {sname}: {err}[/yellow]")
                return

        if tr == "stdio":
            proxy.serve_stdio()
        else:
            proxy.connect_all()
            render_success(
                f"mcpx HTTP/SSE proxy listening on http://{host}:{port} "
                f"(POST /mcp, GET /sse, GET /health) — {len(proxy._exposed_tools)} tools active."
            )
            proxy.serve_http(host=host, port=port)
    except McpxError as e:
        render_error(message=getattr(e, "message", str(e)), title=e.title, suggestion=e.suggestion)
        raise typer.Exit(code=e.exit_code)
    except typer.Exit:
        raise
    except KeyboardInterrupt:
        raise typer.Exit(code=0)
    except Exception as e:
        render_error(message=f"Proxy error: {e}", title="Proxy Error")
        raise typer.Exit(code=1)


@app.command(name="create")
def create_command(
    name: str = typer.Argument(..., help="Project directory and MCP server name."),
    lang: str = typer.Option("python", "--lang", "-l", help="Server template language (python or typescript)."),
    dir_path: Optional[Path] = typer.Option(None, "--dir", "-d", help="Parent directory (defaults to current working directory)."),
    description: Optional[str] = typer.Option(None, "--description", help="Short project description."),
    install: bool = typer.Option(True, "--install/--no-install", help="Register server in mcpx for immediate ping/call."),
    force: bool = typer.Option(False, "--force", "-f", help="Overwrite existing project directory files."),
    json_output: bool = typer.Option(False, "--json", help="Output scaffolding result as JSON."),
) -> None:
    """Scaffold a new Python (FastMCP) or TypeScript MCP server project."""
    try:
        from mcpx.scaffold import scaffold_server

        res = scaffold_server(
            name=name,
            lang=lang,
            base_dir=dir_path,
            description=description,
            install=install,
            force=force,
        )
        if json_output:
            sys.stdout.write(json.dumps(res, indent=2) + "\n")
            return
        slug = res["slug"]
        render_success(
            f"Created {res['language']} MCP server '{slug}' at '{res['project_dir']}' "
            f"({len(res['files'])} files)."
        )
        console.print(f"  Next: [bold cyan]mcpx ping {slug}[/bold cyan]  |  [bold cyan]mcpx call {slug} hello name=World[/bold cyan]")
    except McpxError as e:
        render_error(message=getattr(e, "message", str(e)), title=e.title, suggestion=e.suggestion)
        raise typer.Exit(code=e.exit_code)
    except typer.Exit:
        raise
    except Exception as e:
        render_error(message=f"Failed to scaffold server: {e}", title="Create Error")
        raise typer.Exit(code=1)


auth_app = typer.Typer(
    name="auth",
    help="Store and manage API keys securely in the OS Keychain.",
    no_args_is_help=True,
)
app.add_typer(auth_app, name="auth")


@auth_app.command(name="set")
def auth_set(
    server: str = typer.Argument(..., help="Target server slug (or 'global')."),
    key: str = typer.Argument(..., help="Secret key name or KEY=VALUE."),
    value: Optional[str] = typer.Argument(None, help="Secret value (omit to prompt securely)."),
    value_opt: Optional[str] = typer.Option(None, "--value", "-v", help="Secret value (alternative to positional argument)."),
    header: bool = typer.Option(False, "--header", "-H", help="Bind reference to remote server HTTP headers instead of env."),
) -> None:
    """Store a credential in the OS Keychain and link it in config.json."""
    try:
        from mcpx.config import ConfigManager
        from mcpx.secrets import SecretStore

        slug_clean = server.strip().lower()
        secret_key = key.strip()
        secret_val = value_opt if value_opt is not None else value

        if "=" in secret_key and secret_val is None:
            secret_key, secret_val = secret_key.split("=", 1)
            secret_key = secret_key.strip()

        if not secret_key:
            raise McpxError("Secret key name cannot be empty.", title="Invalid Argument")

        if secret_val is None:
            secret_val = typer.prompt(f"Enter secret value for {slug_clean}/{secret_key}", hide_input=True)

        store = SecretStore()
        ref = store.set(slug_clean, secret_key, secret_val)

        cm = ConfigManager()
        linked = False
        if cm.has_server(slug_clean):
            if header:
                cm.update_server(slug_clean, set_headers={secret_key: ref})
            else:
                cm.update_server(slug_clean, set_env={secret_key: ref})
            linked = True

        msg = f"Stored '{slug_clean}/{secret_key}' in {store.backend.backend_name} ({ref})."
        if linked:
            msg += f" Linked in '{slug_clean}' config."
        render_success(msg)
    except McpxError as e:
        render_error(message=getattr(e, "message", str(e)), title=e.title, suggestion=e.suggestion)
        raise typer.Exit(code=e.exit_code)
    except typer.Exit:
        raise
    except Exception as e:
        render_error(message=f"Failed to store secret: {e}", title="Auth Error")
        raise typer.Exit(code=1)


@auth_app.command(name="get")
def auth_get(
    server: str = typer.Argument(..., help="Server slug."),
    key: str = typer.Argument(..., help="Secret key name."),
    reveal: bool = typer.Option(False, "--reveal", help="Print unmasked plaintext secret value."),
) -> None:
    """Retrieve a stored credential from the OS Keychain."""
    try:
        from mcpx.secrets import SecretStore, mask_secret

        store = SecretStore()
        val = store.get(server, key)
        if val is None:
            raise McpxError(
                f"No secret found for '{server.lower()}/{key}' in {store.backend.backend_name}.",
                suggestion=f"Store it with: mcpx auth set {server.lower()} {key}",
                title="Secret Not Found",
            )
        if reveal:
            typer.echo(val)
        else:
            console.print(f"[bold cyan]{server.lower()}/{key}[/bold cyan]: {mask_secret(val)}")
    except McpxError as e:
        render_error(message=getattr(e, "message", str(e)), title=e.title, suggestion=e.suggestion)
        raise typer.Exit(code=e.exit_code)
    except typer.Exit:
        raise
    except Exception as e:
        render_error(message=f"Failed to retrieve secret: {e}", title="Auth Error")
        raise typer.Exit(code=1)


@auth_app.command(name="list")
def auth_list(
    server: Optional[str] = typer.Argument(None, help="Optional server slug filter."),
    json_output: bool = typer.Option(False, "--json", help="Output stored secret keys as JSON."),
) -> None:
    """List credential keys stored in the OS Keychain (values are never printed)."""
    try:
        from mcpx.secrets import SecretStore, make_secret_ref

        store = SecretStore()
        items = store.list_keys(slug=server)
        if json_output:
            payload = {
                "backend": store.backend.backend_name,
                "secrets": [{"server": s, "key": k, "ref": make_secret_ref(s, k)} for s, k in items],
            }
            sys.stdout.write(json.dumps(payload, indent=2) + "\n")
            return

        if not items:
            console.print(f"[dim]No secrets stored in {store.backend.backend_name}.[/dim]")
            return

        table = Table(title=f"OS Keychain Secrets ({store.backend.backend_name})", box=box.ROUNDED, border_style="cyan")
        table.add_column("Server", style="bold cyan")
        table.add_column("Key", style="green")
        table.add_column("Reference URI", style="dim")
        for s, k in items:
            table.add_row(s, k, make_secret_ref(s, k))
        console.print(table)
    except Exception as e:
        render_error(message=f"Failed to list secrets: {e}", title="Auth Error")
        raise typer.Exit(code=1)


@auth_app.command(name="remove")
def auth_remove(
    server: str = typer.Argument(..., help="Server slug."),
    key: str = typer.Argument(..., help="Secret key name."),
) -> None:
    """Delete a stored credential from the OS Keychain."""
    try:
        from mcpx.config import ConfigManager
        from mcpx.secrets import SecretStore, make_secret_ref

        slug_clean = server.strip().lower()
        key_clean = key.strip()
        store = SecretStore()
        deleted = store.delete(slug_clean, key_clean)

        ref = make_secret_ref(slug_clean, key_clean)
        cm = ConfigManager()
        srv = cm.get_server(slug_clean)
        if srv:
            rem_env = [key_clean] if srv.env.get(key_clean) == ref else None
            rem_hdrs = [key_clean] if srv.headers.get(key_clean) == ref else None
            if rem_env or rem_hdrs:
                cm.update_server(slug_clean, remove_env=rem_env, remove_headers=rem_hdrs)

        if deleted:
            render_success(f"Removed secret '{slug_clean}/{key_clean}' from {store.backend.backend_name}.")
        else:
            typer.echo(f"Secret '{slug_clean}/{key_clean}' was not found (nothing to do).")
    except Exception as e:
        render_error(message=f"Failed to remove secret: {e}", title="Auth Error")
        raise typer.Exit(code=1)


@auth_app.command(name="delete")
def auth_delete_alias(
    server: str = typer.Argument(..., help="Server slug."),
    key: str = typer.Argument(..., help="Secret key name."),
) -> None:
    """Alias for remove: delete a stored credential from the OS Keychain."""
    auth_remove(server=server, key=key)


@auth_app.command(name="status")
def auth_status(
    json_output: bool = typer.Option(False, "--json", help="Output keychain status as JSON."),
) -> None:
    """Show active OS Keychain backend and stored credential count."""
    from mcpx.secrets import SecretStore

    store = SecretStore()
    keys = store.list_keys()
    if json_output:
        sys.stdout.write(
            json.dumps({"backend": store.backend.backend_name, "count": len(keys)}, indent=2) + "\n"
        )
        return
    console.print(f"[bold cyan]Keychain Backend:[/bold cyan] {store.backend.backend_name}")
    console.print(f"[bold cyan]Stored Secrets:[/bold cyan] {len(keys)}")


@app.command(name="skill")
def skill_command() -> None:
    """Output machine-readable SKILL.md format designed for AI coding agents."""
    from mcpx.skill import get_skill_doc
    typer.echo(get_skill_doc())


@app.command(name="help")
def help_command(
    ctx: typer.Context,
    command: Optional[str] = typer.Argument(None, help="Command name to display help for."),
    skill: bool = typer.Option(False, "--skill", help="Output machine-readable skill doc."),
) -> None:
    """Display help information or machine-readable agent skill specification."""
    if skill:
        from mcpx.skill import get_skill_doc
        typer.echo(get_skill_doc())
        return

    root_ctx = ctx.parent or ctx
    if not command:
        typer.echo(root_ctx.get_help())
        return

    cmd_name = command.strip().lower()
    root_cmd = root_ctx.command
    if hasattr(root_cmd, "get_command"):
        subcmd = root_cmd.get_command(root_ctx, cmd_name)
        if subcmd:
            with typer.Context(subcmd, parent=root_ctx, info_name=cmd_name) as sub_ctx:
                typer.echo(subcmd.get_help(sub_ctx))
            return

    all_cmds = list(root_cmd.list_commands(root_ctx)) if hasattr(root_cmd, "list_commands") else []
    match = get_did_you_mean(cmd_name, all_cmds)
    suggestion = f"Did you mean '{match}'?" if match else "Run 'mcpx help' to list all available commands."
    render_error(f"Unknown command '{command}'.", title="Help Error", suggestion=suggestion)
    raise typer.Exit(code=1)


if __name__ == "__main__":
    app()
