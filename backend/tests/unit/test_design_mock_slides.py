"""Unit tests for slide decks: ops, ordering, notes, owner route, handoff, history, guide, lint, and schema."""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest

from agentbox.api import routes_design_mock
from agentbox.design_mock import (
    DesignMockError,
    GUIDE_TOPICS,
    OWNER_AGENT,
    OWNER_ALLOWED_OPS,
    TOOLS,
    apply_ops,
    build_handoff,
    call as mock_tool_call,
    duplicate_frame,
    guide,
    list_frames,
    list_versions,
    read_frame,
    release_locks,
    restore_version,
    set_frame_status,
)
from agentbox.design_mock.guide import GUIDE
from agentbox.design_mock.lint import lint_frame
from agentbox.design_mock.store import get_frame
from agentbox.design_mock.tools import _EDIT_DESCRIPTION
from agentbox.memory.session_store import SessionStore


def _make_store(tmp_path: Path):
    store = SessionStore(tmp_path / "sessions.sqlite")
    parent = store.create({"route": {"cli": "claude"}})
    return store, parent["id"]


def _design_events(store, sid: str, start: int = 0) -> list[dict]:
    return [e["data"] for e in store.events(sid)[start:] if e["type"] == "design_mock"]


def test_slide_create_defaults_sizes_and_non_slide_clean(tmp_path):
    store, sid = _make_store(tmp_path)

    ev_start = len(store.events(sid))
    res = apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "frame": "s1", "title": "Cover", "deck": "pitch"},
            {
                "op": "frame.create",
                "frame": "s2",
                "title": "HD Slide",
                "deck": "pitch",
                "width": 1920,
                "height": 1080,
                "preset": "Full HD",
                "notes": "Speak for 30s.",
            },
            {"op": "frame.create", "frame": "scr", "title": "Web", "width": 1440},
        ],
        now=100.0,
    )
    assert res["ok"] is True

    by_id = {f["id"]: f for f in list_frames(store, sid, include_html=True, now=100.0)}
    assert by_id["s1"]["width"] == 1280 and by_id["s1"]["height"] == 720 and by_id["s1"]["preset"] == "Slide"
    assert by_id["s1"]["deck"] == "pitch" and by_id["s1"]["order"] == 0 and by_id["s1"]["notes"] == ""

    assert by_id["s2"]["width"] == 1920 and by_id["s2"]["height"] == 1080 and by_id["s2"]["preset"] == "Full HD"
    assert by_id["s2"]["deck"] == "pitch" and by_id["s2"]["order"] == 1 and by_id["s2"]["notes"] == "Speak for 30s."

    # Non-slide frame carries none of deck, order, notes.
    for key in ("deck", "order", "notes"):
        assert key not in by_id["scr"]
        assert key not in read_frame(store, sid, "scr")

    # Events carry slide fields on slides only.
    create_evs = [ev for ev in _design_events(store, sid, ev_start) if ev["kind"] == "frame" and ev["action"] == "create"]
    by_ev = {ev["frame"]["id"]: ev["frame"] for ev in create_evs}
    assert by_ev["s1"]["deck"] == "pitch" and by_ev["s1"]["order"] == 0 and by_ev["s1"]["notes"] == ""
    assert by_ev["s2"]["deck"] == "pitch" and by_ev["s2"]["order"] == 1 and by_ev["s2"]["notes"] == "Speak for 30s."
    for key in ("deck", "order", "notes"):
        assert key not in by_ev["scr"]

    # Slide with width only or height only -> INVALID_OP.
    for bad_op in (
        {"op": "frame.create", "title": "NoH", "deck": "pitch", "width": 1280},
        {"op": "frame.create", "title": "NoW", "deck": "pitch", "height": 720},
        {"op": "frame.create", "title": "BadDeck", "deck": "bad deck!"},
        {"op": "frame.create", "title": "LongDeck", "deck": "d" * 33},
        {"op": "frame.create", "title": "LongNotes", "deck": "pitch", "notes": "x" * 2001},
        {"op": "frame.create", "title": "NegIdx", "deck": "pitch", "index": -1},
        {"op": "frame.create", "title": "BoolIdx", "deck": "pitch", "index": True},
        {"op": "frame.create", "title": "NotesNoDeck", "width": 390, "notes": "hi"},
        {"op": "frame.create", "title": "IdxNoDeck", "width": 390, "index": 0},
    ):
        with pytest.raises(DesignMockError) as exc:
            apply_ops(store, sid, [bad_op], now=101.0)
        assert exc.value.code == "INVALID_OP", bad_op


