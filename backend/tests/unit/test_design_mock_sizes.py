"""Unit tests for flexible frame sizes, fixed-height artboards, frame.resize, and lint overflow."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest

from agentbox.api import routes_design_mock
from agentbox.design_mock import (
    DesignMockError,
    OWNER_AGENT,
    TOOLS,
    apply_ops,
    build_handoff,
    call as mock_tool_call,
    duplicate_frame,
    get_outline,
    list_frames,
    read_frame,
    release_locks,
    set_frame_status,
)
from agentbox.design_mock import ops as design_ops
from agentbox.design_mock.lint import lint_frame
from agentbox.design_mock.store import get_frame
from agentbox.memory.session_store import SessionStore


def _make_store(tmp_path: Path):
    store = SessionStore(tmp_path / "sessions.sqlite")
    parent = store.create({"route": {"cli": "claude"}})
    return store, parent["id"]


def test_create_and_resize_size_limits(tmp_path):
    store, sid = _make_store(tmp_path)

    # Boundary valid values: width 320..2560, height 200..4000, preset <= 24 chars
    res = apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "frame": "min_scr", "title": "Min", "width": 320},
            {"op": "frame.create", "frame": "max_art", "title": "Max", "width": 2560, "height": 4000, "preset": "A" * 24},
            {"op": "frame.create", "frame": "min_art", "title": "Small", "width": 600, "height": 200, "preset": "  Email  "},
        ],
        now=100.0,
    )
    assert res["ok"] is True
    by_id = {f["id"]: f for f in list_frames(store, sid, now=100.0)}
    assert by_id["min_scr"]["width"] == 320 and "height" not in by_id["min_scr"] and "preset" not in by_id["min_scr"]
    assert by_id["max_art"]["width"] == 2560 and by_id["max_art"]["height"] == 4000 and by_id["max_art"]["preset"] == "A" * 24
    assert by_id["min_art"]["width"] == 600 and by_id["min_art"]["height"] == 200 and by_id["min_art"]["preset"] == "Email"

    # Invalid widths
    for bad_w in (319, 2561, 0, -390, 390.5, True, False, "1440", None):
        with pytest.raises(DesignMockError) as exc:
            apply_ops(store, sid, [{"op": "frame.create", "title": "BadW", "width": bad_w}], now=101.0)
        assert exc.value.code == "INVALID_OP", bad_w
        with pytest.raises(DesignMockError) as exc2:
            apply_ops(store, sid, [{"op": "frame.resize", "frame": "min_scr", "width": bad_w}], now=101.0)
        assert exc2.value.code == "INVALID_OP", bad_w

    # Invalid heights
    for bad_h in (199, 4001, 0, -200, 720.5, True, False, "720"):
        with pytest.raises(DesignMockError) as exc:
            apply_ops(store, sid, [{"op": "frame.create", "title": "BadH", "width": 1080, "height": bad_h}], now=101.0)
        assert exc.value.code == "INVALID_OP", bad_h
        with pytest.raises(DesignMockError) as exc2:
            apply_ops(store, sid, [{"op": "frame.resize", "frame": "min_scr", "width": 1080, "height": bad_h}], now=101.0)
        assert exc2.value.code == "INVALID_OP", bad_h

    # Invalid presets (> 24 chars or non-string)
    for bad_p in ("X" * 25, 123, True, ["Social"]):
        with pytest.raises(DesignMockError) as exc:
            apply_ops(store, sid, [{"op": "frame.create", "title": "BadP", "width": 1080, "preset": bad_p}], now=101.0)
        assert exc.value.code == "INVALID_OP", bad_p
        with pytest.raises(DesignMockError) as exc2:
            apply_ops(store, sid, [{"op": "frame.resize", "frame": "min_scr", "width": 1080, "preset": bad_p}], now=101.0)
        assert exc2.value.code == "INVALID_OP", bad_p


def test_artboard_vs_screen_events_handoff_duplicate_and_resize(tmp_path):
    store, sid = _make_store(tmp_path)

    apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "frame": "f1", "title": "Landing", "width": 1440, "preset": "Desktop"},
            {"op": "node.insert", "frame": "f1", "anchor": "body", "position": "append", "html": "<main><h1>Hi</h1></main>"},
        ],
        now=100.0,
    )
    # Screen: no height in snapshot, read_frame, outline, or handoff
    f1 = list_frames(store, sid, include_html=True, now=100.0)[0]
    assert f1["width"] == 1440 and f1["preset"] == "Desktop" and "height" not in f1
    rd = read_frame(store, sid, "f1")
    assert rd["width"] == 1440 and rd["preset"] == "Desktop" and "height" not in rd
    assert "1440px" in get_outline(store, sid, "f1")
    handoff_screen = build_handoff(store, sid, "f1")
    assert handoff_screen["frame"] == {
        "id": "f1",
        "title": "Landing",
        "width": 1440,
        "preset": "Desktop",
        "version": 2,
        "status": "mock",
    }

    # Mark implemented, then resize screen -> artboard: bumps version, keeps body/ids, emits resize + status reset
    set_frame_status(store, sid, "f1", "implemented", files=["src/Landing.tsx"], now=101.0)
    ev_before = len(store.events(sid))
    res = apply_ops(
        store,
        sid,
        [{"op": "frame.resize", "frame": "f1", "width": 1080, "height": 1080, "preset": "Social"}],
        now=102.0,
    )
    assert res["ok"] is True and res["frame"] == "f1" and res["version"] == 3

    f1_art = list_frames(store, sid, include_html=True, now=102.0)[0]
    assert f1_art["width"] == 1080 and f1_art["height"] == 1080 and f1_art["preset"] == "Social"
    assert f1_art["status"] == "mock"
    assert 'data-bf-id="n1"' in f1_art["body"] and 'data-bf-id="n2"' in f1_art["body"]
    assert "1080x1080px" in get_outline(store, sid, "f1")

    new_events = [e["data"] for e in store.events(sid)[ev_before:] if e["type"] == "design_mock"]
    resize_ev = next(ev for ev in new_events if ev["kind"] == "frame" and ev["action"] == "resize")
    assert resize_ev["frame"] == {"id": "f1", "version": 3, "width": 1080, "height": 1080, "preset": "Social"}
    status_ev = next(ev for ev in new_events if ev["kind"] == "frame" and ev["action"] == "status")
    assert status_ev["frame"]["status"] == "mock" and status_ev["frame"]["height"] == 1080

    handoff_art = build_handoff(store, sid, "f1")
    assert handoff_art["frame"] == {
        "id": "f1",
        "title": "Landing",
        "width": 1080,
        "height": 1080,
        "preset": "Social",
        "version": 3,
        "status": "mock",
    }
    assert handoff_art["previousBuild"]["files"] == ["src/Landing.tsx"]

    # Duplicate preserves artboard height & preset
    dup = duplicate_frame(store, sid, "f1", now=103.0)["frame"]
    assert dup["width"] == 1080 and dup["height"] == 1080 and dup["preset"] == "Social"

    # Resize artboard back to screen (omit height) removes height
    ev_before2 = len(store.events(sid))
    apply_ops(store, sid, [{"op": "frame.resize", "frame": "f1", "width": 1920, "preset": "Wide"}], now=104.0)
    f1_wide = next(f for f in list_frames(store, sid, now=104.0) if f["id"] == "f1")
    assert f1_wide["width"] == 1920 and f1_wide["preset"] == "Wide" and "height" not in f1_wide
    resize_ev2 = next(
        e["data"]
        for e in store.events(sid)[ev_before2:]
        if e["type"] == "design_mock" and e["data"].get("action") == "resize"
    )
    assert resize_ev2["frame"] == {"id": "f1", "version": 4, "width": 1920, "preset": "Wide"}


def test_owner_resize_route_allowed_locks_conflicts_and_status_reset(tmp_path):
    store, sid = _make_store(tmp_path)
    apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "frame": "f1", "title": "Hero", "width": 390},
            {"op": "node.insert", "frame": "f1", "anchor": "body", "position": "append", "html": "<section><h1>Title</h1></section>"},
        ],
    )
    set_frame_status(store, sid, "f1", "approved", mode="guide", scope="screen")

    async def exercise():
        runtime = SimpleNamespace(store=store, executor=SimpleNamespace(), client=None, tasks={})
        app = web.Application()
        routes_design_mock.register(app, runtime)
        async with TestClient(TestServer(app)) as client:
            # 1. Locked by agent -> 409 FRAME_LOCKED
            r_locked = await client.post(
                f"/api/design-mock/{sid}/frames/f1/ops",
                json={"baseVersion": 2, "ops": [{"op": "frame.resize", "width": 1280, "height": 720, "preset": "Slide"}]},
            )
            assert r_locked.status == 409
            assert (await r_locked.json())["code"] == "FRAME_LOCKED"

            release_locks(store, sid)

            # 2. Stale version -> 409 VERSION_CONFLICT
            r_stale = await client.post(
                f"/api/design-mock/{sid}/frames/f1/ops",
                json={"baseVersion": 1, "ops": [{"op": "frame.resize", "width": 1280, "height": 720}]},
            )
            assert r_stale.status == 409
            assert (await r_stale.json())["code"] == "VERSION_CONFLICT"

            # 3. Cross-frame resize -> 400 INVALID_OP
            r_cross = await client.post(
                f"/api/design-mock/{sid}/frames/f1/ops",
                json={"baseVersion": 2, "ops": [{"op": "frame.resize", "frame": "f2", "width": 1440}]},
            )
            assert r_cross.status == 400
            assert (await r_cross.json())["code"] == "INVALID_OP"

            # 4. Out-of-range size -> 400 INVALID_OP
            r_bad = await client.post(
                f"/api/design-mock/{sid}/frames/f1/ops",
                json={"baseVersion": 2, "ops": [{"op": "frame.resize", "width": 100}]},
            )
            assert r_bad.status == 400
            assert (await r_bad.json())["code"] == "INVALID_OP"

            # 5. Valid owner resize -> 200, no lock taken, version bumped, resize + status reset emitted
            ev_before = len(store.events(sid))
            r_ok = await client.post(
                f"/api/design-mock/{sid}/frames/f1/ops",
                json={
                    "baseVersion": 2,
                    "ops": [{"op": "frame.resize", "width": 1280, "height": 720, "preset": "Slide"}],
                },
            )
            assert r_ok.status == 200
            body = await r_ok.json()
            assert body["ok"] is True and body["frame"] == "f1" and body["version"] == 3

            f1 = next(f for f in list_frames(store, sid, include_html=True) if f["id"] == "f1")
            assert f1["width"] == 1280 and f1["height"] == 720 and f1["preset"] == "Slide"
            assert f1["ownerAgent"] is None
            assert f1["status"] == "mock"
            assert 'data-bf-id="n1"' in f1["body"]

            new_evs = [e["data"] for e in store.events(sid)[ev_before:] if e["type"] == "design_mock"]
            assert [ev["action"] for ev in new_evs] == ["resize", "status"]
            assert all(ev["agent"] == OWNER_AGENT for ev in new_evs)
            assert new_evs[0]["frame"] == {"id": "f1", "version": 3, "width": 1280, "height": 720, "preset": "Slide"}

    asyncio.run(exercise())


def test_lint_overflow_custom_width_and_artboard_height(tmp_path):
    store, sid = _make_store(tmp_path)

    # Custom width: 650px overflows 600px email screen, but fits 1440px desktop screen
    apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "frame": "email", "title": "Email", "width": 600, "preset": "Email"},
            {"op": "node.insert", "frame": "email", "anchor": "body", "position": "append", "html": '<div style="width:650px">Wide</div>'},
            {"op": "frame.create", "frame": "desk", "title": "Desktop", "width": 1440, "preset": "Desktop"},
            {
                "op": "node.insert",
                "frame": "desk",
                "anchor": "body",
                "position": "append",
                "html": '<div style="width:650px">OK</div><div style="width:1500px">TooWide</div>',
            },
        ],
        now=100.0,
    )
    email_issues = lint_frame(get_frame(store, sid, "email"))
    assert any(i["rule"] == "overflow" and "600px frame" in i["msg"] for i in email_issues)

    desk_issues = lint_frame(get_frame(store, sid, "desk"))
    desk_overflows = [i for i in desk_issues if i["rule"] == "overflow"]
    assert len(desk_overflows) == 1 and "1500px" in desk_overflows[0]["msg"] and "1440px frame" in desk_overflows[0]["msg"]

    # Artboard single tall element -> flagged; inner scroll/clip or max-height -> skipped; screen -> never flagged
    apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "frame": "art1", "title": "Banner", "width": 1200, "height": 628, "preset": "Banner"},
            {
                "op": "node.insert",
                "frame": "art1",
                "anchor": "body",
                "position": "append",
                "html": (
                    '<div style="height:800px">Tall</div>'
                    '<div style="height:800px;max-height:600px">Capped</div>'
                    '<div style="overflow-y:auto;height:400px"><div style="height:900px">Scrollable</div></div>'
                ),
            },
        ],
        now=101.0,
    )
    art1_overflows = [i for i in lint_frame(get_frame(store, sid, "art1")) if i["rule"] == "overflow"]
    assert len(art1_overflows) == 1
    assert "628px artboard" in art1_overflows[0]["msg"]

    # Artboard stacked certain heights sum > artboard height -> flagged
    apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "frame": "art2", "title": "Slide", "width": 1280, "height": 720, "preset": "Slide"},
            {
                "op": "node.insert",
                "frame": "art2",
                "anchor": "body",
                "position": "append",
                "html": '<section style="height:400px">Top</section><section style="height:400px">Bottom</section>',
            },
        ],
        now=102.0,
    )
    art2_overflows = [i for i in lint_frame(get_frame(store, sid, "art2")) if i["rule"] == "overflow"]
    assert len(art2_overflows) == 1
    assert "720px artboard" in art2_overflows[0]["msg"] and "800px" in art2_overflows[0]["msg"]

    # Unheighted / uncertain content in artboard -> skipped (no false positives)
    apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "frame": "art3", "title": "Social", "width": 1080, "height": 1080, "preset": "Social"},
            {
                "op": "node.insert",
                "frame": "art3",
                "anchor": "body",
                "position": "append",
                "html": "<section><h1>Headline</h1><p>Paragraph without fixed pixel heights.</p></section>",
            },
        ],
        now=103.0,
    )
    assert not any(i["rule"] == "overflow" for i in lint_frame(get_frame(store, sid, "art3")))

    # Screen with tall stacked sections -> vertical artboard check does NOT fire
    apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "frame": "scr", "title": "Long Page", "width": 1440},
            {
                "op": "node.insert",
                "frame": "scr",
                "anchor": "body",
                "position": "append",
                "html": '<section style="height:1200px">Hero</section><section style="height:1200px">Body</section>',
            },
        ],
        now=104.0,
    )
    assert not any(i["rule"] == "overflow" for i in lint_frame(get_frame(store, sid, "scr")))


def test_schema_has_no_width_or_height_enums_and_removes_valid_widths():
    assert not hasattr(design_ops, "VALID_WIDTHS")
    edit_tool = next(t for t in TOOLS if t["name"] == "mock_edit")
    op_props = edit_tool["inputSchema"]["properties"]["ops"]["items"]["properties"]

    assert "frame.resize" in op_props["op"]["enum"]
    assert op_props["width"]["type"] == "integer"
    assert op_props["width"]["minimum"] == 320 and op_props["width"]["maximum"] == 2560
    assert "enum" not in op_props["width"]

    assert op_props["height"]["type"] == "integer"
    assert op_props["height"]["minimum"] == 200 and op_props["height"]["maximum"] == 4000
    assert "enum" not in op_props["height"]

    assert op_props["preset"]["type"] == "string" and op_props["preset"]["maxLength"] == 24
    assert "enum" not in op_props["preset"]

    # Every remaining enum in TOOLS must be string-only
    def check_enums(node):
        if isinstance(node, dict):
            if "enum" in node:
                assert node.get("type") == "string" and all(isinstance(v, str) for v in node["enum"]), node
            for v in node.values():
                check_enums(v)
        elif isinstance(node, list):
            for v in node:
                check_enums(v)

    check_enums(TOOLS)


def test_mock_guide_includes_size_guidance_within_2000_chars():
    from agentbox.design_mock.guide import GUIDE, guide

    full = guide()
    assert len(full["guide"]) <= 2000
    wf = GUIDE["workflow"]
    assert "390" in wf and "768" in wf and "1440" in wf
    assert "600" in wf and "artboard" in wf and "height" in wf
    assert "responsive" in wf.lower() and "Responsive" in wf
    # Existing mock_guide workflow contract assertions remain intact
    assert "mock_context" in wf and "mock_lint" in wf
    assert "tokens, components and folders" in wf
    assert "at most 2 project files" in wf
    assert "refresh: true" in wf


def test_mock_context_suggests_1440_for_websites_only(tmp_path):
    from agentbox.design_mock.context import MAX_CONTEXT_BYTES, scan_project

    # Website (React + Vite) -> suggests 1440
    web_dir = tmp_path / "web"
    web_dir.mkdir()
    (web_dir / "package.json").write_text(json.dumps({"dependencies": {"react": "^18.0.0"}}), encoding="utf-8")
    web_ctx, _ = scan_project(web_dir)
    assert web_ctx["hasUI"] is True
    assert web_ctx["suggestedWidth"] == 1440
    assert "1440" in web_ctx["sizeHint"]
    assert len(json.dumps(web_ctx, ensure_ascii=False, separators=(",", ":")).encode()) <= MAX_CONTEXT_BYTES

    # Plain HTML site -> suggests 1440
    html_dir = tmp_path / "static_site"
    html_dir.mkdir()
    (html_dir / "index.html").write_text("<!doctype html><h1>Site</h1>", encoding="utf-8")
    html_ctx, _ = scan_project(html_dir)
    assert html_ctx["suggestedWidth"] == 1440

    # Mobile (Expo / React Native) -> does NOT suggest 1440
    expo_dir = tmp_path / "expo_app"
    expo_dir.mkdir()
    (expo_dir / "package.json").write_text(
        json.dumps({"dependencies": {"expo": "^51.0.0", "react-native": "0.74.0", "react": "18.2.0"}}),
        encoding="utf-8",
    )
    expo_ctx, _ = scan_project(expo_dir)
    assert expo_ctx["framework"] == "expo"
    assert "suggestedWidth" not in expo_ctx and "sizeHint" not in expo_ctx

    # Mobile (Flutter) -> does NOT suggest 1440
    flutter_dir = tmp_path / "flutter_app"
    flutter_dir.mkdir()
    (flutter_dir / "pubspec.yaml").write_text("name: app\ndependencies:\n  flutter:\n    sdk: flutter\n", encoding="utf-8")
    flutter_ctx, _ = scan_project(flutter_dir)
    assert flutter_ctx["framework"] == "flutter"
    assert "suggestedWidth" not in flutter_ctx and "sizeHint" not in flutter_ctx

    # Non-UI project -> does NOT suggest 1440
    plain_dir = tmp_path / "cli"
    plain_dir.mkdir()
    (plain_dir / "README.md").write_text("# CLI tool\n", encoding="utf-8")
    plain_ctx, _ = scan_project(plain_dir)
    assert plain_ctx["hasUI"] is False
    assert "suggestedWidth" not in plain_ctx and "sizeHint" not in plain_ctx

