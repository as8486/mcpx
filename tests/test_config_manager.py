"""Unit and integration tests for configuration management."""

import json
from pathlib import Path
import pytest
from typer.testing import CliRunner

from mcpx.cli import app
from mcpx.config import ConfigManager, InstalledServer, McpxConfig
from mcpx.exceptions import (
    ConfigCorruptedError,
    McpxError,
    ServerAlreadyInstalledError,
    ServerNotFoundError,
    ServerNotInstalledError,
)
from mcpx.manager import ServerManager
from mcpx.registry import Registry, ServerModel
from mcpx.ui import render_installed_json, render_installed_table


# =============================================================================
# 1. InstalledServer Model Tests
# =============================================================================

def test_installed_server_model_complete():
    server = InstalledServer(
        name="SQLite Database",
        slug="sqlite",
        runtime="uvx",
        command="uvx",
        args=["mcp-server-sqlite", "--db-path", "test.db"],
        env={"DEBUG": "1"},
        installed_at="2026-10-28T12:00:00Z",
    )
    assert server.name == "SQLite Database"
    assert server.slug == "sqlite"
    assert server.runtime == "uvx"
    assert server.command == "uvx"
    assert server.args == ["mcp-server-sqlite", "--db-path", "test.db"]
    assert server.env == {"DEBUG": "1"}
    assert server.installed_at == "2026-10-28T12:00:00Z"


def test_installed_server_identifier_synchronization():
    # Derive slug from name
    s1 = InstalledServer(name="My Super Server")
    assert s1.slug == "my-super-server"
    assert s1.name == "My Super Server"

    # Derive name from slug
    s2 = InstalledServer(slug="custom-tool")
    assert s2.name == "custom-tool"
    assert s2.slug == "custom-tool"


def test_installed_server_lenient_defaults_and_null_safety():
    # Pass None for nullable fields
    s = InstalledServer(name="test", command="test", args=None, env=None)
    assert s.args == []
    assert s.env == {}
    assert s.runtime == "npx"
    assert s.installed_at == ""


# =============================================================================
# 2. McpxConfig Model Tests
# =============================================================================

def test_mcpx_config_defaults_and_aliases():
    cfg = McpxConfig()
    assert cfg.version == "1.0"
    assert cfg.servers == {}
    assert cfg.mcpServers == {}

    # Dict-like item access
    assert cfg["version"] == "1.0"
    assert cfg["servers"] == {}
    assert cfg["mcpServers"] == {}
    assert "servers" in cfg
    assert "mcpServers" in cfg
    assert "version" in cfg
    assert cfg.get("version") == "1.0"
    assert cfg.get("nonexistent", "fallback") == "fallback"


def test_mcpx_config_dual_schema_normalization():
    # Populated using 'mcpServers' alias
    server_data = {
        "sqlite": {
            "name": "sqlite",
            "slug": "sqlite",
            "runtime": "uvx",
            "command": "uvx",
        }
    }
    cfg1 = McpxConfig.model_validate({"version": "1.0", "mcpServers": server_data})
    assert "sqlite" in cfg1.servers
    assert cfg1.servers["sqlite"].slug == "sqlite"

    # Populated using both 'servers' and 'mcpServers' (servers takes precedence on conflict)
    cfg2 = McpxConfig.model_validate({
        "version": "1.0",
        "mcpServers": {
            "git": {"name": "git", "slug": "git", "runtime": "uvx", "command": "uvx"},
            "sqlite": {"name": "old-sqlite", "slug": "sqlite", "runtime": "uvx", "command": "uvx"},
        },
        "servers": {
            "sqlite": {"name": "new-sqlite", "slug": "sqlite", "runtime": "uvx", "command": "uvx"},
        },
    })
    assert "git" in cfg2.servers
    assert "sqlite" in cfg2.servers
    assert cfg2.servers["sqlite"].name == "new-sqlite"


def test_mcpx_config_to_dict_format():
    server = InstalledServer(name="sqlite", slug="sqlite", runtime="uvx", command="uvx")
    cfg = McpxConfig(version="1.0", servers={"sqlite": server})
    d = cfg.to_dict()
    assert d["version"] == "1.0"
    assert "sqlite" in d["servers"]
    assert d["servers"]["sqlite"]["slug"] == "sqlite"