def test_slide_caps_60_per_deck_and_8_decks_per_task(tmp_path):
    store, sid = _make_store(tmp_path)

    # 60 slides in deck d1 (3 batches of 20) -> ok.
    for batch in range(3):
        ops = [
            {"op": "frame.create", "title": f"Slide {batch * 20 + i + 1}", "deck": "d1"}
            for i in range(20)
        ]
        apply_ops(store, sid, ops, now=100.0 + batch)

    d1_slides = [f for f in list_frames(store, sid, now=105.0) if f.get("deck") == "d1"]
    assert len(d1_slides) == 60
    assert sorted(f["order"] for f in d1_slides) == list(range(60))

    # 61st slide in d1 -> rejected.
    with pytest.raises(DesignMockError) as exc_slide:
        apply_ops(store, sid, [{"op": "frame.create", "title": "Too many", "deck": "d1"}], now=106.0)
    assert exc_slide.value.code == "INVALID_OP"

    # Duplicating in full 60-slide deck -> rejected.
    with pytest.raises(DesignMockError) as exc_dup:
        duplicate_frame(store, sid, d1_slides[0]["id"], now=106.0)
    assert exc_dup.value.code == "INVALID_OP"

    # 7 more decks (d2..d8) -> total 8 decks ok.
    apply_ops(
        store,
        sid,
        [{"op": "frame.create", "title": f"Deck {n}", "deck": f"d{n}"} for n in range(2, 9)],
        now=107.0,
    )

    # 9th deck -> rejected.
    with pytest.raises(DesignMockError) as exc_deck:
        apply_ops(store, sid, [{"op": "frame.create", "title": "Ninth", "deck": "d9"}], now=108.0)
    assert exc_deck.value.code == "INVALID_OP"


def test_slide_index_insert_remove_densifies_and_deck_events(tmp_path):
    store, sid = _make_store(tmp_path)

    apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "frame": "s1", "title": "One", "deck": "pitch"},
            {"op": "frame.create", "frame": "s2", "title": "Two", "deck": "pitch"},
            {"op": "frame.create", "frame": "s3", "title": "Three", "deck": "pitch"},
            {"op": "frame.create", "frame": "o1", "title": "Other", "deck": "other"},
        ],
        now=100.0,
    )

    # Insert at index 0 -> shifts existing slides and emits deck order event.
    ev_start = len(store.events(sid))
    apply_ops(store, sid, [{"op": "frame.create", "frame": "s0", "title": "Zero", "deck": "pitch", "index": 0}], now=101.0)
    by_id = {f["id"]: f for f in list_frames(store, sid, now=101.0)}
    assert [by_id[k]["order"] for k in ("s0", "s1", "s2", "s3")] == [0, 1, 2, 3]
    assert by_id["o1"]["order"] == 0
    evs = _design_events(store, sid, ev_start)
    deck_evs = [e for e in evs if e["kind"] == "deck" and e["action"] == "order"]
    assert len(deck_evs) == 1
    assert deck_evs[0]["deck"] == "pitch" and deck_evs[0]["frames"] == ["s0", "s1", "s2", "s3"]

    # Insert in middle (index 2).
    apply_ops(store, sid, [{"op": "frame.create", "frame": "sm", "title": "Mid", "deck": "pitch", "index": 2}], now=102.0)
    by_id = {f["id"]: f for f in list_frames(store, sid, now=102.0)}
    assert [by_id[k]["order"] for k in ("s0", "s1", "sm", "s2", "s3")] == [0, 1, 2, 3, 4]

    # Remove middle slide -> re-densifies order and emits deck order event.
    ev_rm = len(store.events(sid))
    apply_ops(store, sid, [{"op": "frame.remove", "frame": "s1"}], now=103.0)
    by_id = {f["id"]: f for f in list_frames(store, sid, now=103.0)}
    assert "s1" not in by_id
    assert [by_id[k]["order"] for k in ("s0", "sm", "s2", "s3")] == [0, 1, 2, 3]
    rm_evs = _design_events(store, sid, ev_rm)
    assert [(e["kind"], e["action"]) for e in rm_evs] == [("frame", "remove"), ("deck", "order")]
    assert rm_evs[1]["deck"] == "pitch" and rm_evs[1]["frames"] == ["s0", "sm", "s2", "s3"]

    # Removing last slide of `other` emits deck order with empty frames list.
    ev_rm2 = len(store.events(sid))
    apply_ops(store, sid, [{"op": "frame.remove", "frame": "o1"}], now=104.0)
    rm2_evs = _design_events(store, sid, ev_rm2)
    assert rm2_evs[-1]["kind"] == "deck" and rm2_evs[-1]["deck"] == "other" and rm2_evs[-1]["frames"] == []


