"""Durable per-session mock store under `<profile>/design/<sid>/`."""
from __future__ import annotations

import gzip
import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Any

from .events import emit_agent, emit_deck, emit_frame, emit_ops
from .fidelity import BUILD_MODES, BUILD_SCOPES, NODE_REQUIRED_SCOPES
from .ops import (
    DesignMockError,
    MAX_OPS_PER_BATCH,
    _frame_slide_fields,
    build_standalone_html,
    compose_head,
    deck_slide_ids,
    find_by_id,
    outline_tree,
    parse_body_html,
    apply_ops as _apply_ops_batch,
)
from lxml import html as lxml_html

FRAME_LOCK_TTL = 600.0
PLAIN_VERSIONS_KEEP = 10
GZIP_MAX_PER_WRITE = 4
VERSION_FILE_RE = re.compile(r"^v(\d+)\.html(\.gz)?$")
OWNER_AGENT = {"id": "owner", "label": "Owner", "cli": "owner"}
OWNER_ALLOWED_OPS = frozenset({
    "node.text", "node.attrs", "node.move", "node.remove", "frame.resize", "frame.notes", "deck.order",
})
_LOCK = threading.RLock()
_CLI_LABELS = {
    "claude": "Claude Code",
    "codex": "Codex",
    "agy": "Antigravity",
    "opencode": "OpenCode",
}


def profile_dir(store) -> Path:
    path = getattr(store, "path", None)
    if path is None:
        raise DesignMockError("STORE_UNAVAILABLE", "Session store has no profile directory.", 500)
    return Path(path).parent


def resolve_task_sid(store, sid: str) -> str:
    """Resolve child helper session ids back to the root task session owning the canvas."""
    visited: set[str] = set()
    cur = sid
    while cur and cur not in visited:
        visited.add(cur)
        session = store.get(cur)
        config = session.get("config") or {}
        root_id = config.get("rootId")
        if isinstance(root_id, str) and root_id:
            try:
                store.get(root_id)
                return root_id
            except KeyError:
                pass
        parent_id = session.get("parent_id")
        if isinstance(parent_id, str) and parent_id:
            cur = parent_id
            continue
        return cur
    return sid


def resolve_agent_info(store, sid: str) -> dict[str, str]:
    """Return `{id, label}` identifying the calling session (parent or delegated helper)."""
    try:
        session = store.get(sid)
    except KeyError:
        return {"id": sid, "label": "Agent"}
    config = session.get("config") or {}
    suffix = ""
    if session.get("parent_id"):
        number = (config.get("delegation") or {}).get("helperIndex") or sid[:6]
        suffix = f" · {number}"
    agent = config.get("agent")
    if isinstance(agent, dict):
        label = agent.get("label") or _CLI_LABELS.get(str(agent.get("cli") or "")) or agent.get("modelId")
        if isinstance(label, str) and label.strip():
            return {"id": sid, "label": label.strip() + suffix}
    route = config.get("route")
    if isinstance(route, dict) and route.get("cli"):
        cli = str(route["cli"])
        return {"id": sid, "label": _CLI_LABELS.get(cli, cli) + suffix}
    if isinstance(config.get("model"), str) and config["model"].strip():
        return {"id": sid, "label": config["model"].strip() + suffix}
    return {"id": sid, "label": ("Helper" if session.get("parent_id") else "Agent") + suffix}


def _ancestor_sids(store, sid: str) -> frozenset[str]:
    """Only a caller's actual parent chain may hand its locks down to that caller."""
    ancestors: set[str] = set()
    current = sid
    while current:
        try:
            parent = store.get(current).get("parent_id")
        except KeyError:
            break
        if not isinstance(parent, str) or not parent or parent == sid or parent in ancestors:
            break
        ancestors.add(parent)
        current = parent
    return frozenset(ancestors)


def _design_root(store, task_sid: str) -> Path:
    return profile_dir(store) / "design" / task_sid


def _meta_path(root: Path) -> Path:
    return root / "meta.json"


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _load_meta(root: Path) -> dict[str, Any]:
    path = _meta_path(root)
    if not path.exists():
        return {"seq": 0, "sharedHead": "", "frames": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"seq": 0, "sharedHead": "", "frames": {}}
    if not isinstance(data, dict):
        return {"seq": 0, "sharedHead": "", "frames": {}}
    frames = data.get("frames")
    shared_head = data.get("sharedHead")
    meta: dict[str, Any] = {
        "seq": int(data.get("seq") or 0),
        "sharedHead": shared_head if isinstance(shared_head, str) else "",
        "frames": frames if isinstance(frames, dict) else {},
    }
    comments = data.get("comments")
    if isinstance(comments, list):
        meta["comments"] = [c for c in comments if isinstance(c, dict)]
        meta["commentSeq"] = int(data.get("commentSeq") or 0)
    return meta


