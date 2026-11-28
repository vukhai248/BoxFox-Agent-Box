"""Structured handoff package extraction (`mock_handoff`) over stored canvas frame HTML."""
from __future__ import annotations

from collections import Counter
import copy
import re
from typing import Any

from lxml import html as lxml_html

from .ops import (
    DesignMockError,
    ID_ATTR,
    _inner_html,
    _is_element,
    _missing_id_message,
    _short_text,
    compose_head,
    deck_slide_ids,
    find_by_id,
    parse_body_html,
)

HANDOFF_PARTS = ("summary", "html", "css", "script")
SECTION_KINDS = ("header", "nav", "hero", "list", "grid", "card", "form", "footer", "bar", "section")
MAX_PART_BYTES = 60 * 1024
MAX_SECTIONS = 60
MAX_TOKENS_PER_GROUP = 12
MAX_INTERACTIONS = 12

from .fidelity import (  # noqa: E402
    BUILD_MODES,
    BUILD_SCOPES,
    GUIDE_INSTRUCTIONS,
    NODE_REQUIRED_SCOPES,
    UPDATE_NOTE,
    instructions_for,
    normalize_mode,
    normalize_scope,
    summarize_changes,
)

# Kept for callers that import the old name; the text now depends on the build mode (see fidelity.py).
HANDOFF_INSTRUCTIONS = GUIDE_INSTRUCTIONS

_CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
_DECL_RE = re.compile(r"([A-Za-z_-][A-Za-z0-9_-]*)\s*:\s*([^;{}]+)")
_HEX_RE = re.compile(r"#([0-9a-fA-F]{3,8})\b")
_RGB_RE = re.compile(
    r"rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})(?:\s*,\s*([0-9.]+))?\s*\)",
    re.I,
)
_STYLE_ATTR_IN_TAG_RE = re.compile(r'\bstyle="([^"]*)"', re.I)
_EMOJI_RE = re.compile(
    r"[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U00002B50\U00002728]"
)

_BG_PROPS = frozenset({"background", "background-color", "background-image"})
_TEXT_PROPS = frozenset({"color", "-webkit-text-fill-color"})
_BORDER_PROPS = frozenset({
    "border",
    "border-top",
    "border-right",
    "border-bottom",
    "border-left",
    "border-color",
    "border-top-color",
    "border-right-color",
    "border-bottom-color",
    "border-left-color",
    "outline",
    "outline-color",
})
_RADIUS_PROPS = frozenset({
    "border-radius",
    "border-top-left-radius",
    "border-top-right-radius",
    "border-bottom-left-radius",
    "border-bottom-right-radius",
})
_SPACING_PROPS = frozenset({
    "padding",
    "padding-top",
    "padding-right",
    "padding-bottom",
    "padding-left",
    "margin",
    "margin-top",
    "margin-right",
    "margin-bottom",
    "margin-left",
    "gap",
    "row-gap",
    "column-gap",
})
_SHADOW_PROPS = frozenset({"box-shadow", "text-shadow"})
_SKIP_SECTION_TAGS = frozenset({
    "style",
    "script",
    "svg",
    "path",
    "circle",
    "ellipse",
    "line",
    "rect",
    "polygon",
    "polyline",
    "g",
    "defs",
    "lineargradient",
    "radialgradient",
    "stop",
    "clippath",
    "mask",
})


