"""Per-project component mapping memory (`<profile>/design/_projects/<sha1>/components.json`).

Records which project files implemented which mock sections when `mock_mark` succeeds, and surfaces matching
files as `knownComponents` on later `mock_handoff` summaries for the same project.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import time
from typing import Any

from .handoff import extract_sections
from .ops import DesignMockError, _is_element, find_by_id, parse_body_html
from .store import _LOCK, _atomic_write_text, profile_dir

STORE_VERSION = 1
MAX_ENTRIES = 200
MAX_KNOWN_COMPONENTS = 8
CLASS_OVERLAP_MIN = 0.6
MAX_FILE_BYTES = 400 * 1024
KNOWN_COMPONENTS_NOTE = "Reuse the files in knownComponents before creating new ones."

_WS_RE = re.compile(r"\s+")
_SKIP_TEXT_TAGS = frozenset({"style", "script", "noscript", "template", "svg"})
_STYLE_EXTS = frozenset({".css", ".scss", ".sass", ".less"})


def _norm_text(value: str) -> str:
    return _WS_RE.sub(" ", value).strip()


def project_key(workspace: str | os.PathLike[str]) -> str:
    """Stable SHA-1 digest of the normalised workspace path."""
    norm = os.path.normcase(os.path.normpath(str(Path(workspace).resolve())))
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()


def components_path(store, workspace: str | os.PathLike[str]) -> Path:
    return profile_dir(store) / "design" / "_projects" / project_key(workspace) / "components.json"


def section_classes(section: dict[str, Any]) -> list[str]:
    return sorted({c.strip() for c in (section.get("classes") or []) if isinstance(c, str) and c.strip()})


def section_signature(section: dict[str, Any]) -> str:
    """Signature of a section: tag + sorted class names + section kind."""
    tag = str(section.get("tag") or "").strip().lower()
    classes = section_classes(section)
    kind = str(section.get("kind") or "section").strip().lower()
    return f"{tag}|{','.join(classes)}|{kind}"


def _is_specific_section(section: dict[str, Any]) -> bool:
    """Only record and match sections that have at least one class of length >= 2."""
    return any(len(c) >= 2 for c in section_classes(section))


def _signature_has_classes(signature: str) -> bool:
    """True when a stored `tag|cls1,cls2|kind` signature has at least one class of length >= 2."""
    parts = signature.split("|")
    if len(parts) < 3:
        return False
    classes = [c.strip() for c in parts[1].split(",") if c.strip()]
    return any(len(c) >= 2 for c in classes)


def _meaningful_text(value: str) -> bool:
    return len(value) >= 3 and sum(1 for ch in value if ch.isalpha()) >= 2


def _section_texts(body: Any, section: dict[str, Any]) -> list[str]:
    """Distinct meaningful visible texts inside a section element for static file matching."""
    out: list[str] = []
    seen: set[str] = set()

    def add(raw: Any) -> None:
        if len(out) >= 12 or not isinstance(raw, str):
            return
        text = _norm_text(raw).rstrip("…").strip()
        if _meaningful_text(text) and text not in seen:
            seen.add(text)
            out.append(text)

    sec_id = section.get("id")
    el = find_by_id(body, sec_id) if isinstance(sec_id, str) and sec_id else None
    if el is not None:
        for node in el.iter():
            if not _is_element(node):
                continue
            tag = node.tag.lower()
            if tag in _SKIP_TEXT_TAGS:
                continue
            for attr in ("placeholder", "aria-label", "alt", "title"):
                add(node.attrib.get(attr))
            add(node.text)
            for child in node:
                add(child.tail)
            if len(out) >= 12:
                break
    add(section.get("text"))
    return out


def _read_candidate_files(workspace: str | os.PathLike[str], files: list[str]) -> list[tuple[str, str, str]]:
    """Read project-relative files safely inside `workspace`; returns `(rel_path, raw, normalized_text)`."""
    root = Path(workspace).resolve()
    out: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for raw_name in files:
        if not isinstance(raw_name, str) or not raw_name.strip():
            continue
        rel = raw_name.strip().replace("\\", "/")
        if rel in seen:
            continue
        try:
            target = (root / rel).resolve()
            target.relative_to(root)
            if not target.is_file() or target.stat().st_size > MAX_FILE_BYTES:
                continue
            raw = target.read_text(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            continue
        seen.add(rel)
        out.append((rel, raw, _norm_text(raw)))
    return out


def _match_files_for_section(
    classes: list[str],
    texts: list[str],
    file_texts: list[tuple[str, str, str]],
) -> list[str]:
    """Cheap static match of a section to files containing its classes or texts; returns `[]` when unsure."""
    check_classes = [c for c in classes if len(c) >= 2]
    if not check_classes and not texts:
        return []
    class_res = [re.compile(r"(?<![\w-])" + re.escape(c) + r"(?![\w-])") for c in check_classes]

    scored: list[tuple[int, int, int, str]] = []
    for rel, raw, norm in file_texts:
        class_hits = sum(1 for rx in class_res if rx.search(raw))
        text_hits = sum(1 for t in texts if t in norm)
        score = class_hits * 2 + min(text_hits, 4)
        if score > 0:
            scored.append((score, class_hits, text_hits, rel))
    if not scored:
        return []

    max_score = max(item[0] for item in scored)
    max_class = max(item[1] for item in scored)
    # Skip when unsure: weak text-only match spread across too many files.
    if max_class == 0 and len(scored) > 3:
        return []
    winners = [item for item in scored if item[0] == max_score]
    if max_score == 1 and len(winners) > 2:
        return []
    return [item[3] for item in winners]


def _load_entries(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    raw = data.get("entries")
    if not isinstance(raw, list):
        return []
    return [
        e for e in raw
        if isinstance(e, dict)
        and isinstance(e.get("signature"), str)
        and isinstance(e.get("file"), str)
        and _signature_has_classes(e["signature"])
    ]


def _save_entries(path: Path, entries: list[dict[str, Any]]) -> None:
    payload = {"v": STORE_VERSION, "entries": entries[:MAX_ENTRIES]}
    _atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2))


def record_mark_components(
    store,
    workspace: str | os.PathLike[str] | None,
    frame: dict[str, Any],
    files: list[str],
    *,
    now: float | None = None,
) -> int:
    """Record section -> file mappings for a frame after `mock_mark` succeeds. Returns count recorded."""
    if not workspace or not files:
        return 0
    ws_path = Path(workspace)
    if not ws_path.is_dir():
        return 0
    file_texts = _read_candidate_files(ws_path, files)
    if not file_texts:
        return 0

    body = parse_body_html(str(frame.get("body") or ""))
    sections = extract_sections(body, is_body=True)
    if not sections:
        return 0

    # Deduplicate (signature, file) within a single mark call so repeating cards increment seenCount once.
    updates: list[tuple[str, str, list[str], str, str]] = []
    seen_pairs: set[tuple[str, str]] = set()
    for sec in sections:
        if not _is_specific_section(sec):
            continue
        classes = section_classes(sec)
        texts = _section_texts(body, sec)
        matched_files = _match_files_for_section(classes, texts, file_texts)
        if not matched_files:
            continue
        sig = section_signature(sec)
        tag = str(sec.get("tag") or "").strip().lower()
        kind = str(sec.get("kind") or "section").strip().lower()
        for rel in matched_files:
            pair = (sig, rel)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            updates.append((sig, tag, classes, kind, rel))

    if not updates:
        return 0

    ts = time.time() if now is None else float(now)
    path = components_path(store, ws_path)
    with _LOCK:
        existing = _load_entries(path)
        by_key: dict[tuple[str, str], dict[str, Any]] = {
            (str(e["signature"]), str(e["file"])): e for e in existing
        }
        updated_keys: set[tuple[str, str]] = set()
        fresh_head: list[dict[str, Any]] = []
        # Maintain newest-first ordering so the newest 200 entries strictly win on cap even with equal timestamps.
        for sig, tag, classes, kind, rel in reversed(updates):
            key = (sig, rel)
            updated_keys.add(key)
            prev = by_key.get(key)
            seen_count = (int(prev.get("seenCount") or 0) + 1) if prev else 1
            fresh_head.append({
                "signature": sig,
                "tag": tag,
                "classes": classes,
                "kind": kind,
                "file": rel,
                "seenCount": seen_count,
                "updatedAt": ts,
            })
        remaining = [e for e in existing if (str(e["signature"]), str(e["file"])) not in updated_keys]
        merged = (fresh_head + remaining)[:MAX_ENTRIES]
        _save_entries(path, merged)
    return len(updates)


def class_overlap(classes_a: set[str], classes_b: set[str]) -> float:
    """Symmetric class overlap `|A ∩ B| / max(|A|, |B|)` (0.0 if either set is empty)."""
    if not classes_a or not classes_b:
        return 0.0
    return len(classes_a & classes_b) / max(len(classes_a), len(classes_b))


def lookup_known_components(
    store,
    workspace: str | os.PathLike[str] | None,
    sections: list[dict[str, Any]],
    *,
    limit: int = MAX_KNOWN_COMPONENTS,
) -> list[dict[str, Any]]:
    """Find up to `limit` known project files matching sections of a frame by signature or >= 60% class overlap."""
    if not workspace or not sections or limit <= 0:
        return []
    try:
        path = components_path(store, workspace)
    except (DesignMockError, OSError, ValueError):
        return []
    with _LOCK:
        entries = _load_entries(path)
    if not entries:
        return []

    results: list[dict[str, Any]] = []
    for sec in sections:
        if len(results) >= limit:
            break
        sec_id = sec.get("id")
        if not isinstance(sec_id, str) or not sec_id or not _is_specific_section(sec):
            continue
        sig = section_signature(sec)
        sec_cls = set(section_classes(sec))

        best_rank: tuple[int, float, int, int, int] | None = None
        best_entry: dict[str, Any] | None = None
        for idx, entry in enumerate(entries):
            exact = entry.get("signature") == sig
            overlap = 1.0 if exact else class_overlap(sec_cls, set(entry.get("classes") or []))
            if not exact and overlap < CLASS_OVERLAP_MIN:
                continue
            file_path = str(entry.get("file") or "")
            is_code = 1 if Path(file_path).suffix.lower() not in _STYLE_EXTS else 0
            seen_count = int(entry.get("seenCount") or 1)
            rank = (1 if exact else 0, overlap, is_code, seen_count, -idx)
            if best_rank is None or rank > best_rank:
                best_rank = rank
                best_entry = entry

        if best_entry is not None:
            results.append({
                "sectionId": sec_id,
                "file": str(best_entry["file"]),
                "seenCount": int(best_entry.get("seenCount") or 1),
            })
    return results