def _save_meta(root: Path, meta: dict[str, Any]) -> None:
    _atomic_write_text(_meta_path(root), json.dumps(meta, ensure_ascii=False, indent=2))


def list_version_files(root: Path, frame_id: str) -> dict[int, Path]:
    """Map stored version numbers to their file path (`vNNNN.html` or `vNNNN.html.gz`), preferring plain if both exist."""
    folder = root / "frames" / frame_id
    if not folder.is_dir():
        return {}
    out: dict[int, Path] = {}
    for path in folder.iterdir():
        match = VERSION_FILE_RE.match(path.name)
        if not match:
            continue
        ver = int(match.group(1))
        is_gz = bool(match.group(2))
        if ver not in out or not is_gz:
            out[ver] = path
    return out


def read_version_text(root: Path, frame_id: str, version: int) -> str | None:
    """Read a stored version file as UTF-8 text from either `vNNNN.html` or `vNNNN.html.gz` (None if missing)."""
    folder = root / "frames" / frame_id
    plain = folder / f"v{version:04d}.html"
    if plain.is_file():
        try:
            return plain.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise DesignMockError("BAD_VERSION_FILE", "The stored version file cannot be read.", 500) from exc
    gz = folder / f"v{version:04d}.html.gz"
    if gz.is_file():
        try:
            # Plain files are written in text mode (CRLF on Windows) and read back with universal newlines;
            # the gzip copy keeps the raw bytes, so normalise it the same way.
            return gzip.decompress(gz.read_bytes()).decode("utf-8").replace("\r\n", "\n")
        except (OSError, EOFError, gzip.BadGzipFile, UnicodeDecodeError) as exc:
            raise DesignMockError("BAD_VERSION_FILE", "The stored version file cannot be read.", 500) from exc
    return None


def compact_frame_versions(
    root: Path,
    frame_id: str,
    *,
    keep: int = PLAIN_VERSIONS_KEEP,
    max_files: int | None = GZIP_MAX_PER_WRITE,
) -> int:
    """Gzip plain `vNNNN.html` files older than the newest `keep` versions (at most `max_files` per call)."""
    folder = root / "frames" / frame_id
    if not folder.is_dir():
        return 0
    all_versions: set[int] = set()
    plain_by_ver: dict[int, Path] = {}
    for path in folder.iterdir():
        match = VERSION_FILE_RE.match(path.name)
        if not match:
            continue
        ver = int(match.group(1))
        all_versions.add(ver)
        if not match.group(2):
            plain_by_ver[ver] = path
    if not plain_by_ver:
        return 0
    ordered = sorted(all_versions)
    keep_set = set(ordered[-keep:]) if keep > 0 else set()
    targets = [ver for ver in sorted(plain_by_ver) if ver not in keep_set]
    if max_files is not None:
        targets = targets[:max_files]
    compressed = 0
    for ver in targets:
        src = plain_by_ver[ver]
        dst = src.with_name(src.name + ".gz")
        try:
            st = src.stat()
            raw = src.read_bytes()
            tmp = dst.with_name(f".{dst.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_bytes(gzip.compress(raw, compresslevel=6))
            tmp.replace(dst)
            try:
                os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))
            except OSError:
                pass
            src.unlink(missing_ok=True)
            compressed += 1
        except OSError:
            continue
    return compressed


def _write_version_file(root: Path, frame: dict[str, Any], *, shared_head: str = "") -> None:
    fid = frame["id"]
    ver = int(frame["version"])
    path = root / "frames" / fid / f"v{ver:04d}.html"
    _atomic_write_text(path, build_standalone_html(frame, shared_head=shared_head))
    compact_frame_versions(root, fid)


def _append_ops_log(root: Path, entry: dict[str, Any]) -> None:
    path = root / "ops.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _active_owner(frame: dict[str, Any], now: float) -> str | None:
    owner = frame.get("owner_agent")
    locked_at = float(frame.get("lock_updated_at") or 0)
    if isinstance(owner, str) and owner and (now - locked_at) < FRAME_LOCK_TTL:
        return owner
    return None


