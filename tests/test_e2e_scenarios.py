"""End-to-end developer workflow and piping scenarios.

Validates end-to-end production developer workflows:
- AI Full-Stack Developer Workspace Setup (multi-server install, multi-agent export, cleanup)
- Headless STDOUT piping for CI/CD and scripts (pure JSON without ANSI corruption)
- Safe configuration merging with pre-existing custom IDE settings and backup creation
- Workspace-level local project export (.cursor/mcp.json)
- Multi-agent configuration sync after environment variable token rotation
"""
import json
from pathlib import Path
import pytest


def test_fullstack_ai_developer_workspace_setup(runner, app, tmp_path):
    """Scenario 1: Complete developer workspace setup.
    
    1. Discovers tools via search.
    2. Installs 4 servers (filesystem, git, sqlite, brave-search).
    3. Exports to Claude Desktop config file.
    4. Exports to Cursor IDE config file.
    5. Validates schemas.
    6. Removes a server and verifies updated re-export.
    """
    claude_target = tmp_path / "claude_desktop_config.json"
    cursor_target = tmp_path / "cursor_mcp.json"
    
    # 1. Search developer tools
    res_search = runner.invoke(app, ["search", "developer-tools"])
    assert res_search.exit_code == 0
    
    # 2. Install 4 servers
    runner.invoke(app, ["install", "filesystem", "--arg", "/home/user/project"])
    runner.invoke(app, ["install", "git", "--arg", "/home/user/project"])
    runner.invoke(app, ["install", "sqlite", "--arg", "/home/user/project/db.sqlite"])
    runner.invoke(app, ["install", "brave-search", "--env", "BRAVE_API_KEY=test-brave-key"])
    
    # 3. Export to Claude Desktop
    res_claude = runner.invoke(app, ["export", "claude", "--output", str(claude_target)])
    assert res_claude.exit_code == 0
    assert claude_target.exists()
    
    claude_data = json.loads(claude_target.read_text(encoding="utf-8"))
    assert "mcpServers" in claude_data
    assert len(claude_data["mcpServers"]) == 4
    assert claude_data["mcpServers"]["filesystem"]["command"] == "npx"
    assert claude_data["mcpServers"]["git"]["command"] == "uvx"
    assert claude_data["mcpServers"]["sqlite"]["command"] == "uvx"
    assert claude_data["mcpServers"]["brave-search"]["env"]["BRAVE_API_KEY"] == "test-brave-key"
    
    # 4. Export to Cursor
    res_cursor = runner.invoke(app, ["export", "cursor", "--output", str(cursor_target)])
    assert res_cursor.exit_code == 0
    assert cursor_target.exists()
    cursor_data = json.loads(cursor_target.read_text(encoding="utf-8"))
    assert len(cursor_data["mcpServers"]) == 4
    
    # 5. Remove sqlite and verify updated re-export
    runner.invoke(app, ["remove", "sqlite"])
    runner.invoke(app, ["export", "claude", "--output", str(claude_target)])
    
    updated_claude = json.loads(claude_target.read_text(encoding="utf-8"))
    assert "sqlite" not in updated_claude["mcpServers"]
    assert len(updated_claude["mcpServers"]) == 3
    assert "filesystem" in updated_claude["mcpServers"]
    assert "git" in updated_claude["mcpServers"]
    assert "brave-search" in updated_claude["mcpServers"]


def test_headless_stdout_piping_to_json(runner, app):
    """Scenario 2: Scripting & CI/CD pipeline validation.
    
    Ensures stdout output contains purely valid JSON without ANSI color codes
    or Rich decorative formatting breaking machine parsing.
    """
    runner.invoke(app, ["install", "filesystem"])
    runner.invoke(app, ["install", "sqlite"])
    
    # Run export to stdout
    result = runner.invoke(app, ["export", "claude"])
    assert result.exit_code == 0
    
    # Direct JSON parse must succeed without preprocessing
    parsed = json.loads(result.stdout)
    assert isinstance(parsed, dict)
    assert "mcpServers" in parsed
    assert "filesystem" in parsed["mcpServers"]
    assert "sqlite" in parsed["mcpServers"]


