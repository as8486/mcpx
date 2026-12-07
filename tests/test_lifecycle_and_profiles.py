"""Tests for runner, stash/pop, importer, profiles, wizard, config editor, doctor, and CI files."""

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from mcpx.cli import app
from mcpx.config import ConfigManager, InstalledServer, McpxConfig
from mcpx.exceptions import McpxError, ServerNotFoundError, ServerNotInstalledError
from mcpx.exporters.claude import ClaudeExporter
from mcpx.importer import ImportResult, import_from_agent, import_from_file
from mcpx.manager import ServerManager
from mcpx.runner import resolve_run_target, run_server
from mcpx.skill import get_skill_doc
from mcpx.wizard import PRESETS, run_init_wizard


# =============================================================================
# Direct server execution (mcpx run)
# =============================================================================

def test_resolve_run_target_installed(tmp_path: Path):
    cm = ConfigManager(tmp_path / "config.json")
    cm.add_server(
        InstalledServer(
            name="custom-srv",
            slug="custom-srv",
            command="node",
            runtime="npx",
            args=["index.js"],
            env={"PORT": "8080"},
        )
    )
    cmd, runtime, args, env = resolve_run_target("custom-srv", config_mgr=cm)
    assert cmd == "node"
    assert runtime == "npx"
    assert args == ["index.js"]
    assert env.get("PORT") == "8080"


def test_resolve_run_target_registry(tmp_path: Path):
    cm = ConfigManager(tmp_path / "config.json")
    cmd, runtime, args, env = resolve_run_target("sqlite", config_mgr=cm)
    assert cmd == "uvx"
    assert runtime == "uvx"
    assert "mcp-server-sqlite" in args


def test_resolve_run_target_not_found(tmp_path: Path):
    cm = ConfigManager(tmp_path / "config.json")
    with pytest.raises(ServerNotFoundError) as exc_info:
        resolve_run_target("nonexistent-srv-xyz", config_mgr=cm)
    assert "nonexistent-srv-xyz" in str(exc_info.value)


def test_run_server_invocation(tmp_path: Path):
    cm = ConfigManager(tmp_path / "config.json")
    cm.add_server(
        InstalledServer(
            name="echo-srv",
            slug="echo-srv",
            command=sys.executable,
            runtime="uvx",
            args=["-c", "print('hello from runner')"],
        )
    )
    with patch("subprocess.Popen") as mock_popen:
        mock_proc = MagicMock()
        mock_proc.wait.return_value = 0
        mock_popen.return_value = mock_proc

        ret = run_server("echo-srv", custom_args=["--extra"], custom_env={"FOO": "BAR"}, config_mgr=cm)
        assert ret == 0
        mock_popen.assert_called_once()
        cmd_called = mock_popen.call_args[0][0]
        assert sys.executable in cmd_called[0]
        assert "--extra" in cmd_called
        env_called = mock_popen.call_args[1]["env"]
        assert env_called["FOO"] == "BAR"


def test_run_server_timeout(tmp_path: Path):
    cm = ConfigManager(tmp_path / "config.json")
    cm.add_server(
        InstalledServer(
            name="sleep-srv",
            slug="sleep-srv",
            command="python",
            runtime="uvx",
            args=["-c", "import time; time.sleep(10)"],
        )
    )
    with patch("subprocess.Popen") as mock_popen:
        mock_proc = MagicMock()
        mock_proc.wait.side_effect = subprocess.TimeoutExpired(cmd="sleep", timeout=1.0)
        mock_popen.return_value = mock_proc

        with pytest.raises(McpxError) as exc_info:
            run_server("sleep-srv", timeout=1.0, config_mgr=cm)
        assert "timed out after 1.0 seconds" in str(exc_info.value)
        mock_proc.terminate.assert_called_once()


def test_cli_run_command(runner: CliRunner):
    runner.invoke(app, ["install", "sqlite"])
    with patch("mcpx.runner.run_server", return_value=0) as mock_run:
        res = runner.invoke(app, ["run", "sqlite", "-e", "TEST_KEY=123", "-a", "--db-path", "-a", "mydb.db"])
        assert res.exit_code == 0
        mock_run.assert_called_once_with(
            server_name="sqlite",
            custom_args=["--db-path", "mydb.db"],
            custom_env={"TEST_KEY": "123"},
            timeout=None,
        )


