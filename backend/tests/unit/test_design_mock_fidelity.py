"""Build modes (guide / exact), the static fidelity check, and updating code after a design edit."""
from __future__ import annotations

from pathlib import Path

from agentbox.design_mock import apply_ops, build_handoff, call as mock_tool_call, list_frames
from agentbox.design_mock.fidelity import check_fidelity, design_facts
from agentbox.memory.session_store import SessionStore

HEAD = "<style>.card{background:#FFF;color:#2d2420;border-radius:12px}.cta{background:#4a2810}</style>"
BODY = (
    '<header class="top"><h1>Your Cart</h1></header>'
    '<div class="card"><p class="name">House Flat White</p><input placeholder="Barista note"></div>'
    '<button class="cta">Place Order</button>'
)


def _store(tmp_path: Path):
    store = SessionStore(tmp_path / "sessions.sqlite")
    sid = store.create({"route": {"cli": "claude"}})["id"]
    apply_ops(store, sid, [
        {"op": "frame.create", "frame": "f1", "title": "Cart", "width": 390, "head": HEAD},
        {"op": "node.insert", "frame": "f1", "anchor": "body", "position": "append", "html": BODY},
    ])
    return store, sid


def _frame(store, sid):
    return next(f for f in list_frames(store, sid, include_html=True) if f["id"] == "f1")


def test_design_facts_lists_text_colours_and_classes(tmp_path):
    store, sid = _store(tmp_path)
    facts = design_facts(_frame(store, sid))
    assert facts["texts"] == ["Your Cart", "House Flat White", "Barista note", "Place Order"]
    assert facts["colours"] == ["#ffffff", "#2d2420", "#4a2810"]
    assert facts["classes"] == ["top", "card", "name", "cta"]


def test_guide_mode_judges_text_only(tmp_path):
    store, sid = _store(tmp_path)
    code = '<Card><h1>Your Cart</h1><p>House Flat White</p><Input placeholder="Barista note" /><Button>Place Order</Button></Card>'
    report = check_fidelity(_frame(store, sid), code, mode="guide")
    assert report["ok"] and report["score"] == 100 and report["judged"] == ["text"]
    assert report["colours"]["percent"] == 0 and report["classes"]["percent"] == 0  # listed, not judged


def test_exact_mode_needs_text_colours_and_classes(tmp_path):
    store, sid = _store(tmp_path)
    frame = _frame(store, sid)
    partial = '<div className="card"><h1>Your Cart</h1></div> .card{background:#fff}'
    report = check_fidelity(frame, partial, mode="exact")
    assert not report["ok"]
    assert "Place Order" in report["text"]["missing"]
    assert "#4a2810" in report["colours"]["missing"]
    assert "cta" in report["classes"]["missing"]
    full = BODY.replace("class=", "className=") + HEAD
    assert check_fidelity(frame, full, mode="exact")["ok"]


def test_handoff_instructions_follow_the_mode_and_remember_it(tmp_path):
    store, sid = _store(tmp_path)
    assert build_handoff(store, sid, "f1")["mode"] == "guide"
    exact = build_handoff(store, sid, "f1", mode="exact")
    assert exact["mode"] == "exact" and exact["instructions"].startswith("Mode: exact")
    assert build_handoff(store, sid, "f1")["mode"] == "exact"  # remembered on the frame
    assert _frame(store, sid)["buildMode"] == "exact"


