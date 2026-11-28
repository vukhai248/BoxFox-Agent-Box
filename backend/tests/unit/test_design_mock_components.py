"""Unit tests for P2-12: per-project component mapping memory (`design_mock/components.py`)."""
from __future__ import annotations

import json
from pathlib import Path

from agentbox.design_mock import apply_ops, call as mock_tool_call
from agentbox.design_mock.components import (
    KNOWN_COMPONENTS_NOTE,
    MAX_ENTRIES,
    MAX_KNOWN_COMPONENTS,
    components_path,
    lookup_known_components,
    project_key,
    record_mark_components,
)
from agentbox.memory.session_store import SessionStore


def _make_store(tmp_path: Path):
    store = SessionStore(tmp_path / "sessions.sqlite")
    sid = store.create({"route": {"cli": "claude"}})["id"]
    return store, sid


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_record_on_mark_and_match_on_second_frame_with_similar_classes(tmp_path):
    store, sid1 = _make_store(tmp_path)
    proj = tmp_path / "coffee-app"
    _write(
        proj / "src" / "components" / "TopHeader.tsx",
        'export function TopHeader() { return <header className="top-bar sticky-nav"><h1>Coffee Menu</h1></header>; }\n',
    )
    _write(
        proj / "src" / "components" / "DrinkCard.tsx",
        'export function DrinkCard() { return <article className="drink-card rounded shadow"><h3>Caramel Latte</h3></article>; }\n',
    )
    _write(
        proj / "src" / "utils" / "noop.ts",
        "export const VERSION = 1;\n",
    )

    apply_ops(
        store,
        sid1,
        [
            {"op": "frame.create", "frame": "f1", "title": "Menu", "width": 390},
            {
                "op": "node.insert",
                "frame": "f1",
                "anchor": "body",
                "position": "append",
                "html": (
                    '<header class="sticky-nav top-bar"><h1>Coffee Menu</h1></header>'
                    '<article class="drink-card rounded shadow"><h3>Caramel Latte</h3></article>'
                    '<section class="promo-box"><p>Completely Unbuilt Copy</p></section>'
                ),
            },
        ],
        now=100.0,
    )

    marked = mock_tool_call(
        store,
        sid1,
        "mock_mark",
        {
            "frame": "f1",
            "status": "implemented",
            "files": [
                "src/components/TopHeader.tsx",
                "src/components/DrinkCard.tsx",
                "src/utils/noop.ts",
            ],
        },
        now=101.0,
        workspace=str(proj),
    )
    assert marked["ok"] is True

    # Stored under <profile>/design/_projects/<sha1>/components.json
    cpath = components_path(store, proj)
    assert cpath == tmp_path / "design" / "_projects" / project_key(proj) / "components.json"
    assert cpath.is_file()
    stored = json.loads(cpath.read_text(encoding="utf-8"))["entries"]
    sigs = {e["signature"]: e for e in stored}
    assert sigs["header|sticky-nav,top-bar|nav"]["file"] == "src/components/TopHeader.tsx"
    assert sigs["header|sticky-nav,top-bar|nav"]["seenCount"] == 1
    assert sigs["article|drink-card,rounded,shadow|card"]["file"] == "src/components/DrinkCard.tsx"
    # Unmatched section is skipped (skip when unsure); noop.ts is not recorded.
    assert all(e["file"] != "src/utils/noop.ts" for e in stored)
    assert all("promo-box" not in e["signature"] for e in stored)

    # Mark again to verify seenCount increments.
    mock_tool_call(
        store,
        sid1,
        "mock_mark",
        {"frame": "f1", "status": "implemented", "files": ["src/components/DrinkCard.tsx"]},
        now=102.0,
        workspace=str(proj),
    )

    # Second task on the SAME project shares the component memory and matches both exact and >= 60% overlap.
    sid2 = store.create({"route": {"cli": "claude"}})["id"]
    apply_ops(
        store,
        sid2,
        [
            {"op": "frame.create", "frame": "f1", "title": "Specials", "width": 390},
            {
                "op": "node.insert",
                "frame": "f1",
                "anchor": "body",
                "position": "append",
                "html": (
                    '<header class="top-bar sticky-nav"><h1>Today Specials</h1></header>'
                    '<div class="drink-card rounded featured"><h3>Matcha Tonic</h3></div>'
                    '<div class="drink-card totally-different-1 totally-different-2"><h3>No Match</h3></div>'
                ),
            },
        ],
        now=200.0,
    )

    summary = mock_tool_call(store, sid2, "mock_handoff", {"frame": "f1", "part": "summary"}, workspace=str(proj))
    known = summary["knownComponents"]
    assert len(known) == 2
    by_file = {item["file"]: item for item in known}
    assert by_file["src/components/TopHeader.tsx"]["seenCount"] == 1
    assert by_file["src/components/DrinkCard.tsx"]["seenCount"] == 2
    section_ids = {s["id"] for s in summary["sections"]}
    assert all(item["sectionId"] in section_ids for item in known)
    assert KNOWN_COMPONENTS_NOTE in summary["instructions"]


