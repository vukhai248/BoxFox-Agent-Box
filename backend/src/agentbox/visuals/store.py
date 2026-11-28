"""Durable per-session visual store under `<profile>/visuals/<task_sid>/`."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable

MAX_CODE_BYTES = 200 * 1024
MAX_TOTAL_DOC_BYTES = 2 * 1024 * 1024
MAX_STATE_BYTES = 16 * 1024
MAX_TITLE_LEN = 160
MAX_VERSIONS = 100
MIN_HEIGHT = 120
MAX_HEIGHT = 1600

_VISUAL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_BF_DATA_BLOCK_RE = re.compile(
    r"<script\b(?=[^>]*\btype\s*=\s*['\"]application/json['\"])(?=[^>]*\bid\s*=\s*['\"]bf-data['\"])[^>]*>[\s\S]*?</script>",
    re.I,
)
_LOCK = threading.RLock()
_NOTIFIER: Callable[[dict[str, Any]], None] | None = None


class VisualError(ValueError):
    """Structured error mapped to HTTP JSON responses or MCP tool error results."""

    def __init__(self, code: str, message: str, status: int = 400, *, extra: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.extra = extra or {}


def set_notifier(notifier: Callable[[dict[str, Any]], None] | None) -> None:
    """Register the SSE broadcast callback (`EventHub.broadcast`)."""
    global _NOTIFIER
    _NOTIFIER = notifier


def _notify_updated(session_id: str, visual_id: str, version: int) -> None:
    fn = _NOTIFIER
    if fn is None:
        return
    try:
        fn({
            "kind": "visual.updated",
            "sessionId": session_id,
            "id": visual_id,
            "version": int(version),
        })
    except Exception:
        pass


def profile_dir(store: Any) -> Path:
    path = getattr(store, "path", None)
    if path is None:
        raise VisualError("STORE_UNAVAILABLE", "Session store has no profile directory.", 500)
    return Path(path).parent


def resolve_task_sid(store: Any, sid: str) -> str:
    """Resolve child helper session ids back to the root task session owning the visuals."""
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


def _visuals_root(store: Any, task_sid: str) -> Path:
    return profile_dir(store) / "visuals" / task_sid


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _validate_visual_id(visual_id: Any) -> str:
    if not isinstance(visual_id, str) or not _VISUAL_ID_RE.fullmatch(visual_id):
        raise VisualError("INVALID_ID", "Visual id must match ^[A-Za-z0-9_-]{1,64}$.", 400)
    return visual_id


def measure_doc_bytes(code: str) -> tuple[int, int]:
    """Return `(code_bytes_without_bf_data, total_doc_bytes)` in UTF-8."""
    total_bytes = len(code.encode("utf-8"))
    stripped = _BF_DATA_BLOCK_RE.sub("", code)
    code_bytes = len(stripped.encode("utf-8"))
    return code_bytes, total_bytes


def _load_meta(root: Path) -> dict[str, Any]:
    path = root / "meta.json"
    if not path.exists():
        return {"seq": 0, "ids": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"seq": 0, "ids": []}
    if not isinstance(data, dict):
        return {"seq": 0, "ids": []}
    ids = [str(i) for i in data.get("ids", []) if isinstance(i, str) and _VISUAL_ID_RE.fullmatch(i)]
    return {"seq": int(data.get("seq") or 0), "ids": ids}


def _save_meta(root: Path, meta: dict[str, Any]) -> None:
    _atomic_write_text(root / "meta.json", json.dumps(meta, ensure_ascii=False, indent=2))


def _record_path(root: Path, visual_id: str) -> Path:
    return root / f"{visual_id}.json"


def _load_record(root: Path, visual_id: str) -> dict[str, Any] | None:
    path = _record_path(root, visual_id)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise VisualError("CORRUPT_VISUAL", f"Visual '{visual_id}' could not be read.", 500) from exc
    if not isinstance(data, dict) or not isinstance(data.get("versions"), list):
        raise VisualError("CORRUPT_VISUAL", f"Visual '{visual_id}' record is malformed.", 500)
    return data


def _save_record(root: Path, record: dict[str, Any]) -> None:
    _atomic_write_text(_record_path(root, record["id"]), json.dumps(record, ensure_ascii=False))


def _version_meta(ver: dict[str, Any]) -> dict[str, Any]:
    n = int(ver["n"])
    item: dict[str, Any] = {
        "n": n,
        "version": n,
        "title": str(ver.get("title") or ""),
        "libs": list(ver.get("libs") or []),
        "createdAt": float(ver.get("createdAt") or 0),
        "lint": ver.get("lint") if isinstance(ver.get("lint"), dict) else {"errors": [], "warnings": []},
    }
    if type(ver.get("height")) is int:
        item["height"] = ver["height"]
    return item


def _states_map(record: dict[str, Any]) -> dict[str, dict[str, Any]]:
    raw = record.get("states")
    if isinstance(raw, dict):
        return {str(k): v for k, v in raw.items() if isinstance(v, dict)}
    return {}


def _state_for_version(record: dict[str, Any], version: int) -> dict[str, Any]:
    states = _states_map(record)
    key = str(version)
    if key in states:
        return dict(states[key])
    # Fallback for records with only top-level state on latest version.
    latest_n = int(record["versions"][-1]["n"]) if record.get("versions") else 0
    if version == latest_n and isinstance(record.get("state"), dict):
        return dict(record["state"])
    return {}


def save_visual(
    store: Any,
    sid: str,
    *,
    title: str,
    code: str,
    libs: list[str],
    lint: dict[str, Any],
    visual_id: str | None = None,
    height: int | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Create a new visual or append a new version to an existing visual atomically."""
    store.get(sid)
    task_sid = resolve_task_sid(store, sid)
    if not isinstance(title, str) or not title.strip():
        raise VisualError("INVALID_TITLE", "title must be a non-empty string.", 400)
    clean_title = " ".join(title.split())[:MAX_TITLE_LEN]
    if not isinstance(code, str) or not code.strip():
        raise VisualError("INVALID_CODE", "code must be a non-empty string.", 400)
    code_bytes, total_bytes = measure_doc_bytes(code)
    if code_bytes > MAX_CODE_BYTES:
        raise VisualError(
            "CODE_TOO_LARGE",
            f"Visual code ({code_bytes} bytes) exceeds the {MAX_CODE_BYTES // 1024} KB limit.",
            400,
        )
    if total_bytes > MAX_TOTAL_DOC_BYTES:
        raise VisualError(
            "DOC_TOO_LARGE",
            f"Visual document ({total_bytes} bytes) exceeds the {MAX_TOTAL_DOC_BYTES // (1024 * 1024)} MB limit.",
            400,
        )
    if height is not None:
        if type(height) is not int or height < MIN_HEIGHT or height > MAX_HEIGHT:
            raise VisualError("INVALID_HEIGHT", f"height must be an integer between {MIN_HEIGHT} and {MAX_HEIGHT}.", 400)

    ts = time.time() if now is None else float(now)
    root = _visuals_root(store, task_sid)

    with _LOCK:
        meta = _load_meta(root)
        if visual_id is not None:
            vid = _validate_visual_id(visual_id)
            record = _load_record(root, vid)
            if record is None:
                raise VisualError("UNKNOWN_VISUAL", f"Unknown visual '{vid}'.", 404)
            versions = list(record["versions"])
            if len(versions) >= MAX_VERSIONS:
                raise VisualError("VERSION_LIMIT", f"Visual '{vid}' reached the {MAX_VERSIONS}-version cap.", 400)
            next_n = int(versions[-1]["n"]) + 1 if versions else 1
        else:
            meta["seq"] = int(meta.get("seq") or 0) + 1
            vid = f"vis-{meta['seq']}"
            while _record_path(root, vid).exists():
                meta["seq"] += 1
                vid = f"vis-{meta['seq']}"
            record = {"id": vid, "versions": [], "state": {}, "states": {}}
            versions = []
            next_n = 1

        entry: dict[str, Any] = {
            "n": next_n,
            "title": clean_title,
            "code": code,
            "libs": list(libs),
            "createdAt": ts,
            "lint": {
                "errors": list(lint.get("errors") or []),
                "warnings": list(lint.get("warnings") or []),
            },
        }
        if height is not None:
            entry["height"] = height
        versions.append(entry)
        record["versions"] = versions
        record.setdefault("states", {})
        record.setdefault("state", {})
        _save_record(root, record)
        if vid not in meta["ids"]:
            meta["ids"].append(vid)
        _save_meta(root, meta)

    _notify_updated(task_sid, vid, next_n)
    out: dict[str, Any] = {
        "id": vid,
        "version": next_n,
        "title": clean_title,
        "libs": list(libs),
        "createdAt": ts,
        "lint": entry["lint"],
    }
    if height is not None:
        out["height"] = height
    return out


