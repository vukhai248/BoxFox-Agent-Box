"""Sanitization, id stamping, outlining, and atomic op application via `lxml.html`."""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
import html as html_lib
import re
from typing import Any

from lxml import html as lxml_html

ID_ATTR = "data-bf-id"
MAX_OPS_PER_BATCH = 20
MAX_OP_HTML_BYTES = 200 * 1024
MAX_FRAME_BYTES = 2 * 1024 * 1024
MIN_FRAME_WIDTH = 320
MAX_FRAME_WIDTH = 2560
MIN_FRAME_HEIGHT = 200
MAX_FRAME_HEIGHT = 4000
MAX_PRESET_LEN = 24
MAX_SLIDES_PER_DECK = 60
MAX_DECKS_PER_TASK = 8
MAX_NOTES_LEN = 2000
DEFAULT_SLIDE_WIDTH = 1280
DEFAULT_SLIDE_HEIGHT = 720
DEFAULT_SLIDE_PRESET = "Slide"
POSITIONS = ("before", "after", "append", "prepend")
ALLOWED_FRAME_ID = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
ALLOWED_DECK_ID = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
ATTR_NAME_RE = re.compile(r"^[A-Za-z_:][A-Za-z0-9_.:-]*$")

DROP_ALWAYS = frozenset({
    "iframe", "frame", "frameset", "object", "embed", "applet",
    "base", "link", "noscript", "template", "portal",
})
URL_ATTRS = frozenset({"href", "src", "xlink:href", "poster", "data", "background", "ping", "srcset"})
RESOURCE_ATTRS = frozenset({"src", "xlink:href", "poster", "data", "background", "ping"})
REMOVED_ATTRS = frozenset({"action", "formaction", "srcdoc", "target", "nonce", "autofocus"})
BAD_URL_RE = re.compile(r"^\s*(javascript|vbscript|data\s*:\s*text/html)\s*:?", re.I)
EXTERNAL_URL_RE = re.compile(r"^\s*(https?:)?//", re.I)


class DesignMockError(ValueError):
    def __init__(self, code: str, message: str, status: int = 400, *, extra: dict[str, Any] | None = None):
        self.code = code
        self.message = message
        self.status = status
        self.extra = dict(extra) if extra else None
        super().__init__(f"{code}: {message}")


def clean_css(css: str) -> str:
    """Strip `@import`, legacy bindings, and external `url(...)` references from CSS."""
    css = re.sub(r"@import[^;]*;?", "", css, flags=re.I)
    css = re.sub(r"expression\s*\(", "(", css, flags=re.I)
    css = re.sub(r"-moz-binding\s*:[^;}]*", "", css, flags=re.I)
    css = re.sub(r"behavior\s*:[^;}]*", "", css, flags=re.I)
    css = re.sub(r'url\(\s*"\s*(?:(?:https?:)?//|javascript:)[^"]*"\s*\)', "none", css, flags=re.I)
    css = re.sub(r"url\(\s*'\s*(?:(?:https?:)?//|javascript:)[^']*'\s*\)", "none", css, flags=re.I)
    css = re.sub(r"url\(\s*(?:(?:https?:)?//|javascript:)[^)\s]*\s*\)", "none", css, flags=re.I)
    return css


def clean_srcset(value: str) -> str | None:
    """Drop `http(s):` / `//` / `javascript:` candidates from a `srcset` while keeping `data:` URLs."""
    kept: list[str] = []
    i = 0
    length = len(value)
    while i < length:
        while i < length and (value[i].isspace() or value[i] == ","):
            i += 1
        if i >= length:
            break
        rest = value[i:]
        data_match = re.match(r"^(data:[^,\s]*,[^\s,]*)", rest, re.I)
        if data_match:
            url = data_match.group(1)
        else:
            token_match = re.match(r"^[^\s,]+", rest)
            url = token_match.group(0) if token_match else ""
        if not url:
            break
        i += len(url)
        while i < length and value[i].isspace():
            i += 1
        desc = ""
        if i < length and value[i] != ",":
            desc_start = i
            while i < length and value[i] != ",":
                i += 1
            desc = value[desc_start:i].strip()
        if not BAD_URL_RE.match(url) and not EXTERNAL_URL_RE.match(url):
            kept.append(f"{url} {desc}" if desc else url)
    return ", ".join(kept) if kept else None


def _is_element(node: Any) -> bool:
    return isinstance(getattr(node, "tag", None), str)


def _should_drop(el: Any) -> bool:
    tag = el.tag.lower()
    if tag in DROP_ALWAYS:
        return True
    if tag == "script":
        return any(k.lower() in ("src", "href", "xlink:href") for k in el.attrib)
    if tag == "meta":
        if any(k.lower() == "http-equiv" for k in el.attrib):
            return True
        if str(el.attrib.get("name", "")).strip().lower() == "bf-token":
            return True
    return False


def _drop_node(el: Any) -> None:
    """Remove `el` without losing its trailing text (`tail`), matching DOM `el.remove()`."""
    el.drop_tree()


def _clean_attrs(el: Any) -> int:
    removed = 0
    for key in list(el.attrib):
        low = key.lower()
        val = el.attrib[key]
        if low in REMOVED_ATTRS:
            del el.attrib[key]
            removed += 1
        elif low == "srcset":
            cleaned = clean_srcset(val)
            if cleaned is None:
                del el.attrib[key]
                removed += 1
            elif cleaned != val:
                el.attrib[key] = cleaned
                removed += 1
        elif (low in URL_ATTRS and BAD_URL_RE.match(val)) or (low in RESOURCE_ATTRS and EXTERNAL_URL_RE.match(val)):
            del el.attrib[key]
            removed += 1
        elif low == "style":
            cleaned = clean_css(val)
            if cleaned != val:
                el.attrib[key] = cleaned
    return removed


def _sanitize_tree(nodes: list[Any], next_id: int, *, stamp_ids: bool, strip_existing_ids: bool) -> tuple[int, int]:
    removed = 0
    counter = [next_id]

    def walk(el: Any) -> None:
        nonlocal removed
        if not _is_element(el):
            _drop_node(el)
            return
        if _should_drop(el):
            _drop_node(el)
            removed += 1
            return
        removed += _clean_attrs(el)
        if el.tag.lower() == "style":
            el.text = clean_css(el.text or "")
        if stamp_ids:
            if strip_existing_ids or ID_ATTR not in el.attrib:
                el.attrib[ID_ATTR] = f"n{counter[0]}"
                counter[0] += 1
        for ch in list(el):
            walk(ch)

    for top in list(nodes):
        walk(top)
    return counter[0], removed


def _inner_html(container: Any) -> str:
    parts = [container.text or ""]
    for child in container:
        parts.append(lxml_html.tostring(child, encoding="unicode", method="html"))
    return "".join(parts)


def _kept_attrs(el: Any) -> str:
    if el is None:
        return ""
    out = []
    for name in ("class", "style", "lang", "dir"):
        if name in el.attrib:
            escaped = (
                el.attrib[name]
                .replace("&", "&amp;")
                .replace('"', "&quot;")
                .replace("<", "&lt;")
            )
            out.append(f' {name}="{escaped}"')
    return "".join(out)


