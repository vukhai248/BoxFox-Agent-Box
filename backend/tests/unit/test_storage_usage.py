"""Unit tests for disk storage usage scanning and `GET /api/agent/storage`."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import inspect
import os
from pathlib import Path
import threading
import time

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest

from agentbox.api import routes_storage
from agentbox.storage_usage import CATEGORY_LABELS, scan_storage


def _write_bytes(path: Path, size: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def _by_id(items: list[dict]) -> dict[str, dict]:
    return {item["id"]: item for item in items}


def test_scan_storage_totals_mapping_sorting_and_missing_cli(tmp_path: Path) -> None:
    home = tmp_path / "home"
    harness = tmp_path / "boxfox_harness"
    user_data = tmp_path / "boxfox_userdata"

    # BoxFox harness + ~/BoxFox/logs + Electron userData (total 790 bytes, 12 files)
    _write_bytes(harness / "sessions.sqlite", 250)
    _write_bytes(harness / "sessions.sqlite-wal", 50)
    _write_bytes(harness / "visuals" / "shot.png", 120)
    _write_bytes(harness / "attachments" / "doc.pdf", 80)
    _write_bytes(harness / "artifacts" / "out.txt", 60)
    _write_bytes(harness / "jobs" / "j1.log", 40)
    _write_bytes(harness / "extra.log", 10)
    _write_bytes(harness / "misc.bin", 15)
    _write_bytes(home / "BoxFox" / "logs" / "harness.jsonl", 30)
    _write_bytes(user_data / "Cache" / "blob", 90)
    _write_bytes(user_data / "Local Storage" / "leveldb" / "01.ldb", 20)
    _write_bytes(user_data / "IndexedDB" / "db.bin", 25)

    # Claude Code (total 265 bytes, 7 files)
    _write_bytes(home / ".claude" / "projects" / "a.jsonl", 100)
    _write_bytes(home / ".claude" / "file-history" / "h1", 40)
    _write_bytes(home / ".claude" / "debug" / "x.log", 55)
    _write_bytes(home / ".claude" / "plugins" / "p.js", 35)
    _write_bytes(home / ".claude" / "settings.local.json", 20)
    _write_bytes(home / ".claude" / ".credentials.json", 10)
    _write_bytes(home / ".claude" / "unknown.dat", 5)

    # Codex (total 1180 bytes, 8 files — deliberately larger than BoxFox to verify boxfox sorts first)
    _write_bytes(home / ".codex" / "sessions" / "s1.jsonl", 900)
    _write_bytes(home / ".codex" / "history.jsonl", 100)
    _write_bytes(home / ".codex" / "state_1.sqlite-wal", 50)
    _write_bytes(home / ".codex" / "log" / "codex.log", 30)
    _write_bytes(home / ".codex" / "logs_1.sqlite", 20)
    _write_bytes(home / ".codex" / "models_cache.json", 40)
    _write_bytes(home / ".codex" / "auth.json", 15)
    _write_bytes(home / ".codex" / "config.toml", 25)

    # Antigravity (total 160 bytes, 4 files)
    _write_bytes(home / ".gemini" / "antigravity-cli" / "brain" / "b1.md", 120)
    _write_bytes(home / ".gemini" / "antigravity-cli" / "log" / "a.log", 20)
    _write_bytes(home / ".gemini" / "antigravity-cli" / "mcp" / "m.json", 10)
    _write_bytes(home / ".gemini" / "config" / "settings.json", 10)

    # OpenCode intentionally omitted so `installed` is False.
    fixed_now = datetime(2026, 12, 1, 3, 10, 0, tzinfo=timezone.utc)
    env = {
        "BOXFOX_AGENT_DATA_DIR": str(harness),
        "BOXFOX_USER_DATA_DIR": str(user_data),
    }

    result = scan_storage(now=fixed_now, env=env, home=home)

    assert result["checkedAt"] == "2026-12-01T03:10:00Z"
    assert result["partial"] is False
    assert result["totalBytes"] == 790 + 1180 + 265 + 160

    # Sorting: boxfox first even though codex is larger, then totalBytes desc.
    assert [s["id"] for s in result["sources"]] == [
        "boxfox",
        "codex",
        "claude",
        "agy",
        "opencode",
    ]

    sources = _by_id(result["sources"])

    # BoxFox assertions
    boxfox = sources["boxfox"]
    assert boxfox["name"] == "BoxFox"
    assert boxfox["installed"] is True
    assert boxfox["totalBytes"] == 790
    assert boxfox["files"] == 12
    assert len(boxfox["roots"]) == 3
    bf_cats = _by_id(boxfox["categories"])
    assert [c["id"] for c in boxfox["categories"]] == [
        "sessions",
        "visuals",
        "cache",
        "logs",
        "attachments",
        "artifacts",
        "config",
        "other",
    ]
    assert bf_cats["sessions"] == {
        "id": "sessions",
        "label": CATEGORY_LABELS["sessions"],
        "bytes": 300,
        "files": 2,
    }
    assert bf_cats["visuals"]["bytes"] == 120
    assert bf_cats["cache"]["bytes"] == 90
    assert bf_cats["attachments"]["bytes"] == 80
    assert bf_cats["logs"] == {
        "id": "logs",
        "label": CATEGORY_LABELS["logs"],
        "bytes": 80,
        "files": 3,
    }
    assert bf_cats["artifacts"]["bytes"] == 60
    assert bf_cats["config"] == {
        "id": "config",
        "label": CATEGORY_LABELS["config"],
        "bytes": 45,
        "files": 2,
    }
    assert bf_cats["other"]["bytes"] == 15

    # Claude assertions
    claude = sources["claude"]
    assert claude["name"] == "Claude Code"
    assert claude["installed"] is True
    assert claude["totalBytes"] == 265
    assert claude["files"] == 7
    cl_cats = _by_id(claude["categories"])
    assert cl_cats["sessions"] == {
        "id": "sessions",
        "label": "Sessions & transcripts",
        "bytes": 140,
        "files": 2,
        "note": "Includes inline images",
    }
    assert cl_cats["logs"]["bytes"] == 55
    assert cl_cats["runtime"] == {
        "id": "runtime",
        "label": "Runtime & plugins",
        "bytes": 35,
        "files": 1,
    }
    assert "cache" not in cl_cats
    assert cl_cats["config"] == {
        "id": "config",
        "label": "Config",
        "bytes": 30,
        "files": 2,
    }
    assert cl_cats["other"]["bytes"] == 5
    # Categories sorted by bytes desc, zero-file categories omitted.
    cl_bytes = [c["bytes"] for c in claude["categories"]]
    assert cl_bytes == sorted(cl_bytes, reverse=True)
    assert all(c["files"] > 0 for c in claude["categories"])

    # Codex assertions
    codex = sources["codex"]
    assert codex["name"] == "Codex"
    assert codex["installed"] is True
    assert codex["totalBytes"] == 1180
    assert codex["files"] == 8
    cx_cats = _by_id(codex["categories"])
    assert cx_cats["sessions"] == {
        "id": "sessions",
        "label": "Sessions & transcripts",
        "bytes": 1050,
        "files": 3,
    }
    assert cx_cats["logs"] == {"id": "logs", "label": "Logs", "bytes": 50, "files": 2}
    assert cx_cats["cache"] == {
        "id": "cache",
        "label": "Browser & app cache",
        "bytes": 40,
        "files": 1,
    }
    assert cx_cats["config"] == {"id": "config", "label": "Config", "bytes": 40, "files": 2}

    # Antigravity assertions
    agy = sources["agy"]
    assert agy["name"] == "Antigravity"
    assert agy["installed"] is True
    assert agy["totalBytes"] == 160
    assert agy["files"] == 4
    agy_cats = _by_id(agy["categories"])
    assert agy_cats["sessions"]["bytes"] == 120
    assert agy_cats["logs"]["bytes"] == 20
    assert agy_cats["config"] == {"id": "config", "label": "Config", "bytes": 20, "files": 2}

    # Missing CLI assertions
    opencode = sources["opencode"]
    assert opencode == {
        "id": "opencode",
        "name": "OpenCode",
        "installed": False,
        "roots": [],
        "totalBytes": 0,
        "files": 0,
        "categories": [],
    }


def test_runtime_category_and_extended_cli_mappings(tmp_path: Path) -> None:
    keys = list(CATEGORY_LABELS.keys())
    assert CATEGORY_LABELS["runtime"] == "Runtime & plugins"
    assert keys.index("runtime") == keys.index("config") + 1
    assert keys.index("other") == keys.index("runtime") + 1

    assert routes_storage.DEFAULT_BUDGET_S == 20.0
    assert inspect.signature(scan_storage).parameters["budget_s"].default == 20.0

    home = tmp_path / "home"

    # Codex: runtime, archives -> sessions, cache/.tmp + kept cache entries
    _write_bytes(home / ".codex" / "packages" / "x.bin", 200)
    _write_bytes(home / ".codex" / "plugins" / "p.bin", 100)
    _write_bytes(home / ".codex" / ".sandbox-bin" / "sb.exe", 50)
    _write_bytes(home / ".codex" / ".sandbox" / "s.dat", 25)
    _write_bytes(home / ".codex" / "archives" / "y.jsonl", 80)
    _write_bytes(home / ".codex" / ".tmp" / "z", 15)
    _write_bytes(home / ".codex" / "cache" / "c.bin", 30)
    _write_bytes(home / ".codex" / "tmp" / "t.bin", 10)
    _write_bytes(home / ".codex" / "shell_snapshots" / "snap.sh", 12)
    _write_bytes(home / ".codex" / "models_cache.json", 18)

    # Claude: plugins -> runtime (not cache), backups -> config, jobs -> logs, cache -> cache
    _write_bytes(home / ".claude" / "plugins" / "p.js", 70)
    _write_bytes(home / ".claude" / "backups" / "b.json", 20)
    _write_bytes(home / ".claude" / "jobs" / "j.log", 15)
    _write_bytes(home / ".claude" / "cache" / "c.bin", 10)

    # Antigravity CLI: bin/builtin -> runtime, cache -> cache
    _write_bytes(home / ".gemini" / "antigravity-cli" / "bin" / "a.exe", 60)
    _write_bytes(home / ".gemini" / "antigravity-cli" / "builtin" / "b.dat", 40)
    _write_bytes(home / ".gemini" / "antigravity-cli" / "cache" / "c.bin", 15)

    result = scan_storage(env={}, home=home)
    sources = _by_id(result["sources"])

    # Codex verification
    codex = sources["codex"]
    cx_cats = _by_id(codex["categories"])
    assert cx_cats["runtime"] == {
        "id": "runtime",
        "label": "Runtime & plugins",
        "bytes": 375,
        "files": 4,
    }
    assert cx_cats["sessions"] == {
        "id": "sessions",
        "label": "Sessions & transcripts",
        "bytes": 80,
        "files": 1,
    }
    assert cx_cats["cache"] == {
        "id": "cache",
        "label": "Browser & app cache",
        "bytes": 85,
        "files": 5,
    }
    assert codex["totalBytes"] == 540
    assert codex["files"] == 10

    # Claude verification
    claude = sources["claude"]
    cl_cats = _by_id(claude["categories"])
    assert cl_cats["runtime"] == {
        "id": "runtime",
        "label": "Runtime & plugins",
        "bytes": 70,
        "files": 1,
    }
    assert cl_cats["config"] == {
        "id": "config",
        "label": "Config",
        "bytes": 20,
        "files": 1,
    }
    assert cl_cats["logs"] == {
        "id": "logs",
        "label": "Logs",
        "bytes": 15,
        "files": 1,
    }
    assert cl_cats["cache"] == {
        "id": "cache",
        "label": "Browser & app cache",
        "bytes": 10,
        "files": 1,
    }
    assert claude["totalBytes"] == 115
    assert claude["files"] == 4

    # Antigravity verification
    agy = sources["agy"]
    agy_cats = _by_id(agy["categories"])
    assert agy_cats["runtime"] == {
        "id": "runtime",
        "label": "Runtime & plugins",
        "bytes": 100,
        "files": 2,
    }
    assert agy_cats["cache"] == {
        "id": "cache",
        "label": "Browser & app cache",
        "bytes": 15,
        "files": 1,
    }
    assert agy["totalBytes"] == 115
    assert agy["files"] == 3


def test_opencode_xdg_and_windows_roots(tmp_path: Path) -> None:
    home = tmp_path / "home"
    xdg_data = tmp_path / "xdg_data"
    xdg_cache = tmp_path / "xdg_cache"
    xdg_state = tmp_path / "xdg_state"
    xdg_config = tmp_path / "xdg_config"
    localappdata = tmp_path / "localappdata"

    _write_bytes(xdg_data / "opencode" / "opencode.db", 200)
    _write_bytes(xdg_data / "opencode" / "storage" / "s1.json", 50)
    _write_bytes(xdg_data / "opencode" / "log" / "run.log", 30)
    _write_bytes(xdg_data / "opencode" / "snapshot" / "snap.bin", 20)
    _write_bytes(xdg_cache / "opencode" / "c.bin", 45)
    _write_bytes(xdg_state / "opencode" / "st.json", 15)
    _write_bytes(xdg_config / "opencode" / "opencode.json", 25)
    _write_bytes(localappdata / "opencode" / "extra.bin", 10)

    env = {
        "XDG_DATA_HOME": str(xdg_data),
        "XDG_CACHE_HOME": str(xdg_cache),
        "XDG_STATE_HOME": str(xdg_state),
        "XDG_CONFIG_HOME": str(xdg_config),
        "LOCALAPPDATA": str(localappdata),
    }

    result = scan_storage(env=env, home=home)
    opencode = _by_id(result["sources"])["opencode"]

    assert opencode["installed"] is True
    assert opencode["totalBytes"] == 395
    assert opencode["files"] == 8
    cats = _by_id(opencode["categories"])
    assert cats["sessions"]["bytes"] == 250
    assert cats["cache"]["bytes"] == 45
    assert cats["other"]["bytes"] == 45  # snapshot(20) + state(15) + localappdata(10)
    assert cats["logs"]["bytes"] == 30
    assert cats["config"]["bytes"] == 25


def test_nested_root_dedup(tmp_path: Path) -> None:
    home = tmp_path / "home"
    outer_boxfox = home / "BoxFox"
    nested_logs = outer_boxfox / "logs"
    nested_user_data = outer_boxfox / "profile"
    nested_codex = outer_boxfox / "codex_inside"

    _write_bytes(nested_logs / "app.log", 123)
    _write_bytes(nested_user_data / "cache.bin", 77)
    _write_bytes(nested_codex / "sessions" / "s.jsonl", 50)

    env = {
        "BOXFOX_AGENT_DATA_DIR": str(outer_boxfox),
        "BOXFOX_USER_DATA_DIR": str(nested_user_data),
        "CODEX_HOME": str(nested_codex),
    }

    result = scan_storage(env=env, home=home)
    sources = _by_id(result["sources"])

    # Every file is counted exactly once despite three nested roots inside outer_boxfox.
    assert result["totalBytes"] == 250
    assert sources["boxfox"]["totalBytes"] == 250
    assert sources["boxfox"]["files"] == 3
    assert sources["boxfox"]["roots"] == [str(outer_boxfox)]
    assert sources["codex"]["totalBytes"] == 0
    assert sources["codex"]["installed"] is False


def test_symlinks_not_followed(tmp_path: Path) -> None:
    home = tmp_path / "home"
    projects = home / ".claude" / "projects"
    _write_bytes(projects / "real.jsonl", 50)

    outside = tmp_path / "outside"
    outside_file = _write_bytes(outside / "huge.bin", 5000)

    try:
        os.symlink(outside, projects / "link_dir", target_is_directory=True)
        os.symlink(outside_file, projects / "link_file.jsonl", target_is_directory=False)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation not permitted in this environment")

    result = scan_storage(env={}, home=home)
    claude = _by_id(result["sources"])["claude"]

    assert claude["installed"] is True
    assert claude["totalBytes"] == 50
    assert claude["files"] == 1


def test_budget_zero_returns_partial_true(tmp_path: Path) -> None:
    home = tmp_path / "home"
    _write_bytes(home / ".claude" / "projects" / "a.jsonl", 100)

    result = scan_storage(budget_s=0, env={}, home=home)

    assert result["partial"] is True
    assert result["totalBytes"] == 0
    assert len(result["sources"]) == 5


def test_route_returns_contract_and_handles_cache_and_refresh(tmp_path: Path) -> None:
    home = tmp_path / "home"
    _write_bytes(home / ".claude" / "projects" / "a.jsonl", 100)
    _write_bytes(home / ".claude" / "debug" / "x.log", 25)

    calls = 0

    def counting_scan(*, budget_s=5.0, env=None, home=None):
        nonlocal calls
        calls += 1
        return scan_storage(budget_s=budget_s, env=env, home=home)

    async def _run() -> None:
        scanner = routes_storage.StorageScanner(
            ttl_s=300.0,
            scan_fn=counting_scan,
            env={},
            home=home,
        )
        app = web.Application()
        routes_storage.register(app, scanner=scanner)

        async with TestClient(TestServer(app)) as client:
            resp1 = await client.get("/api/agent/storage")
            assert resp1.status == 200
            data1 = await resp1.json()

            assert set(data1.keys()) == {"checkedAt", "partial", "totalBytes", "sources"}
            assert data1["checkedAt"].endswith("Z")
            assert data1["partial"] is False
            assert data1["totalBytes"] == 125
            claude = _by_id(data1["sources"])["claude"]
            assert claude["installed"] is True
            assert claude["totalBytes"] == 125
            assert calls == 1

            # Cached response does not rescan.
            _write_bytes(home / ".claude" / "debug" / "y.log", 75)
            resp2 = await client.get("/api/agent/storage")
            assert resp2.status == 200
            data2 = await resp2.json()
            assert data2["totalBytes"] == 125
            assert calls == 1

            # ?refresh=1 bypasses cache and picks up the new file.
            resp3 = await client.get("/api/agent/storage?refresh=1")
            assert resp3.status == 200
            data3 = await resp3.json()
            assert data3["totalBytes"] == 200
            assert calls == 2

    asyncio.run(_run())


def test_route_single_flight_lock(tmp_path: Path) -> None:
    home = tmp_path / "home"
    _write_bytes(home / ".claude" / "projects" / "a.jsonl", 100)

    entered = threading.Event()
    release = threading.Event()
    state = {"calls": 0, "in_flight": 0, "max_in_flight": 0}
    state_lock = threading.Lock()

    def slow_scan(*, budget_s=5.0, env=None, home=None):
        with state_lock:
            state["calls"] += 1
            state["in_flight"] += 1
            state["max_in_flight"] = max(state["max_in_flight"], state["in_flight"])
        entered.set()
        release.wait(timeout=2.0)
        try:
            return scan_storage(budget_s=budget_s, env=env, home=home)
        finally:
            with state_lock:
                state["in_flight"] -= 1

    async def _run() -> None:
        scanner = routes_storage.StorageScanner(
            ttl_s=300.0,
            scan_fn=slow_scan,
            env={},
            home=home,
        )
        app = web.Application()
        routes_storage.register(app, scanner=scanner)

        async with TestClient(TestServer(app)) as client:
            task1 = asyncio.create_task(client.get("/api/agent/storage"))
            wait_deadline = time.monotonic() + 2.0
            while not entered.is_set() and time.monotonic() < wait_deadline:
                await asyncio.sleep(0.01)
            assert entered.is_set()
            task2 = asyncio.create_task(client.get("/api/agent/storage"))
            await asyncio.sleep(0.05)
            release.set()

            resp1, resp2 = await asyncio.gather(task1, task2)
            assert resp1.status == 200
            assert resp2.status == 200
            body1 = await resp1.json()
            body2 = await resp2.json()
            assert body1 == body2
            assert body1["totalBytes"] == 100

    asyncio.run(_run())

    assert state["max_in_flight"] == 1
    assert state["calls"] == 1