def get_visual(store: Any, sid: str, visual_id: str) -> dict[str, Any]:
    """Return all versions' metadata plus the latest version's code and persisted state."""
    store.get(sid)
    task_sid = resolve_task_sid(store, sid)
    vid = _validate_visual_id(visual_id)
    root = _visuals_root(store, task_sid)
    with _LOCK:
        record = _load_record(root, vid)
        if record is None or not record["versions"]:
            raise VisualError("UNKNOWN_VISUAL", f"Unknown visual '{vid}'.", 404)
        latest = record["versions"][-1]
        latest_n = int(latest["n"])
        result: dict[str, Any] = {
            "id": record["id"],
            "version": latest_n,
            "latestVersion": latest_n,
            "title": str(latest.get("title") or ""),
            "code": str(latest.get("code") or ""),
            "libs": list(latest.get("libs") or []),
            "createdAt": float(latest.get("createdAt") or 0),
            "lint": latest.get("lint") if isinstance(latest.get("lint"), dict) else {"errors": [], "warnings": []},
            "state": _state_for_version(record, latest_n),
            "states": _states_map(record),
            "versions": [_version_meta(v) for v in record["versions"]],
        }
        if type(latest.get("height")) is int:
            result["height"] = latest["height"]
        return result


def get_visual_version(store: Any, sid: str, visual_id: str, version: int) -> dict[str, Any]:
    """Return a specific stored version `n` of a visual with its persisted state."""
    store.get(sid)
    task_sid = resolve_task_sid(store, sid)
    vid = _validate_visual_id(visual_id)
    if type(version) is not int or version < 1:
        raise VisualError("UNKNOWN_VERSION", f"Unknown version '{version}'.", 404)
    root = _visuals_root(store, task_sid)
    with _LOCK:
        record = _load_record(root, vid)
        if record is None:
            raise VisualError("UNKNOWN_VISUAL", f"Unknown visual '{vid}'.", 404)
        target = next((v for v in record["versions"] if int(v.get("n") or 0) == version), None)
        if target is None:
            raise VisualError("UNKNOWN_VERSION", f"Unknown version '{version}' for visual '{vid}'.", 404)
        result: dict[str, Any] = {
            "id": record["id"],
            "n": version,
            "version": version,
            "title": str(target.get("title") or ""),
            "code": str(target.get("code") or ""),
            "libs": list(target.get("libs") or []),
            "createdAt": float(target.get("createdAt") or 0),
            "lint": target.get("lint") if isinstance(target.get("lint"), dict) else {"errors": [], "warnings": []},
            "state": _state_for_version(record, version),
        }
        if type(target.get("height")) is int:
            result["height"] = target["height"]
        return result


