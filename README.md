# mcpx

<div align="center">

```
  ███╗   ███╗ ██████╗██████╗ ██╗  ██╗
  ████╗ ████║██╔════╝██╔══██╗╚██╗██╔╝
  ██╔████╔██║██║     ██████╔╝ ╚███╔╝ 
  ██║╚██╔╝██║██║     ██╔═══╝  ██╔██╗ 
  ██║ ╚═╝ ██║╚██████╗██║     ██╔╝ ██╗
  ╚═╝     ╚═╝ ╚═════╝╚═╝     ╚═╝  ╚═╝
```

### A simple CLI package manager for MCP servers

*Search, install, and sync MCP servers across Claude Desktop, Cursor, VS Code, Windsurf, Antigravity, and more without editing JSON by hand.*

[![PyPI Version](https://img.shields.io/badge/pypi-v0.1.0-blue.svg?style=flat-square)](https://pypi.org/project/mcpx/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=flat-square)](https://opensource.org/licenses/MIT)
[![Python: 3.9+](https://img.shields.io/badge/python-3.9%20%7C%203.10%20%7C%203.11%20%7C%203.12-brightgreen.svg?style=flat-square)](https://python.org)
[![Tests: Passing](https://img.shields.io/badge/tests-passing%20(100%25)-success.svg?style=flat-square)](https://github.com/as8486/mcpx)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-orange.svg?style=flat-square)](CONTRIBUTING.md)
[![M8ven Score](https://m8ven.ai/badge/mcp/as8486-mcpx-cha8th?v=39e21d292c29f719195389378a4f9709)](https://m8ven.ai/mcp/as8486-mcpx-cha8th?s=readme)

<p align="center">
  <img src="assets/demo.gif" alt="mcpx Terminal Demo" width="920">
</p>

</div>

---

## Why I built this

Setting up MCP servers right now is kind of annoying:
- Hunting down GitHub repos and npm/PyPI package names by hand.
- Copy-pasting JSON blobs into `claude_desktop_config.json`, `~/.cursor/mcp.json`, or `.vscode/settings.json`.
- Missing one comma and breaking your IDE config.
- Leaving API keys sitting in plaintext config files.
- Having to reconfigure every server seperately whenever you switch editors or agents.

**`mcpx` handles all of this from one CLI.** Basically `brew` or `npm`, but for MCP.

| Feature | Without mcpx | With `mcpx` |
|---|---|---|
| **Discovery** | Search Reddit & GitHub | `mcpx search database` (instant fuzzy search) |
| **Installation** | Copy-paste JSON syntax | `mcpx install sqlite` (one command) |
| **Agent Support** | Reconfigure per IDE | `mcpx export cursor` / `mcpx export claude` |
| **Secret Masking** | Plaintext API keys leaked | Terminal output automatically masks credentials (`****`) |
| **Safety** | Corrupted configs break agents | Atomic tempfile writes + automatic `.bak` backups |
| **Diagnostics** | Mysterious agent startup fails | `mcpx doctor` checks npx, uvx, and docker health |

---

## Quick Start

### 1. Install `mcpx`
```bash
pip install git+https://github.com/as8486/mcpx.git
# or with uv (recommended):
uv tool install git+https://github.com/as8486/mcpx.git
```

### 2. Search Curated Registry
```bash
mcpx search filesystem
mcpx search database
mcpx search --category search
```

### 3. Install MCP Servers
```bash
# Node server (npx)
mcpx install filesystem --arg /path/to/project

# Python server (uvx)
mcpx install sqlite --arg /path/to/db.sqlite

# Server with required API key
mcpx install brave-search --env BRAVE_API_KEY=your_key_here

# Remote HTTP / SSE server with bearer token auth
mcpx install github-remote --url https://api.githubcopilot.com/mcp/ --bearer-token ghp_xxx --keychain
```

### 4. Export to Your Favorite Coding Agent
```bash
# Export to Claude Desktop
mcpx export claude -w

# Export to Cursor IDE (~/.cursor/mcp.json)
mcpx export cursor -w

# Output pure JSON for CI/CD or scripting
mcpx export cursor > ~/.cursor/mcp.json
```

---

## Demo

```
$ mcpx search github

                        Available MCP Servers                        
┏━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━┳━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━┳━━━━━━━┓
┃ Name         ┃ Category        ┃ Runtime ┃ Tools              ┃Status ┃
┡━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━╇━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━╇━━━━━━━┩
│ github       │ developer-tools │   npx   │ create_issue, ...  │   -   │
│ gitlab       │ developer-tools │   npx   │ get_project, ...   │   -   │
│ git          │ developer-tools │   uvx   │ git_status, ...    │   -   │
└──────────────┴─────────────────┴─────────┴────────────────────┴───────┘
Showing 3 servers. Run 'mcpx info <name>' for details, or 'mcpx install <name>' to install.

$ mcpx install github --env GITHUB_PERSONAL_ACCESS_TOKEN=ghp_secret
  [OK: Success] Server 'github' installed successfully.

$ mcpx list
                        Installed MCP Servers                        
┏━━━━━━━━━━┳━━━━━━━━━┳━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━┓
┃ Name     ┃ Runtime ┃ Command   ┃ Env                         ┃Status  ┃
┡━━━━━━━━━━╇━━━━━━━━━╇━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━┩
│ github   │   npx   │ npx       │ GITHUB_PERSONAL_ACCES...=** │ active │
└──────────┴─────────┴───────────┴─────────────────────────────┴────────┘
```

---

## Commands

### `mcpx search [QUERY]`
Fuzzy search the registry by name, description, tags, category, or exposed tools.
```bash
mcpx search postgr                      # Typo-resilient fuzzy search
mcpx search --category database        # Filter by category
mcpx search --tag official             # Filter by tag
mcpx search --runtime uvx              # Filter by execution runtime (uvx, npx, docker)
mcpx search --json                     # Output machine-readable JSON array
```

### `mcpx info <SERVER>`
Inspect detailed server metadata, execution command, exposed tools, and environment variables.
```bash
mcpx info filesystem
mcpx info brave-search --json
```

### `mcpx install <SERVER> [OPTIONS]`
Install a local (`npx`/`uvx`/`docker`) or remote (`--url` Streamable HTTP / SSE) MCP server into `~/.mcpx/config.json`.
```bash
mcpx install sqlite
mcpx install brave-search --env BRAVE_API_KEY=sk_123
mcpx install brave-search --secret BRAVE_API_KEY=sk_123    # Store API key in OS Keychain
mcpx install filesystem --arg /var/www --arg /tmp
mcpx install sqlite --force                                # Update existing server configuration

# Remote Streamable HTTP / SSE MCP servers
mcpx install my-api --url https://mcp.example.com/mcp --bearer-token tok_123
mcpx install live-sse --url https://mcp.example.com/sse --transport sse --header "X-API-Key: key_123" --keychain
```

### `mcpx proxy [OPTIONS]`
Aggregate multiple installed MCP servers behind a single unified local endpoint (`stdio` or Streamable `http` / `sse`), with `--allow-tools` and `--deny-tools` glob filtering so AI clients never get flooded with unused tool schemas.
```bash
mcpx proxy --dry-run                                        # Preview aggregated & filtered tools
mcpx proxy --server filesystem --server sqlite --allow-tools "read_*,list_*"
mcpx proxy --deny-tools "*delete*,*write*"                  # Block destructive tools across all servers
mcpx proxy --transport http --port 8765                     # Serve unified HTTP/SSE gateway on 127.0.0.1:8765
```

### `mcpx create <NAME> [OPTIONS]`
Scaffold a ready-to-run Python (`FastMCP`) or TypeScript (`@modelcontextprotocol/sdk`) MCP server project, pre-wired to test immediately with `mcpx ping` and `mcpx call`.
```bash
mcpx create weather-mcp                                     # Python FastMCP server (default)
mcpx create slack-bot --lang typescript                     # TypeScript MCP server
mcpx ping weather-mcp                                       # Verify handshake & tools immediately
mcpx call weather-mcp hello name=World                      # Invoke scaffolded tool directly
```

### `mcpx auth <SUBCOMMAND>`
Store API keys and bearer tokens securely in your OS Keychain (Windows Credential Manager, macOS Keychain, Linux SecretService) instead of plaintext in `~/.mcpx/config.json`. Secrets are resolved transparently at runtime during `mcpx run`, `mcpx ping`, `mcpx call`, `mcpx proxy`, and `mcpx export`.
```bash
mcpx auth set brave-search BRAVE_API_KEY                    # Prompt securely (hidden input) & store in OS Keychain
mcpx auth set github GITHUB_PERSONAL_ACCESS_TOKEN ghp_xxx    # Store and link keychain://github/GITHUB_PERSONAL_ACCESS_TOKEN
mcpx auth list                                              # List stored credential keys (never plaintext values)
mcpx auth get brave-search BRAVE_API_KEY                    # Show masked value (--reveal for plaintext)
mcpx auth remove brave-search BRAVE_API_KEY                 # Remove from OS Keychain
mcpx auth status                                            # Show active OS Keychain backend
```

### `mcpx remove <SERVER> [OPTIONS]` (alias: `uninstall`)
Remove an MCP server from local configuration.
```bash
mcpx remove sqlite
mcpx uninstall brave-search
mcpx remove fake-server --force        # Idempotent (exit code 0 if not installed)
```

### `mcpx list`
List all installed MCP servers. Secrets in environment variables are automatically masked.
```bash
mcpx list
mcpx list --json
```

### `mcpx export <AGENT> [OPTIONS]`
Export installed servers directly into target agent configuration files.
Supports: `claude`, `cursor`, `cline`, `windsurf`, `claude-code`, `gemini`, `copilot`, `antigravity`, or `all`.
```bash
mcpx export claude -w                   # Write to Claude Desktop config
mcpx export cursor -w                   # Write to ~/.cursor/mcp.json
mcpx export cline -w                    # Write to VS Code Cline settings
mcpx export windsurf -w                 # Write to Windsurf config
mcpx export claude-code -w              # Write to ~/.claude.json
mcpx export gemini -w                   # Write to ~/.gemini/settings.json
mcpx export copilot -w                  # Write to ~/.vscode/mcp.json
mcpx export antigravity -w              # Write to Antigravity developer environment
mcpx export all -w                      # Export to all registered AI agent configs
mcpx export claude --dry-run            # Preview serialized JSON without writing to disk
mcpx export claude --output custom.json  # Export to specific file path
```

### `mcpx update` (alias: `sync`)
Synchronize and update the local registry catalog (`~/.mcpx/servers.json`) with the latest official upstream index.
```bash
mcpx update                             # Sync latest registry from upstream repository
mcpx sync --url https://example.com/servers.json  # Sync from custom registry URL
```

### `mcpx run <SERVER> [OPTIONS]`
Run any registry or installed server directly from the terminal with stdio passthrough and signal forwarding.
```bash
mcpx run filesystem --arg /tmp/sandbox
mcpx run brave-search -e BRAVE_API_KEY=sk-xxx
mcpx run github -e GITHUB_TOKEN=ghp_xxx --timeout 30.0
```

### `mcpx ping <SERVER>` & `mcpx test <SERVER>`
Perform stdio JSON-RPC initialization handshake and inspect advertised tools, descriptions, and parameter schemas in a formatted table.
```bash
mcpx ping sqlite                        # Inspect tools on installed or catalog SQLite server
mcpx test postgres --json               # Output raw tool schemas as JSON
mcpx ping github --timeout 10.0         # Inspect with custom handshake timeout
```

### `mcpx call <SERVER> <TOOL> [KEY=VALUE...] [OPTIONS]`
Execute a single MCP tool via JSON-RPC `tools/call` from the command line. Accepts parameters as key=value arguments or via `--params '{"key": "value"}'`.
```bash
# Invoke SQLite query tool
mcpx call sqlite read_query query="SELECT * FROM users LIMIT 5"

# Invoke with --params JSON dictionary
mcpx call sqlite read_query --params '{"query": "SELECT COUNT(*) FROM logs"}'

# Output machine-readable JSON
mcpx call filesystem read_file path=README.md --json
```

### Project-Level `mcpx.json` & Workspace Mode
Collaborate across teams by persisting server definitions directly into your project's repository.
```bash
# Save server to project mcpx.json when installing
mcpx install sqlite --arg ./dev.db --save

# Restore and install all servers defined in ./mcpx.json
mcpx restore

# Workspace subcommands
mcpx workspace init                     # Initialize project mcpx.json template
mcpx workspace list                     # View project-level configured servers
mcpx workspace restore                  # Restore workspace servers
```

### `mcpx ui` (Interactive Live Dashboard)
Launch an interactive Rich terminal dashboard to monitor installed servers, toggle active/stashed states, inspect tools, and trigger multi-agent exports.
```bash
mcpx ui                                 # Interactive dashboard
mcpx ui --once                          # Render status snapshot and exit (CI/CD friendly)
```

### `mcpx bundle <SUBCOMMAND>`
Share, export, and import portable MCP stacks across machines and team members.
```bash
# List available presets and custom bundles
mcpx bundle list
mcpx bundle list --json

# Export current server stack to a bundle file
mcpx bundle export my-stack.json --name "Fullstack Dev Stack"

# Import servers from a bundle file, URL, or built-in preset
mcpx bundle import fullstack            # Import built-in fullstack preset
mcpx bundle import https://example.com/stack.json
mcpx bundle import ./my-stack.json --dry-run
```

### `mcpx stash <SERVER>` & `mcpx pop <SERVER>`
Temporarily disable an installed server without removing its configuration, or re-enable it. Stashed servers are excluded from active IDE exports.
```bash
mcpx stash github                       # Temporarily disable
mcpx pop github                         # Re-enable
```

### `mcpx import [AGENT] [OPTIONS]`
Reverse import existing server definitions from your AI agent configuration files or a custom JSON file.
```bash
mcpx import claude                      # Import from Claude Desktop
mcpx import cursor                      # Import from Cursor
mcpx import all                         # Auto-detect and import from all installed agents
mcpx import --file ~/.cursor/mcp.json   # Import from a specific file
```

### `mcpx profile <SUBCOMMAND>`
Group servers into named profiles (e.g. `work`, `data-eng`) and switch contexts. When a profile is active, `mcpx list` and `mcpx export` filter to only servers in that profile.
```bash
mcpx profile create work
mcpx profile add work github postgres slack
mcpx profile use work                   # Switch to 'work' profile
mcpx profile list                       # List all profiles
mcpx profile current                    # Display active profile
mcpx profile use default                # Clear active profile (restore all servers)
mcpx profile remove work                # Delete profile
```

### `mcpx init [OPTIONS]`
Interactive project setup wizard and curated server presets.
```bash
mcpx init                               # Interactive setup wizard
mcpx init --preset fullstack            # Full-stack preset (filesystem, git, github, postgres, brave-search, puppeteer)
mcpx init --preset data-eng             # Data engineering preset (postgres, duckdb, redis, filesystem)
mcpx init --preset devops               # DevOps & SRE preset (docker, github, gitlab, sentry)
mcpx init --preset minimal              # Minimal core preset (filesystem, git)
```

### `mcpx config <SERVER> [OPTIONS]`
Inspect or mutate an installed server's arguments and environment variables inline.
```bash
mcpx config github                      # View current configuration
mcpx config github --set-env GITHUB_TOKEN=ghp_secret
mcpx config github --add-arg --verbose
mcpx config github --remove-env OLD_TOKEN
```

### `mcpx doctor [OPTIONS]`
Verify system runtime prerequisites (`npx`, `uvx`, `docker`). Use `--deep` to inspect binary presence and upstream package validity for every installed server.
```bash
mcpx doctor                             # Basic system prerequisites
mcpx doctor --deep                      # Deep inspection of all installed servers
```

### `mcpx skill`
Output machine-readable `SKILL.md` format designed for AI coding agents.
```bash
mcpx skill                              # Output agent-ingestible skill definition
```

### Web Catalog (`docs/index.html`)
Browse and search the curated MCP server catalog visually in any browser via `docs/index.html` (ready for GitHub Pages). Regenerate after updating `registry/servers.json`:
```bash
python scripts/build_catalog.py
```

---

## Built-in Server Catalog (20 Servers)

`mcpx` comes pre-seeded with 20 official and community-curated servers:

| Slug | Runtime | Package Name | Category | Tools Included |
|---|:---:|---|---|---|
| `filesystem` | `npx` | `@modelcontextprotocol/server-filesystem` | Storage | `read_file`, `write_file`, `list_directory`, `search_files` |
| `brave-search` | `npx` | `@modelcontextprotocol/server-brave-search` | Search | `brave_web_search`, `brave_local_search` |
| `fetch` | `uvx` | `mcp-server-fetch` | Web | `fetch_html`, `fetch_markdown`, `fetch_json` |
| `postgres` | `npx` | `@modelcontextprotocol/server-postgres` | Database | `query_database`, `list_tables`, `inspect_schema` |
| `sqlite` | `uvx` | `mcp-server-sqlite` | Database | `read_query`, `write_query`, `describe_table` |
| `git` | `uvx` | `mcp-server-git` | Dev Tools | `git_status`, `git_diff`, `git_commit`, `git_log` |
| `github` | `npx` | `@modelcontextprotocol/server-github` | Dev Tools | `create_issue`, `search_repositories`, `get_file_contents` |
| `slack` | `npx` | `@modelcontextprotocol/server-slack` | Communication | `send_message`, `list_channels`, `read_history` |
| `puppeteer` | `npx` | `@modelcontextprotocol/server-puppeteer` | Browser | `navigate`, `screenshot`, `click`, `fill` |
| `google-maps` | `npx` | `@modelcontextprotocol/server-google-maps` | Location | `geocode`, `directions`, `places_search` |
| `memory` | `npx` | `@modelcontextprotocol/server-memory` | Knowledge | `create_entities`, `read_graph`, `search_nodes` |
| `everything` | `npx` | `@modelcontextprotocol/server-everything` | Reference | Complete MCP specification reference server |
| `time` | `uvx` | `mcp-server-time` | Utilities | `get_current_time`, `convert_timezone` |
| `sequential-thinking` | `npx` | `@modelcontextprotocol/server-sequential-thinking` | Reasoning | `sequential_thinking` step-by-step problem solver |
| `sentry` | `uvx` | `mcp-server-sentry` | Monitoring | `search_issues`, `get_event_trace` |
| `docker` | `docker` | `docker/mcp-docker` | DevOps | `list_containers`, `inspect_container`, `container_logs` |
| `duckdb` | `uvx` | `mcp-server-duckdb` | Analytics | `execute_sql`, `export_parquet` |
| `redis` | `uvx` | `mcp-server-redis` | Cache | `get_key`, `set_key`, `list_keys` |
| `gitlab` | `npx` | `@modelcontextprotocol/server-gitlab` | Dev Tools | `get_project`, `create_merge_request` |
| `obsidian` | `uvx` | `mcp-obsidian` | Notes | `search_vault`, `read_note`, `append_note` |

---

## Adding Your Own Server

Adding your MCP server to `mcpx` takes less than 3 minutes:

1. Fork this repository.
2. Edit `registry/servers.json` and append your server definition:
```json
{
  "slug": "my-mcp-server",
  "name": "my-mcp-server",
  "display_name": "My Custom MCP Server",
  "description": "What your awesome MCP server does in 1 sentence.",
  "author": "YourName",
  "category": "developer-tools",
  "tags": ["custom", "tools", "automation"],
  "runtime": "npx",
  "package": "@yourorg/my-mcp-server",
  "command": "npx",
  "args": ["-y", "@yourorg/my-mcp-server"],
  "env": {},
  "tools": ["my_tool_one", "my_tool_two"],
  "repository": "https://github.com/yourname/my-mcp-server",
  "license": "MIT"
}
```
3. Run tests:
```bash
pytest tests/test_registry_search.py
```
4. Submit a Pull Request! Once merged, all `mcpx` users can install your server instantly.

---

## Roadmap

- [x] **v0.1.0**: Core CLI, curated registry of 20 servers, weighted fuzzy search, atomic config management, multi-agent exporter suite.
- [ ] **v0.2.0**: `mcpx context compress` — context window compressor for agent prompts.
- [ ] **v0.3.0**: `mcpx memory` — persistant cross-session SQLite memory bridge.
- [ ] **v0.4.0**: `mcpx audit` — security scanner to audit permissions and dependencies of installed servers.

---


## License

MIT License. See [LICENSE](LICENSE) for details.
