import json
import os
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


# =============================================================================
# 1. CLI --env Flag Fuzzing
# =============================================================================

def test_fuzz_env_multiple_equals_signs(runner: CliRunner):
    res = runner.invoke(app, ["install", "sqlite", "--env", "CONN_STR=host=127.0.0.1;port=5432;db=test", "--force"])
    assert res.exit_code == 0
    cfg = ConfigManager().load()
    assert cfg.servers["sqlite"].env["CONN_STR"] == "host=127.0.0.1;port=5432;db=test"


def test_fuzz_env_keys_with_spaces(runner: CliRunner):
    res = runner.invoke(app, ["install", "sqlite", "--env", "KEY WITH SPACES=my_value", "--force"])
    assert res.exit_code == 0
    cfg = ConfigManager().load()
    assert cfg.servers["sqlite"].env["KEY WITH SPACES"] == "my_value"


def test_fuzz_env_missing_value(runner: CliRunner):
    res = runner.invoke(app, ["install", "sqlite", "--env", "EMPTY_VAL=", "--force"])
    assert res.exit_code == 0
    cfg = ConfigManager().load()
    assert cfg.servers["sqlite"].env["EMPTY_VAL"] == ""


@pytest.mark.parametrize("invalid_env", [
    "",
    "   ",
    "NO_EQUALS_SIGN",
    "=VALUE_WITHOUT_KEY",
    "   =VALUE_WITH_WHITESPACE_KEY",
])
def test_fuzz_env_invalid_formats(runner: CliRunner, invalid_env: str):
    res = runner.invoke(app, ["install", "sqlite", "--env", invalid_env, "--force"])
    assert res.exit_code == 1
    assert "Environment variable must be in KEY=VALUE format" in res.output


def test_fuzz_env_unicode_and_emojis(runner: CliRunner):
    res = runner.invoke(
        app,
        [
            "install",
            "sqlite",
            "--env", "API_🔑=ROCKET_🚀",
            "--env", "LANG_日本語=こんにちは世界",
            "--env", "ARABIC_مرحبا=العالم",
            "--force",
        ],
    )
    assert res.exit_code == 0
    cfg = ConfigManager().load()
    assert cfg.servers["sqlite"].env["API_🔑"] == "ROCKET_🚀"
    assert cfg.servers["sqlite"].env["LANG_日本語"] == "こんにちは世界"
    assert cfg.servers["sqlite"].env["ARABIC_مرحبا"] == "العالم"


def test_fuzz_env_injection_strings(runner: CliRunner):
    injection_val = "$(rm -rf /)&calc.exe|whoami;cat /etc/passwd"
    res = runner.invoke(app, ["install", "sqlite", "--env", f"CMD={injection_val}", "--force"])
    assert res.exit_code == 0
    cfg = ConfigManager().load()
    assert cfg.servers["sqlite"].env["CMD"] == injection_val


def test_fuzz_env_long_values(runner: CliRunner):
    long_val = "x" * 20000
    res = runner.invoke(app, ["install", "sqlite", "--env", f"LONG_KEY={long_val}", "--force"])
    assert res.exit_code == 0
    cfg = ConfigManager().load()
    assert cfg.servers["sqlite"].env["LONG_KEY"] == long_val


def test_fuzz_env_many_flags(runner: CliRunner):
    args = ["install", "sqlite", "--force"]
    expected_env = {}
    for i in range(50):
        k = f"KEY_{i}"
        v = f"VAL_{i}"
        args.extend(["--env", f"{k}={v}"])
        expected_env[k] = v

    res = runner.invoke(app, args)
    assert res.exit_code == 0
    cfg = ConfigManager().load()
    for k, v in expected_env.items():
        assert cfg.servers["sqlite"].env[k] == v


# =============================================================================
# 2. CLI install and remove Argument Fuzzing
# =============================================================================

@pytest.mark.parametrize("hostile_slug", [
    "🚀-server-🔥",
    "日本語サーバー",
    "سيرفر_عربي",
    "$(rm -rf /)",
    "& calc.exe",
    "| whoami",
    "'; DROP TABLE servers; --",
    "<script>alert(1)</script>",
    "../../etc/passwd",
    "sqlite\x00corrupt",
    "sqlite\ncorrupt",
    "a" * 10000,
])
def test_fuzz_install_hostile_slugs(runner: CliRunner, hostile_slug: str):
    res = runner.invoke(app, ["install", hostile_slug])
    assert res.exit_code == 1
    assert "not found" in res.output.lower() or "invalid argument" in res.output.lower()


@pytest.mark.parametrize("empty_slug", [
    "",
    "   ",
    "\t\n",
])
def test_fuzz_install_empty_slug(runner: CliRunner, empty_slug: str):
    res = runner.invoke(app, ["install", empty_slug])
    assert res.exit_code == 1
    assert "cannot be empty" in res.output.lower()