def test_cli_run_invalid_env_format(runner: CliRunner):
    res = runner.invoke(app, ["run", "sqlite", "-e", "INVALID_NO_EQUALS"])
    assert res.exit_code == 1
    assert "KEY=VALUE" in res.output


# =============================================================================
# Stash and pop
# =============================================================================

def test_stash_and_pop_lifecycle(tmp_path: Path):
    cm = ConfigManager(tmp_path / "config.json")
    srv = InstalledServer(name="git", slug="git", command="uvx", args=["mcp-server-git"])
    cm.add_server(srv)

    loaded = cm.get_server("git")
    assert loaded is not None
    assert loaded.enabled is True

    # Stash
    assert cm.stash("git") is True
    stashed = cm.get_server("git")
    assert stashed.enabled is False

    # Pop
    assert cm.pop("git") is True
    popped = cm.get_server("git")
    assert popped.enabled is True


def test_stash_non_installed_raises(tmp_path: Path):
    cm = ConfigManager(tmp_path / "config.json")
    with pytest.raises(ServerNotInstalledError):
        cm.stash("non-installed")
    with pytest.raises(ServerNotInstalledError):
        cm.pop("non-installed")


def test_exporter_omits_stashed_servers(tmp_path: Path):
    cm = ConfigManager(tmp_path / "config.json")
    s1 = InstalledServer(name="active-srv", slug="active-srv", command="uvx", args=["a"], enabled=True)
    s2 = InstalledServer(name="stashed-srv", slug="stashed-srv", command="uvx", args=["b"], enabled=False)
    cm.add_server(s1)
    cm.add_server(s2)

    exporter = ClaudeExporter()
    exported = exporter.format_config(cm.load().servers)
    assert "active-srv" in exported["mcpServers"]
    assert "stashed-srv" not in exported["mcpServers"]

    # Test merge_config preserves custom servers but cleans stashed ones
    existing = {
        "mcpServers": {
            "active-srv": {"command": "uvx", "args": ["old"]},
            "stashed-srv": {"command": "uvx", "args": ["old"]},
            "custom-unknown": {"command": "custom", "args": []},
        }
    }
    merged = exporter.merge_config(existing, cm.load().servers)
    assert "active-srv" in merged["mcpServers"]
    assert "stashed-srv" not in merged["mcpServers"]
    assert "custom-unknown" in merged["mcpServers"]


def test_cli_stash_and_pop(runner: CliRunner):
    runner.invoke(app, ["install", "sqlite"])
    res_stash = runner.invoke(app, ["stash", "sqlite"])
    assert res_stash.exit_code == 0
    assert "stashed (disabled)" in res_stash.output

    # List shows stashed
    res_list = runner.invoke(app, ["list"])
    assert res_list.exit_code == 0
    assert "stashed" in res_list.output

    # Pop
    res_pop = runner.invoke(app, ["pop", "sqlite"])
    assert res_pop.exit_code == 0
    assert "popped (enabled)" in res_pop.output

    # List shows active
    res_list2 = runner.invoke(app, ["list"])
    assert "active" in res_list2.output


# =============================================================================
# IDE configuration importer
# =============================================================================

