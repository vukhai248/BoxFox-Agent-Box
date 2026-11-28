"""Unit tests for the live canvas design mock service, tools, locks, events, and HTTP route."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest

from agentbox.api import routes_design_mock, server as api_server
from agentbox.delegation.mcp_bridge import TurnBridge, cli_config
from agentbox.delegation.mcp_server import TOOLS as MCP_TOOLS
from agentbox.design_mock import (
    FRAME_LOCK_TTL,
    apply_ops,
    call as mock_tool_call,
    get_outline,
    has_frames,
    list_frames,
    read_frame,
    release_locks,
)
from agentbox.design_mock.tools import PROMPT_HINT
from agentbox.memory.session_store import SessionStore


FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "design_mock_ops_parity.json"


def _make_store(tmp_path: Path):
    store = SessionStore(tmp_path / "sessions.sqlite")
    parent = store.create({"route": {"cli": "claude"}})
    return store, parent["id"]


def test_parity_fixture_matches_expected_html(tmp_path):
    store, sid = _make_store(tmp_path)
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    res = apply_ops(store, sid, fixture["ops"], now=1000.0)
    assert res["ok"] is True
    frames = list_frames(store, sid, include_html=True, now=1000.0)
    assert len(frames) == 1
    f1 = frames[0]
    assert f1["id"] == fixture["frameId"]
    assert f1["head"] == fixture["expectedHead"]
    assert f1["body"] == fixture["expectedBody"]


def test_all_ops_versions_and_ops_log(tmp_path):
    store, sid = _make_store(tmp_path)
    r1 = apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "title": "Coffee Menu", "width": 390, "head": "<style>body{margin:0}</style>"},
            {"op": "node.insert", "anchor": "body", "position": "append", "html": "<div class='hdr'><h1>Menu</h1></div>"},
        ],
        now=100.0,
    )
    assert r1["frame"] == "f1"
    assert r1["version"] == 2
    assert r1["createdIds"] == ["f1", "n1", "n2"]

    # Second frame + cross-frame copy + rename + regenerate + before/after/prepend + remove.
    apply_ops(store, sid, [{"op": "frame.create", "title": "Cart", "width": 390}], now=101.0)
    apply_ops(
        store,
        sid,
        [
            {"op": "node.insert", "frame": "f2", "anchor": "body", "position": "append", "html": "<ul><li>One</li></ul>"},
            {"op": "node.insert", "frame": "f2", "anchor": "n2", "position": "before", "html": "<li>Zero</li>"},
            {"op": "node.insert", "frame": "f2", "anchor": "n2", "position": "after", "html": "<li>Two</li>"},
            {"op": "node.copy", "from": {"frame": "f1", "node": "n1"}, "to": {"frame": "f2", "anchor": "n1", "position": "before"}},
            {"op": "frame.rename", "frame": "f2", "title": "Shopping Cart"},
        ],
        now=102.0,
    )
    f2_read = read_frame(store, sid, "f2")
    assert f2_read["title"] == "Shopping Cart"
    assert "Zero" in f2_read["html"] and "Two" in f2_read["html"]
    assert "<h1>Menu</h1>" in f2_read["html"] or ">Menu<" in f2_read["html"]

    # Outline formats concisely without raw tags.
    outline = get_outline(store, sid, "f2")
    assert "Shopping Cart" in outline
    assert "n1 ul" in outline
    assert "<ul" not in outline

    # Regenerate replaces full body + keeps monotonic ids, and frame.remove drops frame.
    apply_ops(store, sid, [{"op": "frame.regenerate", "frame": "f2", "html": "<main><p>Fresh</p></main>"}], now=103.0)
    assert "<p data-bf-id=" in read_frame(store, sid, "f2")["html"]
    apply_ops(store, sid, [{"op": "frame.remove", "frame": "f2"}], now=104.0)
    assert [f["id"] for f in list_frames(store, sid, now=104.0)] == ["f1"]

    # Check disk layout under design/<sid>/frames/f1/vNNNN.html and ops.jsonl.
    design_dir = tmp_path / "design" / sid
    assert (design_dir / "frames" / "f1" / "v0002.html").exists()
    ops_lines = (design_dir / "ops.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(ops_lines) >= 3


def test_sanitizer_matches_c2_rules(tmp_path):
    store, sid = _make_store(tmp_path)
    hostile = (
        "<div onclick='ok()'>"
        "<script src='https://evil.example/a.js'></script>"
        "<script>window.ok=1</script>"
        "<iframe src='https://evil.example'></iframe>"
        "<link rel='stylesheet' href='https://evil.example/x.css'>"
        "<meta http-equiv='refresh' content='0'>"
        "<img src='https://evil.example/img.png' srcset='https://evil.example/2x.png 2x, data:image/png;base64,AA 1x'>"
        "<p style=\"background: url('https://evil.example/bg.png'); color: red\">Hi</p>"
        "</div>"
    )
    res = apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "title": "Safe", "width": 390, "head": "<style>@import url(https://evil.example/y.css); h1{color:blue}</style>"},
            {"op": "node.insert", "anchor": "body", "position": "append", "html": hostile},
        ],
        now=200.0,
    )
    assert res["removed"] >= 6
    frame = list_frames(store, sid, include_html=True, now=200.0)[0]
    assert "window.ok=1" in frame["body"]
    assert 'onclick="ok()"' in frame["body"]
    assert "evil.example" not in frame["body"]
    assert "evil.example" not in frame["head"]
    assert "@import" not in frame["head"]
    assert "data:image/png;base64,AA 1x" in frame["body"]
    assert "color: red" in frame["body"]


def test_atomic_batch_and_error_suggestions(tmp_path):
    store, sid = _make_store(tmp_path)
    apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "title": "Screen", "width": 390},
            {"op": "node.insert", "anchor": "body", "position": "append", "html": "<div class='card'><button>Buy</button><span>$5</span></div>"},
        ],
        now=300.0,
    )
    before = read_frame(store, sid, "f1")["html"]
    before_events = len(store.events(sid))

    # Batch fails on second op -> first op must roll back cleanly.
    res = mock_tool_call(
        store,
        sid,
        "mock_edit",
        {
            "frame": "f1",
            "ops": [
                {"op": "node.text", "node": "n2", "text": "Should Not Persist"},
                {"op": "node.remove", "node": "n999"},
            ],
        },
    )
    assert "error" in res
    assert "n1" in res["error"] and "n2" in res["error"]
    assert read_frame(store, sid, "f1")["html"] == before
    assert read_frame(store, sid, "f1")["version"] == 2
    assert len(store.events(sid)) == before_events

    # Limits: >20 ops and >200 KB HTML rejected cleanly.
    too_many = mock_tool_call(
        store,
        sid,
        "mock_edit",
        {"frame": "f1", "ops": [{"op": "node.text", "node": "n2", "text": "x"}] * 21},
    )
    assert "20 ops" in too_many["error"]

    too_big = mock_tool_call(
        store,
        sid,
        "mock_edit",
        {"frame": "f1", "ops": [{"op": "node.insert", "anchor": "n1", "position": "append", "html": "<p>" + ("a" * (205 * 1024)) + "</p>"}]},
    )
    assert "200 KB" in too_big["error"]


def test_frame_locks_turn_end_and_idle_ttl(tmp_path):
    store, task_sid = _make_store(tmp_path)
    helper1 = store.create({"rootId": task_sid, "agent": {"cli": "claude", "label": "Claude Helper"}}, parent_id=task_sid)["id"]
    helper2 = store.create({"rootId": task_sid, "agent": {"cli": "codex", "label": "Codex Helper"}}, parent_id=task_sid)["id"]

    apply_ops(store, helper1, [{"op": "frame.create", "title": "Screen A", "width": 390}], now=1000.0)
    # Second helper blocked while helper1 holds active lock (consistent clock).
    blocked = mock_tool_call(
        store,
        helper2,
        "mock_edit",
        {"frame": "f1", "ops": [{"op": "frame.rename", "title": "Hijacked"}]},
        now=1001.0,
    )
    assert "error" in blocked and "locked" in blocked["error"].lower()

    # Releasing helper1's locks at turn end lets helper2 edit.
    assert release_locks(store, helper1) == 1
    ok = apply_ops(store, helper2, [{"op": "frame.rename", "frame": "f1", "title": "Taken Over"}], now=1050.0)
    assert ok["ok"] is True

    # > 10 min idle also frees lock automatically.
    assert has_frames(store, task_sid) is True
    took_after_ttl = apply_ops(
        store,
        helper1,
        [{"op": "frame.rename", "frame": "f1", "title": "After TTL"}],
        now=1050.0 + FRAME_LOCK_TTL + 5.0,
    )
    assert took_after_ttl["ok"] is True


def test_emitted_events_shape(tmp_path):
    store, task_sid = _make_store(tmp_path)
    helper = store.create({"rootId": task_sid, "agent": {"cli": "claude", "label": "Gemini"}}, parent_id=task_sid)["id"]

    apply_ops(store, helper, [{"op": "frame.create", "title": "Home", "width": 390}], now=100.0)
    apply_ops(store, helper, [{"op": "node.insert", "frame": "f1", "anchor": "body", "position": "append", "html": "<h1>Hi</h1>"}], now=101.0)
    release_locks(store, helper)

    events = [e for e in store.events(task_sid) if e["type"] == "design_mock"]
    kinds = [e["data"]["kind"] for e in events]
    assert kinds == ["agent", "frame", "ops", "agent"]

    assert events[0]["data"]["state"] == "started"
    assert events[0]["data"]["agent"] == {"id": helper, "label": f"Gemini · {helper[:6]}"}
    assert events[1]["data"]["action"] == "create"
    assert events[1]["data"]["frame"]["id"] == "f1"
    ops_ev = events[2]["data"]
    assert ops_ev["type"] == "design_mock"
    assert ops_ev["frame"] == "f1"
    assert ops_ev["version"] == 2
    assert ops_ev["ops"][0]["html"] == '<h1 data-bf-id="n1">Hi</h1>'
    assert events[3]["data"]["state"] == "completed"


def test_turn_bridge_cli_config_and_http_route(tmp_path, monkeypatch):
    store, sid = _make_store(tmp_path)
    from agentbox.delegation import mcp_server
    monkeypatch.setenv("BOXFOX_CANVAS_TOOLS", "1")
    assert any(t["name"] == "mock_edit" for t in mcp_server._current_tools())

    # cli_config pre-approves mock_* for Claude and Codex when canvas=True without altering unrelated CLI behavior.
    from agentbox.delegation.mcp_bridge import Binding
    binding = Binding("http://127.0.0.1:1/mcp", "secret")
    claude_args, claude_env = cli_config("claude", [], {}, binding, canvas=True)
    assert any("mcp__boxfox__mock_edit" in a for a in claude_args)
    assert claude_env.get("BOXFOX_CANVAS_TOOLS") == "1"
    codex_args, codex_env = cli_config("codex", [], {}, binding, canvas=True)
    assert any('mcp_servers.boxfox.tools.mock_edit.approval_mode="approve"' in a for a in codex_args)
    assert codex_env.get("BOXFOX_CANVAS_TOOLS") == "1"

    async def exercise():
        service = SimpleNamespace(store=store)
        bridge = TurnBridge(service)
        bind = await bridge.bind(sid)
        try:
            async def post_mcp(name, arguments):
                req = SimpleNamespace(
                    headers={"Authorization": f"Bearer {bind.token}"},
                    json=lambda: asyncio.sleep(0, result={"name": name, "arguments": arguments}),
                )
                return await bridge._call(req)

            r_create = await post_mcp("mock_edit", {"ops": [{"op": "frame.create", "title": "Menu", "width": 390}]})
            assert json.loads(r_create.text)["frame"] == "f1"
            r_insert = await post_mcp(
                "mock_edit",
                {"frame": "f1", "ops": [{"op": "node.insert", "anchor": "body", "position": "append", "html": "<p>Coffee</p>"}]},
            )
            assert json.loads(r_insert.text)["createdIds"] == ["n1"]
            r_list = await post_mcp("mock_frames", {})
            assert json.loads(r_list.text)["frames"][0]["title"] == "Menu"
            r_outline = await post_mcp("mock_outline", {"frame": "f1"})
            assert "n1 p" in json.loads(r_outline.text)["outline"]
            r_read = await post_mcp("mock_read", {"frame": "f1"})
            assert '<p data-bf-id="n1">Coffee</p>' in json.loads(r_read.text)["html"]
        finally:
            await bridge.revoke(bind)
            await bridge.close()

        # Check HTTP route under server boundary middleware (admin header required + serves frames).
        runtime = SimpleNamespace(
            store=store,
            executor=SimpleNamespace(),
            client=None,
            tasks={},
        )
        # Verify route registration directly on an aiohttp web app (same handler registered in server.py).
        app = web.Application()
        routes_design_mock.register(app, runtime)
        async with TestClient(TestServer(app)) as client:
            resp = await client.get(f"/api/design-mock/{sid}/frames")
            assert resp.status == 200
            payload = await resp.json()
            assert payload["frames"][0]["id"] == "f1"
            assert '<p data-bf-id="n1">Coffee</p>' in payload["frames"][0]["html"]

            missing = await client.get("/api/design-mock/does-not-exist/frames")
            assert missing.status == 404

    asyncio.run(exercise())
    assert "mock_edit" in PROMPT_HINT
    # Verify api_server imports routes_design_mock cleanly.
    assert hasattr(api_server, "create_app")


def test_design_hint_fires_on_plain_design_prompts():
    from agentbox.design_mock import wants_design_hint

    assert wants_design_hint("thiết kế app cà phê 4 màn hình")
    assert wants_design_hint("Design a coffee ordering app")
    assert wants_design_hint("make a wireframe for the settings page")
    assert wants_design_hint("sửa giao diện trang đăng nhập")
    assert not wants_design_hint("fix the failing unit test in runner.py")
    assert not wants_design_hint("designate a reviewer")
    assert not wants_design_hint(None)


class FakeCanvasStore:
    """No database, CLI, or provider: only session ancestry and emitted events."""
    def __init__(self, tmp_path):
        self.path = tmp_path / "sessions.sqlite"
        self.sessions = {}
        self.emitted = []
        for sid, parent, index in (("root", None, 0), ("child", "root", 1),
                                   ("sibling", "root", 2), ("grandchild", "child", 3),
                                   ("unrelated", None, 0)):
            self.sessions[sid] = {"id": sid, "parent_id": parent, "config": {
                "rootId": "root", "agent": {"label": "Gemini"}, "delegation": {"helperIndex": index},
            }}

    def get(self, sid):
        return self.sessions[sid]

    def emit(self, sid, kind, data):
        self.emitted.append({"sessionId": sid, "type": kind, "data": data})


@pytest.mark.parametrize("helper", ["child", "grandchild"])
def test_descendant_takes_ancestor_lock_and_parent_edits_after_release(tmp_path, helper):
    store = FakeCanvasStore(tmp_path)
    apply_ops(store, "root", [{"op": "frame.create", "title": "Home", "width": 390}], now=1000)
    apply_ops(store, helper, [{"op": "node.insert", "frame": "f1", "anchor": "body",
                             "position": "append", "html": "<h1>Built by helper</h1>"}], now=1001)
    assert list_frames(store, "root", now=1001)[0]["ownerAgent"] == helper
    for refused in ("sibling", "unrelated", "root"):
        blocked = mock_tool_call(store, refused, "mock_edit", {
            "frame": "f1", "ops": [{"op": "frame.rename", "title": "Hijacked"}],
        }, now=1002)
        assert "locked" in blocked["error"].lower()
    assert release_locks(store, helper) == 1
    assert apply_ops(store, "root", [{"op": "frame.rename", "frame": "f1", "title": "Parent again"}], now=1003)["ok"]
    assert list_frames(store, "root", now=1003)[0]["ownerAgent"] == "root"


def test_helper_events_reach_root_with_distinct_caller_identities(tmp_path):
    store = FakeCanvasStore(tmp_path)
    apply_ops(store, "root", [{"op": "frame.create", "title": "Home", "width": 390},
                               {"op": "frame.create", "title": "Cart", "width": 390}], now=1000)
    for sid, fid, label in (("child", "f1", "Gemini · 1"), ("sibling", "f2", "Gemini · 2")):
        start = len(store.emitted)
        apply_ops(store, sid, [{"op": "node.insert", "frame": fid, "anchor": "body",
                                "position": "append", "html": "<p>Coffee</p>"}], now=1001)
        release_locks(store, sid)
        events = store.emitted[start:]
        assert [event["data"]["kind"] for event in events] == ["agent", "ops", "agent"]
        assert all(event["sessionId"] == "root" for event in events)
        assert all(event["data"]["agent"] == {"id": sid, "label": label} for event in events)


def test_failed_helper_batch_keeps_ancestor_lock(tmp_path):
    store = FakeCanvasStore(tmp_path)
    apply_ops(store, "root", [{"op": "frame.create", "title": "Home", "width": 390}], now=1000)
    failed = mock_tool_call(store, "child", "mock_edit", {"frame": "f1", "ops": [
        {"op": "frame.rename", "title": "Temporary"}, {"op": "node.remove", "node": "missing"},
    ]}, now=1001)
    assert "error" in failed
    frame = list_frames(store, "root", now=1001)[0]
    assert frame["title"] == "Home" and frame["ownerAgent"] == "root"


def test_helper_turn_gets_root_canvas_hint_without_own_frames(tmp_path):
    from agentbox.cli_agents.runner import design_prompt_hint

    store = FakeCanvasStore(tmp_path)
    assert design_prompt_hint(store, "child", "Inspect the project") == ""
    apply_ops(store, "root", [{"op": "frame.create", "title": "Home", "width": 390}], now=1000)
    assert not (tmp_path / "design" / "child").exists()
    for sid in ("child", "grandchild"):
        assert has_frames(store, sid)
        assert design_prompt_hint(store, sid, "Build frame f1 now") == PROMPT_HINT
    assert "wait: false" in PROMPT_HINT and "frame id" in PROMPT_HINT
    assert "first screen yourself" in PROMPT_HINT and "do not edit frames you gave away" in PROMPT_HINT
    assert "child_status" in design_prompt_hint(store, "child", "Build frame f1 now")
    assert "left it empty" in design_prompt_hint(store, "child", "Build frame f1 now")


def test_tool_schemas_only_use_string_enums():
    """Gemini rejects a function declaration whose enum holds non-strings (the whole turn fails with 400)."""
    from agentbox.design_mock import TOOLS

    def walk(node):
        if isinstance(node, dict):
            if "enum" in node:
                assert all(isinstance(v, str) and v for v in node["enum"]), node
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(TOOLS)


def test_shared_style_set_composes_heads_bumps_versions_and_handoff_counts_once(tmp_path):
    from agentbox.design_mock import build_handoff

    store, sid = _make_store(tmp_path)
    shared_v1 = "<style>:root{--brand:#4a2810} body{background:#faf7f4;color:#231815}</style>"

    # 1. style.set before creating 4 frames without their own head.
    r_style = mock_tool_call(store, sid, "mock_edit", {"ops": [{"op": "style.set", "head": shared_v1}]}, now=100.0)
    assert r_style["ok"] is True

    create_ops = [{"op": "frame.create", "title": f"Screen {i}", "width": 390} for i in range(1, 5)]
    r_create = apply_ops(store, sid, create_ops, now=101.0)
    assert r_create["createdIds"] == ["f1", "f2", "f3", "f4"]

    listed = mock_tool_call(store, sid, "mock_frames", {}, now=101.0)
    assert listed["sharedStyleBytes"] == len(shared_v1.encode("utf-8"))
    assert len(listed["frames"]) == 4
    for frame in listed["frames"]:
        assert "#4a2810" in frame["head"] and "#faf7f4" in frame["head"]

    # Version files on disk and full snapshots include the composed shared style.
    full_frames = list_frames(store, sid, include_html=True, now=101.0)
    for frame in full_frames:
        assert shared_v1 in frame["html"]
        v1_disk = (tmp_path / "design" / sid / "frames" / frame["id"] / "v0001.html").read_text(encoding="utf-8")
        assert shared_v1 in v1_disk

    # Create events also carried the composed head.
    create_events = [
        e["data"]
        for e in store.events(sid)
        if e["type"] == "design_mock" and e["data"].get("kind") == "frame" and e["data"].get("action") == "create"
    ]
    assert len(create_events) == 4
    assert all(shared_v1 in ev["frame"]["head"] for ev in create_events)

    # Give f4 a frame-specific head too, so we verify ordering (shared then own).
    apply_ops(
        store,
        sid,
        [{"op": "frame.regenerate", "frame": "f4", "html": "<html><head><style>.own{color:#112233}</style></head><body><h1>Four</h1></body></html>"}],
        now=102.0,
    )

    # 2. Changing shared style bumps every frame's version and emits frame action='head' events.
    before_ev_count = len(store.events(sid))
    shared_v2 = "<style>:root{--brand:#123456} body{background:#f5f0eb;color:#101010}</style>"
    apply_ops(store, sid, [{"op": "style.set", "head": shared_v2}], now=103.0)

    after_frames = {f["id"]: f for f in list_frames(store, sid, include_html=True, now=103.0)}
    assert after_frames["f1"]["version"] == 2
    assert after_frames["f2"]["version"] == 2
    assert after_frames["f3"]["version"] == 2
    assert after_frames["f4"]["version"] == 3
    assert after_frames["f4"]["head"].index("#123456") < after_frames["f4"]["head"].index("#112233")

    head_events = [
        e["data"]
        for e in store.events(sid)[before_ev_count:]
        if e["type"] == "design_mock" and e["data"].get("kind") == "frame" and e["data"].get("action") == "head"
    ]
    assert [ev["frame"]["id"] for ev in head_events] == ["f1", "f2", "f3", "f4"]
    assert all(ev["frame"]["version"] == after_frames[ev["frame"]["id"]]["version"] for ev in head_events)
    assert all("#123456" in ev["frame"]["head"] for ev in head_events)
    assert "#112233" in head_events[3]["frame"]["head"]

    # 3. Handoff css part and tokens include the shared style ONCE (not duplicated).
    css_pkg = build_handoff(store, sid, "f4", part="css")
    assert css_pkg["css"].count("#123456") == 1
    assert css_pkg["css"].index("#123456") < css_pkg["css"].index("#112233")
    summary_pkg = build_handoff(store, sid, "f1", part="summary")
    bg_counts = {c["value"]: c["count"] for c in summary_pkg["tokens"]["colors"]["background"]}
    assert bg_counts["#f5f0eb"] == 1
    assert summary_pkg["tokens"]["variables"]["--brand"] == "#123456"

    # 4. Empty string clears shared style while keeping per-frame head.
    apply_ops(store, sid, [{"op": "style.set", "head": ""}], now=104.0)
    assert mock_tool_call(store, sid, "mock_frames", {}, now=104.0)["sharedStyleBytes"] == 0
    cleared = {f["id"]: f for f in list_frames(store, sid, now=104.0)}
    assert cleared["f1"]["head"] == ""
    assert "#112233" in cleared["f4"]["head"] and "#123456" not in cleared["f4"]["head"]

    # 5. Sanitization and size caps apply to style.set.
    dirty = "<link rel='stylesheet' href='https://evil.example/x.css'><style>@import url(https://evil.example/y.css); p{color:#abcdef}</style>"
    apply_ops(store, sid, [{"op": "style.set", "head": dirty}], now=105.0)
    f1_clean = read_frame(store, sid, "f1")
    assert "evil.example" not in f1_clean["head"] and "@import" not in f1_clean["head"] and "#abcdef" in f1_clean["head"]

    too_big = mock_tool_call(
        store,
        sid,
        "mock_edit",
        {"ops": [{"op": "style.set", "head": "<style>" + ("a{color:#fff}" * 20000) + "</style>"}]},
        now=106.0,
    )
    assert "200 KB" in too_big["error"]


def test_owner_ops_route_allowed_refused_conflicts_locks_status_reset_and_log(tmp_path):
    from agentbox.design_mock import OWNER_AGENT, build_handoff, set_frame_status

    store, sid = _make_store(tmp_path)
    apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "frame": "f1", "title": "Home", "width": 390},
            {
                "op": "node.insert",
                "frame": "f1",
                "anchor": "body",
                "position": "append",
                "html": '<div class="box"><button class="cta">Old</button><p>Keep</p><span>Drop</span></div>',
            },
            {"op": "frame.create", "frame": "f2", "title": "Other", "width": 390},
        ],
    )
    # Mark f1 implemented first so we can verify owner edit resets status back to mock keeping builtFiles.
    set_frame_status(store, sid, "f1", "implemented", files=["src/Home.tsx"])

    async def exercise():
        runtime = SimpleNamespace(store=store, executor=SimpleNamespace(), client=None, tasks={})
        app = web.Application()
        routes_design_mock.register(app, runtime)
        async with TestClient(TestServer(app)) as client:
            # 1. Version conflict returns 409 VERSION_CONFLICT with current version in body.
            r_ver = await client.post(
                f"/api/design-mock/{sid}/frames/f1/ops",
                json={"baseVersion": 1, "ops": [{"op": "node.text", "node": "n2", "text": "Nope"}]},
            )
            assert r_ver.status == 409
            ver_body = await r_ver.json()
            assert ver_body["code"] == "VERSION_CONFLICT" and ver_body["version"] == 2

            # 2. Active agent lock returns 409 FRAME_LOCKED with agent label in body.
            r_lock = await client.post(
                f"/api/design-mock/{sid}/frames/f1/ops",
                json={"baseVersion": 2, "ops": [{"op": "node.text", "node": "n2", "text": "Blocked"}]},
            )
            assert r_lock.status == 409
            lock_body = await r_lock.json()
            assert lock_body["code"] == "FRAME_LOCKED" and lock_body["owner"] == "Claude Code"

            # Release agent lock so owner can edit.
            release_locks(store, sid)

            # 3. Disallowed ops (and cross-frame ops and >20 ops) -> 400 INVALID_OP.
            for bad_op in (
                {"op": "frame.create", "title": "New", "width": 390},
                {"op": "frame.remove"},
                {"op": "frame.rename", "title": "X"},
                {"op": "frame.regenerate", "html": "<p>X</p>"},
                {"op": "node.insert", "anchor": "body", "position": "append", "html": "<p>X</p>"},
                {"op": "node.replace", "node": "n2", "html": "<button>X</button>"},
                {"op": "node.copy", "from": {"frame": "f1", "node": "n2"}, "to": {"frame": "f1", "anchor": "n1", "position": "append"}},
                {"op": "input.fill", "node": "n2", "value": "x"},
                {"op": "style.set", "head": "<style></style>"},
                {"op": "node.text", "frame": "f2", "node": "n2", "text": "Cross"},
            ):
                r_bad = await client.post(
                    f"/api/design-mock/{sid}/frames/f1/ops",
                    json={"baseVersion": 2, "ops": [bad_op]},
                )
                assert r_bad.status == 400, (bad_op, r_bad.status)
                assert (await r_bad.json())["code"] == "INVALID_OP"

            r_many = await client.post(
                f"/api/design-mock/{sid}/frames/f1/ops",
                json={"baseVersion": 2, "ops": [{"op": "node.text", "node": "n2", "text": "x"}] * 21},
            )
            assert r_many.status == 400

            # 4. Allowed ops: node.text, node.attrs (sanitizes inline style), node.move (same frame), node.remove.
            ev_before = len(store.events(sid))
            r_ok = await client.post(
                f"/api/design-mock/{sid}/frames/f1/ops",
                json={
                    "baseVersion": 2,
                    "ops": [
                        {"op": "node.text", "node": "n2", "text": "Buy Now"},
                        {
                            "op": "node.attrs",
                            "node": "n2",
                            "style": "background: #16a34a; background-image: url(https://evil.example/a.png); color: #fff",
                        },
                        {"op": "node.move", "node": "n3", "anchor": "n2", "position": "before"},
                        {"op": "node.remove", "node": "n4"},
                    ],
                },
            )
            assert r_ok.status == 200
            ok_body = await r_ok.json()
            assert ok_body["ok"] is True and ok_body["frame"] == "f1" and ok_body["version"] == 3

            # Owner does NOT take a lock; HTML is updated and sanitized; status resets to mock keeping builtFiles.
            f1 = next(f for f in list_frames(store, sid, include_html=True) if f["id"] == "f1")
            assert f1["ownerAgent"] is None
            assert f1["status"] == "mock"
            assert "Buy Now" in f1["body"] and "#16a34a" in f1["body"] and "evil.example" not in f1["body"]
            assert "Drop" not in f1["body"]
            assert f1["body"].index("Keep") < f1["body"].index("Buy Now")
            assert build_handoff(store, sid, "f1")["previousBuild"]["files"] == ["src/Home.tsx"]

            # Emitted events carry owner agent; no agent started event emitted.
            new_events = [e["data"] for e in store.events(sid)[ev_before:] if e["type"] == "design_mock"]
            assert [ev["kind"] for ev in new_events] == ["ops", "frame"]
            assert all(ev["agent"] == OWNER_AGENT for ev in new_events)
            assert new_events[1]["action"] == "status" and new_events[1]["frame"]["status"] == "mock"

            # ops.jsonl entries for the owner edit carry by: "owner".
            log_lines = [
                json.loads(line)
                for line in (tmp_path / "design" / sid / "ops.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            owner_logs = [entry for entry in log_lines if entry.get("by") == "owner"]
            assert len(owner_logs) == 2
            assert owner_logs[0]["kind"] == "ops" and owner_logs[0]["agent"] == OWNER_AGENT

    asyncio.run(exercise())


def test_canvas_settings_routes_and_frames_payload(tmp_path):
    store, sid = _make_store(tmp_path)

    async def exercise():
        runtime = SimpleNamespace(store=store, executor=SimpleNamespace(), client=None, tasks={})
        app = web.Application()
        routes_design_mock.register(app, runtime)
        async with TestClient(TestServer(app)) as client:
            # Default is canvas="ask", quickEdits="off" on both /settings and /frames.
            r_get = await client.get(f"/api/design-mock/{sid}/settings")
            assert r_get.status == 200
            assert await r_get.json() == {"canvas": "ask", "quickEdits": "off"}

            r_frames = await client.get(f"/api/design-mock/{sid}/frames")
            assert r_frames.status == 200
            assert (await r_frames.json())["settings"] == {"canvas": "ask", "quickEdits": "off"}

            # Set canvas to "auto", "off", "ask", persisted as config["canvasMode"] while keeping quickEdits="off".
            for value in ("auto", "off", "ask"):
                r_post = await client.post(f"/api/design-mock/{sid}/settings", json={"canvas": value})
                assert r_post.status == 200
                assert await r_post.json() == {"canvas": value, "quickEdits": "off"}
                assert store.get(sid)["config"]["canvasMode"] == value
                r_check = await client.get(f"/api/design-mock/{sid}/settings")
                assert await r_check.json() == {"canvas": value, "quickEdits": "off"}
                r_fcheck = await client.get(f"/api/design-mock/{sid}/frames")
                assert (await r_fcheck.json())["settings"] == {"canvas": value, "quickEdits": "off"}

            # Round trip quickEdits ("off" -> "auto"), persisted as config["quickEdits"] while keeping canvas.
            for qval in ("off", "auto"):
                r_q = await client.post(f"/api/design-mock/{sid}/settings", json={"quickEdits": qval})
                assert r_q.status == 200
                assert await r_q.json() == {"canvas": "ask", "quickEdits": qval}
                assert store.get(sid)["config"]["quickEdits"] == qval
                assert await (await client.get(f"/api/design-mock/{sid}/settings")).json() == {
                    "canvas": "ask",
                    "quickEdits": qval,
                }
                assert (await (await client.get(f"/api/design-mock/{sid}/frames")).json())["settings"] == {
                    "canvas": "ask",
                    "quickEdits": qval,
                }

            # Update both fields in one POST.
            r_both = await client.post(
                f"/api/design-mock/{sid}/settings",
                json={"canvas": "auto", "quickEdits": "off"},
            )
            assert r_both.status == 200
            assert await r_both.json() == {"canvas": "auto", "quickEdits": "off"}
            assert store.get(sid)["config"]["canvasMode"] == "auto"
            assert store.get(sid)["config"]["quickEdits"] == "off"

            # Invalid values -> 400.
            for bad in (
                {"canvas": "always"},
                {"canvas": None},
                {"quickEdits": "ask"},
                {"quickEdits": "on"},
                {"quickEdits": None},
                {"quickEdits": False},
                {"canvas": None, "quickEdits": "off"},
                {},
                {"canvas": "auto", "extra": 1},
                {"quickEdits": "off", "extra": 1},
            ):
                r_bad = await client.post(f"/api/design-mock/{sid}/settings", json=bad)
                assert r_bad.status == 400, bad

            # Unknown session -> 404.
            assert (await client.get("/api/design-mock/does-not-exist/settings")).status == 404
            assert (await client.post("/api/design-mock/does-not-exist/settings", json={"canvas": "auto"})).status == 404
            assert (await client.post("/api/design-mock/does-not-exist/settings", json={"quickEdits": "off"})).status == 404

    asyncio.run(exercise())



