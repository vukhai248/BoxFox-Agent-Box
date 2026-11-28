"""Frame version history (from `frames/<fid>/vNNNN.html[.gz]` + `ops.jsonl`), restore, and duplicate (owner actions)."""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

from .events import emit_deck, emit_frame
from .ops import (
    MAX_FRAME_BYTES,
    MAX_SLIDES_PER_DECK,
    DesignMockError,
    _frame_slide_fields,
    build_standalone_html,
    compose_head,
    deck_slide_ids,
    reset_status_after_edit,
    sanitize_full_document,
    sanitize_head,
)
from .store import (
    _LOCK,
    OWNER_AGENT,
    _append_ops_log,
    _design_root,
    _load_meta,
    _owner_guard,
    _public_frame,
    _save_meta,
    _write_version_file,
    list_version_files,
    read_ops_log,
    read_version_text,
    resolve_task_sid,
)

MAX_VERSIONS_LISTED = 100
MAX_SUMMARY_ITEMS = 5
_VARIANT_SUFFIX = re.compile(r" · [A-Z]$")


def _root(store, sid: str) -> tuple[str, Path]:
    store.get(sid)
    task_sid = resolve_task_sid(store, sid)
    return task_sid, _design_root(store, task_sid)


def _frame_or_404(meta: dict[str, Any], frame_id: str) -> dict[str, Any]:
    frame = meta["frames"].get(frame_id)
    if frame is None:
        known = ", ".join(meta["frames"].keys()) or "(none)"
        raise DesignMockError("UNKNOWN_FRAME", f"Unknown frame '{frame_id}'. Known frames: {known}.", 404)
    return frame


def _version_files(root: Path, frame_id: str) -> dict[int, Path]:
    return list_version_files(root, frame_id)


def _op_item(op: Any) -> str | None:
    if not isinstance(op, dict) or not isinstance(op.get("op"), str):
        return None
    name = op["op"]
    if name == "frame.restore":
        return f"frame.restore v{op.get('version')}"
    if name == "node.copy":
        src = op.get("from") if isinstance(op.get("from"), dict) else {}
        target = src.get("node")
    else:
        target = op.get("node") or op.get("anchor")
    return f"{name} {target}" if isinstance(target, str) and target and name != "frame.regenerate" else name


def _log_items(entry: dict[str, Any], frame_id: str) -> tuple[int, list[str]] | None:
    """(version, summary items) for a log entry that made a new version of `frame_id`, else None."""
    kind = entry.get("kind")
    if kind == "ops" and entry.get("frame") == frame_id:
        items = [item for item in (_op_item(op) for op in entry.get("ops") or []) if item]
        return int(entry.get("version") or 0), items
    if kind == "frame":
        frame = entry.get("frame") if isinstance(entry.get("frame"), dict) else {}
        action = entry.get("action")
        if frame.get("id") != frame_id or action in ("status", "remove"):
            return None
        if action == "create" and isinstance(entry.get("from"), str):
            item = f"frame.duplicate {entry['from']}"
        else:
            item = {
                "create": "frame.create",
                "rename": "frame.rename",
                "resize": "frame.resize",
                "head": "style.set",
                "notes": "frame.notes",
            }.get(str(action), str(action))
        return int(frame.get("version") or 0), [item]
    return None


def list_versions(store, sid: str, frame_id: str) -> list[dict[str, Any]]:
    """Stored versions of a frame, newest first (at most 100), each with who, when and a short summary."""
    _, root = _root(store, sid)
    with _LOCK:
        meta = _load_meta(root)
        _frame_or_404(meta, frame_id)
        files = _version_files(root, frame_id)
        log = read_ops_log(root)
    numbers = sorted(files)
    groups: dict[int, list[dict[str, Any]]] = {v: [] for v in numbers}
    for entry in log:
        parsed = _log_items(entry, frame_id)
        if parsed is None:
            continue
        version, items = parsed
        # Several commits inside one batch share the batch's single stored version file.
        target = next((v for v in numbers if v >= version), None)
        if target is not None:
            groups[target].append({"entry": entry, "items": items})
    out: list[dict[str, Any]] = []
    for version in reversed(numbers[-MAX_VERSIONS_LISTED:]):
        path = files[version]
        rows = groups[version]
        summary: list[str] = []
        for row in rows:
            for item in row["items"]:
                if item not in summary and len(summary) < MAX_SUMMARY_ITEMS:
                    summary.append(item)
        last = rows[-1]["entry"] if rows else None
        agent = last.get("agent") if last and isinstance(last.get("agent"), dict) else {}
        try:
            size = path.stat().st_size
            mtime = path.stat().st_mtime
        except OSError:
            size, mtime = 0, 0.0
        out.append({
            "version": version,
            "ts": float(last.get("ts") or mtime) if last else mtime,
            "by": str(agent.get("label") or ("Owner" if last and last.get("by") == "owner" else "Agent")),
            "summary": summary,
            "bytes": size,
        })
    return out


def _tag_end(text: str, start: int) -> int:
    """Index of the `>` closing the tag that starts at `start` (attribute values are double-quoted)."""
    quoted = False
    for index in range(start, len(text)):
        char = text[index]
        if char == '"':
            quoted = not quoted
        elif char == ">" and not quoted:
            return index
    return -1