def _public_frame(
    frame: dict[str, Any], *, now: float | None = None, include_html: bool = False, shared_head: str = "",
) -> dict[str, Any]:
    ts = time.time() if now is None else now
    owner = _active_owner(frame, ts)
    status = str(frame.get("status") or "mock")
    if status not in ("mock", "approved", "implemented"):
        status = "mock"
    raw_files = frame.get("implementedFiles")
    implemented_files = [str(f) for f in raw_files if isinstance(f, str) and f.strip()] if isinstance(raw_files, list) else []
    composed_head = compose_head(shared_head, frame.get("head") or "")
    item: dict[str, Any] = {
        "id": frame["id"],
        "title": frame["title"],
        "width": frame["width"],
        **({"height": frame["height"]} if type(frame.get("height")) is int else {}),
        **({"preset": frame["preset"]} if isinstance(frame.get("preset"), str) and frame["preset"] else {}),
        **_frame_slide_fields(frame),
        "version": int(frame["version"]),
        "head": composed_head,
        "ownerAgent": owner,
        "status": status,
        "implementedFiles": implemented_files,
    }
    if frame.get("buildMode") in BUILD_MODES:
        item["buildMode"] = frame["buildMode"]
    if frame.get("buildScope") in BUILD_SCOPES:
        item["buildScope"] = frame["buildScope"]
    if isinstance(frame.get("buildNode"), str) and frame["buildNode"]:
        item["buildNode"] = frame["buildNode"]
    if isinstance(frame.get("fidelity"), dict):
        item["fidelity"] = frame["fidelity"]
    if include_html:
        item.update({
            "body": frame.get("body") or "",
            "htmlAttrs": frame.get("htmlAttrs") or "",
            "bodyAttrs": frame.get("bodyAttrs") or "",
            "nextId": int(frame.get("nextId") or 1),
            "html": build_standalone_html(frame, shared_head=shared_head),
        })
    return item


def has_frames(store, sid: str) -> bool:
    """Fast check for whether the session's root design task already has any mock frames."""
    try:
        task_sid = resolve_task_sid(store, sid)
        meta = _load_meta(_design_root(store, task_sid))
        return bool(meta.get("frames"))
    except Exception:
        return False


def get_shared_style_bytes(store, sid: str) -> int:
    """UTF-8 byte length of the task's shared head style."""
    store.get(sid)
    task_sid = resolve_task_sid(store, sid)
    with _LOCK:
        meta = _load_meta(_design_root(store, task_sid))
        return len((meta.get("sharedHead") or "").encode("utf-8"))


def list_frames(store, sid: str, *, include_html: bool = False, now: float | None = None) -> list[dict[str, Any]]:
    store.get(sid)
    task_sid = resolve_task_sid(store, sid)
    with _LOCK:
        meta = _load_meta(_design_root(store, task_sid))
        shared = meta.get("sharedHead") or ""
        return [_public_frame(f, now=now, include_html=include_html, shared_head=shared) for f in meta["frames"].values()]


def get_outline(store, sid: str, frame_id: str, *, node_id: str | None = None, max_lines: int = 120) -> str:
    store.get(sid)
    task_sid = resolve_task_sid(store, sid)
    with _LOCK:
        meta = _load_meta(_design_root(store, task_sid))
        frame = meta["frames"].get(frame_id)
        if frame is None:
            known = ", ".join(meta["frames"].keys()) or "(none)"
            raise DesignMockError("UNKNOWN_FRAME", f"Unknown frame '{frame_id}'. Known frames: {known}.", 404)
        from .comments import outline_marks

        marks, loose = outline_marks(meta, frame)
        return outline_tree(frame, node_id=node_id, max_lines=max_lines, marks=marks, loose=None if node_id else loose)