def normalize_color(raw: str) -> str | None:
    """Normalize a hex or rgb/rgba color token to lower-case `#rrggbb` or `rgba(r, g, b, a)`."""
    token = raw.strip()
    m_hex = _HEX_RE.fullmatch(token)
    if m_hex:
        h = m_hex.group(1).lower()
        if len(h) == 3:
            return f"#{h[0]*2}{h[1]*2}{h[2]*2}"
        if len(h) == 4:
            r, g, b, a = (int(c * 2, 16) for c in h)
            alpha = round(a / 255.0, 2)
            return f"#{r:02x}{g:02x}{b:02x}" if alpha >= 1 else f"rgba({r}, {g}, {b}, {alpha:g})"
        if len(h) == 6:
            return f"#{h}"
        if len(h) == 8:
            r, g, b, a = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), int(h[6:8], 16)
            alpha = round(a / 255.0, 2)
            return f"#{r:02x}{g:02x}{b:02x}" if alpha >= 1 else f"rgba({r}, {g}, {b}, {alpha:g})"
        return None
    m_rgb = _RGB_RE.fullmatch(token)
    if m_rgb:
        r = max(0, min(255, int(m_rgb.group(1))))
        g = max(0, min(255, int(m_rgb.group(2))))
        b = max(0, min(255, int(m_rgb.group(3))))
        a_str = m_rgb.group(4)
        if a_str is None:
            return f"#{r:02x}{g:02x}{b:02x}"
        try:
            a_val = float(a_str)
        except ValueError:
            return None
        if a_val >= 1.0:
            return f"#{r:02x}{g:02x}{b:02x}"
        return f"rgba({r}, {g}, {b}, {a_val:g})"
    return None


def _extract_colors_from_value(val: str) -> list[str]:
    colors: list[str] = []
    for m in _HEX_RE.finditer(val):
        norm = normalize_color(m.group(0))
        if norm:
            colors.append(norm)
    for m in _RGB_RE.finditer(val):
        norm = normalize_color(m.group(0))
        if norm:
            colors.append(norm)
    return colors


def _top_counts(counter: Counter[str], limit: int = MAX_TOKENS_PER_GROUP) -> list[dict[str, Any]]:
    items = sorted(counter.items(), key=lambda pair: (-pair[1], pair[0]))
    if len(items) > 6:
        repeated = [pair for pair in items if pair[1] > 1]
        if len(repeated) >= 4:
            items = repeated[:8]
        else:
            items = items[:6]
    items = items[:limit]
    return [{"value": val, "count": count} for val, count in items]


def _parse_head_elements(head_html: str) -> list[Any]:
    if not head_html or not head_html.strip():
        return []
    doc = lxml_html.fromstring(f"<!doctype html><html><head>{head_html}</head><body></body></html>")
    head = doc.find("head")
    return [c for c in head if _is_element(c)] if head is not None else []


def extract_tokens(
    head_html: str,
    root_el: Any,
    *,
    html_attrs: str = "",
    body_attrs: str = "",
) -> dict[str, Any]:
    """Extract design tokens and counts from `<style>` blocks and inline `style` attributes."""
    bg_colors: Counter[str] = Counter()
    text_colors: Counter[str] = Counter()
    border_colors: Counter[str] = Counter()
    font_families: Counter[str] = Counter()
    font_sizes: Counter[str] = Counter()
    font_weights: Counter[str] = Counter()
    radii: Counter[str] = Counter()
    spacing: Counter[str] = Counter()
    shadows: Counter[str] = Counter()
    variables: dict[str, str] = {}

    style_chunks: list[str] = []
    for ch in _parse_head_elements(head_html):
        if ch.tag.lower() == "style" and ch.text:
            style_chunks.append(ch.text)

    for attrs_str in (html_attrs, body_attrs):
        if attrs_str:
            for m in _STYLE_ATTR_IN_TAG_RE.finditer(attrs_str):
                style_chunks.append(m.group(1))

    for el in root_el.iter():
        if not _is_element(el):
            continue
        if el.tag.lower() == "style" and el.text:
            style_chunks.append(el.text)
        inline = el.attrib.get("style")
        if inline:
            style_chunks.append(inline)

    for chunk in style_chunks:
        cleaned = _CSS_COMMENT_RE.sub("", chunk)
        for m in _DECL_RE.finditer(cleaned):
            prop = m.group(1).strip().lower()
            val = " ".join(m.group(2).strip().split())
            if not val:
                continue
            val_clean = re.sub(r"\s*!important\s*$", "", val, flags=re.I).strip()
            if not val_clean:
                continue
            if prop.startswith("--"):
                variables[prop] = val_clean
                continue
            low_val = val_clean.lower()
            if low_val in ("inherit", "initial", "unset", "revert"):
                continue

            if prop in _BG_PROPS:
                for c in _extract_colors_from_value(val_clean):
                    bg_colors[c] += 1
            elif prop in _TEXT_PROPS:
                for c in _extract_colors_from_value(val_clean):
                    text_colors[c] += 1
            elif prop in _BORDER_PROPS:
                for c in _extract_colors_from_value(val_clean):
                    border_colors[c] += 1
            elif prop == "font-family":
                font_families[val_clean] += 1
            elif prop == "font-size":
                font_sizes[low_val] += 1
            elif prop == "font-weight":
                font_weights[low_val] += 1
            elif prop in _RADIUS_PROPS:
                if low_val not in ("0", "0px", "none"):
                    radii[low_val] += 1
            elif prop in _SPACING_PROPS:
                if low_val not in ("0", "0px", "auto", "0 auto", "0px auto", "none"):
                    spacing[low_val] += 1
            elif prop in _SHADOW_PROPS:
                if low_val != "none":
                    shadows[val_clean] += 1

    return {
        "colors": {
            "background": _top_counts(bg_colors),
            "text": _top_counts(text_colors),
            "border": _top_counts(border_colors),
        },
        "fontFamilies": _top_counts(font_families),
        "fontSizes": _top_counts(font_sizes),
        "fontWeights": _top_counts(font_weights),
        "radii": _top_counts(radii),
        "spacing": _top_counts(spacing),
        "shadows": _top_counts(shadows),
        "variables": variables,
    }