@pytest.mark.parametrize("hostile_slug", [
    "nonexistent-🚀",
    "日本語-none",
    "$(calc.exe)",
    "& rm -rf /",
    "b" * 10000,
])
def test_fuzz_remove_uninstalled_hostile_slugs(runner: CliRunner, hostile_slug: str):
    # Without force -> error code 1
    res = runner.invoke(app, ["remove", hostile_slug])
    assert res.exit_code == 1
    assert "not currently installed" in res.output.lower()

    # With force -> exit code 0
    res_force = runner.invoke(app, ["remove", hostile_slug, "--force"])
    assert res_force.exit_code == 0
    assert "was not installed" in res_force.output.lower()


@pytest.mark.parametrize("empty_slug", [
    "",
    "   ",
    "\t\r\n",
])
def test_fuzz_remove_empty_slug(runner: CliRunner, empty_slug: str):
    res = runner.invoke(app, ["remove", empty_slug])
    assert res.exit_code == 1
    assert "cannot be empty" in res.output.lower()


def test_fuzz_remove_uninstall_alias(runner: CliRunner):
    runner.invoke(app, ["install", "sqlite", "--force"])
    res = runner.invoke(app, ["uninstall", "sqlite"])
    assert res.exit_code == 0
    assert "removed successfully" in res.output.lower()
    assert not ConfigManager().has_server("sqlite")


def test_fuzz_install_custom_args_hostile(runner: CliRunner):
    hostile_args = [
        "$(calc.exe)",
        "& echo pwned",
        "arg with spaces and 'quotes' and \"double\"",
        "🎉_unicode_arg",
        "x" * 10000,
    ]
    cmd = ["install", "sqlite", "--force"]
    for a in hostile_args:
        cmd.extend(["--arg", a])

    res = runner.invoke(app, cmd)
    assert res.exit_code == 0
    cfg = ConfigManager().load()
    installed = cfg.servers["sqlite"]
    for a in hostile_args:
        assert a in installed.args


# =============================================================================
# 3. Config Storage Roundtrips with Hostile Payloads
# =============================================================================

def test_hostile_server_roundtrip_storage():
    cm = ConfigManager()
    server = InstalledServer(
        name="🔥 Rocket Server 日本語",
        slug="rocket-🔥-日本語",
        runtime="uvx",
        command="$(calc.exe)",
        args=["--flag", "$(rm -rf /)", "arg\x00null", "z" * 10000],
        env={"KEY_🔑": "VAL_🚀", "EMPTY": "", "LONG": "v" * 10000, "INJ": "& calc.exe"},
        installed_at="2026-10-28T00:00:00Z",
    )
    cm.add_server(server)

    loaded = cm.load()
    retrieved = loaded.servers.get("rocket-🔥-日本語")
    assert retrieved is not None
    assert retrieved.name == "🔥 Rocket Server 日本語"
    assert retrieved.command == "$(calc.exe)"
    assert retrieved.args == ["--flag", "$(rm -rf /)", "arg\x00null", "z" * 10000]
    assert retrieved.env["KEY_🔑"] == "VAL_🚀"
    assert retrieved.env["EMPTY"] == ""
    assert retrieved.env["LONG"] == "v" * 10000
    assert retrieved.env["INJ"] == "& calc.exe"

    # Test removal
    removed = cm.remove_server("rocket-🔥-日本語")
    assert removed is True
    assert not cm.has_server("rocket-🔥-日本語")


# =============================================================================
# 4. config.json Corruption and Edge Cases
# =============================================================================

@pytest.mark.parametrize("non_dict_root", [
    "\"a raw string\"",
    "42",
    "-100",
    "3.14159",
    "1e10",
    "true",
    "false",
    "null",
    "[]",
    "[1, 2, 3]",
    "[\"a\", \"b\"]",
    "[{\"version\": \"1.0\"}]",
])
def test_fuzz_config_non_dict_roots(tmp_path: Path, non_dict_root: str):
    cfg_file = tmp_path / "corrupt_root.json"
    cfg_file.write_text(non_dict_root, encoding="utf-8")
    cm = ConfigManager(config_file=cfg_file)
    with pytest.raises(ConfigCorruptedError) as exc_info:
        cm.load()
    assert "JSON object" in str(exc_info.value) or "invalid JSON" in str(exc_info.value)


@pytest.mark.parametrize("corrupted_json", [
    "{\"version\": \"1.0\", \"servers\":",
    "{\"version\": \"1.0\", \"servers\": {\"sq",
    "{\"version\":",
    "{\"",
    "{",
    "[",
    "{'version': '1.0'}",
    "{version: \"1.0\"}",
    "{\"version\": \"1.0\", \"servers\": {},}",
    "{\"a\": 1} {\"b\": 2}",
    "{\"version\": undefined}",
    "{\"version\": True}",
])
def test_fuzz_config_syntax_corruptions(tmp_path: Path, corrupted_json: str):
    cfg_file = tmp_path / "corrupt_syntax.json"
    cfg_file.write_text(corrupted_json, encoding="utf-8")
    cm = ConfigManager(config_file=cfg_file)
    with pytest.raises(ConfigCorruptedError) as exc_info:
        cm.load()
    assert "syntax" in str(exc_info.value).lower() or "invalid json" in str(exc_info.value).lower()