def sanitize_head(head_html: str) -> tuple[str, int]:
    """Keep only `<style>` and inline `<script>` elements from `<head>`."""
    if not head_html or not head_html.strip():
        return "", 0
    doc = lxml_html.fromstring(f"<!doctype html><html><head>{head_html}</head><body></body></html>")
    head = doc.find("head")
    if head is None:
        return "", 0
    _, removed = _sanitize_tree(list(head), 1, stamp_ids=False, strip_existing_ids=False)
    kept: list[str] = []
    for child in head:
        if _is_element(child) and child.tag.lower() in ("style", "script"):
            kept.append(lxml_html.tostring(child, encoding="unicode", method="html", with_tail=False))
        elif _is_element(child):
            removed += 1
    return "\n".join(kept), removed


def parse_body_html(body_html: str):
    """Parse stored body inner HTML into a `<body>` element."""
    wrapped = f"<!doctype html><html><head></head><body>{body_html}</body></html>"
    doc = lxml_html.fromstring(wrapped)
    body = doc.find("body")
    if body is None:
        body = lxml_html.Element("body")
    return body


def sanitize_fragment(
    fragment_html: str,
    next_id: int = 1,
    *,
    strip_existing_ids: bool = True,
) -> tuple[list[Any], str, int, int]:
    """Parse, sanitize, and stamp `data-bf-id` on an HTML fragment.

    Returns `(nodes, serialized_fragment, next_id, removed_count)`.
    Note any leading text before the first element is dropped unless inside an element;
    text inside elements and between sibling elements stays intact.
    """
    body = parse_body_html(fragment_html)
    nodes = list(body)
    new_next, removed = _sanitize_tree(nodes, next_id, stamp_ids=True, strip_existing_ids=strip_existing_ids)
    # Survive only elements that remained attached to `body`.
    surviving = [c for c in body if _is_element(c)]
    serialized = _inner_html(body)
    # Detach cleanly so callers can insert them into target document.
    for child in list(body):
        tail = child.tail
        body.remove(child)
        child.tail = tail
    return surviving, serialized, new_next, removed


def sanitize_full_document(html_str: str, next_id: int = 1, *, strip_existing_ids: bool = True) -> dict[str, Any]:
    """Sanitize a standalone or partial document (used by `frame.regenerate`)."""
    raw = html_str.strip()
    if "<body" in raw.lower() or "<html" in raw.lower():
        doc = lxml_html.fromstring(raw)
        html_el = doc if doc.tag.lower() == "html" else doc.find("..")
        head_el = doc.find(".//head")
        body_el = doc.find(".//body")
    else:
        doc = lxml_html.fromstring(f"<!doctype html><html><head></head><body>{raw}</body></html>")
        html_el = doc
        head_el = doc.find("head")
        body_el = doc.find("body")
    if body_el is None:
        body_el = lxml_html.Element("body")
    removed = 0
    head_str = ""
    if head_el is not None:
        _, r_head = _sanitize_tree(list(head_el), 1, stamp_ids=False, strip_existing_ids=False)
        removed += r_head
        kept_head = []
        for ch in head_el:
            if _is_element(ch) and ch.tag.lower() in ("style", "script"):
                kept_head.append(lxml_html.tostring(ch, encoding="unicode", method="html", with_tail=False))
            elif _is_element(ch):
                removed += 1
        head_str = "\n".join(kept_head)
    new_next, r_body = _sanitize_tree(list(body_el), next_id, stamp_ids=True, strip_existing_ids=strip_existing_ids)
    removed += r_body
    return {
        "head": head_str,
        "body": _inner_html(body_el),
        "htmlAttrs": _kept_attrs(html_el if html_el is not None and _is_element(html_el) else None),
        "bodyAttrs": _kept_attrs(body_el),
        "nextId": new_next,
        "removed": removed,
    }


def compose_head(shared_head: str, frame_head: str) -> str:
    """Compose task-level `sharedHead` followed by a frame's own `head` without duplicating blanks."""
    shared = (shared_head or "").strip()
    own = (frame_head or "").strip()
    if shared and own:
        return f"{shared}\n{own}"
    return shared or own


def build_standalone_html(frame: dict[str, Any], *, shared_head: str = "") -> str:
    """Build standalone sanitized document stored in `vNNNN.html` and returned by read routes."""
    title = html_lib.escape(str(frame.get("title") or "Untitled"), quote=False)
    head = compose_head(shared_head, str(frame.get("head") or ""))
    body = frame.get("body") or ""
    html_attrs = frame.get("htmlAttrs") or ""
    body_attrs = frame.get("bodyAttrs") or ""
    return (
        f"<!doctype html>\n<html{html_attrs}>\n<head>\n<meta charset=\"utf-8\">\n"
        f"<title>{title}</title>\n{head}\n</head>\n<body{body_attrs}>\n{body}\n</body>\n</html>\n"
    )


def _short_text(el: Any, limit: int = 48) -> str:
    # Summarize visible label concisely without child dump noise when nested.
    direct = (el.text or "").strip()
    if direct:
        collapsed = " ".join(direct.split())
    else:
        txt = el.text_content() if hasattr(el, "text_content") else ""
        collapsed = " ".join(str(txt).split())
    if not collapsed:
        for attr in ("aria-label", "placeholder", "alt", "value"):
            if el.attrib.get(attr):
                collapsed = " ".join(el.attrib[attr].split())
                break
    return collapsed[:limit] + ("…" if len(collapsed) > limit else "")


def _describe_el(el: Any) -> str:
    bf_id = el.attrib.get(ID_ATTR, "")
    tag = el.tag.lower() if _is_element(el) else "node"
    classes = [c for c in (el.attrib.get("class") or "").split() if c][:2]
    cls = "".join(f".{c}" for c in classes)
    txt = _short_text(el)
    label = f"{bf_id} {tag}{cls}".strip()
    return f'{label} "{txt}"' if txt else label


def find_by_id(body: Any, bf_id: str):
    for el in body.iter():
        if _is_element(el) and el is not body and el.attrib.get(ID_ATTR) == bf_id:
            return el
    return None


def suggest_ids(body: Any, missing_id: str, limit: int = 5) -> list[str]:
    entries: list[tuple[int, str]] = []
    m_digits = re.search(r"(\d+)", str(missing_id or ""))
    m_num = int(m_digits.group(1)) if m_digits else None
    m_low = str(missing_id or "").lower()
    for idx, el in enumerate(body.iter()):
        if not _is_element(el) or el is body:
            continue
        bf_id = el.attrib.get(ID_ATTR)
        if not bf_id:
            continue
        score = 1000 + idx
        low = bf_id.lower()
        tag = el.tag.lower()
        txt = _short_text(el).lower()
        if m_low and (m_low in low or m_low in tag or m_low in txt):
            score = idx
        elif m_num is not None:
            d = re.search(r"(\d+)", bf_id)
            if d:
                score = 100 + abs(int(d.group(1)) - m_num)
        entries.append((score, _describe_el(el)))
    entries.sort(key=lambda pair: pair[0])
    return [desc for _, desc in entries[:limit]]