def test_component_memory_cap_200_newest_wins_and_handoff_cap_8(tmp_path):
    store, sid = _make_store(tmp_path)
    proj = tmp_path / "big-app"

    # Record 215 distinct sections in batches; newest 200 must survive.
    for i in range(215):
        rel = f"src/components/Comp{i:03d}.tsx"
        _write(proj / rel, f'export function Comp{i:03d}() {{ return <section className="sec-cls-{i:03d}">Block {i}</section>; }}\n')
        frame = {
            "id": "f1",
            "body": f'<section data-bf-id="n1" class="sec-cls-{i:03d}">Block {i}</section>',
        }
        recorded = record_mark_components(store, proj, frame, [rel], now=1000.0 + i)
        assert recorded == 1

    entries = json.loads(components_path(store, proj).read_text(encoding="utf-8"))["entries"]
    assert len(entries) == MAX_ENTRIES
    files = {e["file"] for e in entries}
    # Oldest 15 (0..14) evicted, newest 200 (15..214) retained.
    assert "src/components/Comp000.tsx" not in files
    assert "src/components/Comp014.tsx" not in files
    assert "src/components/Comp015.tsx" in files
    assert "src/components/Comp214.tsx" in files

    # A frame with 12 matching sections only surfaces <= 8 in knownComponents.
    blocks = "".join(
        f'<section class="sec-cls-{i:03d}"><h2>Item {i}</h2></section>'
        for i in range(200, 212)
    )
    apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "frame": "f1", "title": "Many", "width": 1280},
            {"op": "node.insert", "frame": "f1", "anchor": "body", "position": "append", "html": blocks},
        ],
    )
    summary = mock_tool_call(store, sid, "mock_handoff", {"frame": "f1"}, workspace=str(proj))
    assert len(summary["knownComponents"]) == MAX_KNOWN_COMPONENTS


def test_component_memory_per_project_isolation(tmp_path):
    store, sid = _make_store(tmp_path)
    proj_a = tmp_path / "project-a"
    proj_b = tmp_path / "project-b"
    _write(proj_a / "src" / "CardA.tsx", 'export const CardA = () => <article className="hero-card">Alpha</article>;\n')
    proj_b.mkdir(parents=True, exist_ok=True)

    apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "frame": "f1", "title": "Home", "width": 390},
            {"op": "node.insert", "frame": "f1", "anchor": "body", "position": "append",
             "html": '<article class="hero-card">Alpha</article>'},
        ],
    )
    mock_tool_call(
        store,
        sid,
        "mock_mark",
        {"frame": "f1", "status": "implemented", "files": ["src/CardA.tsx"]},
        workspace=str(proj_a),
    )

    # Project A sees CardA.
    sum_a = mock_tool_call(store, sid, "mock_handoff", {"frame": "f1"}, workspace=str(proj_a))
    assert len(sum_a["knownComponents"]) == 1 and sum_a["knownComponents"][0]["file"] == "src/CardA.tsx"

    # Project B has its own isolated store and sees nothing from Project A.
    sum_b = mock_tool_call(store, sid, "mock_handoff", {"frame": "f1"}, workspace=str(proj_b))
    assert "knownComponents" not in sum_b
    assert KNOWN_COMPONENTS_NOTE not in sum_b["instructions"]
    assert project_key(proj_a) != project_key(proj_b)


def test_failed_mock_mark_does_not_record_components(tmp_path):
    store, sid = _make_store(tmp_path)
    proj = tmp_path / "proj"
    _write(proj / "src" / "Card.tsx", 'export const Card = () => <article className="hero-card">Hello</article>;\n')

    # Unknown frame -> mock_mark fails -> nothing written to components.json.
    err = mock_tool_call(
        store,
        sid,
        "mock_mark",
        {"frame": "f99", "status": "implemented", "files": ["src/Card.tsx"]},
        workspace=str(proj),
    )
    assert "error" in err
    assert not components_path(store, proj).exists()