# =============================================================================
# 3. ConfigManager Persistence & Resilience Tests
# =============================================================================

def test_config_manager_load_missing_file_returns_empty_config(tmp_path):
    missing_path = tmp_path / "does_not_exist" / "config.json"
    mgr = ConfigManager(config_file=missing_path)
    cfg = mgr.load()
    assert cfg.version == "1.0"
    assert cfg.servers == {}


def test_config_manager_load_empty_or_whitespace_file_returns_empty_config(tmp_path):
    empty_file = tmp_path / "empty_config.json"
    empty_file.write_text("   \n  \t  ", encoding="utf-8")
    mgr = ConfigManager(config_file=empty_file)
    cfg = mgr.load()
    assert cfg.version == "1.0"
    assert cfg.servers == {}


def test_config_manager_load_corrupted_json_raises_config_corrupted_error(tmp_path):
    corrupt_file = tmp_path / "corrupted.json"
    corrupt_file.write_text("{this is clearly not json", encoding="utf-8")
    mgr = ConfigManager(config_file=corrupt_file)

    with pytest.raises(ConfigCorruptedError) as exc_info:
        mgr.load()
    assert exc_info.value.exit_code == 1
    assert "Malformed JSON" in exc_info.value.details or "corrupted" in str(exc_info.value).lower()
    assert exc_info.value.suggestion is not None


def test_config_manager_load_non_dict_root_raises_config_corrupted_error(tmp_path):
    array_file = tmp_path / "array.json"
    array_file.write_text('["not", "a", "dict"]', encoding="utf-8")
    mgr = ConfigManager(config_file=array_file)

    with pytest.raises(ConfigCorruptedError) as exc_info:
        mgr.load()
    assert "must be a JSON object" in exc_info.value.details


def test_config_manager_load_legacy_list_and_inferred_runtime(tmp_path):
    list_file = tmp_path / "legacy_list.json"
    content = {
        "version": "1.0",
        "servers": [
            {"name": "fetch", "command": "uvx", "args": ["mcp-server-fetch"]},
            {"name": "docker-test", "command": "docker", "args": ["run"]},
            {"name": "default-test", "command": "custom-cmd"},
        ],
    }
    list_file.write_text(json.dumps(content), encoding="utf-8")
    mgr = ConfigManager(config_file=list_file)
    cfg = mgr.load()

    assert len(cfg.servers) == 3
    assert cfg.servers["fetch"].runtime == "uvx"
    assert cfg.servers["docker-test"].runtime == "docker"
    assert cfg.servers["default-test"].runtime == "npx"


def test_config_manager_atomic_save_and_backup(tmp_path):
    config_path = tmp_path / "sub_dir" / "config.json"
    mgr = ConfigManager(config_file=config_path)

    # 1. First save auto-creates parent directory
    cfg1 = McpxConfig(
        version="1.0",
        servers={"srv1": InstalledServer(name="srv1", slug="srv1", command="npx")},
    )
    mgr.save(cfg1)
    assert config_path.is_file()

    # 2. Second save updates file and creates .bak copy of original
    cfg2 = McpxConfig(
        version="1.0",
        servers={
            "srv1": InstalledServer(name="srv1", slug="srv1", command="npx"),
            "srv2": InstalledServer(name="srv2", slug="srv2", command="uvx"),
        },
    )
    mgr.save(cfg2)

    bak_path = config_path.with_suffix(".json.bak")
    assert bak_path.is_file()

    # Verify backup has 1 server, and new file has 2 servers
    bak_data = json.loads(bak_path.read_text(encoding="utf-8"))
    new_data = json.loads(config_path.read_text(encoding="utf-8"))
    assert len(bak_data["servers"]) == 1
    assert len(new_data["servers"]) == 2