def test_fuzz_config_empty_and_whitespace(tmp_path: Path):
    # Completely empty file
    f_empty = tmp_path / "empty.json"
    f_empty.write_text("", encoding="utf-8")
    cfg = ConfigManager(config_file=f_empty).load()
    assert cfg.version == "1.0"
    assert cfg.servers == {}

    # Whitespace only file
    f_white = tmp_path / "white.json"
    f_white.write_text("   \r\n\t  \n  ", encoding="utf-8")
    cfg2 = ConfigManager(config_file=f_white).load()
    assert cfg2.version == "1.0"
    assert cfg2.servers == {}


def test_fuzz_config_utf8_bom(tmp_path: Path):
    f_bom = tmp_path / "bom.json"
    f_bom.write_bytes(b"\xef\xbb\xbf{\"version\": \"1.0\", \"servers\": {}}")
    cm = ConfigManager(config_file=f_bom)
    # Python json.loads fails on UTF-8 BOM, resulting in ConfigCorruptedError
    with pytest.raises(ConfigCorruptedError) as exc_info:
        cm.load()
    assert "Unexpected UTF-8 BOM" in str(exc_info.value) or "invalid JSON" in str(exc_info.value)


def test_fuzz_config_binary_garbage_investigation(tmp_path: Path):
    """Verify ConfigManager.load() handles non-UTF-8 binary data cleanly."""
    f_bin = tmp_path / "garbage.bin"
    f_bin.write_bytes(b"\xff\xfe\x00\x80\xaa\xbb\xcc")
    cm = ConfigManager(config_file=f_bin)

    with pytest.raises((UnicodeDecodeError, ConfigCorruptedError)) as exc_info:
        cm.load()

    assert "utf-8" in str(exc_info.value).lower()


@pytest.mark.parametrize("corrupt_servers_field", [
    "\"a string instead of dict\"",
    "42",
    "true",
    "false",
    "[null, 123, \"str\"]",
    "{\"bad1\": \"not-a-dict\", \"bad2\": 42, \"bad3\": null}",
    "{\"bad_server\": {\"command\": null, \"args\": 999, \"env\": \"bad\"}}",
])
def test_fuzz_config_degraded_schema_graceful(tmp_path: Path, corrupt_servers_field: str):
    f = tmp_path / "degraded.json"
    f.write_text(f'{{"version": "1.0", "servers": {corrupt_servers_field}}}', encoding="utf-8")
    cm = ConfigManager(config_file=f)
    cfg = cm.load()
    assert isinstance(cfg.servers, dict)


# =============================================================================
# 5. CLI Rendering Under Adversarial Server States
# =============================================================================

def test_fuzz_cli_list_under_extreme_payloads(runner: CliRunner):
    cm = ConfigManager()
    cm.add_server(
        InstalledServer(
            name="🔥 Extreme Server 🚀",
            slug="extreme-server",
            runtime="npx",
            command="npx",
            args=["--long", "x" * 5000, "$(calc.exe)"],
            env={"SECRET": "top_secret_value", "EMPTY": "", "LONG": "y" * 5000},
            installed_at="2026-10-28T12:00:00Z",
        )
    )

    # Table output
    res = runner.invoke(app, ["list"])
    assert res.exit_code == 0
    # Env secret must be masked
    assert "top_secret_value" not in res.output
    assert "*" in res.output

    # JSON output
    res_json = runner.invoke(app, ["list", "--json"])
    assert res_json.exit_code == 0
    parsed = json.loads(res_json.output)
    assert "extreme-server" in parsed["servers"]
    assert parsed["servers"]["extreme-server"]["env"]["SECRET"] == "top_secret_value"


def test_fuzz_cli_list_on_binary_garbage(runner: CliRunner, tmp_path: Path, monkeypatch):
    """Verify CLI list handles non-UTF-8 binary bytes in config.json gracefully."""
    garbage_file = tmp_path / ".mcpx" / "config.json"
    garbage_file.parent.mkdir(parents=True, exist_ok=True)
    garbage_file.write_bytes(b"\xff\xfe\x00\x80\xaa\xbb\xcc")
    monkeypatch.setenv("MCPX_CONFIG_PATH", str(garbage_file))

    res = runner.invoke(app, ["list"])
    assert res.exit_code == 1
    assert "Config Corrupted" in res.output or "Internal Error" in res.output


def test_fuzz_cli_list_on_corrupted_config(runner: CliRunner, tmp_path: Path, monkeypatch):
    corrupt_file = tmp_path / ".mcpx" / "config.json"
    corrupt_file.parent.mkdir(parents=True, exist_ok=True)
    corrupt_file.write_text("[1, 2, 3]", encoding="utf-8")
    monkeypatch.setenv("MCPX_CONFIG_PATH", str(corrupt_file))

    res = runner.invoke(app, ["list"])
    assert res.exit_code == 1
    assert "Config Corrupted" in res.output