def test_import_from_file_with_registry_matching(tmp_path: Path):
    cm = ConfigManager(tmp_path / "config.json")
    ide_config = tmp_path / "external_mcp.json"
    ide_config.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "my-postgres": {
                        "command": "npx",
                        "args": ["-y", "@modelcontextprotocol/server-postgres", "postgresql://localhost/db"],
                        "env": {"DEBUG": "true"},
                    },
                    "custom-tool": {
                        "command": "python",
                        "args": ["server.py"],
                        "env": {"API_KEY": "secret"},
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    res = import_from_file(ide_config, config_mgr=cm)
    assert res.total_count == 2
    assert "postgres" in res.imported  # Correlated with registry slug
    assert "custom-tool" in res.imported

    loaded_pg = cm.get_server("postgres")
    assert loaded_pg is not None
    assert loaded_pg.env.get("DEBUG") == "true"

    loaded_custom = cm.get_server("custom-tool")
    assert loaded_custom is not None
    assert loaded_custom.runtime == "uvx"


def test_import_from_file_updates_existing(tmp_path: Path):
    cm = ConfigManager(tmp_path / "config.json")
    cm.add_server(InstalledServer(name="git", slug="git", command="uvx", args=["old-arg"]))

    ide_config = tmp_path / "mcp.json"
    ide_config.write_text(
        json.dumps({"mcpServers": {"git": {"command": "uvx", "args": ["new-arg"]}}}),
        encoding="utf-8",
    )

    res = import_from_file(ide_config, config_mgr=cm)
    assert "git" in res.updated
    assert cm.get_server("git").args == ["new-arg"]


def test_cli_import_file(runner: CliRunner, tmp_path: Path):
    cfg_file = tmp_path / "claude.json"
    cfg_file.write_text(
        json.dumps({"mcpServers": {"sqlite": {"command": "uvx", "args": ["mcp-server-sqlite"]}}}),
        encoding="utf-8",
    )
    res = runner.invoke(app, ["import", "--file", str(cfg_file)])
    assert res.exit_code == 0
    assert "Import complete" in res.output
    assert "sqlite" in res.output


# =============================================================================
# Profile management
# =============================================================================

def test_profile_config_manager(tmp_path: Path):
    cm = ConfigManager(tmp_path / "config.json")
    cm.create_profile("work")
    assert "work" in cm.list_profiles()

    added = cm.add_to_profile("work", ["github", "postgres", "github"])
    assert added == ["github", "postgres"]  # Deduplicated

    removed = cm.remove_from_profile("work", ["github"])
    assert removed == ["github"]
    assert cm.list_profiles()["work"] == ["postgres"]

    cm.set_active_profile("work")
    assert cm.get_active_profile() == "work"

    cm.set_active_profile("default")
    assert cm.get_active_profile() is None

    assert cm.delete_profile("work") is True
    assert "work" not in cm.list_profiles()


def test_profile_filtering_list_and_export(tmp_path: Path):
    cm = ConfigManager(tmp_path / "config.json")
    mgr = ServerManager(config_mgr=cm)

    s1 = InstalledServer(name="github", slug="github", command="npx")
    s2 = InstalledServer(name="sqlite", slug="sqlite", command="uvx")
    cm.add_server(s1)
    cm.add_server(s2)

    cm.create_profile("dev")
    cm.add_to_profile("dev", ["github"])
    cm.set_active_profile("dev")

    # Filtered list
    filtered = mgr.list_installed()
    assert len(filtered) == 1
    assert filtered[0].slug == "github"

    # All servers override
    all_servers = mgr.list_installed(all_servers=True)
    assert len(all_servers) == 2


def test_cli_profile_workflow(runner: CliRunner):
    runner.invoke(app, ["install", "sqlite"])
    runner.invoke(app, ["install", "git"])

    # Create profile
    res1 = runner.invoke(app, ["profile", "create", "backend"])
    assert res1.exit_code == 0
    assert "created" in res1.output

    # Add server to profile
    res2 = runner.invoke(app, ["profile", "add", "backend", "sqlite"])
    assert res2.exit_code == 0
    assert "Added 1 servers" in res2.output

    # List profiles
    res3 = runner.invoke(app, ["profile", "list"])
    assert res3.exit_code == 0
    assert "backend" in res3.output

    # Use profile
    res4 = runner.invoke(app, ["profile", "use", "backend"])
    assert res4.exit_code == 0
    assert "Switched to profile 'backend'" in res4.output

    # Current profile
    res5 = runner.invoke(app, ["profile", "current"])
    assert "backend" in res5.output

    # List filtered by active profile
    res_list = runner.invoke(app, ["list"])
    assert "sqlite" in res_list.output
    assert "git" not in res_list.output

    # Clear profile
    res_clear = runner.invoke(app, ["profile", "use", "none"])
    assert "Active profile cleared" in res_clear.output

    # Remove profile
    res_del = runner.invoke(app, ["profile", "remove", "backend"])
    assert "deleted" in res_del.output


# =============================================================================
# Project setup wizard and presets
# =============================================================================

def test_preset_definitions():
    assert "fullstack" in PRESETS
    assert "data-eng" in PRESETS
    assert "devops" in PRESETS
    assert "minimal" in PRESETS
    assert set(PRESETS["minimal"]["servers"]) == {"filesystem", "git"}


def test_run_init_wizard_non_interactive(tmp_path: Path):
    cm = ConfigManager(tmp_path / "config.json")
    installed = run_init_wizard(
        preset="minimal",
        interactive=False,
        config_mgr=cm,
    )
    assert "filesystem" in installed
    assert "git" in installed
    assert cm.has_server("filesystem")
    assert cm.has_server("git")


def test_run_init_wizard_invalid_preset(tmp_path: Path):
    cm = ConfigManager(tmp_path / "config.json")
    with pytest.raises(McpxError) as exc_info:
        run_init_wizard(preset="non-existent-preset", interactive=False, config_mgr=cm)
    assert "Unknown preset" in str(exc_info.value)


def test_cli_init_command(runner: CliRunner):
    res = runner.invoke(app, ["init", "--preset", "minimal", "--yes"])
    assert res.exit_code == 0
    assert "Setup Complete" in res.output


# =============================================================================
# Inline configuration editor
# =============================================================================

def test_config_manager_update_server(tmp_path: Path):
    cm = ConfigManager(tmp_path / "config.json")
    cm.add_server(
        InstalledServer(
            name="test-srv",
            slug="test-srv",
            command="node",
            args=["--port", "3000"],
            env={"A": "1", "B": "2"},
        )
    )

    updated = cm.update_server(
        slug="test-srv",
        set_env={"B": "3", "C": "4"},
        remove_env=["A"],
        add_args=["--verbose"],
        remove_args=["--port"],
    )
    assert updated.env == {"B": "3", "C": "4"}
    assert updated.args == ["3000", "--verbose"]


def test_cli_config_view_and_mutate(runner: CliRunner):
    runner.invoke(app, ["install", "sqlite"])

    # View
    res_view = runner.invoke(app, ["config", "sqlite"])
    assert res_view.exit_code == 0
    assert "sqlite" in res_view.output

    # JSON view
    res_json = runner.invoke(app, ["config", "sqlite", "--json"])
    assert res_json.exit_code == 0
    data = json.loads(res_json.output)
    assert data["slug"] == "sqlite"

    # Mutate
    res_mut = runner.invoke(
        app,
        ["config", "sqlite", "--set-env", "CUSTOM_VAR=hello", "--add-arg", "--readonly"],
    )
    assert res_mut.exit_code == 0
    assert "Updated configuration for 'sqlite'" in res_mut.output

    # Verify mutation
    res_check = runner.invoke(app, ["config", "sqlite", "--json"])
    check_data = json.loads(res_check.output)
    assert check_data["env"]["CUSTOM_VAR"] == "hello"
    assert "--readonly" in check_data["args"]


# =============================================================================
# Deep health diagnostics (mcpx doctor --deep)
# =============================================================================

def test_cli_doctor_basic(runner: CliRunner):
    res = runner.invoke(app, ["doctor"])
    assert res.exit_code == 0
    assert "System Health & Diagnostics" in res.output


def test_cli_doctor_deep(runner: CliRunner):
    runner.invoke(app, ["install", "sqlite"])
    res = runner.invoke(app, ["doctor", "--deep"])
    assert res.exit_code == 0
    assert "Installed Server Health Diagnostics:" in res.output
    assert "sqlite" in res.output


# =============================================================================
# Shell completions and mcpx skill
# =============================================================================

def test_skill_document_structure():
    doc = get_skill_doc()
    assert doc.startswith("---\nname: mcpx\n")
    assert "mcpx search" in doc
    assert "mcpx run" in doc
    assert "mcpx stash" in doc
    assert "mcpx profile" in doc
    assert "mcpx init" in doc


def test_cli_skill_command(runner: CliRunner):
    res = runner.invoke(app, ["skill"])
    assert res.exit_code == 0
    assert "name: mcpx" in res.output


def test_cli_skill_option(runner: CliRunner):
    res = runner.invoke(app, ["--skill"])
    assert res.exit_code == 0
    assert "name: mcpx" in res.output


def test_cli_help_skill_command(runner: CliRunner):
    res = runner.invoke(app, ["help", "--skill"])
    assert res.exit_code == 0
    assert "name: mcpx" in res.output


# =============================================================================
# Release workflows and community files
# =============================================================================

def test_community_and_ci_files_exist():
    root = Path(__file__).resolve().parent.parent
    assert (root / ".github" / "workflows" / "ci.yml").is_file()
    assert (root / ".github" / "workflows" / "release.yml").is_file()
    assert (root / "CONTRIBUTING.md").is_file()
    assert (root / "LICENSE").is_file()
    assert (root / "README.md").is_file()


# =============================================================================
# Additional Edge Case & Regression Tests
# =============================================================================

def test_resolve_run_target_default_args_and_custom_args(tmp_path: Path):
    cm = ConfigManager(tmp_path / "config.json")
    # 1. Uninstalled: default_args should be included when custom_args is None
    cmd, runtime, args, env = resolve_run_target("sqlite", custom_args=None, config_mgr=cm)
    assert "--db-path" in args
    assert "test.db" in args

    # 2. Uninstalled: custom_args overrides/replaces default_args
    cmd, runtime, args, env = resolve_run_target(
        "sqlite", custom_args=["--db-path", "custom.db"], config_mgr=cm
    )
    assert "test.db" not in args
    assert "custom.db" in args

    # 3. Empty server name raises error
    with pytest.raises(McpxError):
        resolve_run_target("", config_mgr=cm)


def test_cli_config_json_mutation_clean_stdout(runner: CliRunner):
    runner.invoke(app, ["install", "sqlite"])
    res = runner.invoke(app, ["config", "sqlite", "--set-env", "JSON_TEST_KEY=123", "--json"])
    assert res.exit_code == 0
    # Must be 100% valid JSON without rich headers or success panels
    data = json.loads(res.output.strip())
    assert data["env"]["JSON_TEST_KEY"] == "123"


def test_cli_help_subcommands(runner: CliRunner):
    # Subcommand help
    res_install = runner.invoke(app, ["help", "install"])
    assert res_install.exit_code == 0
    assert "Install an MCP server" in res_install.output

    res_profile = runner.invoke(app, ["help", "profile"])
    assert res_profile.exit_code == 0
    assert "Manage server profiles" in res_profile.output

    # Unknown command help
    res_unknown = runner.invoke(app, ["help", "nonexistent-cmd"])
    assert res_unknown.exit_code == 1
    assert "Unknown command" in res_unknown.output


def test_doctor_deep_package_name_resolution(runner: CliRunner, tmp_path: Path):
    # Test that an npx server with -y args resolves package name instead of '-y'
    cm = ConfigManager(tmp_path / "config.json")
    cm.add_server(
        InstalledServer(
            name="postgres",
            slug="postgres",
            runtime="npx",
            command="npx",
            args=["-y", "@modelcontextprotocol/server-postgres", "postgresql://localhost/db"],
        )
    )
    with patch("mcpx.config.ConfigManager", return_value=cm), \
         patch("mcpx.manager.verify_package_exists", return_value=True) as mock_verify:
        res = runner.invoke(app, ["doctor", "--deep"])
        assert res.exit_code == 0
        assert "postgres" in res.output
        assert "OK (verified)" in res.output
        # Verify it checked the package name and NOT '-y'
        mock_verify.assert_called_with("npx", "@modelcontextprotocol/server-postgres")


def test_config_manager_profile_purging(tmp_path: Path):
    cm = ConfigManager(tmp_path / "config.json")
    cm.add_server(InstalledServer(name="srv1", slug="srv1", command="uvx"))
    cm.create_profile("myprofile")
    # Manually introduce duplicate slugs in profile to test thorough purge
    cfg = cm.load()
    cfg.profiles["myprofile"] = ["srv1", "srv1", "srv2"]
    cm.save(cfg)

    # remove_server should purge all instances of srv1
    assert cm.remove_server("srv1") is True
    assert "srv1" not in cm.load().profiles["myprofile"]
    assert cm.load().profiles["myprofile"] == ["srv2"]


def test_importer_display_name_and_command_fallback(tmp_path: Path):
    cm = ConfigManager(tmp_path / "config.json")
    ide_config = tmp_path / "custom_mcp.json"
    ide_config.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "PostgreSQL Database": {
                        "command": "",
                        "args": ["postgresql://localhost/db"],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    res = import_from_file(ide_config, config_mgr=cm)
    assert "postgres" in res.imported
    pg_srv = cm.get_server("postgres")
    assert pg_srv is not None
    assert pg_srv.command == "npx"  # Fallback to catalog command


def test_init_wizard_invalid_agent_raises(tmp_path: Path):
    cm = ConfigManager(tmp_path / "config.json")
    with pytest.raises(McpxError):
        run_init_wizard(
            preset="minimal",
            agent="unsupported-agent-xyz",
            interactive=False,
            config_mgr=cm,
        )