def outline_tree(
    frame: dict[str, Any],
    *,
    node_id: str | None = None,
    max_lines: int = 120,
    marks: dict[str, str] | None = None,
    loose: list[str] | None = None,
) -> str:
    """Return a compact indented outline with `data-bf-id`, tag, classes, and short text.

    `marks` maps a node id to a suffix for its line (open comments); `loose` lines are listed at the end
    under `Comments without element:`.
    """
    marks = marks or {}
    body = parse_body_html(frame.get("body") or "")
    root = body
    size_text = f'{frame["width"]}x{frame["height"]}px' if type(frame.get("height")) is int else f'{frame["width"]}px'
    header = f'{frame["id"]} "{frame["title"]}" ({size_text}, v{frame["version"]})'
    lines = [header]
    if node_id:
        found = find_by_id(body, node_id)
        if found is None:
            raise DesignMockError("UNKNOWN_ID", _missing_id_message(frame["id"], body, node_id))
        root = found
        lines.append(f"  {_describe_el(found)}{marks.get(node_id, '')}")

    truncated = 0

    def walk(parent: Any, depth: int) -> None:
        nonlocal truncated
        for ch in parent:
            if not _is_element(ch):
                continue
            if len(lines) >= max_lines:
                truncated += 1
                continue
            if ch.attrib.get(ID_ATTR):
                lines.append(f'{"  " * depth}{_describe_el(ch)}{marks.get(ch.attrib[ID_ATTR], "")}')
            walk(ch, depth + (1 if ch.attrib.get(ID_ATTR) else 0))

    walk(root, 2 if node_id else 1)
    if truncated > 0:
        lines.append(f"  ... ({truncated} more node(s) omitted; pass node id to inspect a subtree)")
    if loose:
        lines.append("Comments without element:")
        lines.extend(f"  {item}" for item in loose)
    return "\n".join(lines)


def _missing_id_message(frame_id: str, body: Any, missing_id: str) -> str:
    suggestions = suggest_ids(body, missing_id, limit=5)
    if not suggestions:
        return (
            f"Unknown element id '{missing_id}' in frame '{frame_id}': the frame is empty. "
            "Use anchor 'body' with position 'append' first."
        )
    return f"Unknown element id '{missing_id}' in frame '{frame_id}'. Existing ids: {'; '.join(suggestions)}"


def _check_html_size(label: str, text: str) -> None:
    if len(text.encode("utf-8")) > MAX_OP_HTML_BYTES:
        raise DesignMockError("OP_HTML_TOO_LARGE", f"{label} exceeds the 200 KB per-op HTML limit.")


def _check_anchor_and_insert(body: Any, frame_id: str, anchor: str, position: str, nodes: list[Any]) -> None:
    if position not in POSITIONS:
        raise DesignMockError("INVALID_OP", f"position must be one of {', '.join(POSITIONS)}.")
    if not anchor or not isinstance(anchor, str):
        raise DesignMockError("INVALID_OP", "anchor is required.")
    if anchor == "body":
        if position == "append":
            for n in nodes:
                n.tail = None
                body.append(n)
            return
        if position == "prepend":
            for idx, n in enumerate(nodes):
                n.tail = None
                body.insert(idx, n)
            return
        raise DesignMockError("INVALID_OP", "anchor 'body' only supports position 'append' or 'prepend'.")
    target = find_by_id(body, anchor)
    if target is None:
        raise DesignMockError("UNKNOWN_ID", _missing_id_message(frame_id, body, anchor))
    parent = target.getparent()
    if parent is None:
        raise DesignMockError("INVALID_OP", "Cannot position relative to detached element.")
    if position == "before":
        idx = list(parent).index(target)
        for offset, n in enumerate(nodes):
            n.tail = None
            parent.insert(idx + offset, n)
    elif position == "after":
        idx = list(parent).index(target) + 1
        for offset, n in enumerate(nodes):
            n.tail = None
            parent.insert(idx + offset, n)
    elif position == "prepend":
        for idx, n in enumerate(nodes):
            n.tail = None
            target.insert(idx, n)
    else:  # append
        for n in nodes:
            n.tail = None
            target.append(n)


def _detach_preserving_tail(el: Any) -> None:
    parent = el.getparent()
    if parent is None:
        return
    tail = el.tail
    if tail:
        prev = el.getprevious()
        if prev is not None:
            prev.tail = (prev.tail or "") + tail
        else:
            parent.text = (parent.text or "") + tail
    parent.remove(el)
    el.tail = None


def _require_unlocked(
    frame: dict[str, Any], caller_sid: str, now: float, ttl: float, ancestor_sids: frozenset[str],
) -> None:
    owner = frame.get("owner_agent")
    locked_at = float(frame.get("lock_updated_at") or 0)
    if owner and owner != caller_sid and owner not in ancestor_sids and (now - locked_at) < ttl:
        raise DesignMockError(
            "FRAME_LOCKED",
            f"Frame '{frame['id']}' is locked by agent '{owner}'; wait for its turn to finish or edit another frame.",
            409,
        )


def _ensure_frame(frames: dict[str, dict[str, Any]], frame_id: Any) -> dict[str, Any]:
    if not isinstance(frame_id, str) or not frame_id:
        raise DesignMockError("INVALID_OP", "frame id is required for this op.")
    frame = frames.get(frame_id)
    if frame is None:
        known = ", ".join(frames.keys()) or "(none)"
        raise DesignMockError("UNKNOWN_FRAME", f"Unknown frame '{frame_id}'. Known frames: {known}.", 404)
    return frame


def _validate_width(width: Any, op_name: str) -> int:
    if type(width) is not int or width < MIN_FRAME_WIDTH or width > MAX_FRAME_WIDTH:
        raise DesignMockError(
            "INVALID_OP",
            f"{op_name} width must be an integer between {MIN_FRAME_WIDTH} and {MAX_FRAME_WIDTH}.",
        )
    return width


def _validate_height(height: Any, op_name: str) -> int | None:
    if height is None:
        return None
    if type(height) is not int or height < MIN_FRAME_HEIGHT or height > MAX_FRAME_HEIGHT:
        raise DesignMockError(
            "INVALID_OP",
            f"{op_name} height must be an integer between {MIN_FRAME_HEIGHT} and {MAX_FRAME_HEIGHT}.",
        )
    return height


def _validate_preset(preset: Any, op_name: str) -> str | None:
    if preset is None:
        return None
    if not isinstance(preset, str):
        raise DesignMockError("INVALID_OP", f"{op_name} preset must be a string (at most {MAX_PRESET_LEN} chars).")
    clean = preset.strip()
    if not clean:
        return None
    if len(clean) > MAX_PRESET_LEN:
        raise DesignMockError("INVALID_OP", f"{op_name} preset must be at most {MAX_PRESET_LEN} characters.")
    return clean