def put_visual_state(
    store: Any,
    sid: str,
    visual_id: str,
    state: Any,
    *,
    version: int | None = None,
) -> dict[str, Any]:
    """Persist interactive widget state (<= 16 KB JSON object) for a visual id+version."""
    store.get(sid)
    task_sid = resolve_task_sid(store, sid)
    vid = _validate_visual_id(visual_id)
    if not isinstance(state, dict):
        raise VisualError("INVALID_STATE", "state must be a JSON object.", 400)
    try:
        encoded = json.dumps(state, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise VisualError("INVALID_STATE", "state must be JSON-serializable.", 400) from exc
    if len(encoded) > MAX_STATE_BYTES:
        raise VisualError(
            "STATE_TOO_LARGE",
            f"Visual state ({len(encoded)} bytes) exceeds the {MAX_STATE_BYTES // 1024} KB limit.",
            413,
        )
    root = _visuals_root(store, task_sid)
    with _LOCK:
        record = _load_record(root, vid)
        if record is None or not record["versions"]:
            raise VisualError("UNKNOWN_VISUAL", f"Unknown visual '{vid}'.", 404)
        latest_n = int(record["versions"][-1]["n"])
        target_n = latest_n if version is None else version
        if type(target_n) is not int or not any(int(v.get("n") or 0) == target_n for v in record["versions"]):
            raise VisualError("UNKNOWN_VERSION", f"Unknown version '{target_n}' for visual '{vid}'.", 404)
        states = _states_map(record)
        states[str(target_n)] = state
        record["states"] = states
        if target_n == latest_n:
            record["state"] = state
        _save_record(root, record)
    return {"ok": True, "id": vid, "version": target_n, "state": state}


def list_visuals(store: Any, sid: str) -> list[dict[str, Any]]:
    """List summaries of all stored visuals for the task session."""
    store.get(sid)
    task_sid = resolve_task_sid(store, sid)
    root = _visuals_root(store, task_sid)
    with _LOCK:
        meta = _load_meta(root)
        items: list[dict[str, Any]] = []
        for vid in meta["ids"]:
            record = _load_record(root, vid)
            if not record or not record["versions"]:
                continue
            latest = record["versions"][-1]
            items.append({
                "id": record["id"],
                "version": int(latest["n"]),
                "title": str(latest.get("title") or ""),
                "libs": list(latest.get("libs") or []),
                "createdAt": float(latest.get("createdAt") or 0),
                "versionCount": len(record["versions"]),
            })
        return items
