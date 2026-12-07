"""Registry search stress, output purity, and latency benchmark tests."""

import gc
import json
import os
import re
import time
import tracemalloc
from pathlib import Path
from unittest.mock import patch
import pytest
from typer.testing import CliRunner

from mcpx.cli import app
from mcpx.registry import Registry, ServerModel
from mcpx.exceptions import RegistryLoadError, ServerNotFoundError, McpxError

ANSI_REGEX = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


def assert_pure_json(raw_text: str):
    """Assert text is valid JSON and completely free of ANSI escape sequences."""
    assert not ANSI_REGEX.search(raw_text), f"ANSI escape sequence detected in JSON output: {repr(raw_text[:100])}"
    try:
        return json.loads(raw_text)
    except json.JSONDecodeError as e:
        pytest.fail(f"Failed to decode JSON: {e}\nOutput was: {raw_text[:200]}")


# =============================================================================
# SUITE 1: CLI OUTPUT PURITY & ANSI ESCAPE SEQUENCES
# =============================================================================

@pytest.mark.parametrize("args", [
    ["search", "--json"],
    ["search", "sqlite", "--json"],
    ["search", "nonexistentquery_xyz_12345", "--json"],
    ["search", "--category", "database", "--json"],
    ["search", "--tag", "official", "--json"],
    ["search", "--runtime", "uvx", "--json"],
    ["search", "file", "--limit", "5", "--json"],
    ["info", "sqlite", "--json"],
    ["info", "filesystem", "--json"],
    ["info", "postgres", "--json"],
    ["list", "--json"],
])
def test_cli_json_output_purity(runner, args):
    """Verify that --json commands produce strictly valid JSON without ANSI codes."""
    result = runner.invoke(app, args)
    assert result.exit_code == 0
    data = assert_pure_json(result.stdout)
    assert isinstance(data, (list, dict))


def test_cli_info_not_found_json_purity(runner):
    """Verify mcpx info <nonexistent> --json emits valid JSON without ANSI codes on exit code 1."""
    result = runner.invoke(app, ["info", "nonexistent_server_123", "--json"])
    assert result.exit_code == 1
    data = assert_pure_json(result.stdout)
    assert "error" in data
    assert "nonexistent_server_123" in data["error"]


@pytest.mark.parametrize("force_env", ["FORCE_COLOR", "CLICOLOR_FORCE"])
def test_cli_json_purity_with_forced_color_env(runner, monkeypatch, force_env):
    """Verify that even when terminal color is forced via environment, --json remains pure."""
    monkeypatch.setenv(force_env, "1")
    monkeypatch.setenv("TERM", "xterm-256color")

    # Search with forced color
    res_search = runner.invoke(app, ["search", "sqlite", "--json"])
    assert res_search.exit_code == 0
    assert_pure_json(res_search.stdout)

    # Info with forced color
    res_info = runner.invoke(app, ["info", "sqlite", "--json"])
    assert res_info.exit_code == 0
    assert_pure_json(res_info.stdout)


def test_cli_installed_server_info_json_purity(runner):
    """Verify info --json for an installed server with active env is pure JSON."""
    runner.invoke(app, ["install", "sqlite", "--env", "TEST_KEY=secret_val", "--arg", "--custom-flag"])
    result = runner.invoke(app, ["info", "sqlite", "--json"])
    assert result.exit_code == 0
    data = assert_pure_json(result.stdout)
    assert data["installed"] is True
    assert data["name"] == "sqlite"


# =============================================================================
# SUITE 2: ERROR HANDLING & BAD OPTIONS / COMMANDS
# =============================================================================

def test_nonexistent_subcommand(runner):
    """Verify non-existent command fails with exit code 2 and no traceback."""
    result = runner.invoke(app, ["foobar_unknown_cmd"])
    assert result.exit_code == 2
    combined_err = result.output + (result.stderr or "")
    assert "Traceback (most recent call last)" not in combined_err
    assert "No such command" in combined_err or "Usage" in combined_err


def test_bad_option_on_search(runner):
    """Verify unknown option on search fails cleanly with exit code 2 and no traceback."""
    result = runner.invoke(app, ["search", "--invalid-option-xyz"])
    assert result.exit_code == 2
    combined_err = result.output + (result.stderr or "")
    assert "Traceback (most recent call last)" not in combined_err
    assert "No such option" in combined_err or "Usage" in combined_err


def test_invalid_limit_type(runner):
    """Verify invalid limit type fails with exit code 2 and no traceback."""
    result = runner.invoke(app, ["search", "sqlite", "--limit", "not_an_int"])
    assert result.exit_code == 2
    combined_err = result.output + (result.stderr or "")
    assert "Traceback (most recent call last)" not in combined_err