def guess_section_kind(el: Any) -> str:
    """Guess a visual block's semantic kind from tag, role, class, id, and inline style."""
    tag = el.tag.lower() if _is_element(el) else "div"
    role = (el.attrib.get("role") or "").strip().lower()
    cls_str = (el.attrib.get("class") or "").lower()
    el_id = (el.attrib.get("id") or "").lower()
    style = (el.attrib.get("style") or "").lower()
    tokens = set(re.split(r"[^a-z0-9]+", f"{cls_str} {el_id}"))
    combined = f"{cls_str} {el_id}"

    if tag == "nav" or role in ("navigation", "tablist", "menubar") or (tokens & {"nav", "navbar", "tabbar", "tabs", "breadcrumb", "menubar"}) or "tab-bar" in combined or "bottom-nav" in combined:
        return "nav"
    if tag == "header" or role == "banner" or (tokens & {"header", "topbar", "appbar", "masthead", "toolbar"}) or "top-bar" in combined or "app-bar" in combined:
        return "header"
    if tag == "footer" or role == "contentinfo" or (tokens & {"footer", "foot"}):
        return "footer"
    if (tokens & {"hero", "jumbotron", "splash", "showcase"}) or "hero-" in combined or "-hero" in combined:
        return "hero"
    if (tokens & {"bar", "statusbar", "actionbar", "bottombar", "searchbar", "filterbar", "dock"}) or any(
        k in combined for k in ("action-bar", "bottom-bar", "status-bar", "search-bar", "filter-bar", "sticky-bar")
    ) or (("position: fixed" in style or "position:fixed" in style or "position: sticky" in style) and ("bottom: 0" in style or "bottom:0" in style or "top: 0" in style or "top:0" in style)):
        return "bar"
    if tag in ("form", "fieldset", "input", "select", "textarea") or role in ("form", "search") or (tokens & {"form", "field", "input", "searchbox"}):
        return "form"
    if tag == "article" or role in ("dialog", "alertdialog", "region") and "card" in tokens or (tokens & {"card", "tile", "panel", "sheet", "modal", "dialog", "callout"}):
        return "card"
    if tag in ("ul", "ol", "dl", "table", "tbody") or role in ("list", "listbox", "feed", "menu") or (tokens & {"list", "feed", "checklist", "rows"}) or "-list" in combined or "list-" in combined:
        return "list"
    if role == "grid" or (tokens & {"grid", "gallery", "masonry", "columns"}) or "display: grid" in style or "display:grid" in style:
        return "grid"
    return "section"


def _is_visual_el(el: Any) -> bool:
    return _is_element(el) and el.tag.lower() not in _SKIP_SECTION_TAGS