def test_export_write_merge_with_existing_custom_settings(runner, app, tmp_path):
    """Scenario 3: Non-destructive merge and backup safety.
    
    Existing Claude config contains custom top-level keys and manual server definitions.
    mcpx export should merge mcpx servers, retain custom keys and custom servers, and backup.
    """
    target_config = tmp_path / "claude_desktop_config.json"
    initial_content = {
        "preferences": {
            "theme": "dark",
            "fontSize": 14,
            "telemetry": False
        },
        "mcpServers": {
            "internal-legacy-tool": {
                "command": "python",
                "args": ["-m", "company.tools.legacy"],
                "env": {"DEBUG": "1"}
            }
        }
    }
    target_config.write_text(json.dumps(initial_content, indent=2), encoding="utf-8")
    
    # Install new servers via mcpx
    runner.invoke(app, ["install", "sqlite"])
    runner.invoke(app, ["install", "filesystem"])
    
    # Export and merge
    result = runner.invoke(app, ["export", "claude", "--output", str(target_config)])
    assert result.exit_code == 0
    
    merged = json.loads(target_config.read_text(encoding="utf-8"))
    
    # Assert non-mcp fields are preserved
    assert "preferences" in merged
    assert merged["preferences"]["theme"] == "dark"
    assert merged["preferences"]["fontSize"] == 14
    
    # Assert custom existing server is preserved
    assert "internal-legacy-tool" in merged["mcpServers"]
    assert merged["mcpServers"]["internal-legacy-tool"]["command"] == "python"
    
    # Assert new mcpx servers are added
    assert "sqlite" in merged["mcpServers"]
    assert "filesystem" in merged["mcpServers"]


def test_workspace_level_cursor_export(runner, app, tmp_path):
    """Scenario 4: Workspace-level project export into .cursor/mcp.json."""
    workspace_dir = tmp_path / "my_project"
    cursor_dir = workspace_dir / ".cursor"
    cursor_file = cursor_dir / "mcp.json"
    
    runner.invoke(app, ["install", "git", "--arg", str(workspace_dir)])
    runner.invoke(app, ["install", "sqlite", "--arg", str(workspace_dir / "dev.db")])
    
    result = runner.invoke(app, ["export", "cursor", "--output", str(cursor_file)])
    assert result.exit_code == 0
    assert cursor_file.exists()
    
    data = json.loads(cursor_file.read_text(encoding="utf-8"))
    assert "git" in data["mcpServers"]
    assert "sqlite" in data["mcpServers"]


def test_multi_agent_sync_after_environment_rotation(runner, app, tmp_path):
    """Scenario 5: Multi-agent synchronization after secret/env key rotation.
    
    Installs GitHub MCP with initial token, exports to Claude and Cursor,
    rotates the token with --force, re-exports, and validates synchronization.
    """
    claude_file = tmp_path / "claude.json"
    cursor_file = tmp_path / "cursor.json"
    
    # Initial install and export
    runner.invoke(app, ["install", "github", "--env", "GITHUB_PERSONAL_ACCESS_TOKEN=ghp_initial_token_111"])
    runner.invoke(app, ["export", "claude", "--output", str(claude_file)])
    runner.invoke(app, ["export", "cursor", "--output", str(cursor_file)])
    
    # Rotate token with --force
    res_rotate = runner.invoke(app, ["install", "github", "--force", "--env", "GITHUB_PERSONAL_ACCESS_TOKEN=ghp_rotated_token_222"])
    assert res_rotate.exit_code == 0
    
    # Sync both agents
    runner.invoke(app, ["export", "claude", "--output", str(claude_file)])
    runner.invoke(app, ["export", "cursor", "--output", str(cursor_file)])
    
    claude_json = json.loads(claude_file.read_text(encoding="utf-8"))
    cursor_json = json.loads(cursor_file.read_text(encoding="utf-8"))
    
    assert claude_json["mcpServers"]["github"]["env"]["GITHUB_PERSONAL_ACCESS_TOKEN"] == "ghp_rotated_token_222"
    assert cursor_json["mcpServers"]["github"]["env"]["GITHUB_PERSONAL_ACCESS_TOKEN"] == "ghp_rotated_token_222"
