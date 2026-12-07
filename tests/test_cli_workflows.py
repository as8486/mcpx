"""Cross-feature lifecycle and state transition tests.

Validates multi-step lifecycle combinations and state transitions:
- Full lifecycle cycle: install -> list -> info -> export -> remove -> list
- Multi-server incremental installation and selective removal
- Reinstallation parameter updates with --force
- Multi-agent export schema consistency across Claude, Cursor, Cline, Windsurf
- Mixed runtime lifecycle (Python uvx, Node npx, Docker)
- Search -> Info -> Install workflow progression
"""
import json
from pathlib import Path
import pytest


def test_full_lifecycle_state_machine(runner, app, isolated_config_file):
    """Verify complete state machine transition from empty to installed to exported to removed to empty."""
    # State 0: Empty
    res_list_0 = runner.invoke(app, ["list"])
    assert res_list_0.exit_code == 0
    assert any(term in res_list_0.stdout.lower() for term in ["no", "empty", "install", "search"])
    
    res_export_0 = runner.invoke(app, ["export", "claude"])
    assert res_export_0.exit_code == 0
    data_0 = json.loads(res_export_0.stdout)
    assert data_0.get("mcpServers") == {}
    
    # Transition 1: Install sqlite
    res_install = runner.invoke(app, ["install", "sqlite"])
    assert res_install.exit_code == 0
    
    # State 1: Single server installed
    res_list_1 = runner.invoke(app, ["list"])
    assert res_list_1.exit_code == 0
    assert "sqlite" in res_list_1.stdout.lower()
    
    res_info_1 = runner.invoke(app, ["info", "sqlite"])
    assert res_info_1.exit_code == 0
    assert "installed" in res_info_1.stdout.lower()
    
    res_export_1 = runner.invoke(app, ["export", "claude"])
    assert res_export_1.exit_code == 0
    data_1 = json.loads(res_export_1.stdout)
    assert "sqlite" in data_1["mcpServers"]
    assert data_1["mcpServers"]["sqlite"]["command"] == "uvx"
    
    # Transition 2: Remove sqlite
    res_remove = runner.invoke(app, ["remove", "sqlite"])
    assert res_remove.exit_code == 0
    
    # State 2: Back to empty state
    res_list_2 = runner.invoke(app, ["list"])
    assert res_list_2.exit_code == 0
    assert "sqlite" not in res_list_2.stdout
    
    res_info_2 = runner.invoke(app, ["info", "sqlite"])
    assert res_info_2.exit_code == 0
    assert "not installed" in res_info_2.stdout.lower() or "available" in res_info_2.stdout.lower()
    
    res_export_2 = runner.invoke(app, ["export", "claude"])
    assert res_export_2.exit_code == 0
    data_2 = json.loads(res_export_2.stdout)
    assert len(data_2["mcpServers"]) == 0


def test_multi_server_incremental_install_and_selective_removal(runner, app, isolated_config_file):
    """Verify incremental addition of 3 servers followed by selective removal."""
    # Step 1: Install filesystem (node)
    runner.invoke(app, ["install", "filesystem", "--arg", "."])
    # Step 2: Install sqlite (python)
    runner.invoke(app, ["install", "sqlite"])
    # Step 3: Install brave-search with env key
    runner.invoke(app, ["install", "brave-search", "--env", "BRAVE_API_KEY=test_key_123"])
    
    # Verify all 3 exist in list
    list_all = runner.invoke(app, ["list"])
    assert list_all.exit_code == 0
    for s in ["filesystem", "sqlite", "brave-search"]:
        assert s in list_all.stdout
        
    # Selective Removal of sqlite
    rem_sqlite = runner.invoke(app, ["remove", "sqlite"])
    assert rem_sqlite.exit_code == 0
    
    # Verify exactly sqlite was removed while filesystem and brave-search remain
    config = json.loads(isolated_config_file.read_text(encoding="utf-8"))
    servers = config.get("servers", config.get("mcpServers", {}))
    assert "sqlite" not in servers
    assert "filesystem" in servers
    assert "brave-search" in servers
    
    # Verify export to Cursor reflects exactly the remaining 2 servers
    exp_cursor = runner.invoke(app, ["export", "cursor"])
    assert exp_cursor.exit_code == 0
    cursor_data = json.loads(exp_cursor.stdout)
    assert "sqlite" not in cursor_data["mcpServers"]
    assert "filesystem" in cursor_data["mcpServers"]
    assert "brave-search" in cursor_data["mcpServers"]