def test_frame_notes_op_bumps_version_keeps_status_and_emits_event(tmp_path):
    store, sid = _make_store(tmp_path)

    apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "frame": "s1", "title": "Intro", "deck": "pitch", "notes": "Draft"},
            {"op": "node.insert", "frame": "s1", "anchor": "body", "position": "append", "html": "<h1>Hello</h1>"},
            {"op": "frame.create", "frame": "scr", "title": "Screen", "width": 390},
        ],
        now=100.0,
    )
    set_frame_status(store, sid, "s1", "approved", by="owner", now=101.0)

    ev_start = len(store.events(sid))
    res = apply_ops(store, sid, [{"op": "frame.notes", "frame": "s1", "notes": "Pause for Q&A."}], now=102.0)
    assert res["ok"] is True and res["frame"] == "s1" and res["version"] == 3

    s1 = next(f for f in list_frames(store, sid, now=102.0) if f["id"] == "s1")
    assert s1["notes"] == "Pause for Q&A."
    assert s1["version"] == 3
    assert s1["status"] == "approved"  # status must NOT reset

    evs = _design_events(store, sid, ev_start)
    assert len(evs) == 1
    assert evs[0]["kind"] == "frame" and evs[0]["action"] == "notes"
    assert evs[0]["frame"] == {"id": "s1", "version": 3, "notes": "Pause for Q&A."}

    # Also does not reset `implemented` status or implementedFiles.
    set_frame_status(store, sid, "s1", "implemented", files=["src/Slide1.tsx"], now=103.0)
    apply_ops(store, sid, [{"op": "frame.notes", "frame": "s1", "notes": ""}], now=104.0)
    s1_after = next(f for f in list_frames(store, sid, now=104.0) if f["id"] == "s1")
    assert s1_after["notes"] == "" and s1_after["version"] == 4
    assert s1_after["status"] == "implemented" and s1_after["implementedFiles"] == ["src/Slide1.tsx"]

    # Version history records frame.notes.
    assert list_versions(store, sid, "s1")[0]["summary"] == ["frame.notes"]

    # Rejects non-slide frame, missing/non-string notes, >2000 chars.
    for bad in (
        {"op": "frame.notes", "frame": "scr", "notes": "nope"},
        {"op": "frame.notes", "frame": "s1"},
        {"op": "frame.notes", "frame": "s1", "notes": 123},
        {"op": "frame.notes", "frame": "s1", "notes": "a" * 2001},
    ):
        with pytest.raises(DesignMockError) as exc:
            apply_ops(store, sid, [bad], now=105.0)
        assert exc.value.code == "INVALID_OP", bad