def test_config_manager_add_get_remove_and_has_server(tmp_path):
    config_path = tmp_path / "config.json"
    mgr = ConfigManager(config_file=config_path)

    server = InstalledServer(name="Git Server", slug="git", command="uvx")
    mgr.add_server(server)

    assert mgr.has_server("git")
    assert mgr.has_server("GIT")  # case-insensitive
    assert not mgr.has_server("unknown")

    retrieved = mgr.get_server("git")
    assert retrieved is not None
    assert retrieved.name == "Git Server"

    # Remove server
    assert mgr.remove_server("git") is True
    assert mgr.has_server("git") is False
    assert mgr.remove_server("git") is False


# =============================================================================
# 4. ServerManager Lifecycle Operations Tests
# =============================================================================

def test_server_manager_install_success_and_merge(tmp_path):
    config_path = tmp_path / "config.json"
    config_mgr = ConfigManager(config_file=config_path)
    manager = ServerManager(config_mgr=config_mgr)

    installed = manager.install(
        slug="sqlite",
        custom_args=["--custom-flag", "val"],
        custom_env={"CUSTOM_KEY": "CUSTOM_VAL"},
    )
    assert installed.slug == "sqlite"
    assert "--custom-flag" in installed.args
    assert installed.env.get("CUSTOM_KEY") == "CUSTOM_VAL"
    assert installed.installed_at != ""

    # Verify persisted in config
    saved = config_mgr.get_server("sqlite")
    assert saved is not None
    assert saved.slug == "sqlite"


def test_server_manager_install_empty_slug_raises_mcpx_error(tmp_path):
    manager = ServerManager(config_mgr=ConfigManager(config_file=tmp_path / "config.json"))
    with pytest.raises(McpxError) as exc_info:
        manager.install(slug="   ")
    assert "cannot be empty" in str(exc_info.value).lower()


def test_server_manager_install_unknown_server_with_typo_suggestion(tmp_path):
    manager = ServerManager(config_mgr=ConfigManager(config_file=tmp_path / "config.json"))
    with pytest.raises(ServerNotFoundError) as exc_info:
        manager.install(slug="sqlit")  # Typo for sqlite
    assert "sqlit" in exc_info.value.server_name
    assert "sqlite" in exc_info.value.suggestion


def test_server_manager_install_duplicate_without_force_fails(tmp_path):
    manager = ServerManager(config_mgr=ConfigManager(config_file=tmp_path / "config.json"))
    manager.install(slug="sqlite")

    with pytest.raises(ServerAlreadyInstalledError) as exc_info:
        manager.install(slug="sqlite", force=False)
    assert "already installed" in str(exc_info.value).lower()


def test_server_manager_install_duplicate_with_force_succeeds(tmp_path):
    config_mgr = ConfigManager(config_file=tmp_path / "config.json")
    manager = ServerManager(config_mgr=config_mgr)

    manager.install(slug="sqlite", custom_env={"A": "1"})
    # Reinstall with force
    updated = manager.install(slug="sqlite", custom_env={"A": "2", "B": "3"}, force=True)
    assert updated.env["A"] == "2"
    assert updated.env["B"] == "3"


def test_server_manager_remove_success_and_case_insensitivity(tmp_path):
    config_mgr = ConfigManager(config_file=tmp_path / "config.json")
    manager = ServerManager(config_mgr=config_mgr)

    manager.install(slug="sqlite")
    assert config_mgr.has_server("sqlite")

    # Case-insensitive remove
    removed = manager.remove("SQLITE")
    assert removed is True
    assert not config_mgr.has_server("sqlite")


def test_server_manager_remove_uninstalled_without_force_raises_error(tmp_path):
    manager = ServerManager(config_mgr=ConfigManager(config_file=tmp_path / "config.json"))
    with pytest.raises(ServerNotInstalledError) as exc_info:
        manager.remove("sqlite", force=False)
    assert "sqlite" in str(exc_info.value).lower()


def test_server_manager_remove_uninstalled_with_force_is_idempotent(tmp_path):
    manager = ServerManager(config_mgr=ConfigManager(config_file=tmp_path / "config.json"))
    # Does not raise, returns False
    result = manager.remove("sqlite", force=True)
    assert result is False


def test_server_manager_remove_empty_slug_raises_error(tmp_path):
    manager = ServerManager(config_mgr=ConfigManager(config_file=tmp_path / "config.json"))
    with pytest.raises(McpxError):
        manager.remove("")