def _split_version_file(text: str) -> dict[str, str]:
    """Parts of a file written by `build_standalone_html`: composed head, body, html/body attributes."""
    html_start = text.find("<html")
    title_end = text.find("</title>\n")
    head_end = text.find("\n</head>\n<body", title_end)
    body_end = text.rfind("\n</body>\n</html>")
    if min(html_start, title_end, head_end, body_end) < 0:
        raise DesignMockError("BAD_VERSION_FILE", "The stored version file cannot be read.", 500)
    html_tag_end = _tag_end(text, html_start)
    body_tag_start = head_end + len("\n</head>\n")
    body_tag_end = _tag_end(text, body_tag_start)
    if html_tag_end < 0 or body_tag_end < 0 or body_tag_end + 2 > body_end:
        raise DesignMockError("BAD_VERSION_FILE", "The stored version file cannot be read.", 500)
    return {
        "htmlAttrs": text[html_start + len("<html"):html_tag_end],
        "head": text[title_end + len("</title>\n"):head_end],
        "bodyAttrs": text[body_tag_start + len("<body"):body_tag_end],
        "body": text[body_tag_end + 2:body_end],
    }


def _load_version(root: Path, frame_id: str, version: Any) -> dict[str, str]:
    if type(version) is not int or version < 1:
        raise DesignMockError("INVALID_ARGS", "version must be a positive integer.", 400)
    text = read_version_text(root, frame_id, version)
    if text is None:
        raise DesignMockError("UNKNOWN_VERSION", f"Frame '{frame_id}' has no stored version {version}.", 404)
    return _split_version_file(text)


def read_version(store, sid: str, frame_id: str, version: Any) -> dict[str, Any]:
    _, root = _root(store, sid)
    with _LOCK:
        _frame_or_404(_load_meta(root), frame_id)
        parts = _load_version(root, frame_id, version)
    return {"version": version, "head": parts["head"], "body": parts["body"]}


def restore_version(
    store, sid: str, frame_id: str, version: Any, *, base_version: Any, now: float | None = None,
) -> dict[str, Any]:
    """Make a stored version's content the frame's content again, as a new version (history is kept)."""
    if type(base_version) is not int:
        raise DesignMockError("INVALID_ARGS", "baseVersion must be an integer.", 400)
    task_sid, root = _root(store, sid)
    ts = time.time() if now is None else float(now)
    agent = dict(OWNER_AGENT)
    with _LOCK:
        meta = _load_meta(root)
        frame = _frame_or_404(meta, frame_id)
        _owner_guard(store, frame, base_version, ts)
        parts = _load_version(root, frame_id, version)
        shared = (meta.get("sharedHead") or "").strip()
        composed = parts["head"].strip()
        if not shared:
            own_raw = composed
        elif composed.startswith(shared):
            own_raw = composed[len(shared):].strip()
        else:
            # The shared style changed since; it cannot be told apart from the frame's own head, so keep that.
            own_raw = str(frame.get("head") or "")
        # Same sanitising as any frame content; ids are kept so element comments still point at their nodes.
        own_head, _ = sanitize_head(own_raw)
        doc = sanitize_full_document(
            f"<!doctype html><html{parts['htmlAttrs']}><head></head><body{parts['bodyAttrs']}>{parts['body']}</body></html>",
            int(frame.get("nextId") or 1),
            strip_existing_ids=False,
        )
        frame["head"] = own_head
        frame["body"] = doc["body"]
        frame["htmlAttrs"] = doc["htmlAttrs"]
        frame["bodyAttrs"] = doc["bodyAttrs"]
        frame["nextId"] = max(int(frame.get("nextId") or 1), int(doc["nextId"]))
        if len(build_standalone_html(frame, shared_head=meta.get("sharedHead") or "").encode("utf-8")) > MAX_FRAME_BYTES:
            raise DesignMockError("FRAME_TOO_LARGE", f"Frame '{frame_id}' exceeds the 2 MB size limit.", 400)
        frame["version"] = int(frame["version"]) + 1
        status_event = reset_status_after_edit(frame, agent)
        _save_meta(root, meta)
        _write_version_file(root, frame, shared_head=meta.get("sharedHead") or "")
        new_version = int(frame["version"])
        base = {"ts": ts, "sid": sid, "taskSid": task_sid, "by": "owner"}
        _append_ops_log(root, {
            **base, "kind": "ops", "frame": frame_id, "version": new_version, "agent": agent,
            "ops": [{"op": "frame.restore", "version": version}],
        })
        if status_event:
            _append_ops_log(root, {**base, **status_event})
        emit_frame(store, task_sid, action="replace", frame={
            "id": frame_id,
            "version": new_version,
            "head": compose_head(meta.get("sharedHead") or "", own_head),
            "body": frame["body"],
            "htmlAttrs": frame["htmlAttrs"],
            "bodyAttrs": frame["bodyAttrs"],
            **_frame_slide_fields(frame),
        }, agent=agent)
        if status_event:
            emit_frame(store, task_sid, action="status", frame=status_event["frame"], agent=agent)
    return {"ok": True, "frame": frame_id, "version": new_version, "restoredFrom": version}