def test_mock_check_and_mark_read_project_files(tmp_path):
    store, sid = _store(tmp_path)
    project = tmp_path / "project"
    (project / "src").mkdir(parents=True)
    (project / "src" / "Cart.jsx").write_text("<h1>Your Cart</h1><p>House Flat White</p>", encoding="utf-8")
    args = {"frame": "f1", "files": ["src/Cart.jsx", "../outside.txt", "src/missing.jsx"]}
    report = mock_tool_call(store, sid, "mock_check", args, workspace=str(project))
    assert report["filesRead"] == ["src/Cart.jsx"]
    assert report["filesNotRead"] == ["../outside.txt", "src/missing.jsx"]  # outside the project or absent
    assert report["text"]["percent"] == 50 and not report["ok"]

    marked = mock_tool_call(store, sid, "mock_mark",
                            {"frame": "f1", "status": "implemented", "files": ["src/Cart.jsx"], "mode": "guide"},
                            workspace=str(project))
    assert marked["ok"] and "warning" in marked and marked["fidelity"]["text"]["missing"] == ["Barista note", "Place Order"]
    frame = _frame(store, sid)
    assert frame["status"] == "implemented"
    assert frame["fidelity"] == {"mode": "guide", "ok": False, "score": 50, "text": 50, "colours": 0, "classes": 0}


def test_editing_a_built_screen_asks_for_a_code_update_not_a_rebuild(tmp_path):
    store, sid = _store(tmp_path)
    mock_tool_call(store, sid, "mock_mark", {"frame": "f1", "status": "implemented", "files": ["src/Cart.jsx"]})
    outline = mock_tool_call(store, sid, "mock_outline", {"frame": "f1"})
    button = next(n["id"] for n in outline["nodes"] if n.get("tag") == "button") if "nodes" in outline else None
    if button is None:
        frame = _frame(store, sid)
        import re
        button = re.search(r'<button[^>]*data-bf-id="([^"]+)"', frame["body"]).group(1)
    mock_tool_call(store, sid, "mock_edit", {"frame": "f1", "ops": [{"op": "node.text", "node": button, "text": "Pay now"}]})

    frame = _frame(store, sid)
    assert frame["status"] == "mock" and "fidelity" not in frame
    package = build_handoff(store, sid, "f1")
    assert package["previousBuild"]["files"] == ["src/Cart.jsx"]
    assert package["previousBuild"]["changes"] == [
        {"op": "node.text", "version": package["frame"]["version"], "node": button, "text": "Pay now"}
    ]
    assert package["instructions"].startswith("This screen was built in code before")


def test_scope_instructions_and_length_caps():
    from agentbox.design_mock.fidelity import (
        COMPONENT_INSTRUCTIONS,
        EXACT_INSTRUCTIONS,
        GUIDE_INSTRUCTIONS,
        LAYOUT_INSTRUCTIONS,
        STYLE_INSTRUCTIONS,
        instructions_for,
    )

    assert instructions_for("guide", "screen") == GUIDE_INSTRUCTIONS
    assert instructions_for("exact", "screen") == EXACT_INSTRUCTIONS
    assert instructions_for("guide", "part") == GUIDE_INSTRUCTIONS
    assert instructions_for("exact", "part") == EXACT_INSTRUCTIONS
    assert instructions_for("guide", "layout") == LAYOUT_INSTRUCTIONS
    assert instructions_for("exact", "layout") == LAYOUT_INSTRUCTIONS
    assert instructions_for("guide", "style") == STYLE_INSTRUCTIONS
    assert instructions_for("guide", "component") == COMPONENT_INSTRUCTIONS

    for txt in (LAYOUT_INSTRUCTIONS, STYLE_INSTRUCTIONS, COMPONENT_INSTRUCTIONS):
        assert len(txt) <= 900
        assert "mock_check" in txt and "mock_mark" in txt
        assert txt.index("mock_check") < txt.index("mock_mark")
        assert "differs" in txt.lower()