def read_frame(store, sid: str, frame_id: str, *, node_id: str | None = None) -> dict[str, Any]:
    store.get(sid)
    task_sid = resolve_task_sid(store, sid)
    with _LOCK:
        meta = _load_meta(_design_root(store, task_sid))
        frame = meta["frames"].get(frame_id)
        if frame is None:
            known = ", ".join(meta["frames"].keys()) or "(none)"
            raise DesignMockError("UNKNOWN_FRAME", f"Unknown frame '{frame_id}'. Known frames: {known}.", 404)
        if node_id:
            body = parse_body_html(frame.get("body") or "")
            target = find_by_id(body, node_id)
            if target is None:
                from .ops import _missing_id_message
                raise DesignMockError("UNKNOWN_ID", _missing_id_message(frame_id, body, node_id))
            snippet = lxml_html.tostring(target, encoding="unicode", method="html", with_tail=False)
            return {
                "frame": frame["id"],
                "version": int(frame["version"]),
                "node": node_id,
                "html": snippet,
            }
        return {
            "frame": frame["id"],
            "title": frame["title"],
            "width": frame["width"],
            **({"height": frame["height"]} if type(frame.get("height")) is int else {}),
            **({"preset": frame["preset"]} if isinstance(frame.get("preset"), str) and frame["preset"] else {}),
            **_frame_slide_fields(frame),
            "version": int(frame["version"]),
            "head": compose_head(meta.get("sharedHead") or "", frame.get("head") or ""),
            "html": frame.get("body") or "",
        }


