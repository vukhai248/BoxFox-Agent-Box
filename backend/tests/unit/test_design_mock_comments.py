"""Canvas wave 2: comments pinned to frames/elements (routes, events, outline marks, mock_frames, mock_comments)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from agentbox.api import routes_design_mock
from agentbox.delegation import mcp_server
from agentbox.design_mock import (
    OWNER_AGENT,
    TOOL_NAMES,
    TOOLS,
    add_comment,
    apply_ops,
    apply_owner_ops,
    call as mock_tool_call,
    list_comments,
    release_locks,
)
from agentbox.design_mock.ops import DesignMockError
from agentbox.design_mock.tools import PROMPT_HINT
from agentbox.memory.session_store import SessionStore


def _make_store(tmp_path: Path):
    store = SessionStore(tmp_path / "sessions.sqlite")
    parent = store.create({"route": {"cli": "claude"}})
    return store, parent["id"]


def _seed(store, sid):
    apply_ops(store, sid, [
        {"op": "frame.create", "frame": "f1", "title": "Home", "width": 390},
        {"op": "node.insert", "anchor": "body", "position": "append",
         "html": '<div class="box"><h1>Title</h1><button class="cta">Buy</button></div>'},
        {"op": "frame.create", "frame": "f2", "title": "Cart", "width": 390},
    ], now=100.0)
    release_locks(store, sid)


def _events(store, sid, start=0):
    return [e["data"] for e in store.events(sid)[start:] if e["type"] == "design_mock" and e["data"]["kind"] == "comment"]


def test_comment_routes_crud_events_and_errors(tmp_path):
    store, sid = _make_store(tmp_path)
    _seed(store, sid)

    async def exercise():
        runtime = SimpleNamespace(store=store)
        app = web.Application()
        routes_design_mock.register(app, runtime)
        async with TestClient(TestServer(app)) as client:
            base = f"/api/design-mock/{sid}/comments"
            r = await client.get(base)
            assert r.status == 200 and await r.json() == {"comments": []}

            r = await client.post(base, json={"frame": "f1", "node": "n3", "text": "  Make this green  "})
            assert r.status == 200
            c1 = (await r.json())["comment"]
            assert c1["id"] == "c1" and c1["frame"] == "f1" and c1["node"] == "n3" and c1["text"] == "Make this green"
            assert c1["status"] == "open" and c1["by"] == "Owner" and isinstance(c1["ts"], float)
            r = await client.post(base, json={"frame": "f1", "text": "Whole screen too dark"})
            c2 = (await r.json())["comment"]
            assert c2["id"] == "c2" and c2["node"] is None

            r = await client.post(base, json={"frame": "f9", "text": "x"})
            assert r.status == 404
            r = await client.post(base, json={"frame": "f1", "node": "n33", "text": "x"})
            assert r.status == 400
            bad = await r.json()
            assert bad["code"] == "UNKNOWN_NODE" and bad["nearest"] and "n3" in bad["error"]
            r = await client.post(base, json={"frame": "f1", "text": "x" * 501})
            assert r.status == 400
            r = await client.post(base, json={"frame": "f1", "text": "   "})
            assert r.status == 400

            r = await client.post(f"{base}/c1", json={"status": "done"})
            assert r.status == 200 and (await r.json())["comment"]["status"] == "done"
            r = await client.post(f"{base}/c1", json={"status": "open", "text": "Greener"})
            updated = (await r.json())["comment"]
            assert updated["status"] == "open" and updated["text"] == "Greener"
            r = await client.post(f"{base}/c1", json={"status": "maybe"})
            assert r.status == 400
            r = await client.post(f"{base}/c9", json={"status": "done"})
            assert r.status == 404

            r = await client.delete(f"{base}/c2")
            assert r.status == 200 and await r.json() == {"ok": True}
            r = await client.delete(f"{base}/c2")
            assert r.status == 404
            r = await client.get(base)
            assert [c["id"] for c in (await r.json())["comments"]] == ["c1"]

            # Ids keep counting after a delete.
            r = await client.post(base, json={"frame": "f2", "text": "Next"})
            assert (await r.json())["comment"]["id"] == "c3"

    asyncio.run(exercise())
    events = _events(store, sid)
    assert [e["action"] for e in events] == ["add", "add", "update", "update", "remove", "add"]
    assert events[0]["comment"]["id"] == "c1" and events[0]["agent"] == OWNER_AGENT
    assert events[4]["comment"]["id"] == "c2"


def test_comments_survive_edits_and_orphan_after_node_removed(tmp_path):
    store, sid = _make_store(tmp_path)
    _seed(store, sid)
    add_comment(store, sid, "f1", "n3", "Button label")
    # Agent and owner edits rewrite meta; comments must stay.
    apply_ops(store, sid, [{"op": "node.text", "frame": "f1", "node": "n2", "text": "Hello"}])
    release_locks(store, sid)
    apply_owner_ops(store, sid, "f1", [{"op": "node.remove", "node": "n3"}], base_version=3)
    comments = list_comments(store, sid)
    assert len(comments) == 1 and comments[0]["node"] == "n3"  # keeps the node id
    out = mock_tool_call(store, sid, "mock_outline", {"frame": "f1"})["outline"]
    assert "Comments without element:" in out and '💬c1 "Button label" (was n3)' in out


def test_outline_marks_and_mock_frames_counts(tmp_path):
    store, sid = _make_store(tmp_path)
    _seed(store, sid)
    add_comment(store, sid, "f1", "n3", "Make the buy button bigger and use the brand colour please, thanks a lot!!")
    add_comment(store, sid, "f1", "n3", 'Say "Order"')
    add_comment(store, sid, "f1", None, "Too dark")
    done = add_comment(store, sid, "f1", "n2", "Done one")
    from agentbox.design_mock import update_comment

    update_comment(store, sid, done["id"], status="done")
    outline = mock_tool_call(store, sid, "mock_outline", {"frame": "f1"})["outline"]
    button_line = next(line for line in outline.splitlines() if line.strip().startswith("n3 "))
    assert button_line.endswith(" 💬c1 \"Make the buy button bigger and use the brand colour please,…\" 💬c2 \"Say 'Order'\"")
    assert len("Make the buy button bigger and use the brand colour please,…") == 60
    assert "c4" not in outline
    assert outline.splitlines()[-2:] == ["Comments without element:", '  💬c3 "Too dark"']
    # Subtree outline marks the node but skips the loose list.
    sub = mock_tool_call(store, sid, "mock_outline", {"frame": "f1", "node": "n1"})["outline"]
    assert "💬c1" in sub and "Comments without element" not in sub
    frames = {f["id"]: f for f in mock_tool_call(store, sid, "mock_frames", {})["frames"]}
    assert frames["f1"]["openComments"] == 3 and frames["f2"]["openComments"] == 0


def test_mock_comments_list_resolve_reply(tmp_path):
    store, sid = _make_store(tmp_path)
    _seed(store, sid)
    add_comment(store, sid, "f1", "n3", "Bigger button")
    add_comment(store, sid, "f1", None, "Too dark")
    add_comment(store, sid, "f2", None, "Empty state")

    listed = mock_tool_call(store, sid, "mock_comments", {})
    assert listed["open"] == 3
    assert listed["comments"][0] == "c1 f1/n3 Owner: Bigger button"
    assert mock_tool_call(store, sid, "mock_comments", {"frame": "f2"})["comments"] == ["c3 f2 Owner: Empty state"]

    start = len(store.events(sid))
    out = mock_tool_call(store, sid, "mock_comments", {"resolve": ["c1", "c2"]})
    assert out["resolved"] == ["c1", "c2"] and out["open"] == 1
    events = _events(store, sid, start)
    assert [e["action"] for e in events] == ["update", "update"] and events[0]["agent"]["label"] == "Claude Code"
    stored = {c["id"]: c for c in list_comments(store, sid)}
    assert stored["c1"]["status"] == "done" and stored["c1"]["doneBy"] == "Claude Code"

    out = mock_tool_call(store, sid, "mock_comments", {"reply": {"id": "c3", "text": "Which empty state?"}})
    assert out["reply"] == "c4" and out["open"] == 1  # the reply is for the owner, not an open task for the agent
    reply = {c["id"]: c for c in list_comments(store, sid)}["c4"]
    assert reply["replyTo"] == "c3" and reply["by"] == "Claude Code" and reply["frame"] == "f2"

    assert "error" in mock_tool_call(store, sid, "mock_comments", {"resolve": ["c99"]})
    assert "error" in mock_tool_call(store, sid, "mock_comments", {"resolve": [f"c{i}" for i in range(21)]})
    assert "error" in mock_tool_call(store, sid, "mock_comments", {"reply": {"id": "c3"}})
    assert "error" in mock_tool_call(store, sid, "mock_comments", {"other": 1})
    # Unknown resolve ids change nothing.
    mock_tool_call(store, sid, "mock_comments", {"resolve": ["c3", "c99"]})
    assert {c["id"]: c for c in list_comments(store, sid)}["c3"]["status"] == "open"


def test_mock_comments_registered_gated_and_small(tmp_path, monkeypatch):
    assert "mock_comments" in TOOL_NAMES and "mock_comments" in mcp_server._CANVAS_TOOL_NAMES
    tool = next(t for t in TOOLS if t["name"] == "mock_comments")
    assert len(json.dumps(tool)) < 700
    assert "enum" not in json.dumps(tool)
    assert len(PROMPT_HINT) <= 700 and "mock_comments" in PROMPT_HINT

    async def call(name, arguments):
        return {"ok": True}

    monkeypatch.delenv("BOXFOX_CANVAS_TOOLS", raising=False)
    listed = asyncio.run(mcp_server.dispatch({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, call))
    assert "mock_comments" not in {t["name"] for t in listed["result"]["tools"]}
    refused = asyncio.run(mcp_server.dispatch({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                               "params": {"name": "mock_comments", "arguments": {}}}, call))
    assert "error" in refused
    monkeypatch.setenv("BOXFOX_CANVAS_TOOLS", "1")
    listed = asyncio.run(mcp_server.dispatch({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, call))
    assert "mock_comments" in {t["name"] for t in listed["result"]["tools"]}
    allowed = asyncio.run(mcp_server.dispatch({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                                               "params": {"name": "mock_comments", "arguments": {}}}, call))
    assert "result" in allowed


def test_add_comment_unknown_node_error_lists_ids(tmp_path):
    store, sid = _make_store(tmp_path)
    _seed(store, sid)
    try:
        add_comment(store, sid, "f1", "n9", "x")
        raise AssertionError("expected UNKNOWN_NODE")
    except DesignMockError as exc:
        assert exc.code == "UNKNOWN_NODE" and exc.status == 400 and exc.extra["nearest"]