def test_info_missing_argument(runner):
    """Verify info without server argument fails with exit code 2 and clean error."""
    result = runner.invoke(app, ["info"])
    assert result.exit_code == 2
    combined_err = result.output + (result.stderr or "")
    assert "Traceback (most recent call last)" not in combined_err


def test_missing_registry_fallback_to_bundled(runner, tmp_path, monkeypatch):
    """Verify that if MCPX_REGISTRY_PATH is missing, paths resolver safely falls back to bundled registry."""
    nonexistent = tmp_path / "nonexistent_registry.json"
    monkeypatch.setenv("MCPX_REGISTRY_PATH", str(nonexistent))

    # Should fall back to bundled registry and succeed
    result = runner.invoke(app, ["search", "sqlite"])
    assert result.exit_code == 0
    assert "sqlite" in result.stdout.lower()


def test_missing_all_registry_files_error_handling(runner):
    """Verify mcpx gracefully handles completely missing bundled registry without unhandled crash."""
    with patch.object(Registry, "_resolve_bundled_path", return_value=Path("/nonexistent/servers.json")):
        result = runner.invoke(app, ["search", "sqlite"])
        assert result.exit_code == 1
        combined_err = result.output + (result.stderr or "")
        assert "Traceback (most recent call last)" not in combined_err
        assert "Registry Load Error" in combined_err or "not found" in combined_err.lower()


def test_corrupted_registry_file_error_handling(runner, tmp_path, monkeypatch):
    """Verify mcpx gracefully handles syntactically malformed JSON in registry."""
    corrupted = tmp_path / "corrupted_registry.json"
    corrupted.write_text("{ this is completely invalid json !!!", encoding="utf-8")
    monkeypatch.setenv("MCPX_REGISTRY_PATH", str(corrupted))

    result = runner.invoke(app, ["search", "sqlite"])
    assert result.exit_code == 1
    combined_err = result.output + (result.stderr or "")
    assert "Traceback (most recent call last)" not in combined_err
    assert "Malformed JSON" in combined_err or "Registry Load Error" in combined_err


def test_registry_schema_invalid_entry(tmp_path):
    """Verify RegistryLoadError is raised when registry contains schema violations."""
    invalid_catalog = tmp_path / "bad_schema.json"
    invalid_catalog.write_text(json.dumps([{"slug": "test", "runtime": "unsupported_runtime_123"}]), encoding="utf-8")

    reg = Registry(registry_file=invalid_catalog)
    with pytest.raises(RegistryLoadError) as exc_info:
        reg.load()
    assert "Schema validation failed" in exc_info.value.message


# =============================================================================
# SUITE 3: PERFORMANCE BENCHMARKING (1,000 QUERIES < 5MS LATENCY)
# =============================================================================