def test_scope_judging_rules_for_all_scopes(tmp_path):
    from agentbox.design_mock import DesignMockError
    import pytest

    store = SessionStore(tmp_path / "sessions.sqlite")
    sid = store.create({"route": {"cli": "claude"}})["id"]
    head = (
        "<style>"
        "body{font-family:'Inter', sans-serif;background:#faf7f4;color:#231815}"
        ".card{background:#ffffff;color:#2d2420;font-family:'Playfair Display', serif}"
        ".cta{background:#4a2810}"
        "</style>"
    )
    body = (
        '<header class="top"><h1>Your Cart</h1></header>'
        '<section class="hero"><h2>Fresh Brew</h2></section>'
        '<ul class="item-list"><li>Flat White</li></ul>'
        '<div class="card"><p class="name">House Flat White</p><button class="cta">Order Now</button></div>'
        '<footer><p>Store Hours</p></footer>'
    )
    apply_ops(store, sid, [
        {"op": "frame.create", "frame": "f1", "title": "Cart", "width": 390, "head": head},
        {"op": "node.insert", "frame": "f1", "anchor": "body", "position": "append", "html": body},
    ])
    frame = _frame(store, sid)
    import re
    card_id = re.search(r'<div[^>]*class="card"[^>]*data-bf-id="([^"]+)"|<div[^>]*data-bf-id="([^"]+)"[^>]*class="card"', frame["body"])
    card_node = card_id.group(1) or card_id.group(2)

    # 1. part/component without node -> error
    for bad_scope in ("part", "component"):
        with pytest.raises(DesignMockError):
            check_fidelity(frame, "<div />", scope=bad_scope)
        with pytest.raises(DesignMockError):
            build_handoff(store, sid, "f1", scope=bad_scope)
        err_h = mock_tool_call(store, sid, "mock_handoff", {"frame": "f1", "scope": bad_scope})
        assert "error" in err_h and "node" in err_h["error"].lower()
        err_c = mock_tool_call(store, sid, "mock_check", {"frame": "f1", "files": ["a.tsx"], "scope": bad_scope})
        assert "error" in err_c and "node" in err_c["error"].lower()

    # 2. part scope: limited to card subtree (ignores "Your Cart" / "Store Hours" outside the card).
    part_code = "<Card><p>House Flat White</p><Button>Order Now</Button></Card>"
    part_rep = check_fidelity(frame, part_code, mode="guide", scope="part", node=card_node)
    assert part_rep["ok"] and part_rep["scope"] == "part" and part_rep["node"] == card_node
    assert part_rep["text"]["percent"] == 100

    # 3. layout scope: judges section count and order only (no text, no colours).
    good_layout = (
        "<header><h1>Project Title</h1></header>"
        "<section className='hero'><h2>Different Copy</h2></section>"
        "<ul><li>Other item</li></ul>"
        "<article className='card'><p>Unrelated</p></article>"
        "<footer><p>Different Footer</p></footer>"
    )
    layout_ok = check_fidelity(frame, good_layout, scope="layout")
    assert layout_ok["ok"] and layout_ok["judged"] == ["layout"]
    assert "heuristic" in layout_ok["note"].lower()

    # Reordered / missing sections fail layout check (including same count in reversed order).
    bad_order = "<footer><p>End</p></footer><header><h1>Top</h1></header>"
    layout_bad = check_fidelity(frame, bad_order, scope="layout")
    assert not layout_bad["ok"]
    reversed_same_count = (
        "<footer><p>End</p></footer>"
        "<article className='card'><p>Card</p></article>"
        "<ul><li>Item</li></ul>"
        "<section className='hero'><h2>Hero</h2></section>"
        "<header><h1>Top</h1></header>"
    )
    assert not check_fidelity(frame, reversed_same_count, scope="layout")["ok"]

    # 4. style scope: judges colours and font families only (no markup or text).
    theme_css = ":root { --bg: #faf7f4; --ink: #231815; --card: #ffffff; --text: #2d2420; --cta: #4a2810; --font-body: 'Inter'; --font-display: 'Playfair Display'; }"
    style_ok = check_fidelity(frame, theme_css, scope="style")
    assert style_ok["ok"] and style_ok["judged"] == ["colours", "fonts"]
    assert style_ok["colours"]["percent"] == 100 and style_ok["fonts"]["percent"] == 100

    missing_font = ":root { --bg: #faf7f4; --ink: #231815; --card: #ffffff; --text: #2d2420; --cta: #4a2810; }"
    style_bad = check_fidelity(frame, missing_font, scope="style")
    assert not style_bad["ok"] and "Inter" in style_bad["fonts"]["missing"]

    # 5. component scope: subtree text found + component file exists.
    project = tmp_path / "proj"
    (project / "src" / "components").mkdir(parents=True)
    (project / "src" / "components" / "DrinkCard.tsx").write_text(
        "export function DrinkCard({ title = 'House Flat White', cta = 'Order Now' }) { return <div>{title}<button>{cta}</button></div>; }",
        encoding="utf-8",
    )
    comp_ok = mock_tool_call(
        store,
        sid,
        "mock_check",
        {"frame": "f1", "files": ["src/components/DrinkCard.tsx"], "scope": "component", "node": card_node},
        workspace=str(project),
    )
    assert comp_ok["ok"] and comp_ok["judged"] == ["text", "file"] and comp_ok["fileExists"] is True

    comp_missing_file = mock_tool_call(
        store,
        sid,
        "mock_check",
        {"frame": "f1", "files": ["src/components/Missing.tsx"], "scope": "component", "node": card_node},
        workspace=str(project),
    )
    assert not comp_missing_file["ok"]