def test_reinstall_parameter_update_and_export(runner, app, isolated_config_file):
    """Verify reinstalling with --force updates server arguments and propagates to exports."""
    # Initial install with db1.sqlite
    res1 = runner.invoke(app, ["install", "sqlite", "--arg", "/var/db/db1.sqlite"])
    assert res1.exit_code == 0
    
    # Update with --force and new path
    res2 = runner.invoke(app, ["install", "sqlite", "--force", "--arg", "/var/db/db2.sqlite"])
    assert res2.exit_code == 0
    
    # Check config
    config = json.loads(isolated_config_file.read_text(encoding="utf-8"))
    servers = config.get("servers", config.get("mcpServers", {}))
    assert "/var/db/db2.sqlite" in servers["sqlite"]["args"]
    assert "/var/db/db1.sqlite" not in servers["sqlite"]["args"]
    
    # Check export reflects updated arguments
    exp_res = runner.invoke(app, ["export", "claude"])
    assert exp_res.exit_code == 0
    data = json.loads(exp_res.stdout)
    assert "/var/db/db2.sqlite" in data["mcpServers"]["sqlite"]["args"]


def test_multi_agent_export_consistency(runner, app):
    """Verify multiple installed servers export consistently across all supported client formats."""
    runner.invoke(app, ["install", "filesystem", "--arg", "/workspace"])
    runner.invoke(app, ["install", "sqlite", "--arg", "/workspace/test.db"])
    
    agents = ["claude", "cursor", "cline", "windsurf"]
    exported_configs = {}
    
    for agent in agents:
        res = runner.invoke(app, ["export", agent])
        assert res.exit_code == 0, f"Export to {agent} failed"
        data = json.loads(res.stdout)
        assert "mcpServers" in data
        assert "filesystem" in data["mcpServers"]
        assert "sqlite" in data["mcpServers"]
        # Verify commands are identical across all exporters
        assert data["mcpServers"]["filesystem"]["command"] == "npx"
        assert data["mcpServers"]["sqlite"]["command"] == "uvx"
        exported_configs[agent] = data
        
    # Additional Cline schema verification
    cline_servers = exported_configs["cline"]["mcpServers"]
    for s_name in ["filesystem", "sqlite"]:
        assert "disabled" in cline_servers[s_name]
        assert "autoApprove" in cline_servers[s_name]


def test_mixed_runtime_lifecycle_resilience(runner, app, isolated_config_file):
    """Verify co-existence and lifecycle management of Python (uvx), Node (npx), and Docker runtimes."""
    # Install across all 3 runtime technologies
    runner.invoke(app, ["install", "sqlite"])        # Python (uvx)
    runner.invoke(app, ["install", "filesystem"])    # Node.js (npx)
    runner.invoke(app, ["install", "docker"])        # Docker
    
    list_res = runner.invoke(app, ["list", "--json"])
    assert list_res.exit_code == 0
    config = json.loads(isolated_config_file.read_text(encoding="utf-8"))
    servers = config.get("servers", config.get("mcpServers", {}))
    
    assert servers["sqlite"]["command"] == "uvx"
    assert servers["filesystem"]["command"] == "npx"
    assert servers["docker"]["command"] == "docker"
    
    # Remove Docker server
    runner.invoke(app, ["remove", "docker"])
    config_after = json.loads(isolated_config_file.read_text(encoding="utf-8"))
    servers_after = config_after.get("servers", config_after.get("mcpServers", {}))
    
    assert "docker" not in servers_after
    assert "sqlite" in servers_after
    assert "filesystem" in servers_after


def test_search_info_install_lifecycle_chain(runner, app):
    """Verify user journey: search for category, inspect info, install, verify status."""
    # 1. Search database category
    search_res = runner.invoke(app, ["search", "--category", "database"])
    assert search_res.exit_code == 0
    assert "sqlite" in search_res.stdout.lower()
    
    # 2. Inspect info
    info_before = runner.invoke(app, ["info", "sqlite"])
    assert info_before.exit_code == 0
    assert "not installed" in info_before.stdout.lower() or "available" in info_before.stdout.lower()
    
    # 3. Install
    inst_res = runner.invoke(app, ["install", "sqlite"])
    assert inst_res.exit_code == 0
    
    # 4. Verify info reflects installed status
    info_after = runner.invoke(app, ["info", "sqlite"])
    assert info_after.exit_code == 0
    assert "installed" in info_after.stdout.lower()
