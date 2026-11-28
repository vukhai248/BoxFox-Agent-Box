"""Canvas wave 2: frame version history, restore, and duplicate (routes + store)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from agentbox.api import routes_design_mock
from agentbox.design_mock import (
    OWNER_AGENT,
    apply_ops,
    apply_owner_ops,
    list_frames,
    list_versions,
    read_version,
    release_locks,
    restore_version,
    set_frame_status,
)
from agentbox.design_mock.history import MAX_VERSIONS_LISTED, _split_version_file
from agentbox.design_mock.ops import DesignMockError, build_standalone_html
from agentbox.memory.session_store import SessionStore


def _make_store(tmp_path: Path):
    store = SessionStore(tmp_path / "sessions.sqlite")
    parent = store.create({"route": {"cli": "claude"}})
    return store, parent["id"]


def _seed(store, sid):
    apply_ops(store, sid, [
        {"op": "style.set", "head": "<style>:root{--c:#111}</style>"},
        {"op": "frame.create", "frame": "f1", "title": "Home", "width": 390},
        {"op": "node.insert", "anchor": "body", "position": "append",
         "html": '<div class="box"><h1>Old title</h1><p>Body</p></div>'},
    ], now=100.0)
    release_locks(store, sid)
    apply_owner_ops(store, sid, "f1", [{"op": "node.text", "node": "n2", "text": "New title"}], base_version=2, now=110.0)


def _frame(store, sid, fid="f1"):
    return next(f for f in list_frames(store, sid, include_html=True) if f["id"] == fid)


def _events(store, sid, start=0):
    return [e["data"] for e in store.events(sid)[start:] if e["type"] == "design_mock"]


def _log(tmp_path, sid):
    path = tmp_path / "design" / sid / "ops.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_versions_newest_first_with_summary_and_who(tmp_path):
    store, sid = _make_store(tmp_path)
    _seed(store, sid)
    set_frame_status(store, sid, "f1", "approved", by="owner")  # a status event is not a version
    versions = list_versions(store, sid, "f1")
    assert [v["version"] for v in versions] == [3, 2]
    newest, first = versions
    assert newest["by"] == "Owner" and newest["summary"] == ["node.text n2"] and newest["ts"] == 110.0
    assert newest["bytes"] > 0
    # v1 (create) and the insert share one stored file (one batch): the summary covers both.
    assert first["by"] == "Claude Code"
    assert first["summary"] == ["frame.create", "node.insert body"]


def test_versions_summary_capped_and_list_capped(tmp_path):
    store, sid = _make_store(tmp_path)
    apply_ops(store, sid, [{"op": "frame.create", "frame": "f1", "title": "A", "width": 390}], now=1.0)
    apply_ops(store, sid, [
        {"op": "node.insert", "frame": "f1", "anchor": "body", "position": "append", "html": f"<p>{i}</p>"}
        for i in range(8)
    ], now=2.0)
    apply_ops(store, sid, [
        {"op": "node.text", "frame": "f1", "node": f"n{i + 1}", "text": "x"} for i in range(8)
    ], now=2.5)
    assert len(list_versions(store, sid, "f1")[0]["summary"]) == 5
    for i in range(MAX_VERSIONS_LISTED + 3):
        apply_ops(store, sid, [{"op": "node.text", "frame": "f1", "node": "n1", "text": str(i)}], now=3.0 + i)
    versions = list_versions(store, sid, "f1")
    assert len(versions) == MAX_VERSIONS_LISTED
    assert versions[0]["version"] > versions[-1]["version"]


def test_read_version_returns_stored_head_and_body(tmp_path):
    store, sid = _make_store(tmp_path)
    _seed(store, sid)
    old = read_version(store, sid, "f1", 2)
    assert old["version"] == 2 and "Old title" in old["body"] and "New title" not in old["body"]
    assert old["head"] == "<style>:root{--c:#111}</style>"
    try:
        read_version(store, sid, "f1", 99)
        raise AssertionError("expected UNKNOWN_VERSION")
    except DesignMockError as exc:
        assert exc.code == "UNKNOWN_VERSION" and exc.status == 404


def test_split_version_file_round_trips_attrs_and_tricky_body():
    frame = {"title": "T <x>", "head": "<style>a{}</style>", "htmlAttrs": ' lang="vi"',
             "bodyAttrs": ' class="a>b" style="x"', "body": '<script>var s="\n</body>\n</html>";</script><p>x</p>'}
    parts = _split_version_file(build_standalone_html(frame, shared_head=""))
    assert parts == {"htmlAttrs": ' lang="vi"', "head": "<style>a{}</style>",
                     "bodyAttrs": ' class="a>b" style="x"', "body": frame["body"]}


def test_restore_creates_new_version_event_log_status_reset_and_refusals(tmp_path):
    store, sid = _make_store(tmp_path)
    _seed(store, sid)
    set_frame_status(store, sid, "f1", "implemented", files=["src/Home.tsx"])

    async def exercise():
        runtime = SimpleNamespace(store=store)
        app = web.Application()
        routes_design_mock.register(app, runtime)
        async with TestClient(TestServer(app)) as client:
            r = await client.get(f"/api/design-mock/{sid}/frames/f1/versions")
            assert r.status == 200 and [v["version"] for v in (await r.json())["versions"]] == [3, 2]
            r = await client.get(f"/api/design-mock/{sid}/frames/f1/versions/2")
            assert r.status == 200 and "Old title" in (await r.json())["body"]
            r = await client.get(f"/api/design-mock/{sid}/frames/f1/versions/42")
            assert r.status == 404 and (await r.json())["code"] == "UNKNOWN_VERSION"
            r = await client.get(f"/api/design-mock/{sid}/frames/nope/versions")
            assert r.status == 404

            # Conflict: stale base version.
            r = await client.post(f"/api/design-mock/{sid}/frames/f1/restore", json={"version": 2, "baseVersion": 2})
            assert r.status == 409 and (await r.json())["version"] == 3
            # Unknown version.
            r = await client.post(f"/api/design-mock/{sid}/frames/f1/restore", json={"version": 9, "baseVersion": 3})
            assert r.status == 404

            ev_start = len(store.events(sid))
            r = await client.post(f"/api/design-mock/{sid}/frames/f1/restore", json={"version": 2, "baseVersion": 3})
            assert r.status == 200
            body = await r.json()
            assert body["ok"] is True and body["version"] == 4 and body["restoredFrom"] == 2

            frame = _frame(store, sid)
            assert frame["version"] == 4 and "Old title" in frame["body"] and 'data-bf-id="n2"' in frame["body"]
            assert frame["status"] == "mock"
            assert frame["head"] == "<style>:root{--c:#111}</style>"  # shared style not copied into the frame head
            events = _events(store, sid, ev_start)
            assert [(e["kind"], e["action"]) for e in events] == [("frame", "replace"), ("frame", "status")]
            replace = events[0]
            assert replace["agent"] == OWNER_AGENT
            assert set(replace["frame"]) >= {"id", "version", "head", "body"} and replace["frame"]["version"] == 4
            entry = [e for e in _log(tmp_path, sid) if e.get("kind") == "ops"][-1]
            assert entry["by"] == "owner" and entry["ops"] == [{"op": "frame.restore", "version": 2}]
            # History is never rewritten: v2, v3 and the new v4 are all listed.
            versions = list_versions(store, sid, "f1")
            assert [v["version"] for v in versions] == [4, 3, 2]
            assert versions[0]["summary"] == ["frame.restore v2"] and versions[0]["by"] == "Owner"

            # Locked by an agent -> FRAME_LOCKED.
            apply_ops(store, sid, [{"op": "node.text", "frame": "f1", "node": "n3", "text": "Agent"}])
            r = await client.post(f"/api/design-mock/{sid}/frames/f1/restore", json={"version": 3, "baseVersion": 5})
            assert r.status == 409
            locked = await r.json()
            assert locked["code"] == "FRAME_LOCKED" and locked["owner"] == "Claude Code"

            r = await client.post(f"/api/design-mock/{sid}/frames/f1/restore", json={"version": 2})
            assert r.status == 400

    asyncio.run(exercise())


def test_restore_resanitises_stored_content(tmp_path):
    store, sid = _make_store(tmp_path)
    _seed(store, sid)
    path = tmp_path / "design" / sid / "frames" / "f1" / "v0002.html"
    text = path.read_text(encoding="utf-8").replace(
        "<p data-bf-id=\"n3\">Body</p>",
        '<p data-bf-id="n3" onclick="x()">Body</p><iframe src="https://evil.example"></iframe>'
        '<img src="https://evil.example/a.png"><span>new</span>',
    )
    path.write_text(text, encoding="utf-8")
    restore_version(store, sid, "f1", 2, base_version=3)
    body = _frame(store, sid)["body"]
    assert "iframe" not in body and "evil.example" not in body
    assert 'data-bf-id="n3"' in body
    assert 'data-bf-id="n4"' in body and 'data-bf-id="n5"' in body  # missing ids stamped from nextId


def test_duplicate_names_body_and_create_event(tmp_path):
    store, sid = _make_store(tmp_path)
    _seed(store, sid)

    async def exercise():
        runtime = SimpleNamespace(store=store)
        app = web.Application()
        routes_design_mock.register(app, runtime)
        async with TestClient(TestServer(app)) as client:
            ev_start = len(store.events(sid))
            r = await client.post(f"/api/design-mock/{sid}/frames/f1/duplicate", json={})
            assert r.status == 200
            dup = (await r.json())["frame"]
            assert dup["id"] == "f2" and dup["title"] == "Home · B" and dup["width"] == 390 and dup["version"] == 1
            assert dup["body"] == _frame(store, sid)["body"] and dup["ownerAgent"] is None
            events = _events(store, sid, ev_start)
            assert len(events) == 1 and events[0]["kind"] == "frame" and events[0]["action"] == "create"
            assert events[0]["agent"] == OWNER_AGENT and "New title" in events[0]["frame"]["body"]

            r = await client.post(f"/api/design-mock/{sid}/frames/f1/duplicate")
            assert (await r.json())["frame"]["title"] == "Home · C"
            r = await client.post(f"/api/design-mock/{sid}/frames/f2/duplicate", json={})
            assert (await r.json())["frame"]["title"] == "Home · D"
            r = await client.post(f"/api/design-mock/{sid}/frames/f1/duplicate", json={"title": "Dark"})
            assert (await r.json())["frame"]["title"] == "Dark"
            r = await client.post(f"/api/design-mock/{sid}/frames/f9/duplicate", json={})
            assert r.status == 404
            r = await client.post(f"/api/design-mock/{sid}/frames/f1/duplicate", json={"title": ""})
            assert r.status == 400

    asyncio.run(exercise())
    order = [f["id"] for f in list_frames(store, sid)]
    assert order == ["f1", "f2", "f3", "f4", "f5"]
    # Own head copied; shared style still composes; one version file and a create log entry without the body.
    assert _frame(store, sid, "f2")["head"] == "<style>:root{--c:#111}</style>"
    assert (tmp_path / "design" / sid / "frames" / "f2" / "v0001.html").is_file()
    create = next(e for e in _log(tmp_path, sid) if e.get("from") == "f1")
    assert create["action"] == "create" and "body" not in create["frame"]
    assert list_versions(store, sid, "f2")[0]["summary"] == ["frame.duplicate f1"]
    # A later agent edit keeps working on the duplicate.
    assert apply_ops(store, sid, [{"op": "node.text", "frame": "f2", "node": "n2", "text": "Variant"}])["version"] == 2


def test_old_versions_gzipped_and_all_readers_support_both_forms(tmp_path):
    import gzip
    from agentbox.design_mock import build_handoff, call as mock_tool_call
    from agentbox.design_mock.store import GZIP_MAX_PER_WRITE, PLAIN_VERSIONS_KEEP, compact_frame_versions, read_version_text

    store, sid = _make_store(tmp_path)
    apply_ops(store, sid, [
        {"op": "style.set", "head": "<style>:root{--brand:#4a2810}.hero{color:#231815}</style>"},
        {"op": "frame.create", "frame": "f1", "title": "Menu", "width": 390},
        {"op": "node.insert", "frame": "f1", "anchor": "body", "position": "append",
         "html": '<section class="hero"><h1>Version 2</h1><p>Espresso</p></section>'},
    ], now=100.0)
    # Mark implemented at v2 so previousBuild later spans across gzipped versions.
    set_frame_status(store, sid, "f1", "implemented", files=["src/Menu.tsx"], now=101.0)

    # Write 13 more edits (versions 3..15 -> 14 stored files: v2..v15).
    for v in range(3, 16):
        apply_ops(store, sid, [{"op": "node.text", "frame": "f1", "node": "n2", "text": f"Version {v}"}], now=100.0 + v)
    release_locks(store, sid)

    fdir = tmp_path / "design" / sid / "frames" / "f1"
    plain_files = sorted(p.name for p in fdir.glob("*.html"))
    gz_files = sorted(p.name for p in fdir.glob("*.html.gz"))
    # Newest 10 (v0006..v0015) stay plain; older 4 (v0002..v0005) are gzipped.
    assert len(plain_files) == PLAIN_VERSIONS_KEEP
    assert plain_files == [f"v{v:04d}.html" for v in range(6, 16)]
    assert gz_files == [f"v{v:04d}.html.gz" for v in range(2, 6)]
    assert gzip.decompress((fdir / "v0002.html.gz").read_bytes()).decode("utf-8").count("Version 2") >= 1

    # 1. History list sees both gzipped and plain versions in order.
    listed = list_versions(store, sid, "f1")
    assert [v["version"] for v in listed] == list(range(15, 1, -1))
    assert all(v["bytes"] > 0 for v in listed)

    # 2. read_version reads both gzipped (v2) and plain (v15) identically.
    old_v2 = read_version(store, sid, "f1", 2)
    new_v15 = read_version(store, sid, "f1", 15)
    assert "Version 2" in old_v2["body"] and "--brand:#4a2810" in old_v2["head"]
    assert "Version 15" in new_v15["body"]

    # 3. handoff previousBuild + fidelity check work after older built version is gzipped.
    handoff = build_handoff(store, sid, "f1")
    assert handoff["previousBuild"]["files"] == ["src/Menu.tsx"]
    assert handoff["previousBuild"]["version"] == 2
    assert len(handoff["previousBuild"]["changes"]) >= 10
    proj = tmp_path / "proj"
    (proj / "src").mkdir(parents=True)
    (proj / "src" / "Menu.tsx").write_text("<h1>Version 15</h1><p>Espresso</p>", encoding="utf-8")
    check = mock_tool_call(store, sid, "mock_check", {"frame": "f1", "files": ["src/Menu.tsx"]}, workspace=str(proj))
    assert check["ok"] is True and check["text"]["percent"] == 100

    # 4. restore_version restores from a gzipped version (v2) into a new plain version (v16).
    restored = restore_version(store, sid, "f1", 2, base_version=15, now=200.0)
    assert restored == {"ok": True, "frame": "f1", "version": 16, "restoredFrom": 2}
    assert "Version 2" in _frame(store, sid)["body"]
    assert (fdir / "v0016.html").is_file()
    assert (fdir / "v0006.html.gz").is_file()  # v6 aged out of the newest 10 on write of v16.

    # 5. Per-call compaction cap (GZIP_MAX_PER_WRITE) bounds work on a backlog of plain files.
    backlog_root = tmp_path / "backlog"
    bfdir = backlog_root / "frames" / "f9"
    bfdir.mkdir(parents=True)
    for v in range(1, 21):
        (bfdir / f"v{v:04d}.html").write_text(f"<html><body><p>v{v}</p></body></html>", encoding="utf-8")
    first_pass = compact_frame_versions(backlog_root, "f9")
    assert first_pass == GZIP_MAX_PER_WRITE
    assert len(list(bfdir.glob("*.html.gz"))) == GZIP_MAX_PER_WRITE
    # Reading via read_version_text works for both forms.
    assert "v1" in (read_version_text(backlog_root, "f9", 1) or "")
    assert "v20" in (read_version_text(backlog_root, "f9", 20) or "")

    # 6. Corrupt gzip file raises BAD_VERSION_FILE (500).
    (fdir / "v0003.html.gz").write_bytes(b"not-a-gzip")
    try:
        read_version(store, sid, "f1", 3)
        raise AssertionError("expected BAD_VERSION_FILE")
    except DesignMockError as exc:
        assert exc.code == "BAD_VERSION_FILE" and exc.status == 500