def test_deck_order_validation_and_slide_resize(tmp_path):
    store, sid = _make_store(tmp_path)

    apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "frame": "s1", "title": "One", "deck": "pitch"},
            {"op": "frame.create", "frame": "s2", "title": "Two", "deck": "pitch"},
            {"op": "frame.create", "frame": "s3", "title": "Three", "deck": "pitch"},
            {"op": "frame.create", "frame": "o1", "title": "Other", "deck": "other"},
        ],
        now=100.0,
    )
    set_frame_status(store, sid, "s1", "approved", by="owner", now=101.0)

    ev_start = len(store.events(sid))
    res = apply_ops(store, sid, [{"op": "deck.order", "deck": "pitch", "frames": ["s3", "s1", "s2"]}], now=102.0)
    assert res["ok"] is True

    by_id = {f["id"]: f for f in list_frames(store, sid, now=102.0)}
    assert [by_id[k]["order"] for k in ("s3", "s1", "s2")] == [0, 1, 2]
    assert by_id["s1"]["version"] == 1 and by_id["s1"]["status"] == "approved"
    evs = _design_events(store, sid, ev_start)
    assert len(evs) == 1 and evs[0]["kind"] == "deck" and evs[0]["action"] == "order"
    assert evs[0]["deck"] == "pitch" and evs[0]["frames"] == ["s3", "s1", "s2"]

    # Invalid deck.order cases report INVALID_OP with current order in the message.
    for bad_frames in (
        ["s3", "s1"],            # missing s2
        ["s3", "s1", "s2", "o1"],  # extra from other deck
        ["s3", "s1", "s1"],      # duplicate
        ["s3", "s1", "missing"], # unknown id
        "s3,s1,s2",              # not a list
    ):
        with pytest.raises(DesignMockError) as exc:
            apply_ops(store, sid, [{"op": "deck.order", "deck": "pitch", "frames": bad_frames}], now=103.0)
        assert exc.value.code == "INVALID_OP"
        msg = exc.value.message
        assert msg.index("s3") < msg.index("s1") < msg.index("s2"), msg

    # Unknown deck -> INVALID_OP.
    with pytest.raises(DesignMockError) as exc_unk:
        apply_ops(store, sid, [{"op": "deck.order", "deck": "nope", "frames": ["s1"]}], now=103.0)
    assert exc_unk.value.code == "INVALID_OP"

    # frame.resize on a slide requires height.
    with pytest.raises(DesignMockError) as exc_rsz:
        apply_ops(store, sid, [{"op": "frame.resize", "frame": "s1", "width": 1920}], now=104.0)
    assert exc_rsz.value.code == "INVALID_OP"

    apply_ops(store, sid, [{"op": "frame.resize", "frame": "s1", "width": 1920, "height": 1080, "preset": "Full HD"}], now=105.0)
    s1 = next(f for f in list_frames(store, sid, now=105.0) if f["id"] == "s1")
    assert s1["width"] == 1920 and s1["height"] == 1080 and s1["deck"] == "pitch" and s1["order"] == 1


def test_owner_route_accepts_frame_notes_and_deck_order(tmp_path):
    assert {"frame.notes", "deck.order"} <= OWNER_ALLOWED_OPS
    store, sid = _make_store(tmp_path)
    apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "frame": "s1", "title": "Slide 1", "deck": "pitch"},
            {"op": "frame.create", "frame": "s2", "title": "Slide 2", "deck": "pitch"},
            {"op": "frame.create", "frame": "scr", "title": "Screen", "width": 390},
        ],
    )
    set_frame_status(store, sid, "s1", "approved", by="owner")

    async def exercise():
        runtime = SimpleNamespace(store=store, executor=SimpleNamespace(), client=None, tasks={})
        app = web.Application()
        routes_design_mock.register(app, runtime)
        async with TestClient(TestServer(app)) as client:
            # Locked by agent -> 409 FRAME_LOCKED for both ops.
            r1 = await client.post(
                f"/api/design-mock/{sid}/frames/s1/ops",
                json={"baseVersion": 1, "ops": [{"op": "frame.notes", "notes": "Blocked"}]},
            )
            assert r1.status == 409 and (await r1.json())["code"] == "FRAME_LOCKED"

            r2 = await client.post(
                f"/api/design-mock/{sid}/frames/s1/ops",
                json={"baseVersion": 1, "ops": [{"op": "deck.order", "deck": "pitch", "frames": ["s2", "s1"]}]},
            )
            assert r2.status == 409 and (await r2.json())["code"] == "FRAME_LOCKED"

            release_locks(store, sid)

            # Owner frame.notes succeeds without resetting status or taking lock.
            ev_notes = len(store.events(sid))
            r_notes = await client.post(
                f"/api/design-mock/{sid}/frames/s1/ops",
                json={"baseVersion": 1, "ops": [{"op": "frame.notes", "notes": "Owner speaker note."}]},
            )
            assert r_notes.status == 200
            notes_body = await r_notes.json()
            assert notes_body["ok"] is True and notes_body["frame"] == "s1" and notes_body["version"] == 2
            evs_n = _design_events(store, sid, ev_notes)
            assert len(evs_n) == 1 and evs_n[0]["kind"] == "frame" and evs_n[0]["action"] == "notes"
            assert evs_n[0]["agent"] == OWNER_AGENT
            assert evs_n[0]["frame"] == {"id": "s1", "version": 2, "notes": "Owner speaker note."}

            # Owner deck.order succeeds and emits deck event.
            ev_ord = len(store.events(sid))
            r_ord = await client.post(
                f"/api/design-mock/{sid}/frames/s1/ops",
                json={"baseVersion": 2, "ops": [{"op": "deck.order", "deck": "pitch", "frames": ["s2", "s1"]}]},
            )
            assert r_ord.status == 200
            ord_body = await r_ord.json()
            assert ord_body["ok"] is True and ord_body["frame"] == "s1" and ord_body["version"] == 2
            evs_o = _design_events(store, sid, ev_ord)
            assert len(evs_o) == 1 and evs_o[0]["kind"] == "deck" and evs_o[0]["action"] == "order"
            assert evs_o[0]["agent"] == OWNER_AGENT and evs_o[0]["frames"] == ["s2", "s1"]

            # Invalid owner deck.order (missing slide) -> 400 INVALID_OP with current order.
            r_bad = await client.post(
                f"/api/design-mock/{sid}/frames/s1/ops",
                json={"baseVersion": 2, "ops": [{"op": "deck.order", "deck": "pitch", "frames": ["s2"]}]},
            )
            assert r_bad.status == 400
            bad_json = await r_bad.json()
            assert bad_json["code"] == "INVALID_OP" and "s2" in bad_json["error"] and "s1" in bad_json["error"]

            # GET /frames snapshot carries deck/order/notes on slides only.
            r_snap = await client.get(f"/api/design-mock/{sid}/frames")
            assert r_snap.status == 200
            snap = {f["id"]: f for f in (await r_snap.json())["frames"]}
            assert snap["s1"]["status"] == "approved" and snap["s1"]["ownerAgent"] is None
            assert snap["s1"]["deck"] == "pitch" and snap["s1"]["order"] == 1 and snap["s1"]["notes"] == "Owner speaker note."
            assert snap["s2"]["deck"] == "pitch" and snap["s2"]["order"] == 0 and snap["s2"]["notes"] == ""
            for key in ("deck", "order", "notes"):
                assert key not in snap["scr"]

    asyncio.run(exercise())