def _visual_children(el: Any) -> list[Any]:
    return [c for c in el if _is_visual_el(c)]


def _section_row(el: Any) -> dict[str, Any]:
    classes = [c for c in (el.attrib.get("class") or "").split() if c]
    v_children = _visual_children(el)
    return {
        "id": el.attrib.get(ID_ATTR, ""),
        "tag": el.tag.lower(),
        "classes": classes,
        "text": _short_text(el, limit=32),
        "children": len(v_children),
        "kind": guess_section_kind(el),
    }


def extract_sections(root_el: Any, *, is_body: bool = True, max_rows: int = MAX_SECTIONS) -> list[dict[str, Any]]:
    """Extract top-level visual blocks up to two levels deep (capped at `max_rows`)."""
    rows: list[dict[str, Any]] = []

    def add_row(el: Any) -> bool:
        if len(rows) >= max_rows:
            return False
        rows.append(_section_row(el))
        return True

    if not is_body:
        # Node-scoped call: include the target node itself and two levels of visual children beneath it.
        add_row(root_el)
        for ch1 in _visual_children(root_el):
            if not add_row(ch1):
                break
            for ch2 in _visual_children(ch1):
                if not add_row(ch2):
                    break
        return rows

    top_children = _visual_children(root_el)
    # If the frame wraps all sections in a single generic screen container (e.g. `.app-container`),
    # treat its children as the top-level screen sections so two levels deep reaches the sections
    # and their cards/grids/lists without wasting rows on outer/inner layout wrappers.
    if len(top_children) == 1 and _visual_children(top_children[0]) and guess_section_kind(top_children[0]) == "section":
        level1 = _visual_children(top_children[0])
    else:
        level1 = top_children

    for sec in level1:
        if len(rows) >= max_rows:
            break
        sec_row = _section_row(sec)
        if sec_row["children"] == 0 and not sec_row["text"] and sec_row["kind"] == "section":
            continue
        rows.append(sec_row)
        if sec_row["kind"] in ("bar", "header", "footer", "nav"):
            continue
        for ch in _visual_children(sec):
            if len(rows) >= max_rows:
                break
            ch_row = _section_row(ch)
            if ch_row["children"] == 0 and not ch_row["text"] and ch_row["kind"] == "section":
                continue
            if sec_row["kind"] == "hero" and ch_row["kind"] == "section":
                continue
            rows.append(ch_row)
            # When a level-2 block is a card or section container, surface any direct child that has
            # a distinct structural kind (grid, list, form, nav, bar, header, footer, card).
            for sub in _visual_children(ch):
                if len(rows) >= max_rows:
                    break
                sub_kind = guess_section_kind(sub)
                if sub_kind != "section":
                    rows.append(_section_row(sub))

    return rows[:max_rows]


def _sample_120(text: str) -> str:
    collapsed = " ".join(text.strip().split())
    return collapsed[:120] + ("…" if len(collapsed) > 120 else "")


def extract_interactions(head_html: str, root_el: Any, *, is_body: bool = True) -> dict[str, Any]:
    """Extract interactive attributes (`on*`, `data-bf-goto`, `<a href>`) and inline `<script>` info."""
    items: list[dict[str, str]] = []
    seen_CallTargets: Counter[tuple[str, str]] = Counter()
    script_texts: list[str] = []

    if is_body:
        for ch in _parse_head_elements(head_html):
            if ch.tag.lower() == "script" and (ch.text or "").strip():
                script_texts.append((ch.text or "").strip())

    def record(bf_id: str, event_name: str, raw_target: str) -> None:
        if len(items) >= MAX_INTERACTIONS:
            return
        sample = _sample_120(raw_target)
        fn_prefix = sample.split("(", 1)[0].strip() if "(" in sample and len(sample) < 40 else sample
        key = (event_name, fn_prefix)
        seen_CallTargets[key] += 1
        if seen_CallTargets[key] > 1:
            return
        items.append({
            "id": bf_id,
            "event": event_name,
            "target": sample,
        })

    for el in root_el.iter():
        if not _is_element(el):
            continue
        tag = el.tag.lower()
        if tag == "script":
            if (el.text or "").strip():
                script_texts.append((el.text or "").strip())
            continue
        if root_el is el and is_body:
            continue
        bf_id = el.attrib.get(ID_ATTR, "")
        for attr, val in el.attrib.items():
            low = attr.lower()
            if low.startswith("on") and len(low) > 2 and val.strip():
                record(bf_id, low, val)
            elif low == "data-bf-goto" and val.strip():
                record(bf_id, "goto", val)
        if tag == "a":
            href = (el.attrib.get("href") or "").strip()
            if href and href not in ("#", "javascript:void(0)", "javascript:;"):
                record(bf_id, "href", href)

    total_script_len = sum(len(s) for s in script_texts)
    return {
        "items": items,
        "hasScript": total_script_len > 0,
        "scriptLength": total_script_len,
    }