def _frame_size_fields(frame: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if type(frame.get("height")) is int:
        out["height"] = frame["height"]
    if isinstance(frame.get("preset"), str) and frame["preset"]:
        out["preset"] = frame["preset"]
    return out


def _validate_deck(deck: Any, op_name: str) -> str | None:
    if deck is None:
        return None
    if not isinstance(deck, str) or not ALLOWED_DECK_ID.match(deck):
        raise DesignMockError("INVALID_OP", f"{op_name} deck must match [A-Za-z0-9_-]{{1,32}}.")
    return deck


def _validate_notes(notes: Any, op_name: str, *, required: bool = False) -> str:
    if notes is None:
        if required:
            raise DesignMockError("INVALID_OP", f"{op_name} requires a notes string (at most {MAX_NOTES_LEN} chars).")
        return ""
    if not isinstance(notes, str):
        raise DesignMockError("INVALID_OP", f"{op_name} notes must be a string (at most {MAX_NOTES_LEN} chars).")
    if len(notes) > MAX_NOTES_LEN:
        raise DesignMockError("INVALID_OP", f"{op_name} notes must be at most {MAX_NOTES_LEN} characters.")
    return notes


def _validate_index(index: Any, op_name: str) -> int | None:
    if index is None:
        return None
    if type(index) is not int or index < 0:
        raise DesignMockError("INVALID_OP", f"{op_name} index must be a non-negative integer.")
    return index


def _frame_slide_fields(frame: dict[str, Any]) -> dict[str, Any]:
    deck = frame.get("deck")
    if not isinstance(deck, str) or not deck:
        return {}
    return {
        "deck": deck,
        "order": int(frame.get("order") or 0),
        "notes": str(frame.get("notes") or ""),
    }


def deck_slide_ids(frames: dict[str, dict[str, Any]], deck: str) -> list[str]:
    """Return slide frame ids belonging to `deck`, ordered by their dense `order`."""
    items = [
        (int(f.get("order") or 0), idx, fid)
        for idx, (fid, f) in enumerate(frames.items())
        if isinstance(f.get("deck"), str) and f["deck"] == deck
    ]
    items.sort(key=lambda pair: (pair[0], pair[1]))
    return [fid for _, _, fid in items]


def reset_status_after_edit(frame: dict[str, Any], agent_info: dict[str, Any]) -> dict[str, Any] | None:
    """An edited approved/implemented frame goes back to `mock`; returns the `status` frame event (or None)."""
    if frame.get("status") not in ("approved", "implemented"):
        return None
    if frame.get("status") == "implemented" and frame.get("implementedFiles"):
        # Remember the build: the next handoff tells the agent which files to update and what changed.
        frame["builtFiles"] = list(frame["implementedFiles"])
        frame.setdefault("builtVersion", int(frame["version"]) - 1)
    frame["status"] = "mock"
    frame["implementedFiles"] = []
    frame.pop("fidelity", None)
    status_frame: dict[str, Any] = {
        "id": frame["id"],
        "title": frame["title"],
        "width": frame["width"],
        **_frame_size_fields(frame),
        **_frame_slide_fields(frame),
        "version": int(frame["version"]),
        "status": "mock",
        "files": [],
        "implementedFiles": [],
    }
    if frame.get("buildMode") in ("guide", "exact"):
        status_frame["buildMode"] = frame["buildMode"]
    if frame.get("buildScope") in ("screen", "part", "layout", "style", "component"):
        status_frame["buildScope"] = frame["buildScope"]
    if isinstance(frame.get("buildNode"), str) and frame["buildNode"]:
        status_frame["buildNode"] = frame["buildNode"]
    return {"kind": "frame", "action": "status", "frame": status_frame, "agent": agent_info}


@dataclass
class BatchResult:
    frames: dict[str, dict[str, Any]]
    seq: int
    shared_head: str = ""
    events: list[dict[str, Any]] = field(default_factory=list)
    created_ids: list[str] = field(default_factory=list)
    touched_frames: list[str] = field(default_factory=list)
    removed_count: int = 0


def apply_ops(
    meta: dict[str, Any],
    caller_sid: str,
    agent_info: dict[str, Any],
    default_frame: str | None,
    raw_ops: Any,
    *,
    now: float,
    lock_ttl: float = 600.0,
    ancestor_sids: frozenset[str] = frozenset(),
    take_lock: bool = True,
) -> BatchResult:
    """Validate and apply an atomic batch of design mock ops onto a copy of `meta`."""
    if not isinstance(raw_ops, list) or not raw_ops:
        raise DesignMockError("INVALID_OP", "ops must be a non-empty list.")
    if len(raw_ops) > MAX_OPS_PER_BATCH:
        raise DesignMockError("TOO_MANY_OPS", f"At most {MAX_OPS_PER_BATCH} ops allowed per mock_edit call.")

    frames: dict[str, dict[str, Any]] = copy.deepcopy(meta.get("frames") or {})
    seq = int(meta.get("seq") or 0)
    shared_head = meta.get("sharedHead") if isinstance(meta.get("sharedHead"), str) else ""
    trees: dict[str, Any] = {}
    batch_events: list[dict[str, Any]] = []
    created_ids: list[str] = []
    touched: list[str] = []
    status_reset_frames: set[str] = set()
    pending_dom_ops: list[tuple[str, dict[str, Any]]] = []
    removed_total = 0

    def body_of(fid: str):
        if fid not in trees:
            trees[fid] = parse_body_html(frames[fid].get("body") or "")
        return trees[fid]

    def flush_dom_ops() -> None:
        # Flush buffered DOM ops grouped cleanly by target frame so versions increment strictly per batch commit.
        nonlocal pending_dom_ops
        if not pending_dom_ops:
            return
        by_frame: dict[str, list[dict[str, Any]]] = {}
        order: list[str] = []
        for fid, op in pending_dom_ops:
            if fid not in by_frame:
                by_frame[fid] = []
                order.append(fid)
            by_frame[fid].append(op)
        for fid in order:
            frame = frames[fid]
            frame["body"] = _inner_html(body_of(fid))
            encoded = build_standalone_html(frame, shared_head=shared_head).encode("utf-8")
            if len(encoded) > MAX_FRAME_BYTES:
                raise DesignMockError("FRAME_TOO_LARGE", f"Frame '{fid}' exceeds the 2 MB size limit.")
            frame["version"] = int(frame["version"]) + 1
            status_reset_frames.add(fid)
            batch_events.append({
                "kind": "ops",
                "frame": fid,
                "version": frame["version"],
                "agent": agent_info,
                "ops": by_frame[fid],
            })
        pending_dom_ops = []

    current_default_frame = default_frame

    for index, raw in enumerate(raw_ops):
        if not isinstance(raw, dict):
            raise DesignMockError("INVALID_OP", f"Op {index + 1} must be an object.")
        op_name = raw.get("op")
        if not isinstance(op_name, str) or not op_name:
            raise DesignMockError("INVALID_OP", f"Op {index + 1} requires an 'op' string.")

        if op_name == "style.set":
            flush_dom_ops()
            head_raw = raw.get("head")
            if not isinstance(head_raw, str):
                raise DesignMockError("INVALID_OP", "style.set requires a head string (empty string clears it).")
            _check_html_size("head", head_raw)
            head_clean, r_head = sanitize_head(head_raw)
            removed_total += r_head
            for fid, frame in frames.items():
                _require_unlocked(frame, caller_sid, now, lock_ttl, ancestor_sids)
                if len(build_standalone_html(frame, shared_head=head_clean).encode("utf-8")) > MAX_FRAME_BYTES:
                    raise DesignMockError("FRAME_TOO_LARGE", f"Frame '{fid}' exceeds the 2 MB size limit.")
            if head_clean != shared_head:
                shared_head = head_clean
                for fid, frame in frames.items():
                    frame["version"] = int(frame["version"]) + 1
                    if fid not in touched:
                        touched.append(fid)
                    status_reset_frames.add(fid)
                    batch_events.append({
                        "kind": "frame",
                        "action": "head",
                        "frame": {
                            "id": fid,
                            "version": frame["version"],
                            "head": compose_head(shared_head, frame.get("head") or ""),
                        },
                        "agent": agent_info,
                    })
            continue

        if op_name == "frame.create":
            flush_dom_ops()
            title = raw.get("title")
            deck = _validate_deck(raw.get("deck"), "frame.create")
            raw_notes = raw.get("notes")
            raw_index = raw.get("index")
            if deck is None:
                if raw_notes is not None:
                    raise DesignMockError("INVALID_OP", "frame.create notes requires deck.")
                if raw_index is not None:
                    raise DesignMockError("INVALID_OP", "frame.create index requires deck.")
                width = _validate_width(raw.get("width"), "frame.create")
                height = _validate_height(raw.get("height"), "frame.create")
                preset = _validate_preset(raw.get("preset"), "frame.create")
                notes = ""
                insert_index = None
                deck_ids: list[str] = []
            else:
                notes = _validate_notes(raw_notes, "frame.create", required=False)
                insert_index = _validate_index(raw_index, "frame.create")
                existing_decks = {f["deck"] for f in frames.values() if isinstance(f.get("deck"), str) and f["deck"]}
                deck_ids = deck_slide_ids(frames, deck)
                if deck not in existing_decks and len(existing_decks) >= MAX_DECKS_PER_TASK:
                    raise DesignMockError("INVALID_OP", f"At most {MAX_DECKS_PER_TASK} decks allowed per task.")
                if len(deck_ids) >= MAX_SLIDES_PER_DECK:
                    raise DesignMockError("INVALID_OP", f"Deck '{deck}' already has the maximum of {MAX_SLIDES_PER_DECK} slides.")
                raw_width = raw.get("width")
                raw_height = raw.get("height")
                preset = _validate_preset(raw.get("preset"), "frame.create")
                if raw_width is None and raw_height is None:
                    width = DEFAULT_SLIDE_WIDTH
                    height = DEFAULT_SLIDE_HEIGHT
                    if preset is None:
                        preset = DEFAULT_SLIDE_PRESET
                else:
                    width = _validate_width(raw_width, "frame.create")
                    if raw_height is None:
                        raise DesignMockError("INVALID_OP", "frame.create for a slide requires height when width is given.")
                    height = _validate_height(raw_height, "frame.create")
            head_raw = raw.get("head") or ""
            if not isinstance(title, str) or not title.strip():
                raise DesignMockError("INVALID_OP", "frame.create requires a non-empty title.")
            if not isinstance(head_raw, str):
                raise DesignMockError("INVALID_OP", "frame.create head must be a string.")
            _check_html_size("head", head_raw)
            requested_id = raw.get("frame")
            if requested_id is not None:
                if not isinstance(requested_id, str) or not ALLOWED_FRAME_ID.match(requested_id):
                    raise DesignMockError("INVALID_OP", "frame id must match [A-Za-z0-9_-]{1,32}.")
                if requested_id in frames:
                    raise DesignMockError("FRAME_EXISTS", f"Frame '{requested_id}' already exists.", 409)
                fid = requested_id
                seq_match = re.fullmatch(r"f(\d+)", fid)
                if seq_match:
                    seq = max(seq, int(seq_match.group(1)))
            else:
                seq += 1
                while f"f{seq}" in frames:
                    seq += 1
                fid = f"f{seq}"
            head_clean, r_head = sanitize_head(head_raw)
            removed_total += r_head
            slide_pos = 0
            new_deck_ids: list[str] = []
            if deck is not None:
                slide_pos = len(deck_ids) if insert_index is None else min(insert_index, len(deck_ids))
                new_deck_ids = list(deck_ids)
                new_deck_ids.insert(slide_pos, fid)
            frame_obj: dict[str, Any] = {
                "id": fid,
                "title": title.strip()[:120],
                "width": width,
                **({"height": height} if height is not None else {}),
                **({"preset": preset} if preset is not None else {}),
                **({"deck": deck, "order": slide_pos, "notes": notes} if deck is not None else {}),
                "version": 1,
                "head": head_clean,
                "htmlAttrs": "",
                "bodyAttrs": "",
                "body": "",
                "nextId": 1,
                "owner_agent": caller_sid,
                "lock_updated_at": now,
                "status": "mock",
                "implementedFiles": [],
            }
            if len(build_standalone_html(frame_obj, shared_head=shared_head).encode("utf-8")) > MAX_FRAME_BYTES:
                raise DesignMockError("FRAME_TOO_LARGE", f"Frame '{fid}' exceeds the 2 MB size limit.")
            frames[fid] = frame_obj
            if deck is not None:
                for pos_i, sfid in enumerate(new_deck_ids):
                    frames[sfid]["order"] = pos_i
            trees[fid] = parse_body_html("")
            current_default_frame = fid
            created_ids.append(fid)
            if fid not in touched:
                touched.append(fid)
            batch_events.append({
                "kind": "frame",
                "action": "create",
                "frame": {
                    "id": fid,
                    "title": frame_obj["title"],
                    "width": width,
                    **_frame_size_fields(frame_obj),
                    **_frame_slide_fields(frame_obj),
                    "version": 1,
                    "head": compose_head(shared_head, head_clean),
                    "body": "",
                    "htmlAttrs": "",
                    "bodyAttrs": "",
                },
                "agent": agent_info,
            })
            if deck is not None and slide_pos < len(deck_ids):
                batch_events.append({
                    "kind": "deck",
                    "action": "order",
                    "deck": deck,
                    "frames": new_deck_ids,
                    "agent": agent_info,
                })
            continue

        if op_name == "frame.resize":
            flush_dom_ops()
            fid = raw.get("frame") or current_default_frame
            frame = _ensure_frame(frames, fid)
            _require_unlocked(frame, caller_sid, now, lock_ttl, ancestor_sids)
            width = _validate_width(raw.get("width"), "frame.resize")
            height = _validate_height(raw.get("height"), "frame.resize")
            if isinstance(frame.get("deck"), str) and frame["deck"] and height is None:
                raise DesignMockError("INVALID_OP", "frame.resize on a slide requires height (slides are always artboards).")
            preset = _validate_preset(raw.get("preset"), "frame.resize")
            frame["width"] = width
            if height is not None:
                frame["height"] = height
            else:
                frame.pop("height", None)
            if preset is not None:
                frame["preset"] = preset
            else:
                frame.pop("preset", None)
            frame["version"] = int(frame["version"]) + 1
            if take_lock:
                frame["owner_agent"] = caller_sid
                frame["lock_updated_at"] = now
            if frame["id"] not in touched:
                touched.append(frame["id"])
            status_reset_frames.add(frame["id"])
            batch_events.append({
                "kind": "frame",
                "action": "resize",
                "frame": {
                    "id": frame["id"],
                    "version": frame["version"],
                    "width": width,
                    **_frame_size_fields(frame),
                    **_frame_slide_fields(frame),
                },
                "agent": agent_info,
            })
            continue

        if op_name == "frame.rename":
            flush_dom_ops()
            fid = raw.get("frame") or current_default_frame
            frame = _ensure_frame(frames, fid)
            _require_unlocked(frame, caller_sid, now, lock_ttl, ancestor_sids)
            title = raw.get("title")
            if not isinstance(title, str) or not title.strip():
                raise DesignMockError("INVALID_OP", "frame.rename requires a non-empty title.")
            frame["title"] = title.strip()[:120]
            frame["version"] = int(frame["version"]) + 1
            frame["owner_agent"] = caller_sid
            frame["lock_updated_at"] = now
            if frame["id"] not in touched:
                touched.append(frame["id"])
            status_reset_frames.add(frame["id"])
            batch_events.append({
                "kind": "frame",
                "action": "rename",
                "frame": {
                    "id": frame["id"],
                    "title": frame["title"],
                    "width": frame["width"],
                    **_frame_size_fields(frame),
                    **_frame_slide_fields(frame),
                    "version": frame["version"],
                },
                "agent": agent_info,
            })
            continue

        if op_name == "frame.remove":
            flush_dom_ops()
            fid = raw.get("frame") or current_default_frame
            frame = _ensure_frame(frames, fid)
            _require_unlocked(frame, caller_sid, now, lock_ttl, ancestor_sids)
            removed_deck = frame.get("deck") if isinstance(frame.get("deck"), str) and frame["deck"] else None
            frames.pop(frame["id"], None)
            trees.pop(frame["id"], None)
            if frame["id"] not in touched:
                touched.append(frame["id"])
            batch_events.append({
                "kind": "frame",
                "action": "remove",
                "frame": {
                    "id": frame["id"],
                    "title": frame["title"],
                    "width": frame["width"],
                    **_frame_size_fields(frame),
                    **_frame_slide_fields(frame),
                    "version": int(frame["version"]) + 1,
                },
                "agent": agent_info,
            })
            if removed_deck:
                remaining = deck_slide_ids(frames, removed_deck)
                for pos_i, sfid in enumerate(remaining):
                    frames[sfid]["order"] = pos_i
                batch_events.append({
                    "kind": "deck",
                    "action": "order",
                    "deck": removed_deck,
                    "frames": remaining,
                    "agent": agent_info,
                })
            continue

        if op_name == "frame.notes":
            flush_dom_ops()
            fid = raw.get("frame") or current_default_frame
            frame = _ensure_frame(frames, fid)
            if not (isinstance(frame.get("deck"), str) and frame["deck"]):
                raise DesignMockError("INVALID_OP", f"Frame '{frame['id']}' is not a slide; frame.notes requires a slide frame.")
            _require_unlocked(frame, caller_sid, now, lock_ttl, ancestor_sids)
            notes = _validate_notes(raw.get("notes"), "frame.notes", required=True)
            frame["notes"] = notes
            frame["version"] = int(frame["version"]) + 1
            if take_lock:
                frame["owner_agent"] = caller_sid
                frame["lock_updated_at"] = now
            if frame["id"] not in touched:
                touched.append(frame["id"])
            batch_events.append({
                "kind": "frame",
                "action": "notes",
                "frame": {
                    "id": frame["id"],
                    "version": frame["version"],
                    "notes": notes,
                },
                "agent": agent_info,
            })
            continue

        if op_name == "deck.order":
            flush_dom_ops()
            deck = _validate_deck(raw.get("deck"), "deck.order")
            if deck is None:
                raise DesignMockError("INVALID_OP", "deck.order requires a deck id.")
            current_ids = deck_slide_ids(frames, deck)
            if not current_ids:
                raise DesignMockError("INVALID_OP", f"Unknown deck '{deck}'. Current order: [].")
            raw_ids = raw.get("frames")
            if (
                not isinstance(raw_ids, list)
                or not all(isinstance(x, str) for x in raw_ids)
                or len(raw_ids) != len(current_ids)
                or len(set(raw_ids)) != len(current_ids)
                or set(raw_ids) != set(current_ids)
            ):
                raise DesignMockError(
                    "INVALID_OP",
                    f"deck.order frames must be exactly the slides of deck '{deck}'. Current order: [{', '.join(current_ids)}].",
                )
            for sfid in current_ids:
                _require_unlocked(frames[sfid], caller_sid, now, lock_ttl, ancestor_sids)
            new_ids = list(raw_ids)
            for pos_i, sfid in enumerate(new_ids):
                frames[sfid]["order"] = pos_i
            batch_events.append({
                "kind": "deck",
                "action": "order",
                "deck": deck,
                "frames": new_ids,
                "agent": agent_info,
            })
            continue

        if op_name == "frame.regenerate":
            fid = raw.get("frame") or current_default_frame
            frame = _ensure_frame(frames, fid)
            _require_unlocked(frame, caller_sid, now, lock_ttl, ancestor_sids)
            html_str = raw.get("html")
            if not isinstance(html_str, str):
                raise DesignMockError("INVALID_OP", "frame.regenerate requires an html string.")
            _check_html_size("html", html_str)
            regen = sanitize_full_document(html_str, int(frame.get("nextId") or 1), strip_existing_ids=True)
            removed_total += regen["removed"]
            # Also track head/attrs update alongside body so full doc updates serialize identically.
            if regen["head"] or "<head" in html_str.lower():
                frame["head"] = regen["head"]
            if regen["htmlAttrs"]:
                frame["htmlAttrs"] = regen["htmlAttrs"]
            if regen["bodyAttrs"]:
                frame["bodyAttrs"] = regen["bodyAttrs"]
            frame["nextId"] = regen["nextId"]
            trees[frame["id"]] = parse_body_html(regen["body"])
            frame["owner_agent"] = caller_sid
            frame["lock_updated_at"] = now
            if frame["id"] not in touched:
                touched.append(frame["id"])
            norm: dict[str, Any] = {
                "op": "frame.regenerate",
                "frame": frame["id"],
                "html": regen["body"],
            }
            composed_head = compose_head(shared_head, frame.get("head") or "")
            if composed_head:
                norm["head"] = composed_head
            pending_dom_ops.append((frame["id"], norm))
            continue

        if op_name == "node.insert":
            fid = raw.get("frame") or current_default_frame
            frame = _ensure_frame(frames, fid)
            _require_unlocked(frame, caller_sid, now, lock_ttl, ancestor_sids)
            html_str = raw.get("html")
            anchor = raw.get("anchor")
            position = raw.get("position")
            if not isinstance(html_str, str):
                raise DesignMockError("INVALID_OP", "node.insert requires an html string.")
            _check_html_size("html", html_str)
            nodes, serialized, next_id, rem = sanitize_fragment(html_str, int(frame.get("nextId") or 1), strip_existing_ids=True)
            if not nodes:
                raise DesignMockError("INVALID_OP", "node.insert html must contain at least one surviving element.")
            _check_anchor_and_insert(body_of(frame["id"]), frame["id"], anchor, position, nodes)
            frame["nextId"] = next_id
            frame["owner_agent"] = caller_sid
            frame["lock_updated_at"] = now
            removed_total += rem
            for node in nodes:
                for sub in node.iter():
                    if _is_element(sub) and ID_ATTR in sub.attrib:
                        created_ids.append(sub.attrib[ID_ATTR])
            if frame["id"] not in touched:
                touched.append(frame["id"])
            pending_dom_ops.append((frame["id"], {
                "op": "node.insert",
                "frame": frame["id"],
                "anchor": anchor,
                "position": position,
                "html": serialized,
            }))
            continue

        if op_name == "node.replace":
            fid = raw.get("frame") or current_default_frame
            frame = _ensure_frame(frames, fid)
            _require_unlocked(frame, caller_sid, now, lock_ttl, ancestor_sids)
            node_id = raw.get("node")
            html_str = raw.get("html")
            if not isinstance(node_id, str) or not node_id:
                raise DesignMockError("INVALID_OP", "node.replace requires a node id.")
            if not isinstance(html_str, str):
                raise DesignMockError("INVALID_OP", "node.replace requires an html string.")
            _check_html_size("html", html_str)
            body = body_of(frame["id"])
            target = find_by_id(body, node_id)
            if target is None:
                raise DesignMockError("UNKNOWN_ID", _missing_id_message(frame["id"], body, node_id))
            nodes, serialized, next_id, rem = sanitize_fragment(html_str, int(frame.get("nextId") or 1), strip_existing_ids=True)
            if not nodes:
                raise DesignMockError("INVALID_OP", "node.replace html must contain at least one surviving element.")
            parent = target.getparent()
            idx = list(parent).index(target)
            for offset, n in enumerate(nodes):
                n.tail = None
                parent.insert(idx + offset, n)
            _detach_preserving_tail(target)
            frame["nextId"] = next_id
            frame["owner_agent"] = caller_sid
            frame["lock_updated_at"] = now
            removed_total += rem
            for node in nodes:
                for sub in node.iter():
                    if _is_element(sub) and ID_ATTR in sub.attrib:
                        created_ids.append(sub.attrib[ID_ATTR])
            if frame["id"] not in touched:
                touched.append(frame["id"])
            pending_dom_ops.append((frame["id"], {
                "op": "node.replace",
                "frame": frame["id"],
                "node": node_id,
                "html": serialized,
            }))
            continue

        if op_name == "node.remove":
            fid = raw.get("frame") or current_default_frame
            frame = _ensure_frame(frames, fid)
            _require_unlocked(frame, caller_sid, now, lock_ttl, ancestor_sids)
            node_id = raw.get("node")
            if not isinstance(node_id, str) or not node_id:
                raise DesignMockError("INVALID_OP", "node.remove requires a node id.")
            body = body_of(frame["id"])
            target = find_by_id(body, node_id)
            if target is None:
                raise DesignMockError("UNKNOWN_ID", _missing_id_message(frame["id"], body, node_id))
            _detach_preserving_tail(target)
            if take_lock:
                frame["owner_agent"] = caller_sid
                frame["lock_updated_at"] = now
            if frame["id"] not in touched:
                touched.append(frame["id"])
            pending_dom_ops.append((frame["id"], {
                "op": "node.remove",
                "frame": frame["id"],
                "node": node_id,
            }))
            continue

        if op_name == "node.text":
            fid = raw.get("frame") or current_default_frame
            frame = _ensure_frame(frames, fid)
            _require_unlocked(frame, caller_sid, now, lock_ttl, ancestor_sids)
            node_id = raw.get("node")
            text = raw.get("text")
            if not isinstance(node_id, str) or not node_id:
                raise DesignMockError("INVALID_OP", "node.text requires a node id.")
            if not isinstance(text, str):
                raise DesignMockError("INVALID_OP", "node.text requires a text string.")
            body = body_of(frame["id"])
            target = find_by_id(body, node_id)
            if target is None:
                raise DesignMockError("UNKNOWN_ID", _missing_id_message(frame["id"], body, node_id))
            for ch in list(target):
                target.remove(ch)
            target.text = text
            if take_lock:
                frame["owner_agent"] = caller_sid
                frame["lock_updated_at"] = now
            if frame["id"] not in touched:
                touched.append(frame["id"])
            pending_dom_ops.append((frame["id"], {
                "op": "node.text",
                "frame": frame["id"],
                "node": node_id,
                "text": text,
            }))
            continue

        if op_name == "node.attrs":
            fid = raw.get("frame") or current_default_frame
            frame = _ensure_frame(frames, fid)
            _require_unlocked(frame, caller_sid, now, lock_ttl, ancestor_sids)
            node_id = raw.get("node")
            if not isinstance(node_id, str) or not node_id:
                raise DesignMockError("INVALID_OP", "node.attrs requires a node id.")
            body = body_of(frame["id"])
            target = find_by_id(body, node_id)
            if target is None:
                raise DesignMockError("UNKNOWN_ID", _missing_id_message(frame["id"], body, node_id))
            norm_op: dict[str, Any] = {"op": "node.attrs", "frame": frame["id"], "node": node_id}
            if "class" in raw:
                cls_val = raw["class"]
                if cls_val is None:
                    target.attrib.pop("class", None)
                    norm_op["class"] = None
                elif isinstance(cls_val, str):
                    target.attrib["class"] = cls_val
                    norm_op["class"] = cls_val
                else:
                    raise DesignMockError("INVALID_OP", "node.attrs class must be a string or null.")
            if "style" in raw:
                st_val = raw["style"]
                if st_val is None:
                    target.attrib.pop("style", None)
                    norm_op["style"] = None
                elif isinstance(st_val, str):
                    cleaned = clean_css(st_val)
                    target.attrib["style"] = cleaned
                    norm_op["style"] = cleaned
                else:
                    raise DesignMockError("INVALID_OP", "node.attrs style must be a string or null.")
            if "attrs" in raw and raw["attrs"] is not None:
                attrs = raw["attrs"]
                if not isinstance(attrs, dict):
                    raise DesignMockError("INVALID_OP", "node.attrs attrs must be an object.")
                clean_attrs_out: dict[str, str | None] = {}
                for k, v in attrs.items():
                    if not isinstance(k, str) or not ATTR_NAME_RE.match(k):
                        raise DesignMockError("INVALID_OP", f"Invalid attribute name '{k}'.")
                    low = k.lower()
                    if low == ID_ATTR:
                        continue
                    if low in REMOVED_ATTRS:
                        removed_total += 1
                        continue
                    if v is None:
                        target.attrib.pop(k, None)
                        clean_attrs_out[k] = None
                        continue
                    if not isinstance(v, str):
                        raise DesignMockError("INVALID_OP", f"Attribute '{k}' value must be a string or null.")
                    if low == "style":
                        v = clean_css(v)
                    elif low == "srcset":
                        cleaned_srcset = clean_srcset(v)
                        if cleaned_srcset is None:
                            removed_total += 1
                            continue
                        v = cleaned_srcset
                    elif (low in URL_ATTRS and BAD_URL_RE.match(v)) or (low in RESOURCE_ATTRS and EXTERNAL_URL_RE.match(v)):
                        removed_total += 1
                        continue
                    target.attrib[k] = v
                    clean_attrs_out[k] = v
                norm_op["attrs"] = clean_attrs_out
            if take_lock:
                frame["owner_agent"] = caller_sid
                frame["lock_updated_at"] = now
            if frame["id"] not in touched:
                touched.append(frame["id"])
            pending_dom_ops.append((frame["id"], norm_op))
            continue

        if op_name == "node.move":
            fid = raw.get("frame") or current_default_frame
            frame = _ensure_frame(frames, fid)
            _require_unlocked(frame, caller_sid, now, lock_ttl, ancestor_sids)
            node_id = raw.get("node")
            anchor = raw.get("anchor")
            position = raw.get("position")
            if not isinstance(node_id, str) or not node_id:
                raise DesignMockError("INVALID_OP", "node.move requires a node id.")
            body = body_of(frame["id"])
            target = find_by_id(body, node_id)
            if target is None:
                raise DesignMockError("UNKNOWN_ID", _missing_id_message(frame["id"], body, node_id))
            if anchor == node_id:
                raise DesignMockError("INVALID_OP", "Cannot move a node relative to itself.")
            if anchor != "body":
                anchor_el = find_by_id(body, str(anchor or ""))
                if anchor_el is None:
                    raise DesignMockError("UNKNOWN_ID", _missing_id_message(frame["id"], body, str(anchor or "")))
                if any(anc is target for anc in anchor_el.iterancestors()):
                    raise DesignMockError("INVALID_OP", "Cannot move a node inside its own descendant.")
            _detach_preserving_tail(target)
            _check_anchor_and_insert(body, frame["id"], anchor, position, [target])
            if take_lock:
                frame["owner_agent"] = caller_sid
                frame["lock_updated_at"] = now
            if frame["id"] not in touched:
                touched.append(frame["id"])
            pending_dom_ops.append((frame["id"], {
                "op": "node.move",
                "frame": frame["id"],
                "node": node_id,
                "anchor": anchor,
                "position": position,
            }))
            continue

        if op_name == "node.copy":
            src_spec = raw.get("from")
            dst_spec = raw.get("to")
            if not isinstance(src_spec, dict) or not isinstance(dst_spec, dict):
                raise DesignMockError("INVALID_OP", "node.copy requires 'from' and 'to' objects.")
            src_fid = src_spec.get("frame") or current_default_frame
            dst_fid = dst_spec.get("frame") or src_fid
            src_frame = _ensure_frame(frames, src_fid)
            dst_frame = _ensure_frame(frames, dst_fid)
            _require_unlocked(dst_frame, caller_sid, now, lock_ttl, ancestor_sids)
            src_node_id = src_spec.get("node")
            if not isinstance(src_node_id, str) or not src_node_id:
                raise DesignMockError("INVALID_OP", "node.copy requires from.node.")
            src_body = body_of(src_frame["id"])
            src_el = find_by_id(src_body, src_node_id)
            if src_el is None:
                raise DesignMockError("UNKNOWN_ID", _missing_id_message(src_frame["id"], src_body, src_node_id))
            cloned = copy.deepcopy(src_el)
            cloned.tail = None
            next_id, rem = _sanitize_tree([cloned], int(dst_frame.get("nextId") or 1), stamp_ids=True, strip_existing_ids=True)
            removed_total += rem
            _check_anchor_and_insert(body_of(dst_frame["id"]), dst_frame["id"], dst_spec.get("anchor"), dst_spec.get("position"), [cloned])
            dst_frame["nextId"] = next_id
            dst_frame["owner_agent"] = caller_sid
            dst_frame["lock_updated_at"] = now
            for sub in cloned.iter():
                if _is_element(sub) and ID_ATTR in sub.attrib:
                    created_ids.append(sub.attrib[ID_ATTR])
            if dst_frame["id"] not in touched:
                touched.append(dst_frame["id"])
            cloned_html = lxml_html.tostring(cloned, encoding="unicode", method="html", with_tail=False)
            pending_dom_ops.append((dst_frame["id"], {
                "op": "node.copy",
                "from": {"frame": src_frame["id"], "node": src_node_id},
                "to": {"frame": dst_frame["id"], "anchor": dst_spec.get("anchor"), "position": dst_spec.get("position")},
                "html": cloned_html,
            }))
            continue

        if op_name == "input.fill":
            fid = raw.get("frame") or current_default_frame
            frame = _ensure_frame(frames, fid)
            _require_unlocked(frame, caller_sid, now, lock_ttl, ancestor_sids)
            node_id = raw.get("node")
            value = raw.get("value")
            if not isinstance(node_id, str) or not node_id:
                raise DesignMockError("INVALID_OP", "input.fill requires a node id.")
            if not isinstance(value, str):
                raise DesignMockError("INVALID_OP", "input.fill requires a string value.")
            body = body_of(frame["id"])
            target = find_by_id(body, node_id)
            if target is None:
                raise DesignMockError("UNKNOWN_ID", _missing_id_message(frame["id"], body, node_id))
            tag = target.tag.lower()
            if tag not in ("input", "textarea", "select"):
                raise DesignMockError("INVALID_OP", f"Element '{node_id}' (<{tag}>) is not a form input.")
            if tag == "textarea":
                for ch in list(target):
                    target.remove(ch)
                target.text = value
            else:
                target.attrib["value"] = value
            frame["owner_agent"] = caller_sid
            frame["lock_updated_at"] = now
            if frame["id"] not in touched:
                touched.append(frame["id"])
            pending_dom_ops.append((frame["id"], {
                "op": "input.fill",
                "frame": frame["id"],
                "node": node_id,
                "value": value,
            }))
            continue

        raise DesignMockError("INVALID_OP", f"Unknown design mock op '{op_name}'.")

    flush_dom_ops()
    for fid in touched:
        if fid in frames and fid not in created_ids and fid in status_reset_frames:
            status_event = reset_status_after_edit(frames[fid], agent_info)
            if status_event is not None:
                batch_events.append(status_event)
    return BatchResult(
        frames=frames,
        seq=seq,
        shared_head=shared_head,
        events=batch_events,
        created_ids=created_ids,
        touched_frames=touched,
        removed_count=removed_total,
    )