def test_slide_handoff_restore_and_duplicate_keep_deck_and_notes(tmp_path):
    store, sid = _make_store(tmp_path)
    apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "frame": f"s{i}", "title": f"Slide {i}", "deck": "q4", "notes": f"Note {i}"}
            for i in range(1, 9)
        ],
        now=100.0,
    )
    apply_ops(
        store,
        sid,
        [{"op": "node.insert", "frame": "s3", "anchor": "body", "position": "append", "html": "<h1>Revenue</h1>"}],
        now=101.0,
    )
    release_locks(store, sid)

    # Handoff summary includes deck, 1-based position "3/8", and notes.
    pkg = build_handoff(store, sid, "s3", part="summary")
    assert pkg["frame"]["deck"] == "q4"
    assert pkg["frame"]["position"] == "3/8"
    assert pkg["frame"]["notes"] == "Note 3"

    # Restore keeps deck, order, and notes.
    apply_ops(store, sid, [{"op": "node.text", "frame": "s3", "node": "n1", "text": "Updated"}], now=102.0)
    release_locks(store, sid)
    ev_rest = len(store.events(sid))
    restore_version(store, sid, "s3", 2, base_version=3, now=103.0)
    s3 = next(f for f in list_frames(store, sid, now=103.0) if f["id"] == "s3")
    assert s3["deck"] == "q4" and s3["order"] == 2 and s3["notes"] == "Note 3"
    rest_ev = next(e for e in _design_events(store, sid, ev_rest) if e["action"] == "replace")
    assert rest_ev["frame"]["deck"] == "q4" and rest_ev["frame"]["order"] == 2 and rest_ev["frame"]["notes"] == "Note 3"

    # Duplicate keeps deck/notes and goes right after its source (index 3, shifting s4..s8).
    ev_dup = len(store.events(sid))
    dup = duplicate_frame(store, sid, "s3", now=104.0)["frame"]
    assert dup["deck"] == "q4" and dup["notes"] == "Note 3" and dup["order"] == 3
    by_id = {f["id"]: f for f in list_frames(store, sid, now=104.0)}
    expected_ids = ["s1", "s2", "s3", dup["id"], "s4", "s5", "s6", "s7", "s8"]
    assert [by_id[k]["order"] for k in expected_ids] == list(range(9))
    dup_evs = _design_events(store, sid, ev_dup)
    assert [(e["kind"], e["action"]) for e in dup_evs] == [("frame", "create"), ("deck", "order")]
    assert dup_evs[1]["deck"] == "q4" and dup_evs[1]["frames"] == expected_ids


