"""mcpx.skill: Machine-readable skill specification and documentation generator."""

from __future__ import annotations

SKILL_SPEC = """---
name: mcpx
description: Fast, developer-first CLI package manager and discovery tool for Model Context Protocol (MCP) servers.
---

# mcpx Skill Documentation

`mcpx` is a universal CLI package manager for Model Context Protocol (MCP) servers across all major AI coding assistants (Claude Desktop, Cursor, Cline, Windsurf, Claude Code, Gemini CLI, GitHub Copilot, and Antigravity).

## Core Capabilities

1. **Discovery & Search**: Fuzzy search curated catalog across 20+ servers by keyword, category, tag, or runtime.
2. **Lifecycle Management**: Install, remove, inspect, list, stash, and pop MCP servers.
3. **Multi-Agent Exporter**: Synchronize installed servers into IDE configs (`claude`, `cursor`, `cline`, `windsurf`, `gemini`, `copilot`, `antigravity`, or `all`).
4. **Direct Execution & Testing**: Run servers interactively or ping/test live tools via stdio JSON-RPC handshake (`mcpx ping`, `mcpx call`).
5. **Project-Level mcpx.json & Workspace Mode**: Share repo-level configs (`mcpx install --save`, `mcpx restore`, `mcpx workspace`).
6. **Interactive Live Dashboard**: Rich terminal UI for monitoring and managing servers (`mcpx ui`).
7. **Portable Bundles**: Export and import entire MCP server stacks across machines (`mcpx bundle`).
8. **Reverse Import**: Scan existing IDE configs to import servers into mcpx.
9. **Profile Management**: Group servers into named profiles (e.g. `work`, `data-eng`) and selectively export them.
10. **Inline Configuration**: Modify environment variables and arguments in-place.
11. **Health Diagnostics**: Inspect runtime prerequisites (`npx`, `uvx`, `docker`) and deeply verify installed servers.
12. **Remote HTTP/SSE Support**: Install, ping, call, and export remote Streamable HTTP and SSE MCP servers with custom headers and bearer tokens.
13. **Unified MCP Proxy & Tool Filtering**: Aggregate multiple installed servers behind one local stdio/HTTP endpoint with `--allow-tools` / `--deny-tools`.
14. **Server Scaffolding**: Bootstrap Python (`FastMCP`) or TypeScript MCP servers in one command (`mcpx create`).
15. **OS Keychain Secret Storage**: Store credentials in Windows Credential Manager, macOS Keychain, or Linux SecretService (`mcpx auth`).

## Command Reference

### `mcpx search [query] [options]`
Search curated servers by keyword, category, tag, or runtime.
- `--category, -c <cat>`: Filter by category (storage, database, web, developer-tools, etc.).
- `--tag, -t <tag>`: Filter by tag.
- `--runtime, -r <rt>`: Filter by runtime (`npx`, `uvx`, `pipx`, `docker`).
- `--limit, -n <int>`: Max results (default 20).
- `--json`: Output as JSON array.

### `mcpx info <server> [--json]`
Display detailed metadata, tools catalog, environment variables, and execution specs.

### `mcpx ping <server> [--json] [--timeout <sec>]` (alias: `test`)
Spawn server, complete stdio JSON-RPC handshake, and display a formatted table of supported tools and parameters.

### `mcpx call <server> <tool> [key=value...] [--params <json>] [--json]`
Invoke a single MCP tool directly over stdio JSON-RPC and return stdout or JSON output.

### `mcpx install [server] [options]`
Install a local or remote server into local configuration (`~/.mcpx/config.json`).
- `--env, -e <KEY=VALUE>`: Set environment variable (repeatable).
- `--secret <KEY=VALUE>`: Store env secret in OS Keychain and write `keychain://` ref.
- `--keychain, -k`: Store `--env` / `--header` / `--bearer-token` secrets in OS Keychain.
- `--url, -u <URL>`: Install remote Streamable HTTP or SSE MCP server.
- `--transport <http|streamable-http|sse>`: Specify remote transport protocol.
- `--header, -H <KEY: VALUE>`: Custom HTTP header for remote server (repeatable).
- `--bearer-token, --token <TOKEN>`: Bearer token for `Authorization` header.
- `--arg, -a <ARG>`: Append launcher argument (repeatable).
- `--force, -f`: Overwrite existing configuration.
- `--preflight / --no-preflight`: Verify package on npm/PyPI registry before saving.
- `--handshake`: Perform JSON-RPC handshake before saving.
- `--save, -s`: Persist server definition to project-level `mcpx.json`.

### `mcpx proxy [options]`
Aggregate multiple installed servers behind a unified stdio or HTTP/SSE gateway.
- `--server, -s <slug>`: Filter to specific server slug(s).
- `--allow-tools <patterns>`: Allow tools matching glob/name (comma-separated or repeatable).
- `--deny-tools <patterns>`: Exclude tools matching glob/name.
- `--transport, -t <stdio|http>`: Gateway transport mode.
- `--host <host>` / `--port, -p <port>`: Bind address for HTTP/SSE mode.
- `--prefix / --no-prefix`: Namespace tools as `<server>__<tool>`.
- `--dry-run [--json]`: Print aggregated & filtered tools summary and exit.

### `mcpx create <name> [options]`
Bootstrap a new Python (`FastMCP`) or TypeScript MCP server project.
- `--lang, -l <python|typescript>`: Project template language.
- `--dir, -d <path>`: Parent directory.
- `--install / --no-install`: Auto-register in mcpx for immediate `mcpx ping` / `mcpx call`.
- `--force, -f`: Overwrite existing directory.

### `mcpx auth <subcommand>`
Manage credentials in OS Keychain (Windows Credential Manager / macOS Keychain / Linux SecretService):
- `mcpx auth set <server> <key> [value] [--header]`: Store secret and link `keychain://` ref.
- `mcpx auth get <server> <key> [--reveal]`: Retrieve masked (or revealed) secret.
- `mcpx auth list [server] [--json]`: List stored credential keys.
- `mcpx auth remove <server> <key>`: Delete secret from OS Keychain.
- `mcpx auth status`: Show active OS Keychain backend.

### `mcpx restore [--file <path>] [--json]`
Restore and install all servers defined in repository-level `mcpx.json` into workspace configuration.

### `mcpx workspace <subcommand>`
Manage project-level `mcpx.json`:
- `mcpx workspace init [--force]`: Initialize a fresh `mcpx.json` template.
- `mcpx workspace list [--json]`: List servers configured in local `mcpx.json`.
- `mcpx workspace restore`: Restore workspace servers.

### `mcpx ui [--once]`
Launch interactive Rich TUI dashboard to view server health, toggle active/stashed status, inspect tools, and trigger agent exports.

### `mcpx bundle <subcommand>`
Share, export, and import portable MCP server stacks:
- `mcpx bundle list [--json]`: List built-in presets (`fullstack`, `data-eng`, `devops`, `minimal`) and local bundles.
- `mcpx bundle export <target> [--name <name>] [--desc <description>]`: Export installed servers to shareable JSON bundle.
- `mcpx bundle import <file_or_url_or_preset> [--force] [--dry-run]`: Import servers from bundle with environment variable verification.

### `mcpx remove <server> [--force]` (alias: `uninstall`)
Remove an installed MCP server.

### `mcpx list [--json]`
List installed MCP servers, their runtime, command, args, status, and install timestamp. Filters by active profile when set.

### `mcpx stash <server>`
Temporarily disable an installed server. Stashed servers remain in configuration but are omitted from exported agent configs.

### `mcpx pop <server>`
Re-enable a previously stashed server.

### `mcpx run <server> [options]`
Execute a server directly in the foreground with stdio passthrough.
- `--env, -e <KEY=VALUE>`: Override or append environment variable.
- `--arg, -a <ARG>`: Pass extra argument.
- `--timeout <float>`: Optional execution timeout in seconds.

### `mcpx import [agent] [options]`
Import existing MCP servers from agent configuration files.
- `agent`: Agent identifier (`claude`, `cursor`, `cline`, `windsurf`, `gemini`, `copilot`, `antigravity`, or `all`).
- `--file, -f <path>`: Import from a specific JSON file.

### `mcpx profile <subcommand>`
Manage server profiles:
- `mcpx profile create <name>`: Create new profile.
- `mcpx profile add <name> <servers...>`: Add server slugs to a profile.
- `mcpx profile remove <name> [servers...]`: Remove servers from a profile or delete the profile.
- `mcpx profile use <name>`: Switch active profile (`default` or `none` to deactivate).
- `mcpx profile list`: List all profiles and current active profile.
- `mcpx profile current`: Display currently active profile.

### `mcpx init [options]`
Project setup wizard to batch-install preset servers.
- `--preset, -p <name>`: One of `fullstack`, `data-eng`, `devops`, `minimal`.
- `--agent <agent>`: Auto-export after install.
- `--force, -f`: Overwrite existing installations.
- `--yes, -y, --non-interactive`: Run non-interactively.

### `mcpx config <server> [options]`
Inspect and modify an installed server's settings:
- `--set-env, -s <KEY=VALUE>`: Set/update environment variable.
- `--remove-env <KEY>`: Delete an environment variable.
- `--add-arg, -a <ARG>`: Append launcher argument.
- `--remove-arg <ARG>`: Remove a launcher argument.
- `--json`: Output current server configuration as JSON.

### `mcpx export <agent> [options]`
Export installed servers to agent config.
- `agent`: Target agent or `all`.
- `--write, -w`: Write directly to target file.
- `--output, -o <path>`: Custom destination path.
- `--dry-run`: Preview config JSON without writing.

### `mcpx doctor [--deep]`
Inspect system dependencies (`npx`, `uvx`, `docker`). With `--deep`, verify binary existence and package health for all installed servers.

### `mcpx update` (alias: `sync`)
Synchronize local registry catalog with upstream remote repository.

### `mcpx skill`
Output this machine-readable skill document for AI agent context.
"""


def get_skill_doc() -> str:
    """Return machine-readable skill markdown document."""
    return SKILL_SPEC.strip() + "\n"
