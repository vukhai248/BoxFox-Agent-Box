"""Unit tests for P2-14: canvas token meter (`GET /api/design-mock/{sid}/usage`)."""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from agentbox.api import routes_design_mock
from agentbox.design_mock import OWNER_AGENT, apply_ops, apply_owner_ops, canvas_usage, release_locks
from agentbox.design_mock.usage import extract_usage_tokens
from agentbox.memory.session_store import SessionStore


def _make_store(tmp_path: Path):
    store = SessionStore(tmp_path / "sessions.sqlite")
    sid = store.create({"route": {"cli": "claude"}})["id"]
    return store, sid


def test_extract_usage_tokens_handles_all_cli_shapes():
    # OpenAI / BoxFox normalized shape (runner.py -> {'usage': {...}, 'target': {'cli': ...}})
    assert extract_usage_tokens({
        "usage": {
            "prompt_tokens": 12000,
            "completion_tokens": 1500,
            "total_tokens": 13500,
            "prompt_tokens_details": {"cached_tokens": 8000},
        },
        "target": {"cli": "codex"},
    }) == (12000, 8000, 1500)

    # Anthropic / Claude raw field names
    assert extract_usage_tokens({
        "usage": {
            "input_tokens": 4000,
            "output_tokens": 900,
            "cache_read_input_tokens": 25000,
        },
        "target": {"cli": "claude"},
    }) == (4000, 25000, 900)

    # Bare dict without outer 'usage' envelope + ACP/camelCase fallback
    assert extract_usage_tokens({
        "inputTokens": 3000,
        "outputTokens": 600,
        "cachedReadTokens": 1200,
    }) == (3000, 1200, 600)

    assert extract_usage_tokens({}) == (0, 0, 0)
    assert extract_usage_tokens(None) == (0, 0, 0)


