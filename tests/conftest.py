"""Strict environment isolation fixtures for mcpx test suite."""
import json
import os
import sys
from pathlib import Path
import pytest
from typer.testing import CliRunner

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


@pytest.fixture(autouse=True)
def isolate_mcpx_environment(tmp_path, monkeypatch):
    """Guarantees 100% environment isolation so tests NEVER modify ~/.mcpx or user home.
    
    1. Sets MCPX_CONFIG_DIR to a temporary directory.
    2. Sets MCPX_CONFIG_PATH to a temporary config.json.
    3. Monkeypatches Path.home() to return a fake home directory.
    4. Overrides APPDATA, USERPROFILE, HOME, and XDG_CONFIG_HOME.
    5. Validates post-test that real developer profile ~/.mcpx was not touched.
    """
    test_config_dir = tmp_path / ".mcpx"
    test_config_dir.mkdir(parents=True, exist_ok=True)
    test_config_file = test_config_dir / "config.json"
    
    fake_home = tmp_path / "fake_home"
    fake_home.mkdir(parents=True, exist_ok=True)
    (fake_home / "AppData" / "Roaming").mkdir(parents=True, exist_ok=True)
    (fake_home / ".config").mkdir(parents=True, exist_ok=True)
    
    # Store initial state of real home directory if it exists
    real_home_mcpx = Path(os.path.expanduser("~/.mcpx"))
    real_existed = real_home_mcpx.exists()
    real_mtime = real_home_mcpx.stat().st_mtime if real_existed else None

    # Apply environment variable overrides
    monkeypatch.setenv("MCPX_CONFIG_DIR", str(test_config_dir))
    monkeypatch.setenv("MCPX_CONFIG_PATH", str(test_config_file))
    monkeypatch.setenv("MCPX_KEYCHAIN_BACKEND", "file")
    monkeypatch.setenv("USERPROFILE", str(fake_home))
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("APPDATA", str(fake_home / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(fake_home / ".config"))
    
    # Monkeypatch Path.home()
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    
    yield test_config_dir
    
    # Post-test leak detection assertion
    if not real_existed:
        assert not real_home_mcpx.exists(), (
            f"LEAK DETECTED: Test created ~/.mcpx in real home directory! ({real_home_mcpx})"
        )
    else:
        assert real_home_mcpx.stat().st_mtime == real_mtime, (
            "LEAK DETECTED: Test modified ~/.mcpx in real home directory!"
        )


@pytest.fixture
def runner():
    """Provides a fresh Typer CliRunner instance with clean terminal output."""
    return CliRunner()


@pytest.fixture
def isolated_config_file(tmp_path):
    """Provides direct access to the isolated config.json file path."""
    return tmp_path / ".mcpx" / "config.json"


@pytest.fixture
def sample_registry_data():
    """Provides sample registry server dictionaries for testing."""
    return {
        "version": "1.0.0",
        "updated_at": "2026-10-28T00:00:00Z",
        "servers": {
            "sqlite": {
                "name": "sqlite",
                "display_name": "SQLite Database",
                "description": "Local embedded database query execution",
                "category": "database",
                "tags": ["sqlite", "sql", "database"],
                "runtime": "uvx",
                "package": "mcp-server-sqlite",
                "command": "uvx",
                "args": ["mcp-server-sqlite"],
                "default_args": ["--db-path", "test.db"],
                "env": {},
                "tools": ["read_query", "write_query"]
            },
            "filesystem": {
                "name": "filesystem",
                "display_name": "Local Filesystem",
                "description": "Secure file operations",
                "category": "storage",
                "tags": ["files", "storage", "local"],
                "runtime": "npx",
                "package": "@modelcontextprotocol/server-filesystem",
                "command": "npx",
                "args": ["-y", "@modelcontextprotocol/server-filesystem"],
                "default_args": ["."],
                "env": {},
                "tools": ["read_file", "write_file"]
            }
        }
    }


@pytest.fixture
def app():
    """Provides the Typer application instance."""
    try:
        from mcpx.cli import app as typer_app
        return typer_app
    except ImportError as e:
        pytest.fail(f"Could not import mcpx.cli.app: {e}")