def extract_assets(root_el: Any) -> dict[str, Any]:
    """Count inline `<svg>`, `<img>` (with `data:` vs dropped/empty sources), and emoji icons."""
    svg_count = 0
    img_total = 0
    img_data = 0
    img_dropped = 0
    emoji_list: list[str] = []

    for el in root_el.iter():
        if not _is_element(el):
            continue
        tag = el.tag.lower()
        if tag in ("style", "script"):
            continue
        if tag == "svg":
            svg_count += 1
            continue
        if tag == "img":
            img_total += 1
            src = (el.attrib.get("src") or "").strip().lower()
            srcset = (el.attrib.get("srcset") or "").strip().lower()
            if src.startswith("data:") or "data:" in srcset:
                img_data += 1
            elif not src and not srcset:
                img_dropped += 1
        if el.text and tag not in _SKIP_SECTION_TAGS:
            for m in _EMOJI_RE.finditer(el.text):
                emoji_list.append(m.group(0))

    unique_emojis = list(dict.fromkeys(emoji_list))
    return {
        "svg": svg_count,
        "img": img_total,
        "imgData": img_data,
        "imgDropped": img_dropped,
        "emoji": len(emoji_list),
        "emojis": unique_emojis[:16],
    }


def _cap_utf8(text: str, max_bytes: int = MAX_PART_BYTES) -> tuple[str, bool]:
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text, False
    return raw[:max_bytes].decode("utf-8", errors="ignore"), True


def _strip_style_and_script(container: Any) -> None:
    for el in list(container.iter()):
        if _is_element(el) and el is not container and el.tag.lower() in ("style", "script"):
            parent = el.getparent()
            if parent is not None:
                tail = el.tail
                if tail:
                    prev = el.getprevious()
                    if prev is not None:
                        prev.tail = (prev.tail or "") + tail
                    else:
                        parent.text = (parent.text or "") + tail
                parent.remove(el)


