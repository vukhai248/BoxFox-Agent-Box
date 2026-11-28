"""Comments pinned to canvas frames/elements, stored in the task meta (`comments`, ids c1, c2… per task)."""
from __future__ import annotations

import time
from typing import Any

from .events import emit_comment
from .ops import DesignMockError, _missing_id_message, find_by_id, parse_body_html, suggest_ids
from .store import (
    _LOCK,
    _design_root,
    _load_meta,
    _save_meta,
    OWNER_AGENT,
    resolve_agent_info,
    resolve_task_sid,
)

MAX_COMMENT_TEXT = 500
MAX_COMMENTS = 500
MAX_RESOLVE = 20
COMMENT_STATUSES = ("open", "done")
_MARK_TEXT = 60
_LIST_LIMIT = 50


def _public(comment: dict[str, Any]) -> dict[str, Any]:
    return dict(comment)


def _clean_text(text: Any) -> str:
    if not isinstance(text, str) or not text.strip():
        raise DesignMockError("INVALID_ARGS", "text must be a non-empty string.", 400)
    clean = text.strip()
    if len(clean) > MAX_COMMENT_TEXT:
        raise DesignMockError("INVALID_ARGS", f"text must be at most {MAX_COMMENT_TEXT} characters.", 400)
    return clean


def _frame_or_404(meta: dict[str, Any], frame_id: Any) -> dict[str, Any]:
    if not isinstance(frame_id, str) or not frame_id:
        raise DesignMockError("INVALID_ARGS", "frame is required.", 400)
    frame = meta["frames"].get(frame_id)
    if frame is None:
        known = ", ".join(meta["frames"].keys()) or "(none)"
        raise DesignMockError("UNKNOWN_FRAME", f"Unknown frame '{frame_id}'. Known frames: {known}.", 404)
    return frame


def _find(meta: dict[str, Any], cid: Any) -> dict[str, Any]:
    for comment in meta.get("comments") or []:
        if comment.get("id") == cid:
            return comment
    raise DesignMockError("UNKNOWN_COMMENT", f"Unknown comment '{cid}'.", 404)


def _root(store, sid: str):
    store.get(sid)
    task_sid = resolve_task_sid(store, sid)
    return task_sid, _design_root(store, task_sid)


def list_comments(store, sid: str) -> list[dict[str, Any]]:
    """All comments of the task, oldest first."""
    _, root = _root(store, sid)
    with _LOCK:
        meta = _load_meta(root)
        return [_public(c) for c in meta.get("comments") or []]


def add_comment(
    store, sid: str, frame_id: Any, node: Any, text: Any, *, agent: dict[str, Any] | None = None,
    reply_to: str | None = None, now: float | None = None,
) -> dict[str, Any]:
    """Add a comment on a frame (or one element of it). `agent` defaults to the owner."""
    task_sid, root = _root(store, sid)
    who = dict(agent or OWNER_AGENT)
    clean = _clean_text(text)
    if node is not None and (not isinstance(node, str) or not node.strip()):
        raise DesignMockError("INVALID_ARGS", "node must be a non-empty string or null.", 400)
    ts = time.time() if now is None else float(now)
    with _LOCK:
        meta = _load_meta(root)
        frame = _frame_or_404(meta, frame_id)
        node_id = node.strip() if isinstance(node, str) else None
        if node_id and reply_to is None:
            body = parse_body_html(frame.get("body") or "")
            if find_by_id(body, node_id) is None:
                raise DesignMockError(
                    "UNKNOWN_NODE", _missing_id_message(frame_id, body, node_id), 400,
                    extra={"nearest": suggest_ids(body, node_id, limit=5)},
                )
        comments = meta.setdefault("comments", [])
        if len(comments) >= MAX_COMMENTS:
            raise DesignMockError("TOO_MANY_COMMENTS", f"A task holds at most {MAX_COMMENTS} comments.", 400)
        seq = int(meta.get("commentSeq") or 0) + 1
        meta["commentSeq"] = seq
        comment: dict[str, Any] = {
            "id": f"c{seq}", "frame": frame_id, "node": node_id, "text": clean,
            "status": "open", "ts": ts, "by": str(who.get("label") or "Agent"),
        }
        if reply_to:
            comment["replyTo"] = reply_to
        comments.append(comment)
        _save_meta(root, meta)
        emit_comment(store, task_sid, action="add", comment=_public(comment), agent=who)
        return _public(comment)