def _variant_title(base: str, taken: set[str]) -> str:
    stem = _VARIANT_SUFFIX.sub("", base.strip())
    for letter in "BCDEFGHIJKLMNOPQRSTUVWXYZ":
        title = f"{stem[:116]} · {letter}"
        if title not in taken:
            return title
    number = 2
    while f"{stem[:110]} · {number}" in taken:
        number += 1
    return f"{stem[:110]} · {number}"


def duplicate_frame(store, sid: str, frame_id: str, *, title: Any = None, now: float | None = None) -> dict[str, Any]:
    """Copy a frame (own head, body, width) into a new frame placed after the last one (or right after source for slides)."""
    if title is not None and (not isinstance(title, str) or not title.strip()):
        raise DesignMockError("INVALID_ARGS", "title must be a non-empty string.", 400)
    task_sid, root = _root(store, sid)
    ts = time.time() if now is None else float(now)
    agent = dict(OWNER_AGENT)
    with _LOCK:
        meta = _load_meta(root)
        src = _frame_or_404(meta, frame_id)
        frames = meta["frames"]
        src_deck = src.get("deck") if isinstance(src.get("deck"), str) and src["deck"] else None
        deck_ids: list[str] = []
        insert_pos = 0
        if src_deck:
            deck_ids = deck_slide_ids(frames, src_deck)
            if len(deck_ids) >= MAX_SLIDES_PER_DECK:
                raise DesignMockError("INVALID_OP", f"Deck '{src_deck}' already has the maximum of {MAX_SLIDES_PER_DECK} slides.", 400)
            src_pos = deck_ids.index(frame_id) if frame_id in deck_ids else len(deck_ids) - 1
            insert_pos = src_pos + 1
        seq = int(meta.get("seq") or 0) + 1
        while f"f{seq}" in frames:
            seq += 1
        new_id = f"f{seq}"
        taken = {str(f.get("title")) for f in frames.values()}
        new_title = title.strip()[:120] if isinstance(title, str) else _variant_title(str(src.get("title") or "Untitled"), taken)
        frame = {
            "id": new_id,
            "title": new_title,
            "width": src["width"],
            **({"height": src["height"]} if type(src.get("height")) is int else {}),
            **({"preset": src["preset"]} if isinstance(src.get("preset"), str) and src["preset"] else {}),
            **({"deck": src_deck, "order": insert_pos, "notes": str(src.get("notes") or "")} if src_deck else {}),
            "version": 1,
            "head": src.get("head") or "",
            "htmlAttrs": src.get("htmlAttrs") or "",
            "bodyAttrs": src.get("bodyAttrs") or "",
            "body": src.get("body") or "",
            "nextId": int(src.get("nextId") or 1),
            "owner_agent": None,
            "lock_updated_at": None,
            "status": "mock",
            "implementedFiles": [],
        }
        shared = meta.get("sharedHead") or ""
        if len(build_standalone_html(frame, shared_head=shared).encode("utf-8")) > MAX_FRAME_BYTES:
            raise DesignMockError("FRAME_TOO_LARGE", f"Frame '{new_id}' exceeds the 2 MB size limit.", 400)
        frames[new_id] = frame
        new_deck_ids: list[str] = []
        if src_deck:
            new_deck_ids = list(deck_ids)
            new_deck_ids.insert(insert_pos, new_id)
            for pos_i, sfid in enumerate(new_deck_ids):
                frames[sfid]["order"] = pos_i
        meta["seq"] = seq
        _save_meta(root, meta)
        _write_version_file(root, frame, shared_head=shared)
        event_frame = {
            "id": new_id,
            "title": new_title,
            "width": frame["width"],
            **({"height": frame["height"]} if type(frame.get("height")) is int else {}),
            **({"preset": frame["preset"]} if isinstance(frame.get("preset"), str) and frame["preset"] else {}),
            **_frame_slide_fields(frame),
            "version": 1,
            "head": compose_head(shared, frame["head"]),
        }
        # The log keeps no body copy (the version file has it).
        _append_ops_log(root, {
            "ts": ts, "sid": sid, "taskSid": task_sid, "by": "owner", "kind": "frame", "action": "create",
            "frame": event_frame, "agent": agent, "from": frame_id,
        })
        emit_frame(store, task_sid, action="create", frame={
            **event_frame, "body": frame["body"], "htmlAttrs": frame["htmlAttrs"], "bodyAttrs": frame["bodyAttrs"],
        }, agent=agent)
        if src_deck and insert_pos < len(deck_ids):
            _append_ops_log(root, {
                "ts": ts, "sid": sid, "taskSid": task_sid, "by": "owner", "kind": "deck", "action": "order",
                "deck": src_deck, "frames": new_deck_ids, "agent": agent,
            })
            emit_deck(store, task_sid, action="order", deck=src_deck, frames=new_deck_ids, agent=agent)
        public = _public_frame(frame, now=ts, include_html=True, shared_head=shared)
    return {"frame": public}