def handoff_from_frame(
    frame: dict[str, Any],
    *,
    node: str | None = None,
    part: str = "summary",
    mode: str | None = None,
    scope: str | None = None,
    changes: list[dict[str, Any]] | None = None,
    deck_total: int | None = None,
) -> dict[str, Any]:
    """Build a handoff package (`summary`, `html`, `css`, or `script`) from a stored frame dict."""
    if part not in HANDOFF_PARTS:
        raise DesignMockError("INVALID_ARGS", f"part must be one of {', '.join(HANDOFF_PARTS)}.")
    if scope is not None and scope not in BUILD_SCOPES:
        raise DesignMockError("INVALID_ARGS", f"scope must be one of {', '.join(BUILD_SCOPES)}.")

    build_mode = normalize_mode(mode if mode is not None else frame.get("buildMode"))
    build_scope = normalize_scope(scope if scope is not None else frame.get("buildScope"))
    effective_node = node
    if effective_node is None and build_scope in NODE_REQUIRED_SCOPES:
        stored_node = frame.get("buildNode")
        if isinstance(stored_node, str) and stored_node.strip():
            effective_node = stored_node.strip()
    if build_scope in NODE_REQUIRED_SCOPES and (not isinstance(effective_node, str) or not effective_node.strip()):
        raise DesignMockError("INVALID_ARGS", f"scope '{build_scope}' requires a node id.")

    frame_id = str(frame.get("id") or "f1")
    head_html = str(frame.get("head") or "")
    body_html = str(frame.get("body") or "")
    body = parse_body_html(body_html)

    root_el = body
    is_body = True
    if effective_node is not None:
        if not isinstance(effective_node, str) or not effective_node.strip():
            raise DesignMockError("INVALID_ARGS", "node must be a non-empty element id string.")
        target = find_by_id(body, effective_node)
        if target is None:
            raise DesignMockError("UNKNOWN_ID", _missing_id_message(frame_id, body, effective_node))
        root_el = target
        is_body = False

    if part == "html":
        working = copy.deepcopy(root_el)
        _strip_style_and_script(working)
        if is_body:
            raw_html = _inner_html(working)
        else:
            working.tail = None
            raw_html = lxml_html.tostring(working, encoding="unicode", method="html", with_tail=False)
        capped, truncated = _cap_utf8(raw_html)
        out: dict[str, Any] = {
            "frame": frame_id,
            "version": int(frame.get("version") or 1),
            "part": "html",
            "html": capped,
            "truncated": truncated,
        }
        if effective_node:
            out["node"] = effective_node
        return out

    if part == "css":
        css_blocks: list[str] = []
        for ch in _parse_head_elements(head_html):
            if ch.tag.lower() == "style" and (ch.text or "").strip():
                css_blocks.append((ch.text or "").strip())
        for el in root_el.iter():
            if _is_element(el) and el.tag.lower() == "style" and (el.text or "").strip():
                css_blocks.append((el.text or "").strip())
        joined_css = "\n\n".join(css_blocks)
        capped, truncated = _cap_utf8(joined_css)
        out = {
            "frame": frame_id,
            "version": int(frame.get("version") or 1),
            "part": "css",
            "css": capped,
            "truncated": truncated,
        }
        if effective_node:
            out["node"] = effective_node
        return out

    if part == "script":
        script_blocks: list[str] = []
        if is_body:
            for ch in _parse_head_elements(head_html):
                if ch.tag.lower() == "script" and (ch.text or "").strip():
                    script_blocks.append((ch.text or "").strip())
        for el in root_el.iter():
            if _is_element(el) and el.tag.lower() == "script" and (el.text or "").strip():
                script_blocks.append((el.text or "").strip())
        joined_script = "\n\n".join(script_blocks)
        capped, truncated = _cap_utf8(joined_script)
        out = {
            "frame": frame_id,
            "version": int(frame.get("version") or 1),
            "part": "script",
            "script": capped,
            "truncated": truncated,
        }
        if effective_node:
            out["node"] = effective_node
        return out

    # part == "summary"
    status = str(frame.get("status") or "mock")
    frame_summary: dict[str, Any] = {
        "id": frame_id,
        "title": str(frame.get("title") or "Untitled"),
        "width": int(frame.get("width") or 390),
        "version": int(frame.get("version") or 1),
        "status": status,
    }
    if type(frame.get("height")) is int:
        frame_summary["height"] = frame["height"]
    if isinstance(frame.get("preset"), str) and frame["preset"]:
        frame_summary["preset"] = frame["preset"]
    if isinstance(frame.get("deck"), str) and frame["deck"]:
        order = int(frame.get("order") or 0)
        total = deck_total if isinstance(deck_total, int) and deck_total >= order + 1 else order + 1
        frame_summary["deck"] = frame["deck"]
        frame_summary["position"] = f"{order + 1}/{total}"
        frame_summary["notes"] = str(frame.get("notes") or "")
    summary: dict[str, Any] = {
        "frame": frame_summary,
        "sections": extract_sections(root_el, is_body=is_body),
        "tokens": extract_tokens(
            head_html,
            root_el,
            html_attrs=str(frame.get("htmlAttrs") or "") if is_body else "",
            body_attrs=str(frame.get("bodyAttrs") or "") if is_body else "",
        ),
        "interactions": extract_interactions(head_html, root_el, is_body=is_body),
        "assets": extract_assets(root_el),
        "scope": build_scope,
        "mode": build_mode,
        "instructions": instructions_for(build_mode, build_scope),
        "next": {
            "html": {"part": "html", **({"node": effective_node} if effective_node else {"node": "<optional data-bf-id>"})},
            "css": {"part": "css"},
            "script": {"part": "script"},
        },
    }
    if effective_node:
        summary["node"] = effective_node
    built_files = frame.get("builtFiles")
    if status != "implemented" and isinstance(built_files, list) and built_files:
        summary["previousBuild"] = {
            "files": [str(f) for f in built_files],
            "version": int(frame.get("builtVersion") or 0),
            "changes": changes or [],
        }
        summary["instructions"] = UPDATE_NOTE + "\n" + summary["instructions"]
    return summary