def update_comment(
    store, sid: str, cid: Any, *, status: Any = None, text: Any = None, agent: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if status is None and text is None:
        raise DesignMockError("INVALID_ARGS", "Give status and/or text.", 400)
    if status is not None and status not in COMMENT_STATUSES:
        raise DesignMockError("INVALID_ARGS", "status must be 'open' or 'done'.", 400)
    clean = _clean_text(text) if text is not None else None
    task_sid, root = _root(store, sid)
    who = dict(agent or OWNER_AGENT)
    with _LOCK:
        meta = _load_meta(root)
        comment = _find(meta, cid)
        _apply_update(comment, status, clean, who)
        _save_meta(root, meta)
        emit_comment(store, task_sid, action="update", comment=_public(comment), agent=who)
        return _public(comment)


def _apply_update(comment: dict[str, Any], status: str | None, text: str | None, who: dict[str, Any]) -> None:
    if text is not None:
        comment["text"] = text
    if status is not None:
        comment["status"] = status
        if status == "done":
            comment["doneBy"] = str(who.get("label") or "Agent")
        else:
            comment.pop("doneBy", None)


def delete_comment(store, sid: str, cid: Any) -> None:
    task_sid, root = _root(store, sid)
    with _LOCK:
        meta = _load_meta(root)
        comment = _find(meta, cid)
        meta["comments"] = [c for c in meta["comments"] if c is not comment]
        _save_meta(root, meta)
        emit_comment(store, task_sid, action="remove", comment=_public(comment), agent=dict(OWNER_AGENT))


def _for_agent(comment: dict[str, Any]) -> bool:
    """Open owner-facing comments the agent should act on (its own replies are for the owner)."""
    return comment.get("status") == "open" and not comment.get("replyTo")


def open_counts(meta: dict[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for comment in meta.get("comments") or []:
        if _for_agent(comment):
            fid = str(comment.get("frame"))
            counts[fid] = counts.get(fid, 0) + 1
    return counts


def open_comment_counts(store, sid: str) -> dict[str, int]:
    _, root = _root(store, sid)
    with _LOCK:
        return open_counts(_load_meta(root))


def _short(text: Any, limit: int = _MARK_TEXT) -> str:
    flat = " ".join(str(text or "").split()).replace('"', "'")
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def outline_marks(meta: dict[str, Any], frame: dict[str, Any]) -> tuple[dict[str, str], list[str]]:
    """Line suffixes for nodes with open comments, and lines for frame-level / orphaned ones."""
    marks: dict[str, str] = {}
    loose: list[str] = []
    mine = [c for c in meta.get("comments") or [] if c.get("frame") == frame.get("id") and _for_agent(c)]
    if not mine:
        return marks, loose
    body = parse_body_html(frame.get("body") or "")
    for comment in mine:
        tag = f'💬{comment.get("id")} "{_short(comment.get("text"))}"'
        node = comment.get("node")
        if isinstance(node, str) and node and find_by_id(body, node) is not None:
            marks[node] = marks.get(node, "") + " " + tag
        else:
            loose.append(tag + (f" (was {node})" if node else ""))
    return marks, loose


def _line(comment: dict[str, Any], frames: dict[str, Any]) -> str:
    where = str(comment.get("frame"))
    node = comment.get("node")
    if node:
        where += f"/{node}"
        frame = frames.get(comment.get("frame"))
        if frame is None or find_by_id(parse_body_html(frame.get("body") or ""), node) is None:
            where += " (element gone)"
    elif comment.get("frame") not in frames:
        where += " (frame gone)"
    return f'{comment.get("id")} {where} {comment.get("by")}: {" ".join(str(comment.get("text") or "").split())}'


def tool_call(store, sid: str, arguments: dict[str, Any], *, now: float | None = None) -> dict[str, Any]:
    """`mock_comments`: list open comments; `resolve` marks ids done; `reply` adds an answer for the owner."""
    if not set(arguments).issubset({"frame", "resolve", "reply"}):
        raise DesignMockError("INVALID_ARGS", "mock_comments takes optional frame, resolve, reply.")
    frame_filter = arguments.get("frame")
    if frame_filter is not None and (not isinstance(frame_filter, str) or not frame_filter):
        raise DesignMockError("INVALID_ARGS", "frame must be a frame id.")
    resolve = arguments.get("resolve")
    if resolve is not None and (
        not isinstance(resolve, list) or not resolve or len(resolve) > MAX_RESOLVE
        or any(not isinstance(cid, str) or not cid for cid in resolve)
    ):
        raise DesignMockError("INVALID_ARGS", f"resolve must be a list of 1-{MAX_RESOLVE} comment ids.")
    reply = arguments.get("reply")
    if reply is not None and (
        not isinstance(reply, dict) or set(reply) != {"id", "text"} or not isinstance(reply.get("id"), str)
    ):
        raise DesignMockError("INVALID_ARGS", "reply must be {id, text}.")
    agent = resolve_agent_info(store, sid)
    task_sid, root = _root(store, sid)
    out: dict[str, Any] = {}
    if resolve:
        with _LOCK:
            meta = _load_meta(root)
            targets = []
            unknown = []
            for cid in dict.fromkeys(resolve):
                try:
                    targets.append(_find(meta, cid))
                except DesignMockError:
                    unknown.append(cid)
            if unknown:
                raise DesignMockError("UNKNOWN_COMMENT", f"Unknown comment id(s): {', '.join(unknown)}.")
            for comment in targets:
                _apply_update(comment, "done", None, agent)
            _save_meta(root, meta)
            for comment in targets:
                emit_comment(store, task_sid, action="update", comment=_public(comment), agent=agent)
        out["resolved"] = [c["id"] for c in targets]
    if reply is not None:
        with _LOCK:
            parent = _find(_load_meta(root), reply["id"])
        created = add_comment(
            store, sid, parent.get("frame"), parent.get("node"), reply.get("text"),
            agent=agent, reply_to=parent["id"], now=now,
        )
        out["reply"] = created["id"]
    with _LOCK:
        meta = _load_meta(root)
    items = [
        c for c in meta.get("comments") or []
        if _for_agent(c) and (frame_filter is None or c.get("frame") == frame_filter)
    ]
    out["open"] = len(items)
    out["comments"] = [_line(c, meta["frames"]) for c in items[:_LIST_LIMIT]]
    if len(items) > _LIST_LIMIT:
        out["more"] = len(items) - _LIST_LIMIT
    return out