def test_status_route_stores_scope_and_node_and_handoff_defaults_from_frame(tmp_path):
    import asyncio
    from types import SimpleNamespace
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer
    from agentbox.api import routes_design_mock

    store, sid = _store(tmp_path)
    frame = _frame(store, sid)
    import re
    card_match = re.search(r'<div[^>]*class="card"[^>]*data-bf-id="([^"]+)"|<div[^>]*data-bf-id="([^"]+)"[^>]*class="card"', frame["body"])
    card_node = card_match.group(1) or card_match.group(2)

    async def exercise():
        runtime = SimpleNamespace(store=store, executor=SimpleNamespace(), client=None, tasks={})
        app = web.Application()
        routes_design_mock.register(app, runtime)
        async with TestClient(TestServer(app)) as client:
            # Missing node for component scope -> 400
            r_err = await client.post(
                f"/api/design-mock/{sid}/frames/f1/status",
                json={"status": "approved", "scope": "component", "mode": "guide"},
            )
            assert r_err.status == 400

            # Valid scope + node stored on frame snapshot & emitted in status event.
            r_ok = await client.post(
                f"/api/design-mock/{sid}/frames/f1/status",
                json={"status": "approved", "scope": "component", "mode": "guide", "node": card_node},
            )
            assert r_ok.status == 200
            body = await r_ok.json()
            assert body["buildScope"] == "component" and body["buildNode"] == card_node

            # Snapshot carries buildScope and buildNode.
            snap = _frame(store, sid)
            assert snap["buildScope"] == "component" and snap["buildNode"] == card_node

            # Status event carries buildScope and buildNode.
            status_ev = [
                e["data"]
                for e in store.events(sid)
                if e["type"] == "design_mock" and e["data"].get("kind") == "frame" and e["data"].get("action") == "status"
            ][-1]
            assert status_ev["frame"]["buildScope"] == "component"
            assert status_ev["frame"]["buildNode"] == card_node

            # mock_handoff without scope/node inherits defaults from frame.
            pkg = build_handoff(store, sid, "f1")
            assert pkg["scope"] == "component" and pkg["mode"] == "guide" and pkg["node"] == card_node
            assert pkg["instructions"].startswith("Scope: component")

            # Switching to layout clears stale buildNode and returns layout instructions.
            r_lay = await client.post(
                f"/api/design-mock/{sid}/frames/f1/status",
                json={"status": "approved", "scope": "layout"},
            )
            assert r_lay.status == 200
            pkg_lay = build_handoff(store, sid, "f1")
            assert pkg_lay["scope"] == "layout" and "node" not in pkg_lay
            assert pkg_lay["instructions"].startswith("Scope: layout")

    asyncio.run(exercise())