def _persist_and_emit_batch(
    store,
    root: Path,
    sid: str,
    task_sid: str,
    agent: dict[str, Any],
    result: Any,
    *,
    ts: float,
    log_extra: dict[str, Any] | None = None,
    emit_started_for_sid: str | None = None,
    previously_owned: bool = False,
    base_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    # Keep task-level data the batch does not touch (comments).
    next_meta = {**(base_meta or {}), "seq": result.seq, "sharedHead": result.shared_head, "frames": result.frames}
    _save_meta(root, next_meta)
    for fid in result.touched_frames:
        if fid in result.frames:
            _write_version_file(root, result.frames[fid], shared_head=result.shared_head)
    extra = log_extra or {}
    for ev in result.events:
        _append_ops_log(root, {"ts": ts, "sid": sid, "taskSid": task_sid, **extra, **ev})

    if emit_started_for_sid and not previously_owned and any(
        _active_owner(f, ts) == emit_started_for_sid for f in result.frames.values()
    ):
        first_fid = result.touched_frames[0] if result.touched_frames else None
        emit_agent(store, task_sid, state="started", agent=agent, frame_id=first_fid)

    for ev in result.events:
        if ev["kind"] == "frame":
            emit_frame(store, task_sid, action=ev["action"], frame=ev["frame"], agent=agent)
        elif ev["kind"] == "ops":
            emit_ops(
                store,
                task_sid,
                frame_id=ev["frame"],
                version=ev["version"],
                agent=agent,
                ops=ev["ops"],
            )
        elif ev["kind"] == "deck":
            emit_deck(
                store,
                task_sid,
                action=ev["action"],
                deck=ev["deck"],
                frames=ev["frames"],
                agent=agent,
            )

    primary_frame = result.touched_frames[-1] if result.touched_frames else None
    version = int(result.frames[primary_frame]["version"]) if primary_frame and primary_frame in result.frames else None
    return {
        "ok": True,
        **({"frame": primary_frame} if primary_frame else {}),
        **({"version": version} if version is not None else {}),
        "frames": result.touched_frames,
        "createdIds": result.created_ids,
        "removed": result.removed_count,
    }


def apply_ops(
    store,
    sid: str,
    ops: Any,
    *,
    frame_id: str | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Validate, apply atomically, persist version files + `ops.jsonl`, and emit `design_mock` events."""
    store.get(sid)
    task_sid = resolve_task_sid(store, sid)
    agent = resolve_agent_info(store, sid)
    ts = time.time() if now is None else float(now)
    root = _design_root(store, task_sid)

    with _LOCK:
        meta = _load_meta(root)
        previously_owned = any(
            _active_owner(f, ts) == sid for f in meta["frames"].values()
        )
        result = _apply_ops_batch(
            meta, sid, agent, frame_id, ops, now=ts, lock_ttl=FRAME_LOCK_TTL,
            ancestor_sids=_ancestor_sids(store, sid), take_lock=True,
        )
        out = _persist_and_emit_batch(
            store, root, sid, task_sid, agent, result, ts=ts,
            emit_started_for_sid=sid, previously_owned=previously_owned, base_meta=meta,
        )
    if "frame" not in out and frame_id:
        out["frame"] = frame_id
    return out


def _owner_guard(store, frame: dict[str, Any], base_version: Any, ts: float) -> None:
    """Owner writes need the current version and no active agent lock (409 VERSION_CONFLICT / FRAME_LOCKED)."""
    frame_id = frame["id"]
    current_version = int(frame["version"])
    if current_version != base_version:
        raise DesignMockError(
            "VERSION_CONFLICT",
            f"Frame '{frame_id}' is at version {current_version}, not {base_version}.",
            409,
            extra={"version": current_version},
        )
    active_owner = _active_owner(frame, ts)
    if active_owner:
        owner_label = resolve_agent_info(store, active_owner)["label"]
        raise DesignMockError(
            "FRAME_LOCKED",
            f"Frame '{frame_id}' is currently locked by {owner_label}.",
            409,
            extra={"owner": owner_label},
        )


def apply_owner_ops(
    store,
    sid: str,
    frame_id: str,
    ops: Any,
    *,
    base_version: Any,
    now: float | None = None,
) -> dict[str, Any]:
    """Apply direct owner edits to one frame without an agent or frame lock (contract §1)."""
    store.get(sid)
    task_sid = resolve_task_sid(store, sid)
    if not isinstance(frame_id, str) or not frame_id.strip():
        raise DesignMockError("INVALID_ARGS", "frame id is required.", 400)
    if type(base_version) is not int:
        raise DesignMockError("INVALID_ARGS", "baseVersion must be an integer.", 400)
    if not isinstance(ops, list) or not ops:
        raise DesignMockError("INVALID_OP", "ops must be a non-empty list.", 400)
    if len(ops) > MAX_OPS_PER_BATCH:
        raise DesignMockError("INVALID_OP", f"At most {MAX_OPS_PER_BATCH} ops allowed per request.", 400)
    for index, raw in enumerate(ops):
        if not isinstance(raw, dict):
            raise DesignMockError("INVALID_OP", f"Op {index + 1} must be an object.", 400)
        op_name = raw.get("op")
        if not isinstance(op_name, str) or op_name not in OWNER_ALLOWED_OPS:
            raise DesignMockError("INVALID_OP", f"Owner edits do not allow op '{op_name}'.", 400)
        op_frame = raw.get("frame")
        if op_frame is not None and op_frame != frame_id:
            raise DesignMockError("INVALID_OP", f"Owner edits may only target frame '{frame_id}'.", 400)
        if op_name == "node.move":
            if any(k in raw for k in ("from", "to", "targetFrame")):
                raise DesignMockError("INVALID_OP", "Owner node.move is allowed within the same frame only.", 400)

    ts = time.time() if now is None else float(now)
    root = _design_root(store, task_sid)
    agent = dict(OWNER_AGENT)

    with _LOCK:
        meta = _load_meta(root)
        frame = meta["frames"].get(frame_id)
        if frame is None:
            known = ", ".join(meta["frames"].keys()) or "(none)"
            raise DesignMockError("UNKNOWN_FRAME", f"Unknown frame '{frame_id}'. Known frames: {known}.", 404)
        _owner_guard(store, frame, base_version, ts)
        for raw in ops:
            if raw.get("op") == "deck.order":
                deck_id = raw.get("deck")
                if not isinstance(deck_id, str) or deck_id != frame.get("deck"):
                    raise DesignMockError(
                        "INVALID_OP",
                        f"Owner deck.order via frame '{frame_id}' must target its deck '{frame.get('deck')}'.",
                        400,
                    )
                for sfid in deck_slide_ids(meta["frames"], deck_id):
                    if sfid == frame_id:
                        continue
                    other_owner = _active_owner(meta["frames"][sfid], ts)
                    if other_owner:
                        owner_label = resolve_agent_info(store, other_owner)["label"]
                        raise DesignMockError(
                            "FRAME_LOCKED",
                            f"Frame '{sfid}' is currently locked by {owner_label}.",
                            409,
                            extra={"owner": owner_label},
                        )
        result = _apply_ops_batch(
            meta, "owner", agent, frame_id, ops, now=ts, lock_ttl=FRAME_LOCK_TTL, take_lock=False,
        )
        out = _persist_and_emit_batch(
            store, root, sid, task_sid, agent, result, ts=ts, log_extra={"by": "owner"}, base_meta=meta,
        )
    if "frame" not in out:
        out["frame"] = frame_id
    if "version" not in out and frame_id in result.frames:
        out["version"] = int(result.frames[frame_id]["version"])
    return out


def release_locks(store, caller_sid: str) -> int:
    """Release all frame locks held by `caller_sid` (called at turn end)."""
    try:
        p_dir = profile_dir(store)
    except DesignMockError:
        return 0
    design_dir = p_dir / "design"
    if not design_dir.exists():
        return 0
    released = 0
    with _LOCK:
        for task_dir in design_dir.iterdir():
            if not task_dir.is_dir():
                continue
            meta = _load_meta(task_dir)
            changed = False
            for frame in meta["frames"].values():
                if frame.get("owner_agent") == caller_sid:
                    frame["owner_agent"] = None
                    frame["lock_updated_at"] = None
                    changed = True
                    released += 1
            if changed:
                _save_meta(task_dir, meta)
                try:
                    agent = resolve_agent_info(store, caller_sid)
                    emit_agent(store, task_dir.name, state="completed", agent=agent)
                except Exception:
                    pass
    return released


VALID_FRAME_STATUSES = ("mock", "approved", "implemented")
MAX_IMPLEMENTED_FILES = 50


def set_frame_build_prefs(
    store,
    sid: str,
    frame_id: str,
    *,
    mode: str | None = None,
    scope: str | None = None,
    node: str | None = None,
) -> None:
    """Persist explicit build mode/scope/node choices on a frame (used by mock_check)."""
    if mode is None and scope is None and node is None:
        return
    store.get(sid)
    task_sid = resolve_task_sid(store, sid)
    root = _design_root(store, task_sid)
    with _LOCK:
        meta = _load_meta(root)
        frame = meta["frames"].get(frame_id)
        if frame is None:
            return
        changed = False
        if mode in BUILD_MODES and frame.get("buildMode") != mode:
            frame["buildMode"] = mode
            changed = True
        if scope in BUILD_SCOPES and frame.get("buildScope") != scope:
            frame["buildScope"] = scope
            if scope not in NODE_REQUIRED_SCOPES and node is None:
                frame.pop("buildNode", None)
            changed = True
        if isinstance(node, str) and node.strip() and frame.get("buildNode") != node.strip():
            frame["buildNode"] = node.strip()
            changed = True
        if changed:
            _save_meta(root, meta)


def set_frame_status(
    store,
    sid: str,
    frame_id: str,
    status: str,
    files: list[str] | None = None,
    by: Any = None,
    *,
    now: float | None = None,
    mode: str | None = None,
    scope: str | None = None,
    node: str | None = None,
    fidelity: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Update a frame's workflow status (`mock`, `approved`, `implemented`), log to `ops.jsonl`, and emit event."""
    store.get(sid)
    task_sid = resolve_task_sid(store, sid)
    if not isinstance(frame_id, str) or not frame_id.strip():
        raise DesignMockError("INVALID_ARGS", "frame id is required.")
    if status not in VALID_FRAME_STATUSES:
        raise DesignMockError("INVALID_STATUS", f"status must be one of {', '.join(VALID_FRAME_STATUSES)}.")
    if scope is not None and (not isinstance(scope, str) or scope not in BUILD_SCOPES):
        raise DesignMockError("INVALID_ARGS", f"scope must be one of {', '.join(BUILD_SCOPES)}.")
    clean_node: str | None = None
    if node is not None:
        if not isinstance(node, str) or not node.strip():
            raise DesignMockError("INVALID_ARGS", "node must be a non-empty string.")
        clean_node = node.strip()

    clean_files: list[str] = []
    if files is not None:
        if not isinstance(files, list) or len(files) > MAX_IMPLEMENTED_FILES:
            raise DesignMockError("INVALID_ARGS", f"files must be a list of at most {MAX_IMPLEMENTED_FILES} paths.")
        for item in files:
            if not isinstance(item, str) or not item.strip():
                raise DesignMockError("INVALID_ARGS", "Each entry in files must be a non-empty string path.")
            clean_files.append(item.strip())
    if status != "implemented" and files is None:
        clean_files = []

    if isinstance(by, dict) and isinstance(by.get("id"), str) and isinstance(by.get("label"), str):
        agent_info = {"id": by["id"], "label": by["label"]}
    elif isinstance(by, str) and by.strip():
        label = "Owner" if by.strip().lower() in ("owner", "user") else by.strip()
        agent_info = {"id": by.strip(), "label": label}
    else:
        agent_info = resolve_agent_info(store, sid)

    ts = time.time() if now is None else float(now)
    root = _design_root(store, task_sid)

    with _LOCK:
        meta = _load_meta(root)
        frame = meta["frames"].get(frame_id)
        if frame is None:
            known = ", ".join(meta["frames"].keys()) or "(none)"
            raise DesignMockError("UNKNOWN_FRAME", f"Unknown frame '{frame_id}'. Known frames: {known}.", 404)
        eff_scope = scope if scope is not None else frame.get("buildScope")
        eff_node = clean_node if clean_node is not None else (frame.get("buildNode") if eff_scope in NODE_REQUIRED_SCOPES else None)
        if scope in NODE_REQUIRED_SCOPES and not eff_node:
            raise DesignMockError("INVALID_ARGS", f"scope '{scope}' requires a node id.")
        frame["status"] = status
        frame["implementedFiles"] = clean_files
        if mode in BUILD_MODES:
            frame["buildMode"] = mode
        if scope in BUILD_SCOPES:
            frame["buildScope"] = scope
            if scope not in NODE_REQUIRED_SCOPES and clean_node is None:
                frame.pop("buildNode", None)
        if clean_node is not None:
            frame["buildNode"] = clean_node
        if status == "implemented":
            frame["builtFiles"] = list(clean_files)
            frame["builtVersion"] = int(frame["version"])
            if fidelity is not None:
                frame["fidelity"] = fidelity
            else:
                frame.pop("fidelity", None)
        elif status == "mock":
            frame.pop("fidelity", None)
        _save_meta(root, meta)

        frame_payload = {
            "id": frame["id"],
            "title": frame["title"],
            "width": frame["width"],
            **({"height": frame["height"]} if type(frame.get("height")) is int else {}),
            **({"preset": frame["preset"]} if isinstance(frame.get("preset"), str) and frame["preset"] else {}),
            **_frame_slide_fields(frame),
            "version": int(frame["version"]),
            "status": status,
            "files": clean_files,
            "implementedFiles": clean_files,
        }
        if frame.get("buildMode") in BUILD_MODES:
            frame_payload["buildMode"] = frame["buildMode"]
        if frame.get("buildScope") in BUILD_SCOPES:
            frame_payload["buildScope"] = frame["buildScope"]
        if isinstance(frame.get("buildNode"), str) and frame["buildNode"]:
            frame_payload["buildNode"] = frame["buildNode"]
        if isinstance(frame.get("fidelity"), dict):
            frame_payload["fidelity"] = frame["fidelity"]
        _append_ops_log(
            root,
            {
                "ts": ts,
                "sid": sid,
                "taskSid": task_sid,
                "kind": "frame",
                "action": "status",
                "frame": frame_payload,
                "agent": agent_info,
            },
        )
        emit_frame(store, task_sid, action="status", frame=frame_payload, agent=agent_info)

    result: dict[str, Any] = {
        "ok": True,
        "frame": frame_id,
        "status": status,
        "files": clean_files,
        "implementedFiles": clean_files,
    }
    if frame.get("buildMode") in BUILD_MODES and mode in BUILD_MODES:
        result["buildMode"] = mode
    if frame.get("buildScope") in BUILD_SCOPES and scope in BUILD_SCOPES:
        result["buildScope"] = scope
    if isinstance(frame.get("buildNode"), str) and frame["buildNode"] and (clean_node is not None or scope in NODE_REQUIRED_SCOPES):
        result["buildNode"] = frame["buildNode"]
    return result


def read_ops_log(root: Path) -> list[dict[str, Any]]:
    """Entries of `ops.jsonl` (bad lines skipped)."""
    path = root / "ops.jsonl"
    if not path.exists():
        return []
    entries: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict):
                entries.append(entry)
    return entries


def get_frame(store, sid: str, frame_id: str) -> dict[str, Any]:
    """A copy of the stored frame dict for the task that owns `sid`."""
    store.get(sid)
    task_sid = resolve_task_sid(store, sid)
    with _LOCK:
        meta = _load_meta(_design_root(store, task_sid))
        frame = meta["frames"].get(frame_id)
        if frame is None:
            known = ", ".join(meta["frames"].keys()) or "(none)"
            raise DesignMockError("UNKNOWN_FRAME", f"Unknown frame '{frame_id}'. Known frames: {known}.", 404)
        out = dict(frame)
        out["head"] = compose_head(meta.get("sharedHead") or "", frame.get("head") or "")
        return out