def test_server_manager_uninstall_alias_parity(tmp_path):
    config_mgr = ConfigManager(config_file=tmp_path / "config.json")
    manager = ServerManager(config_mgr=config_mgr)

    manager.install(slug="sqlite")
    assert manager.uninstall("sqlite") is True
    assert not config_mgr.has_server("sqlite")


def test_server_manager_list_installed(tmp_path):
    manager = ServerManager(config_mgr=ConfigManager(config_file=tmp_path / "config.json"))
    assert manager.list_installed() == []

    manager.install(slug="sqlite")
    manager.install(slug="git")

    installed = manager.list_installed()
    slugs = [s.slug for s in installed]
    assert "sqlite" in slugs
    assert "git" in slugs


def test_server_manager_get_info(tmp_path):
    manager = ServerManager(config_mgr=ConfigManager(config_file=tmp_path / "config.json"))

    # 1. Uninstalled server
    s_def, s_inst = manager.get_info("sqlite")
    assert s_def is not None
    assert s_def.slug == "sqlite"
    assert s_inst is None

    # 2. Installed server
    manager.install(slug="sqlite")
    s_def, s_inst = manager.get_info("sqlite")
    assert s_def is not None
    assert s_inst is not None
    assert s_inst.slug == "sqlite"

    # 3. Nonexistent server
    s_def, s_inst = manager.get_info("totally-fake-server-name")
    assert s_def is None
    assert s_inst is None


# =============================================================================
# 5. CLI & UI Integration Tests
# =============================================================================

def test_cli_install_rejects_empty_key_in_env_flag(runner):
    # Missing key before =
    res1 = runner.invoke(app, ["install", "sqlite", "--env", "=secret_value"])
    assert res1.exit_code == 1
    assert "KEY=VALUE" in res1.stdout or "invalid" in res1.stdout.lower()

    # Whitespace key before =
    res2 = runner.invoke(app, ["install", "sqlite", "--env", "   =secret_value"])
    assert res2.exit_code == 1
    assert "KEY=VALUE" in res2.stdout or "invalid" in res2.stdout.lower()


def test_cli_uninstall_and_remove_equivalence(runner):
    # Install server
    runner.invoke(app, ["install", "sqlite"])

    # Uninstall via 'uninstall' command
    res = runner.invoke(app, ["uninstall", "sqlite"])
    assert res.exit_code == 0
    assert "removed successfully" in res.stdout.lower()

    # Verify empty list
    list_res = runner.invoke(app, ["list"])
    assert "No MCP servers are currently installed" in list_res.stdout


def test_cli_list_masks_secrets_and_json_mode(runner):
    runner.invoke(
        app,
        [
            "install",
            "brave-search",
            "--env",
            "BRAVE_API_KEY=my_super_secret_token_12345",
        ],
    )

    # Human table mode: secrets masked
    res_table = runner.invoke(app, ["list"], env={"COLUMNS": "120"})
    assert res_table.exit_code == 0
    assert "my_super_secret_token_12345" not in res_table.stdout
    assert "****" in res_table.stdout
    assert "BRAVE_API_KEY" in res_table.stdout or "brave-search" in res_table.stdout

    # Machine JSON mode: valid pure JSON with unmasked credentials for agent execution
    res_json = runner.invoke(app, ["list", "--json"])
    assert res_json.exit_code == 0
    data = json.loads(res_json.stdout)
    assert "brave-search" in data["servers"]
    assert data["servers"]["brave-search"]["env"]["BRAVE_API_KEY"] == "my_super_secret_token_12345"


def test_cli_info_masks_installed_env_secrets(runner):
    runner.invoke(
        app,
        [
            "install",
            "brave-search",
            "--env",
            "BRAVE_API_KEY=my_super_secret_token_12345",
        ],
    )

    res = runner.invoke(app, ["info", "brave-search"])
    assert res.exit_code == 0
    assert "Currently Installed" in res.stdout
    assert "my_super_secret_token_12345" not in res.stdout
    assert "********" in res.stdout