def test_canvas_usage_sums_only_canvas_turns_including_helpers_and_ignores_owner_and_non_canvas(tmp_path):
    store, root = _make_store(tmp_path)
    helper_canvas = store.create(
        {"rootId": root, "agent": {"cli": "agy", "label": "Antigravity"}, "delegation": {"helperIndex": 1}},
        parent_id=root,
    )["id"]
    helper_non_canvas = store.create(
        {"rootId": root, "agent": {"cli": "codex", "label": "Codex"}, "delegation": {"helperIndex": 2}},
        parent_id=root,
    )["id"]

    # Turn 1 on root: non-canvas chat turn (must NOT count).
    store.emit(root, "turn_start", {"turnId": 1, "step": 1, "cli": "claude"})
    store.emit(root, "usage", {
        "usage": {"prompt_tokens": 50000, "completion_tokens": 5000, "prompt_tokens_details": {"cached_tokens": 10000}},
        "target": {"cli": "claude"},
    })
    store.emit(root, "turn_end", {"turnId": 1, "step": 1, "status": "completed"})

    # Turn 2 on root: creates 2 frames on canvas and delegates to helpers (MUST count).
    store.emit(root, "turn_start", {"turnId": 2, "step": 1, "cli": "claude"})
    apply_ops(store, root, [
        {"op": "frame.create", "frame": "f1", "title": "Menu", "width": 390},
        {"op": "frame.create", "frame": "f2", "title": "Cart", "width": 390},
    ], now=100.0)

    # Helper 1 builds f2 during its own turn (design_mock emits on root with agent.id=helper_canvas -> MUST count).
    store.emit(helper_canvas, "turn_start", {"turnId": 1, "step": 1, "cli": "agy"})
    apply_ops(store, helper_canvas, [
        {"op": "node.insert", "frame": "f2", "anchor": "body", "position": "append", "html": "<h1>Cart</h1>"},
    ], now=101.0)
    store.emit(helper_canvas, "usage", {
        "usage": {"input_tokens": 6000, "output_tokens": 1200, "cache_read_input_tokens": 14000},
        "target": {"cli": "agy"},
    })
    release_locks(store, helper_canvas)
    store.emit(helper_canvas, "turn_end", {"turnId": 1, "step": 1, "status": "completed"})

    # Helper 2 runs a non-canvas turn (must NOT count).
    store.emit(helper_non_canvas, "turn_start", {"turnId": 1, "step": 1, "cli": "codex"})
    store.emit(helper_non_canvas, "usage", {
        "usage": {"prompt_tokens": 99999, "completion_tokens": 8888},
        "target": {"cli": "codex"},
    })
    store.emit(helper_non_canvas, "turn_end", {"turnId": 1, "step": 1, "status": "completed"})

    # Root finishes Turn 2.
    store.emit(root, "usage", {
        "usage": {
            "prompt_tokens": 10000,
            "completion_tokens": 2000,
            "prompt_tokens_details": {"cached_tokens": 4000},
        },
        "target": {"cli": "claude"},
    })
    release_locks(store, root)
    store.emit(root, "turn_end", {"turnId": 2, "step": 1, "status": "completed"})

    # Turn 3 on root: non-canvas turn during which the owner edits f2 directly (owner edit must NOT mark Turn 3!).
    store.emit(root, "turn_start", {"turnId": 3, "step": 1, "cli": "claude"})
    apply_owner_ops(store, root, "f2", [{"op": "node.text", "node": "n1", "text": "My Cart"}], base_version=2, now=120.0)
    store.emit(root, "usage", {
        "usage": {"prompt_tokens": 77777, "completion_tokens": 3333},
        "target": {"cli": "claude"},
    })
    store.emit(root, "turn_end", {"turnId": 3, "step": 1, "status": "completed"})

    # Also verify >500 filler events don't truncate usage via pagination.
    for i in range(520):
        store.emit(root, "assistant_delta", {"text": f"chunk-{i}"})

    # Turn 4 on root: small canvas edit (MUST count).
    store.emit(root, "turn_start", {"turnId": 4, "step": 1, "cli": "codex"})
    apply_ops(store, root, [
        {"op": "node.insert", "frame": "f1", "anchor": "body", "position": "append", "html": "<h1>Menu</h1>"},
    ], now=130.0)
    store.emit(root, "usage", {
        "usage": {"prompt_tokens": 4000, "completion_tokens": 800, "prompt_tokens_details": {"cached_tokens": 2000}},
        "target": {"cli": "codex"},
    })
    release_locks(store, root)
    store.emit(root, "turn_end", {"turnId": 4, "step": 1, "status": "completed"})

    expected = {
        "turns": 3,           # root Turn 2 + helper_canvas Turn 1 + root Turn 4
        "input": 20000,       # 10000 + 6000 + 4000
        "cached": 20000,      # 4000 + 14000 + 2000
        "output": 4000,       # 2000 + 1200 + 800
        "frames": 2,          # f1, f2
        "perFrame": {"input": 10000, "output": 2000},
    }
    assert canvas_usage(store, root) == expected
    # Querying by a helper session id resolves to the root task and returns the same usage.
    assert canvas_usage(store, helper_canvas) == expected

    # HTTP route test: 200 with contract JSON, 404 on unknown session.
    async def exercise():
        runtime = SimpleNamespace(store=store)
        app = web.Application()
        routes_design_mock.register(app, runtime)
        async with TestClient(TestServer(app)) as client:
            r = await client.get(f"/api/design-mock/{root}/usage")
            assert r.status == 200
            assert await r.json() == expected

            missing = await client.get("/api/design-mock/does-not-exist/usage")
            assert missing.status == 404

    asyncio.run(exercise())


def test_canvas_usage_zero_frames_and_empty_task(tmp_path):
    store, sid = _make_store(tmp_path)
    # Empty task: zero turns, zero frames, zero perFrame (no ZeroDivisionError).
    assert canvas_usage(store, sid) == {
        "turns": 0,
        "input": 0,
        "cached": 0,
        "output": 0,
        "frames": 0,
        "perFrame": {"input": 0, "output": 0},
    }

    # Canvas turn that creates and removes its only frame still counts turns/tokens without dividing by zero.
    store.emit(sid, "turn_start", {"turnId": 1, "step": 1, "cli": "claude"})
    apply_ops(store, sid, [
        {"op": "frame.create", "frame": "f1", "title": "Temp", "width": 390},
        {"op": "frame.remove", "frame": "f1"},
    ], now=10.0)
    store.emit(sid, "usage", {
        "usage": {"input_tokens": 1200, "output_tokens": 300, "cache_read_input_tokens": 500},
        "target": {"cli": "claude"},
    })
    store.emit(sid, "turn_end", {"turnId": 1, "step": 1, "status": "completed"})

    assert canvas_usage(store, sid) == {
        "turns": 1,
        "input": 1200,
        "cached": 500,
        "output": 300,
        "frames": 0,
        "perFrame": {"input": 0, "output": 0},
    }
    # Unused import guard: ensure OWNER_AGENT still matches owner check.
    assert OWNER_AGENT["id"] == "owner"