def test_slides_guide_sizes_and_tool_schema():
    assert "slides" in GUIDE_TOPICS
    slides_guide = mock_tool_call(None, "s", "mock_guide", {"topic": "slides"})
    assert slides_guide == guide("slides")
    assert slides_guide["topic"] == "slides"
    assert len(slides_guide["guide"]) <= 700
    for token in ("1280x720", "1920x1080", "1080x1350", "style.set", "24px", "40 words", "notes", "5-12", "deck.order", "mock_lint"):
        assert token in slides_guide["guide"], token

    all_guide = mock_tool_call(None, "s", "mock_guide", {})
    assert all_guide == guide()
    assert all_guide["topic"] == "all"
    assert len(all_guide["guide"]) <= 2000
    assert GUIDE["slides"] not in all_guide["guide"]

    # Tool schemas: mock_guide names slides; mock_edit has slide ops & props; _EDIT_DESCRIPTION growth <= 120 chars.
    guide_tool = next(t for t in TOOLS if t["name"] == "mock_guide")
    assert "slides" in guide_tool["description"]
    assert "slides" in guide_tool["inputSchema"]["properties"]["topic"]["enum"]

    edit_tool = next(t for t in TOOLS if t["name"] == "mock_edit")
    op_props = edit_tool["inputSchema"]["properties"]["ops"]["items"]["properties"]
    assert "frame.notes" in op_props["op"]["enum"]
    assert "deck.order" in op_props["op"]["enum"]
    assert op_props["deck"]["type"] == "string"
    assert op_props["notes"]["type"] == "string"
    assert op_props["index"]["type"] == "integer" and op_props["index"]["minimum"] == 0
    assert op_props["frames"]["type"] == "array" and op_props["frames"]["items"]["type"] == "string"
    assert len(_EDIT_DESCRIPTION) <= 429 + 120


def test_slide_lint_rules_only_on_slides(tmp_path):
    store, sid = _make_store(tmp_path)
    words_79 = " ".join(f"w{i}" for i in range(79))
    words_81 = " ".join(f"w{i}" for i in range(81))

    apply_ops(
        store,
        sid,
        [
            {"op": "style.set", "head": "<style>body{font-size:24px;color:#111;background:#fff}</style>"},
            {"op": "frame.create", "frame": "s_ok", "title": "Clean", "deck": "pitch"},
            {
                "op": "node.insert",
                "frame": "s_ok",
                "anchor": "body",
                "position": "append",
                "html": f'<h1>Title</h1><p>{words_79}</p><span style="display:none">hidden extra words ignored</span>',
            },
            {"op": "frame.create", "frame": "s_bad", "title": "Crowded", "deck": "pitch"},
            {
                "op": "node.insert",
                "frame": "s_bad",
                "anchor": "body",
                "position": "append",
                "html": (
                    f'<p style="font-size:18px">Too small</p>'
                    f'<p>{words_81}</p>'
                    f'<section style="height:400px">Top</section><section style="height:400px">Bottom</section>'
                ),
            },
            {"op": "frame.create", "frame": "web", "title": "Page", "width": 1440},
            {
                "op": "node.insert",
                "frame": "web",
                "anchor": "body",
                "position": "append",
                "html": f'<p style="font-size:16px">{words_81} extra words for web</p>',
            },
        ],
        now=100.0,
    )

    # Clean slide (80 words + hidden text, 24px body) -> no slide issues.
    ok_rules = {i["rule"] for i in lint_frame(get_frame(store, sid, "s_ok"))}
    assert "slide-small-text" not in ok_rules
    assert "slide-too-much-text" not in ok_rules

    # Bad slide -> slide-small-text, slide-too-much-text, and artboard overflow all fire.
    bad_issues = lint_frame(get_frame(store, sid, "s_bad"))
    bad_rules = {i["rule"] for i in bad_issues}
    assert "slide-small-text" in bad_rules
    assert "slide-too-much-text" in bad_rules
    assert any(i["rule"] == "overflow" and "720px artboard" in i["msg"] for i in bad_issues)

    # Non-slide frame -> slide-only rules never fire.
    web_rules = {i["rule"] for i in lint_frame(get_frame(store, sid, "web"))}
    assert "slide-small-text" not in web_rules
    assert "slide-too-much-text" not in web_rules
