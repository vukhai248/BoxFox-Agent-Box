"""Unit tests for `mock_handoff`, `mock_mark`, frame status lifecycle, and HTTP routes."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest

from agentbox.api import routes_design_mock
from agentbox.delegation.mcp_bridge import Binding, TurnBridge, cli_config
from agentbox.delegation.mcp_server import TOOLS as MCP_TOOLS
from agentbox.design_mock import (
    DesignMockError,
    HANDOFF_INSTRUCTIONS,
    TOOLS,
    apply_ops,
    build_handoff,
    call as mock_tool_call,
    list_frames,
    set_frame_status,
)
from agentbox.memory.session_store import SessionStore

FIXTURE_HTML_PATH = Path(__file__).resolve().parent / "fixtures" / "v0006.html"


def _make_store(tmp_path: Path):
    store = SessionStore(tmp_path / "sessions.sqlite")
    parent = store.create({"route": {"cli": "claude"}})
    return store, parent["id"]


def _load_fixture_frame(store, sid: str, frame_id: str = "f2") -> None:
    html_text = FIXTURE_HTML_PATH.read_text(encoding="utf-8")
    apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "frame": frame_id, "title": "2. Chi tiết món (Product Detail)", "width": 390},
            {"op": "frame.regenerate", "frame": frame_id, "html": html_text},
        ],
        now=1000.0,
    )


def test_fixture_summary_tokens_sections_interactions_assets_and_size(tmp_path):
    store, sid = _make_store(tmp_path)
    _load_fixture_frame(store, sid, "f2")

    summary = build_handoff(store, sid, "f2")
    encoded = json.dumps(summary, ensure_ascii=False).encode("utf-8")
    assert len(encoded) < 6.5 * 1024, f"Summary too large: {len(encoded)} bytes"

    # Frame metadata
    assert summary["frame"] == {
        "id": "f2",
        "title": "2. Chi tiết món (Product Detail)",
        "width": 390,
        "version": 2,
        "status": "mock",
    }

    # Sections and semantic kinds
    sections = summary["sections"]
    assert 5 <= len(sections) <= 60
    kinds = {s["kind"] for s in sections}
    assert {"hero", "card", "grid", "list", "bar", "section"}.issubset(kinds)
    for row in sections:
        assert set(row) == {"id", "tag", "classes", "text", "children", "kind"}
        assert row["id"].startswith("n")

    # Tokens extracted from <style> and inline styles
    tokens = summary["tokens"]
    bg_vals = {item["value"]: item["count"] for item in tokens["colors"]["background"]}
    text_vals = {item["value"]: item["count"] for item in tokens["colors"]["text"]}
    border_vals = {item["value"]: item["count"] for item in tokens["colors"]["border"]}
    assert "#faf7f4" in bg_vals and bg_vals["#faf7f4"] >= 9
    assert "#fce8d5" in bg_vals
    assert "#231815" in text_vals and text_vals["#231815"] >= 10
    assert "#efe7de" in border_vals and border_vals["#efe7de"] >= 10
    assert all(len(tokens["colors"][k]) <= 12 for k in ("background", "text", "border"))

    assert tokens["variables"]["--primary"] == "#4A2810"
    assert tokens["variables"]["--accent"] == "#C97A3E"
    assert any("11px" == item["value"] for item in tokens["fontSizes"])
    assert any("600" == item["value"] for item in tokens["fontWeights"])
    assert any("10px" == item["value"] for item in tokens["radii"])
    assert len(tokens["spacing"]) > 0
    assert len(tokens["shadows"]) > 0

    # Interactions
    interactions = summary["interactions"]
    assert interactions["hasScript"] is True
    assert interactions["scriptLength"] > 1000
    events = [item["event"] for item in interactions["items"]]
    assert "onclick" in events
    assert any("selectSize" in item["target"] for item in interactions["items"])
    assert any("addToCartFeedback" in item["target"] for item in interactions["items"])

    # Assets
    assets = summary["assets"]
    assert assets["svg"] == 5
    assert assets["emoji"] >= 3
    assert "🔥" in assets["emojis"] and "📝" in assets["emojis"]

    # Instructions and next hints
    assert summary["instructions"] == HANDOFF_INSTRUCTIONS
    assert "mock_mark" in summary["instructions"]
    assert "data-bf-id" in summary["instructions"]
    assert summary["next"]["html"]["part"] == "html"
    assert summary["next"]["css"]["part"] == "css"


def test_section_kind_guesses_all_categories(tmp_path):
    store, sid = _make_store(tmp_path)
    html_snippet = """
    <header>Top Header</header>
    <nav>Main Nav</nav>
    <div class="hero-banner">Hero Welcome</div>
    <ul class="item-list"><li>Row 1</li></ul>
    <div class="product-grid" style="display: grid"><div>Cell</div></div>
    <article class="card">Card Body</article>
    <form><input type="text" placeholder="Email"></form>
    <footer>Bottom Footer</footer>
    <div class="bottom-bar" style="position: fixed; bottom: 0">Action Bar</div>
    <section>Plain Section</section>
    <a href="#checkout" data-bf-goto="f3">Go Checkout</a>
    <img src="data:image/png;base64,AA">
    <img src="https://evil.example/dropped.png">
    """
    apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "frame": "f1", "title": "All Kinds", "width": 390},
            {"op": "node.insert", "frame": "f1", "anchor": "body", "position": "append", "html": html_snippet},
        ],
    )
    summary = build_handoff(store, sid, "f1")
    kinds = [s["kind"] for s in summary["sections"]]
    for expected in ("header", "nav", "hero", "list", "grid", "card", "form", "footer", "bar", "section"):
        assert expected in kinds, f"Missing kind {expected} in {kinds}"

    events = {(i["event"], i["target"]) for i in summary["interactions"]["items"]}
    assert ("goto", "f3") in events
    assert ("href", "#checkout") in events
    assert summary["assets"]["img"] == 2
    assert summary["assets"]["imgData"] == 1
    assert summary["assets"]["imgDropped"] == 1


def test_parts_html_css_script_node_narrowing_and_60kb_cap(tmp_path):
    store, sid = _make_store(tmp_path)
    _load_fixture_frame(store, sid, "f2")

    html_part = build_handoff(store, sid, "f2", part="html")
    assert html_part["part"] == "html"
    assert html_part["truncated"] is False
    assert "data-bf-id=" in html_part["html"]
    assert "<script" not in html_part["html"].lower()
    assert "<style" not in html_part["html"].lower()

    css_part = build_handoff(store, sid, "f2", part="css")
    assert css_part["part"] == "css"
    assert "--primary: #4A2810" in css_part["css"]
    assert css_part["truncated"] is False

    script_part = build_handoff(store, sid, "f2", part="script")
    assert script_part["part"] == "script"
    assert "function selectSize" in script_part["script"]
    assert script_part["truncated"] is False

    # Node narrowing on summary and html
    # Find the node id of #options-section
    options_sec = next(s for s in build_handoff(store, sid, "f2")["sections"] if "Chọn kích cỡ" in s["text"])
    node_id = options_sec["id"]
    node_summary = build_handoff(store, sid, "f2", node=node_id, part="summary")
    assert node_summary["node"] == node_id
    assert node_summary["sections"][0]["id"] == node_id
    assert all(s["id"] != "n2" for s in node_summary["sections"])

    node_html = build_handoff(store, sid, "f2", node=node_id, part="html")
    assert node_html["node"] == node_id
    assert f'data-bf-id="{node_id}"' in node_html["html"]
    assert "hero-section" not in node_html["html"]

    # 60 KB truncation cap on large HTML/CSS
    big_css = "<style>.a{" + ("color:#123456;" * 5000) + "}</style>"
    big_body = "<div>" + ("<p>Hello world segment content</p>" * 2500) + "</div>"
    apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "frame": "fbig", "title": "Big", "width": 1280, "head": big_css},
            {"op": "node.insert", "frame": "fbig", "anchor": "body", "position": "append", "html": big_body},
        ],
    )
    capped_html = build_handoff(store, sid, "fbig", part="html")
    assert capped_html["truncated"] is True
    assert len(capped_html["html"].encode("utf-8")) <= 60 * 1024

    capped_css = build_handoff(store, sid, "fbig", part="css")
    assert capped_css["truncated"] is True
    assert len(capped_css["css"].encode("utf-8")) <= 60 * 1024


def test_unknown_frame_and_unknown_node_errors(tmp_path):
    store, sid = _make_store(tmp_path)
    _load_fixture_frame(store, sid, "f2")

    with pytest.raises(DesignMockError) as exc_frame:
        build_handoff(store, sid, "f99")
    assert exc_frame.value.code == "UNKNOWN_FRAME"
    assert "f2" in exc_frame.value.message

    with pytest.raises(DesignMockError) as exc_node:
        build_handoff(store, sid, "f2", node="n9999")
    assert exc_node.value.code == "UNKNOWN_ID"
    assert "Existing ids:" in exc_node.value.message

    res_tool = mock_tool_call(store, sid, "mock_handoff", {"frame": "f2", "node": "n9999"})
    assert "error" in res_tool and "Existing ids:" in res_tool["error"]


def test_status_transitions_events_edit_reset_and_helper_resolution(tmp_path):
    store, task_sid = _make_store(tmp_path)
    helper = store.create(
        {"rootId": task_sid, "agent": {"cli": "claude", "label": "Gemini"}, "delegation": {"helperIndex": 2}},
        parent_id=task_sid,
    )["id"]

    apply_ops(
        store,
        task_sid,
        [
            {"op": "frame.create", "frame": "f1", "title": "Home", "width": 390},
            {"op": "node.insert", "frame": "f1", "anchor": "body", "position": "append", "html": "<header><h1>Home</h1></header>"},
        ],
        now=100.0,
    )
    assert list_frames(store, task_sid)[0]["status"] == "mock"
    assert list_frames(store, task_sid)[0]["implementedFiles"] == []

    # Owner approves f1
    res_approve = set_frame_status(store, task_sid, "f1", "approved", by="owner", now=101.0)
    assert res_approve["status"] == "approved"
    assert list_frames(store, task_sid)[0]["status"] == "approved"

    # Helper session resolves to root task for both mock_handoff and mock_mark
    handoff_via_helper = mock_tool_call(store, helper, "mock_handoff", {"frame": "f1"})
    assert handoff_via_helper["frame"]["id"] == "f1"
    assert handoff_via_helper["frame"]["status"] == "approved"

    mark_via_helper = mock_tool_call(
        store,
        helper,
        "mock_mark",
        {"frame": "f1", "status": "implemented", "files": ["src/screens/Home.tsx", "src/components/Header.tsx"]},
        now=102.0,
    )
    assert mark_via_helper["ok"] is True
    assert mark_via_helper["status"] == "implemented"
    assert mark_via_helper["implementedFiles"] == ["src/screens/Home.tsx", "src/components/Header.tsx"]

    f1_snapshot = list_frames(store, task_sid, include_html=True)[0]
    assert f1_snapshot["status"] == "implemented"
    assert f1_snapshot["implementedFiles"] == ["src/screens/Home.tsx", "src/components/Header.tsx"]

    # Agent cannot call mock_mark with status="approved" or "mock"
    bad_mark = mock_tool_call(store, helper, "mock_mark", {"frame": "f1", "status": "approved", "files": []})
    assert "error" in bad_mark

    # Any later mock_edit on an approved or implemented frame resets status back to mock and emits status event
    apply_ops(
        store,
        task_sid,
        [{"op": "node.text", "frame": "f1", "node": "n2", "text": "Updated Home"}],
        now=103.0,
    )
    assert list_frames(store, task_sid)[0]["status"] == "mock"
    assert list_frames(store, task_sid)[0]["implementedFiles"] == []

    status_events = [
        e["data"]
        for e in store.events(task_sid)
        if e["type"] == "design_mock" and e["data"].get("kind") == "frame" and e["data"].get("action") == "status"
    ]
    assert [ev["frame"]["status"] for ev in status_events] == ["approved", "implemented", "mock"]
    assert status_events[1]["frame"]["files"] == ["src/screens/Home.tsx", "src/components/Header.tsx"]
    assert status_events[1]["agent"] == {"id": helper, "label": "Gemini · 2"}
    assert status_events[2]["frame"]["files"] == []

    ops_log = (tmp_path / "design" / task_sid / "ops.jsonl").read_text(encoding="utf-8").strip().splitlines()
    logged_actions = [json.loads(line).get("action") for line in ops_log if json.loads(line).get("kind") == "frame"]
    assert logged_actions == ["create", "status", "status", "status"]


def test_http_routes_and_mcp_bridge_preallow(tmp_path, monkeypatch):
    store, sid = _make_store(tmp_path)
    _load_fixture_frame(store, sid, "f2")

    from agentbox.delegation import mcp_server
    monkeypatch.setenv("BOXFOX_CANVAS_TOOLS", "1")
    tool_names = {t["name"] for t in mcp_server._current_tools()}
    assert {"mock_handoff", "mock_mark"}.issubset(tool_names)

    binding = Binding("http://127.0.0.1:1/mcp", "secret")
    claude_args, _ = cli_config("claude", [], {}, binding, canvas=True)
    assert any("mcp__boxfox__mock_handoff" in a for a in claude_args)
    assert any("mcp__boxfox__mock_mark" in a for a in claude_args)
    codex_args, _ = cli_config("codex", [], {}, binding, canvas=True)
    assert any('mcp_servers.boxfox.tools.mock_handoff.approval_mode="approve"' in a for a in codex_args)
    assert any('mcp_servers.boxfox.tools.mock_mark.approval_mode="approve"' in a for a in codex_args)

    def walk_enums(node):
        if isinstance(node, dict):
            if "enum" in node:
                assert all(isinstance(v, str) and v for v in node["enum"]), node
            for v in node.values():
                walk_enums(v)
        elif isinstance(node, list):
            for v in node:
                walk_enums(v)

    walk_enums(TOOLS)

    async def exercise():
        runtime = SimpleNamespace(store=store, executor=SimpleNamespace(), client=None, tasks={})
        app = web.Application()
        routes_design_mock.register(app, runtime)
        async with TestClient(TestServer(app)) as client:
            r_status = await client.post(f"/api/design-mock/{sid}/frames/f2/status", json={"status": "approved"})
            assert r_status.status == 200
            body_status = await r_status.json()
            assert body_status["status"] == "approved"

            # Route only allows approved | mock from the app
            r_bad = await client.post(f"/api/design-mock/{sid}/frames/f2/status", json={"status": "implemented"})
            assert r_bad.status == 400

            r_handoff = await client.get(f"/api/design-mock/{sid}/frames/f2/handoff?part=summary")
            assert r_handoff.status == 200
            pkg = await r_handoff.json()
            assert pkg["frame"]["id"] == "f2"
            assert pkg["frame"]["status"] == "approved"

            r_frames = await client.get(f"/api/design-mock/{sid}/frames")
            assert r_frames.status == 200
            frames_data = (await r_frames.json())["frames"]
            assert frames_data[0]["status"] == "approved"
            assert frames_data[0]["implementedFiles"] == []

        # Also test through TurnBridge MCP dispatch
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

            r_h = await post_mcp("mock_handoff", {"frame": "f2", "part": "summary"})
            assert json.loads(r_h.text)["frame"]["status"] == "approved"
            r_m = await post_mcp("mock_mark", {"frame": "f2", "status": "implemented", "files": ["src/ProductDetail.tsx"]})
            assert json.loads(r_m.text)["status"] == "implemented"
        finally:
            await bridge.revoke(bind)
            await bridge.close()

    asyncio.run(exercise())