def build_handoff(
    store,
    sid: str,
    frame_id: str,
    node: str | None = None,
    part: str = "summary",
    *,
    node_id: str | None = None,
    mode: str | None = None,
    scope: str | None = None,
    workspace: str | None = None,
) -> dict[str, Any]:
    """Resolve `sid` to its root task session and build a handoff package for `frame_id`.

    With a `workspace`, the summary also gets a short `project` field (framework, styling, screens folder, top
    components) from the cached `mock_context` scan, so the builder knows where screens go.
    """
    from .store import _LOCK, _design_root, _load_meta, _save_meta, read_ops_log, resolve_task_sid

    store.get(sid)
    task_sid = resolve_task_sid(store, sid)
    target_node = node if node is not None else node_id
    with _LOCK:
        meta = _load_meta(_design_root(store, task_sid))
        frame = meta["frames"].get(frame_id)
        if frame is None:
            known = ", ".join(meta["frames"].keys()) or "(none)"
            raise DesignMockError("UNKNOWN_FRAME", f"Unknown frame '{frame_id}'. Known frames: {known}.", 404)
        root = _design_root(store, task_sid)
        changes = None
        if part == "summary" and frame.get("builtFiles") and frame.get("status") != "implemented":
            changes = summarize_changes(read_ops_log(root), frame_id, int(frame.get("builtVersion") or 0))
        composed_frame = {**frame, "head": compose_head(meta.get("sharedHead") or "", frame.get("head") or "")}
        deck_total = None
        if isinstance(frame.get("deck"), str) and frame["deck"]:
            deck_ids = deck_slide_ids(meta["frames"], frame["deck"])
            deck_total = len(deck_ids)
            if frame_id in deck_ids:
                composed_frame["order"] = deck_ids.index(frame_id)
        pkg = handoff_from_frame(
            composed_frame,
            node=target_node,
            part=part,
            mode=mode,
            scope=scope,
            changes=changes,
            deck_total=deck_total,
        )
        changed = False
        if mode in BUILD_MODES and frame.get("buildMode") != mode:
            # Remember requested mode/scope/node so mock_check and the app stay in sync.
            frame["buildMode"] = mode
            changed = True
        if scope in BUILD_SCOPES and frame.get("buildScope") != scope:
            frame["buildScope"] = scope
            if scope not in NODE_REQUIRED_SCOPES and target_node is None:
                frame.pop("buildNode", None)
            changed = True
        if isinstance(target_node, str) and target_node.strip() and frame.get("buildNode") != target_node.strip():
            frame["buildNode"] = target_node.strip()
            changed = True
        if changed:
            _save_meta(root, meta)
    if part == "summary" and workspace:
        from .context import get_context, project_brief

        try:
            brief = project_brief(get_context(workspace, root))
        except (OSError, ValueError):
            brief = None
        if brief:
            pkg["project"] = brief

        from .components import KNOWN_COMPONENTS_NOTE, lookup_known_components

        try:
            known = lookup_known_components(store, workspace, pkg.get("sections") or [])
        except (DesignMockError, OSError, ValueError):
            known = []
        if known:
            pkg["knownComponents"] = known
            pkg["instructions"] = pkg["instructions"] + "\n" + KNOWN_COMPONENTS_NOTE
    return pkg
