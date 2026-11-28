"""Canvas token meter (`GET /api/design-mock/{sid}/usage`).

Sums token usage across turns of a task (and its delegated helpers) that actually touched the canvas
(a non-owner `design_mock` event occurred during the turn). Handles the different CLI usage payload shapes.
"""
from __future__ import annotations

import json
from typing import Any

from .store import _LOCK, _design_root, _load_meta, resolve_task_sid


def _int_val(value: Any) -> int:
    return max(0, value) if isinstance(value, int) and not isinstance(value, bool) else 0


def extract_usage_tokens(payload: Any) -> tuple[int, int, int]:
    """Return `(input, cached, output)` token counts from a recorded `usage` event payload."""
    if not isinstance(payload, dict):
        return 0, 0, 0
    raw = payload.get("usage") if isinstance(payload.get("usage"), dict) else payload
    if not isinstance(raw, dict):
        return 0, 0, 0

    inp = 0
    for key in ("prompt_tokens", "input_tokens", "inputTokens", "input"):
        if key in raw and raw[key] is not None:
            inp = _int_val(raw[key])
            break

    out = 0
    for key in ("completion_tokens", "output_tokens", "outputTokens", "output"):
        if key in raw and raw[key] is not None:
            out = _int_val(raw[key])
            break

    cached = 0
    details = raw.get("prompt_tokens_details")
    if isinstance(details, dict) and details.get("cached_tokens") is not None:
        cached = _int_val(details.get("cached_tokens"))
    else:
        for key in ("cache_read_input_tokens", "cached_input_tokens", "cachedReadTokens", "cached_tokens", "cached"):
            if key in raw and raw[key] is not None:
                cached = _int_val(raw[key])
                break

    return inp, cached, out


def _task_session_ids(store, task_sid: str) -> list[str]:
    """Root task session id plus all descendant/helper session ids in the session store."""
    db = getattr(store, "db", None)
    if db is None:
        return [task_sid]
    children_by_parent: dict[str, list[str]] = {}
    by_root: set[str] = {task_sid}
    for row in db.execute("SELECT id, parent_id, config FROM sessions"):
        row_id = row["id"]
        parent_id = row["parent_id"]
        if isinstance(parent_id, str) and parent_id:
            children_by_parent.setdefault(parent_id, []).append(row_id)
        raw_cfg = row["config"]
        if isinstance(raw_cfg, str) and task_sid in raw_cfg:
            try:
                cfg = json.loads(raw_cfg)
            except ValueError:
                cfg = None
            if isinstance(cfg, dict) and cfg.get("rootId") == task_sid:
                by_root.add(row_id)

    seen: set[str] = set()
    ordered: list[str] = []
    queue = list(by_root)
    while queue:
        cur = queue.pop(0)
        if cur in seen:
            continue
        seen.add(cur)
        ordered.append(cur)
        for child in children_by_parent.get(cur, ()):
            if child not in seen:
                queue.append(child)
    return ordered


def _load_relevant_events(store, session_ids: list[str]) -> list[tuple[int, str, str, dict[str, Any]]]:
    """All `turn_start`, `turn_end`, `usage`, and `design_mock` rows for `session_ids` in global `seq` order."""
    db = getattr(store, "db", None)
    if db is not None and session_ids:
        placeholders = ",".join("?" for _ in session_ids)
        rows = db.execute(
            f"SELECT seq, session_id, kind, payload FROM events "
            f"WHERE session_id IN ({placeholders}) "
            f"AND kind IN ('turn_start', 'turn_end', 'usage', 'design_mock') "
            f"ORDER BY seq",
            tuple(session_ids),
        ).fetchall()
        out: list[tuple[int, str, str, dict[str, Any]]] = []
        for row in rows:
            try:
                payload = json.loads(row["payload"])
            except (TypeError, ValueError):
                continue
            if isinstance(payload, dict):
                out.append((int(row["seq"]), str(row["session_id"]), str(row["kind"]), payload))
        return out

    # Fallback for non-SQLite test doubles exposing `.events(sid)`.
    events_fn = getattr(store, "events", None)
    if not callable(events_fn):
        return []
    out = []
    for sid in session_ids:
        for ev in events_fn(sid):
            kind = str(ev.get("type") or "")
            if kind in ("turn_start", "turn_end", "usage", "design_mock") and isinstance(ev.get("data"), dict):
                out.append((int(ev.get("seq") or 0), sid, kind, ev["data"]))
    out.sort(key=lambda item: item[0])
    return out


def canvas_usage(store, sid: str) -> dict[str, Any]:
    """Token totals across canvas-touching turns of `sid`'s task (and helpers) and per-frame averages."""
    store.get(sid)
    task_sid = resolve_task_sid(store, sid)
    session_ids = _task_session_ids(store, task_sid)
    session_set = set(session_ids)
    events = _load_relevant_events(store, session_ids)

    turns_by_sid: dict[str, list[dict[str, Any]]] = {}
    open_turn: dict[str, dict[str, Any]] = {}
    has_explicit_turns: set[str] = set()
    design_events: list[tuple[int, str, dict[str, Any]]] = []

    for seq, ev_sid, kind, payload in events:
        if kind == "turn_start":
            has_explicit_turns.add(ev_sid)
            prev = open_turn.get(ev_sid)
            if prev is not None and prev["end"] is None:
                prev["end"] = seq - 1
            turn = {"sid": ev_sid, "start": seq, "end": None, "usages": [], "touched": False}
            turns_by_sid.setdefault(ev_sid, []).append(turn)
            open_turn[ev_sid] = turn
        elif kind == "turn_end":
            has_explicit_turns.add(ev_sid)
            cur = open_turn.pop(ev_sid, None)
            if cur is not None:
                cur["end"] = seq
        elif kind == "usage":
            cur = open_turn.get(ev_sid)
            if cur is None and ev_sid not in has_explicit_turns:
                cur = {"sid": ev_sid, "start": 0, "end": None, "usages": [], "touched": False}
                turns_by_sid.setdefault(ev_sid, []).append(cur)
                open_turn[ev_sid] = cur
            if cur is not None:
                cur["usages"].append(payload)
        elif kind == "design_mock":
            design_events.append((seq, ev_sid, payload))

    for seq, ev_sid, payload in design_events:
        agent = payload.get("agent")
        agent_id = agent.get("id") if isinstance(agent, dict) else None
        if agent_id == "owner":
            continue
        if isinstance(agent_id, str) and agent_id:
            if agent_id not in session_set:
                continue
            actor_sid = agent_id
        else:
            actor_sid = ev_sid
        for turn in turns_by_sid.get(actor_sid) or ():
            end = turn["end"]
            if turn["start"] <= seq and (end is None or seq <= end):
                turn["touched"] = True
                break

    turns_count = 0
    total_input = 0
    total_cached = 0
    total_output = 0
    for turn_list in turns_by_sid.values():
        for turn in turn_list:
            if not turn["touched"]:
                continue
            turns_count += 1
            for usage_payload in turn["usages"]:
                inp, cached, out = extract_usage_tokens(usage_payload)
                total_input += inp
                total_cached += cached
                total_output += out

    with _LOCK:
        meta = _load_meta(_design_root(store, task_sid))
        frames_count = len(meta.get("frames") or {})

    return {
        "turns": turns_count,
        "input": total_input,
        "cached": total_cached,
        "output": total_output,
        "frames": frames_count,
        "perFrame": {
            "input": round(total_input / frames_count) if frames_count > 0 else 0,
            "output": round(total_output / frames_count) if frames_count > 0 else 0,
        },
    }