def test_registry_search_benchmark_1000_queries():
    """Benchmark 1,000 diverse search queries on registry; assert latency P95 < 5ms and mean < 2ms."""
    registry = Registry()
    servers = registry.load()
    assert len(servers) >= 20, "Registry must contain at least 20 servers"

    # Assemble 1,000 diverse query permutations
    query_pool = []

    # 1. Exact server slugs and names (20 * 10 = 200 queries)
    for s in servers:
        for _ in range(10):
            query_pool.append((s.slug, None, None, None))

    # 2. Prefix queries (150 queries)
    prefixes = ["sql", "post", "file", "doc", "mem", "git", "sla", "pup", "goo", "bra", "eve", "tim", "seq", "sen", "duc", "red", "obs"]
    for i in range(150):
        query_pool.append((prefixes[i % len(prefixes)], None, None, None))

    # 3. Tag and Category queries (150 queries)
    categories = ["database", "storage", "developer-tools", "browser", "utilities", "communication"]
    tags = ["sql", "git", "official", "search", "docker", "redis", "markdown", "tools"]
    for i in range(150):
        cat = categories[i % len(categories)] if i % 2 == 0 else None
        tag = tags[i % len(tags)] if i % 3 == 0 else None
        query_pool.append(("", cat, tag, None))

    # 4. Tool name queries (150 queries)
    all_tools = [t for s in servers for t in s.tools]
    if all_tools:
        for i in range(150):
            query_pool.append((all_tools[i % len(all_tools)], None, None, None))
    else:
        for i in range(150):
            query_pool.append(("query", None, None, None))

    # 5. Multi-word description queries (150 queries)
    desc_queries = [
        "local database query", "browser automation puppeteer", "github git repository",
        "filesystem operations", "redis cache store", "duckdb analytics",
        "sequential thinking reasoning", "docker container host", "slack team chat",
        "google maps geocoding"
    ]
    for i in range(150):
        query_pool.append((desc_queries[i % len(desc_queries)], None, None, None))

    # 6. Typo / fuzzy queries (100 queries)
    typos = ["sqlte", "postgre", "filesytem", "githb", "pupeer", "memry", "sentryy", "rediss", "dukdb", "obsidn"]
    for i in range(100):
        query_pool.append((typos[i % len(typos)], None, None, None))

    # 7. Runtime filters (50 queries)
    runtimes = ["uvx", "npx", "docker", "pipx"]
    for i in range(50):
        query_pool.append(("", None, None, runtimes[i % len(runtimes)]))

    # 8. Non-matching queries (50 queries)
    non_matches = ["zzzz999", "nonexistent123", "qwertyuiop", "abcde12345", "impossible_mcp_query"]
    for i in range(50):
        query_pool.append((non_matches[i % len(non_matches)], None, None, None))

    assert len(query_pool) == 1000, f"Expected 1000 queries, got {len(query_pool)}"

    # Warmup
    for q, cat, tag, rt in query_pool[:20]:
        registry.search(query=q, category=cat, tag=tag, runtime=rt)

    # Garbage collection before benchmarking
    gc.collect()

    latencies_ns = []
    t_total_start = time.perf_counter_ns()
    for q, cat, tag, rt in query_pool:
        t0 = time.perf_counter_ns()
        res = registry.search(query=q, category=cat, tag=tag, runtime=rt)
        t1 = time.perf_counter_ns()
        latencies_ns.append(t1 - t0)
    t_total_end = time.perf_counter_ns()

    latencies_ms = [ns / 1_000_000 for ns in latencies_ns]
    latencies_ms.sort()

    total_time_ms = (t_total_end - t_total_start) / 1_000_000
    min_ms = latencies_ms[0]
    p50_ms = latencies_ms[int(0.50 * len(latencies_ms))]
    p90_ms = latencies_ms[int(0.90 * len(latencies_ms))]
    p95_ms = latencies_ms[int(0.95 * len(latencies_ms))]
    p99_ms = latencies_ms[int(0.99 * len(latencies_ms))]
    max_ms = latencies_ms[-1]
    avg_ms = sum(latencies_ms) / len(latencies_ms)
    exceeding_5ms = [ms for ms in latencies_ms if ms >= 5.0]

    # Print benchmark report to stdout
    print("\n" + "=" * 60)
    print("BENCHMARK REPORT: 1,000 REGISTRY SEARCH QUERIES")
    print("=" * 60)
    print(f"Total time for 1,000 queries: {total_time_ms:.2f} ms")
    print(f"Average latency per query:    {avg_ms:.4f} ms")
    print(f"Minimum latency:              {min_ms:.4f} ms")
    print(f"50th percentile (Median):     {p50_ms:.4f} ms")
    print(f"90th percentile:              {p90_ms:.4f} ms")
    print(f"95th percentile (P95):        {p95_ms:.4f} ms")
    print(f"99th percentile (P99):        {p99_ms:.4f} ms")
    print(f"Maximum latency:              {max_ms:.4f} ms")
    print(f"Queries exceeding 5.0ms:      {len(exceeding_5ms)} / 1,000 ({len(exceeding_5ms)/10:.1f}%)")
    print("=" * 60)

    # STRICT ASSERTIONS
    assert avg_ms < 2.0, f"Average latency too high: {avg_ms:.4f}ms (expected < 2.0ms)"
    assert p50_ms < 2.5, f"Median latency too high: {p50_ms:.4f}ms (expected < 2.5ms)"
    assert p95_ms < 5.0, f"P95 latency exceeded 5ms SLA: {p95_ms:.4f}ms (expected < 5.0ms)"
    assert max_ms < 30.0, f"Max latency too high: {max_ms:.4f}ms (expected < 30.0ms)"
    assert len(exceeding_5ms) <= 50, f"Too many queries exceeded 5ms SLA ({len(exceeding_5ms)} > 50)"


def test_registry_search_memory_footprint():
    """Verify registry search does not leak memory over repeated queries."""
    registry = Registry()
    registry.load()

    tracemalloc.start()
    for _ in range(100):
        registry.search("sqlite")
        registry.search("database")
        registry.search("query")
        registry.search("")

    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    # Peak memory for 400 searches must be under 2MB
    assert peak < 2 * 1024 * 1024, f"Peak memory {peak / 1024:.2f} KB exceeds 2MB limit"