def test_classless_and_single_char_signatures_not_recorded_or_matched_and_ignored_on_load(tmp_path):
    store, sid = _make_store(tmp_path)
    proj = tmp_path / "classless-app"
    _write(
        proj / "src" / "GridBlock.tsx",
        'export const GridBlock = () => <div><div>Alpha Cell</div><div>Beta Cell</div></div>;\n',
    )
    _write(
        proj / "src" / "BareHeader.tsx",
        'export const BareHeader = () => <header><h1>Brand Title</h1></header>;\n',
    )
    _write(
        proj / "src" / "SingleClassCard.tsx",
        'export const SingleClassCard = () => <article className="x"><h3>Tiny Class</h3></article>;\n',
    )
    _write(
        proj / "src" / "RealCard.tsx",
        'export const RealCard = () => <article className="menu-card"><h3>Matcha Latte</h3></article>;\n',
    )

    apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "frame": "f1", "title": "Mixed", "width": 390},
            {
                "op": "node.insert",
                "frame": "f1",
                "anchor": "body",
                "position": "append",
                "html": (
                    '<div style="display:grid"><div>Alpha Cell</div><div>Beta Cell</div></div>'
                    '<header><h1>Brand Title</h1></header>'
                    '<article class="x"><h3>Tiny Class</h3></article>'
                    '<article class="menu-card"><h3>Matcha Latte</h3></article>'
                ),
            },
        ],
        now=100.0,
    )

    marked = mock_tool_call(
        store,
        sid,
        "mock_mark",
        {
            "frame": "f1",
            "status": "implemented",
            "files": [
                "src/GridBlock.tsx",
                "src/BareHeader.tsx",
                "src/SingleClassCard.tsx",
                "src/RealCard.tsx",
            ],
        },
        now=101.0,
        workspace=str(proj),
    )
    assert marked["ok"] is True

    cpath = components_path(store, proj)
    entries = json.loads(cpath.read_text(encoding="utf-8"))["entries"]
    assert [e["signature"] for e in entries] == ["article|menu-card|card"]
    assert entries[0]["file"] == "src/RealCard.tsx"

    # Inject legacy stored entries with classless and 1-char-class signatures; load must ignore them.
    cpath.write_text(
        json.dumps(
            {
                "v": 1,
                "entries": [
                    {
                        "signature": "div||grid",
                        "tag": "div",
                        "classes": [],
                        "kind": "grid",
                        "file": "src/GridBlock.tsx",
                        "seenCount": 5,
                        "updatedAt": 200.0,
                    },
                    {
                        "signature": "header||header",
                        "tag": "header",
                        "classes": [],
                        "kind": "header",
                        "file": "src/BareHeader.tsx",
                        "seenCount": 4,
                        "updatedAt": 200.0,
                    },
                    {
                        "signature": "article|x|card",
                        "tag": "article",
                        "classes": ["x"],
                        "kind": "card",
                        "file": "src/SingleClassCard.tsx",
                        "seenCount": 3,
                        "updatedAt": 200.0,
                    },
                    entries[0],
                ],
            }
        ),
        encoding="utf-8",
    )

    matched = lookup_known_components(
        store,
        proj,
        [
            {"id": "n1", "tag": "div", "classes": [], "kind": "grid"},
            {"id": "n2", "tag": "header", "classes": [], "kind": "header"},
            {"id": "n3", "tag": "article", "classes": ["x"], "kind": "card"},
            {"id": "n4", "tag": "article", "classes": ["menu-card"], "kind": "card"},
        ],
    )
    assert matched == [{"sectionId": "n4", "file": "src/RealCard.tsx", "seenCount": 1}]

    # A frame with only classless sections surfaces no knownComponents on handoff.
    apply_ops(
        store,
        sid,
        [
            {"op": "frame.create", "frame": "f2", "title": "Bare", "width": 390},
            {
                "op": "node.insert",
                "frame": "f2",
                "anchor": "body",
                "position": "append",
                "html": '<div style="display:grid"><div>One</div><div>Two</div></div><header><h1>Top</h1></header>',
            },
        ],
        now=105.0,
    )
    summary = mock_tool_call(store, sid, "mock_handoff", {"frame": "f2", "part": "summary"}, workspace=str(proj))
    assert "knownComponents" not in summary
