"""How closely project code follows a canvas frame: build scopes, modes, instructions, and static checks.

A design on the canvas is carried into code along two axes:

- ``scope``: ``screen`` (default) | ``part`` | ``layout`` | ``style`` | ``component``.
- ``mode``: ``guide`` (default: fit the project's own components and tokens) | ``exact`` (copy as it is).

The check is static: it reads the files the agent names and checks what the chosen scope cares about.
It cannot see the rendered page, so a pass means the static check found what was expected in the code,
not that the pixels match.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from lxml import html as lxml_html

from .ops import DesignMockError, ID_ATTR, _missing_id_message, find_by_id, parse_body_html

BUILD_MODES = ("guide", "exact")
DEFAULT_BUILD_MODE = "guide"
BUILD_SCOPES = ("screen", "part", "layout", "style", "component")
DEFAULT_BUILD_SCOPE = "screen"
NODE_REQUIRED_SCOPES = ("part", "component")
MAX_FILE_BYTES = 400 * 1024
MAX_MISSING = 20

GUIDE_INSTRUCTIONS = (
    "Mode: guide. The mock shows the look and behaviour to aim for; it is not code to paste.\n"
    "1. Find how this project builds UI (framework, styling, existing components, design tokens, routing) and reuse them.\n"
    "2. Map each section to an existing component where one fits; create new ones in the project's own style where not.\n"
    "3. Use the project's tokens when a mock colour or size is close to one, and say where you had to add a new value.\n"
    "4. Keep the mock's text, order, and interactive states.\n"
    "5. Wire real data and handlers where the project has them; leave a clear TODO where it does not.\n"
    "6. Do not copy `data-bf-id` attributes.\n"
    "7. Fetch structure or styles with `mock_handoff` (`part: \"html\"` or `\"css\"`, optionally with `node`).\n"
    "8. Call `mock_check` with the files you changed and fix any text it reports missing "
    "(text that is now computed from data is fine: say so).\n"
    "9. Call `mock_mark` with `status: \"implemented\"`, `mode: \"guide\"` and the files you changed.\n"
    "10. Tell the owner what differs from the mock and why."
)

EXACT_INSTRUCTIONS = (
    "Mode: exact. Carry the mock over as it is. Use this for a new project or a page with no UI conventions to follow.\n"
    "1. Fetch the whole screen first: `mock_handoff` with `part: \"html\"`, `\"css\"` and `\"script\"`. "
    "If a part says `truncated: true`, fetch it again per section with `node`.\n"
    "2. Keep the same element structure, order, class names and text. Do not rename, merge or restyle anything.\n"
    "3. Move the mock's CSS into the project unchanged: same selectors, same values (colours, sizes, spacing, radii, "
    "shadows, fonts), same custom properties. Do not swap values for project tokens.\n"
    "4. Change only what the framework forces: its template syntax, splitting into files, and how handlers are attached. "
    "Port inline scripts to the same behaviour.\n"
    "5. Remove `data-bf-id` attributes.\n"
    "6. Call `mock_check` with `mode: \"exact\"` and the files you changed. Fix and repeat until text, colours and "
    "classes are all found.\n"
    "7. Call `mock_mark` with `status: \"implemented\"`, `mode: \"exact\"` and the files you changed.\n"
    "8. Tell the owner about anything you could not keep identical."
)

LAYOUT_INSTRUCTIONS = (
    "Scope: layout. Take only regions, order, grid/flex structure and proportions; keep this project's "
    "content, components and styles.\n"
    "1. Study the summary's sections list and fetch `mock_handoff` (`part: \"html\"` or `\"css\"`) only for grid, "
    "flex, column and breakpoint structure.\n"
    "2. Keep the project's existing copy, data, components, colours and theme tokens; do not copy mock text or styles.\n"
    "3. Preserve the region order and semantic landmarks (`header`, `nav`, `main`, `section`, `footer`, headings).\n"
    "4. Do not copy `data-bf-id` attributes.\n"
    "5. Call `mock_check` with `scope: \"layout\"` and the files you changed, and fix missing or reordered regions.\n"
    "6. Call `mock_mark` with `status: \"implemented\"`, `scope: \"layout\"` and the files you changed.\n"
    "7. Tell the owner what layout structure changed and what differs from the mock."
)

STYLE_INSTRUCTIONS = (
    "Scope: style. Take only visual tokens (colours, typography, radii, shadows, spacing) into this project's "
    "theme/tokens; do not add or rewrite screen markup.\n"
    "1. Read `tokens` in the summary and call `mock_handoff` with `part: \"css\"` to inspect custom properties and "
    "palette/type values.\n"
    "2. Locate this project's theme, CSS variables, Tailwind config, or design-token files and update them there.\n"
    "3. Carry over the mock's colours, font families, type scale, radii, shadows and spacing without pasting "
    "screen HTML or `data-bf-id` attributes.\n"
    "4. Call `mock_check` with `scope: \"style\"` and the theme/token files you changed; fix missing colours "
    "or font families.\n"
    "5. Call `mock_mark` with `status: \"implemented\"`, `scope: \"style\"` and the files you changed.\n"
    "6. Tell the owner which tokens were updated and what differs from the mock."
)

COMPONENT_INSTRUCTIONS = (
    "Scope: component. Turn the selected subtree (`node`) into a reusable component in this project's component "
    "folder, with props for its text and data.\n"
    "1. Fetch the subtree with `mock_handoff` (`part: \"html\"` and `\"css\"`, passing `node`).\n"
    "2. Follow the project's component conventions (folder, naming, styling, props) and reuse existing "
    "primitives where they fit.\n"
    "3. Accept props for dynamic text/data while keeping sensible defaults or labels matching the mock; "
    "strip all `data-bf-id` attributes.\n"
    "4. Call `mock_check` with `scope: \"component\"`, `node`, and the component file(s) you created or updated.\n"
    "5. Call `mock_mark` with `status: \"implemented\"`, `scope: \"component\"`, `node`, and the changed files.\n"
    "6. Tell the owner the component path, props API, and anything that differs from the mock."
)

UPDATE_NOTE = (
    "This screen was built in code before (see `previousBuild`) and the design changed after that. "
    "Update those files for what changed (`previousBuild.changes`); do not rebuild the screen from scratch."
)

_HEX_RE = re.compile(r"#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})\b")
_WS_RE = re.compile(r"\s+")
_CLASS_OK_RE = re.compile(r"^[A-Za-z_][\w-]*$")
_FONT_FAMILY_RE = re.compile(r"font-family\s*:\s*([^;{}]+)", re.I)
_CSS_RULE_RE = re.compile(r"([^{}@]+)\{([^{}]+)\}")
_GENERIC_FONTS = frozenset({
    "sans-serif", "serif", "monospace", "cursive", "fantasy", "system-ui", "ui-sans-serif",
    "ui-serif", "ui-monospace", "ui-rounded", "-apple-system", "blinkmacsystemfont",
    "inherit", "initial", "unset", "revert",
})
_LANDMARK_TAG_RE = re.compile(
    r"<\s*([A-Za-z][A-Za-z0-9_-]*)([^<>]{0,400})>",
    re.S,
)
_HEADING_TAG_RE = re.compile(r"<\s*h[1-3]\b", re.I)
_LEAF_CONTENT_TAGS = frozenset({
    "p", "span", "a", "li", "button", "label", "input", "img",
    "strong", "em", "small", "h1", "h2", "h3", "h4", "h5", "h6",
})


def normalize_mode(mode: Any) -> str:
    return mode if isinstance(mode, str) and mode in BUILD_MODES else DEFAULT_BUILD_MODE


def normalize_scope(scope: Any) -> str:
    return scope if isinstance(scope, str) and scope in BUILD_SCOPES else DEFAULT_BUILD_SCOPE


def instructions_for(mode: str, scope: str = DEFAULT_BUILD_SCOPE) -> str:
    scope = normalize_scope(scope)
    if scope == "layout":
        return LAYOUT_INSTRUCTIONS
    if scope == "style":
        return STYLE_INSTRUCTIONS
    if scope == "component":
        return COMPONENT_INSTRUCTIONS
    return EXACT_INSTRUCTIONS if mode == "exact" else GUIDE_INSTRUCTIONS


def _norm_text(value: str) -> str:
    return _WS_RE.sub(" ", value).strip()


def _norm_hex(value: str) -> str:
    raw = value.lower().lstrip("#")
    if len(raw) in (3, 4):
        raw = "".join(ch * 2 for ch in raw)
    if len(raw) == 8 and raw.endswith("ff"):
        raw = raw[:6]
    return "#" + raw


def _extract_font_families(css_text: str) -> list[str]:
    fonts: list[str] = []
    seen: set[str] = set()
    for match in _FONT_FAMILY_RE.finditer(css_text):
        raw_val = re.sub(r"\s*!important\s*$", "", match.group(1), flags=re.I)
        for part in raw_val.split(","):
            name = part.strip().strip("\"'").strip()
            low = name.lower()
            if not name or low in _GENERIC_FONTS or low.startswith("var("):
                continue
            if low not in seen:
                seen.add(low)
                fonts.append(name)
    return fonts


def _matching_head_css(head: str, classes: list[str], tags: set[str], ids: set[str]) -> str:
    """Return CSS rule bodies in `head` whose selector references a class, id, or tag present in a subtree."""
    if not head:
        return ""
    class_set = set(classes)
    kept: list[str] = []
    for match in _CSS_RULE_RE.finditer(head):
        selector, body = match.group(1), match.group(2)
        sel_classes = set(re.findall(r"\.([A-Za-z_][\w-]*)", selector))
        sel_ids = set(re.findall(r"#([A-Za-z_][\w-]*)", selector))
        if (sel_classes & class_set) or (sel_ids & ids):
            kept.append(body)
        elif not sel_classes and not sel_ids:
            sel_tags = {t.lower() for t in re.findall(r"\b([A-Za-z][A-Za-z0-9-]*)\b", selector)}
            if sel_tags & tags:
                kept.append(body)
    return "\n".join(kept)


def design_facts(frame: dict[str, Any], *, node: str | None = None) -> dict[str, list[str]]:
    """Visible text, colours, classes and font families of a stored frame (or one `node` subtree)."""
    head = str(frame.get("head") or "")
    body_html = str(frame.get("body") or "")
    body = parse_body_html(body_html)
    root = body
    if node is not None:
        if not isinstance(node, str) or not node.strip():
            raise DesignMockError("INVALID_ARGS", "node must be a non-empty element id string.")
        found = find_by_id(body, node)
        if found is None:
            raise DesignMockError("UNKNOWN_ID", _missing_id_message(str(frame.get("id") or "f1"), body, node))
        root = found

    texts: list[str] = []
    classes: list[str] = []
    tags: set[str] = set()
    ids: set[str] = set()
    seen_text: set[str] = set()
    seen_class: set[str] = set()
    for el in root.iter():
        tag = el.tag.lower() if isinstance(el.tag, str) else ""
        if not tag or tag in ("style", "script", "noscript", "template"):
            continue
        tags.add(tag)
        el_id = str(el.get("id") or "").strip()
        if el_id:
            ids.add(el_id)
        for name in str(el.get("class") or "").split():
            if _CLASS_OK_RE.match(name) and name not in seen_class:
                seen_class.add(name)
                classes.append(name)
        for attr in ("placeholder", "aria-label", "alt", "title", "value"):
            if attr == "value" and tag not in ("input", "button"):
                continue
            value = _norm_text(str(el.get(attr) or ""))
            if len(value) > 1 and value not in seen_text:
                seen_text.add(value)
                texts.append(value)
        chunks = [el.text] + [child.tail for child in el]
        for chunk in chunks:
            value = _norm_text(chunk or "")
            if len(value) > 1 and value not in seen_text:
                seen_text.add(value)
                texts.append(value)

    if node is not None:
        subtree_html = lxml_html.tostring(root, encoding="unicode", method="html", with_tail=False)
        css_source = _matching_head_css(head, classes, tags, ids) + "\n" + subtree_html
    else:
        css_source = head + "\n" + body_html

    colours: list[str] = []
    seen_colour: set[str] = set()
    for match in _HEX_RE.finditer(css_source):
        value = _norm_hex(match.group(0))
        if value not in seen_colour:
            seen_colour.add(value)
            colours.append(value)
    fonts = _extract_font_families(css_source)
    return {"texts": texts, "colours": colours, "classes": classes, "fonts": fonts}


def read_project_files(workspace: str | None, files: list[str]) -> tuple[str, list[str], list[str]]:
    """Joined text of `files` under `workspace`; returns (text, files read, files skipped)."""
    if not workspace:
        return "", [], list(files)
    root = Path(workspace).resolve()
    parts: list[str] = []
    read: list[str] = []
    skipped: list[str] = []
    for name in files:
        try:
            target = (root / name).resolve()
            target.relative_to(root)
            if not target.is_file() or target.stat().st_size > MAX_FILE_BYTES:
                raise ValueError(name)
            parts.append(target.read_text(encoding="utf-8", errors="replace"))
            read.append(name)
        except (OSError, ValueError):
            skipped.append(name)
    return "\n".join(parts), read, skipped


def _aspect(wanted: list[str], found: list[str]) -> dict[str, Any]:
    missing = [item for item in wanted if item not in found]
    total = len(wanted)
    return {
        "total": total,
        "found": total - len(missing),
        "percent": 100 if total == 0 else round(100 * (total - len(missing)) / total),
        "missing": missing[:MAX_MISSING],
    }


def _classify_code_landmark(tag: str, attrs: str) -> str | None:
    low = tag.lower()
    attrs_low = attrs.lower()
    role_m = re.search(r'\brole\s*=\s*["\']([^"\']+)["\']', attrs_low)
    role = role_m.group(1).strip() if role_m else ""
    cls_m = re.search(r'\bclass(?:name)?\s*=\s*["\']([^"\']+)["\']', attrs_low)
    cls_str = cls_m.group(1) if cls_m else ""
    tokens = set(re.split(r"[^a-z0-9]+", f"{cls_str} {low}"))

    if low in ("nav", "navbar", "tabbar", "bottomnav") or role in ("navigation", "tablist", "menubar") or (tokens & {"nav", "navbar", "tabbar"}):
        return "nav"
    if low in ("header", "topbar", "appbar") or role == "banner" or (tokens & {"header", "topbar", "appbar"}):
        return "header"
    if low in ("footer",) or role == "contentinfo" or (tokens & {"footer"}):
        return "footer"
    if low in ("hero",) or (tokens & {"hero", "jumbotron"}):
        return "hero"
    if low.endswith("bar") and low != "sidebar" or (tokens & {"bottombar", "actionbar", "statusbar", "searchbar", "filterbar"}) or any(
        k in cls_str for k in ("bottom-bar", "action-bar", "status-bar", "search-bar", "filter-bar", "sticky-bar")
    ):
        return "bar"
    if low in ("form",) or role in ("form", "search") or (tokens & {"form"}):
        return "form"
    if low in ("ul", "ol", "dl", "table", "list") or role in ("list", "listbox", "feed") or (tokens & {"list", "feed"}):
        return "list"
    if low in ("grid",) or role == "grid" or (tokens & {"grid", "gallery"}):
        return "grid"
    if low in ("article", "card", "dialog", "modal") or (tokens & {"card", "modal", "dialog"}):
        return "card"
    if low in ("section", "main", "aside") or role == "region":
        return "section"
    return None


def _extract_code_landmarks(code: str) -> list[str]:
    """Static heuristic: extract ordered semantic/component landmarks (or headings fallback) from project code."""
    landmarks: list[str] = []
    for match in _LANDMARK_TAG_RE.finditer(code):
        tag, attrs = match.group(1), match.group(2)
        kind = _classify_code_landmark(tag, attrs)
        if kind:
            landmarks.append(kind)
    if not landmarks:
        # Fallback for div-only markup: count headings as ordered regions.
        landmarks = ["section" for _ in _HEADING_TAG_RE.finditer(code)]
    return landmarks


def _check_layout_heuristic(frame: dict[str, Any], code: str) -> dict[str, Any]:
    from .handoff import extract_sections

    body = parse_body_html(str(frame.get("body") or ""))
    sections = [
        row for row in extract_sections(body, is_body=True)
        if not (row["kind"] == "section" and row["tag"] in _LEAF_CONTENT_TAGS and row["children"] == 0)
    ]
    expected_kinds = [row["kind"] for row in sections]
    found_kinds = _extract_code_landmarks(code)

    # Longest ordered match of expected kinds against detected landmarks in document order.
    cursor = 0
    matched_in_order = 0
    missing_kinds: list[str] = []
    for wanted in expected_kinds:
        hit = -1
        for idx in range(cursor, len(found_kinds)):
            cand = found_kinds[idx]
            if cand == wanted or (wanted in ("section", "hero") and cand in ("section", "hero")):
                hit = idx
                break
        if hit >= 0:
            matched_in_order += 1
            cursor = hit + 1
        else:
            missing_kinds.append(wanted)

    expected_count = len(expected_kinds)
    percent = 100 if expected_count == 0 else round(100 * matched_in_order / expected_count)
    count_ok = len(found_kinds) >= expected_count
    order_ok = (matched_in_order == expected_count) if expected_count <= 4 else (percent >= 80)
    ok = count_ok and order_ok
    return {
        "ok": ok,
        "percent": percent,
        "expectedCount": expected_count,
        "foundCount": len(found_kinds),
        "matchedInOrder": matched_in_order,
        "expected": expected_kinds[:MAX_MISSING],
        "found": found_kinds[:MAX_MISSING],
        "missing": missing_kinds[:MAX_MISSING],
    }


def check_fidelity(
    frame: dict[str, Any],
    code: str,
    *,
    mode: str = DEFAULT_BUILD_MODE,
    scope: str = DEFAULT_BUILD_SCOPE,
    node: str | None = None,
    files_read: list[str] | None = None,
) -> dict[str, Any]:
    """Compare a frame (or `node` subtree) with project `code` according to `scope` and `mode`."""
    mode = normalize_mode(mode)
    scope = normalize_scope(scope)
    if scope in NODE_REQUIRED_SCOPES and (not isinstance(node, str) or not node.strip()):
        raise DesignMockError("INVALID_ARGS", f"scope '{scope}' requires a node id.")

    target_node = node if scope in NODE_REQUIRED_SCOPES else None
    facts = design_facts(frame, node=target_node)
    flat = _norm_text(code)
    found_texts = [t for t in facts["texts"] if t in flat]
    computed: list[str] = []
    wanted_texts = facts["texts"]
    if mode == "guide":
        # Prices, counts and dates usually come from data in real code; a missing text with a digit in it is
        # listed as "computed" and not counted against the build.
        computed = [t for t in facts["texts"] if t not in found_texts and any(ch.isdigit() for ch in t)]
        wanted_texts = [t for t in facts["texts"] if t not in computed]
    text = _aspect(wanted_texts, found_texts)
    if computed:
        text["computed"] = computed[:MAX_MISSING]
    code_colours = {_norm_hex(m.group(0)) for m in _HEX_RE.finditer(code)}
    colours = _aspect(facts["colours"], [c for c in facts["colours"] if c in code_colours])
    class_hits = [c for c in facts["classes"] if re.search(r"(?<![\w-])" + re.escape(c) + r"(?![\w-])", code)]
    classes = _aspect(facts["classes"], class_hits)
    code_low = code.lower()
    font_hits = [f for f in facts["fonts"] if f.lower() in code_low]
    fonts = _aspect(facts["fonts"], font_hits)

    extra: dict[str, Any] = {}
    if scope == "layout":
        layout = _check_layout_heuristic(frame, code)
        ok = bool(layout["ok"])
        judged = ["layout"]
        score = int(layout["percent"])
        extra["layout"] = layout
        note = (
            "Static layout heuristic only: compares section count and order from extract_sections against "
            "HTML/JSX landmarks and headings in the named files; it does not render CSS grid/flex geometry, "
            "proportions, or dynamic components. Text and colours are not judged."
        )
    elif scope == "style":
        threshold = 100 if mode == "exact" else 90
        ok = colours["percent"] >= threshold and fonts["percent"] >= threshold
        judged = ["colours", "fonts"] if fonts["total"] > 0 else ["colours"]
        score = min(colours["percent"], fonts["percent"]) if fonts["total"] > 0 else colours["percent"]
        extra["fonts"] = fonts
        note = (
            "Static check of the named files only; judges colours and font families for style scope. "
            "Text and markup classes are not judged."
        )
    elif scope == "component":
        file_exists = (len(files_read) > 0) if files_read is not None else bool(code.strip())
        text_ok = text["percent"] == 100 if mode == "exact" else text["percent"] >= 90
        ok = file_exists and text_ok
        judged = ["text", "file"]
        score = text["percent"] if file_exists else 0
        extra["fileExists"] = file_exists
        note = (
            "Static check of the named component file(s) only; checks that the component file exists and "
            "the selected subtree's text is found (computed values with digits are excluded in guide mode)."
        )
    else:
        # screen or part (design_facts already narrowed to target_node for part).
        if mode == "exact":
            ok = text["percent"] == 100 and colours["percent"] == 100 and classes["percent"] == 100
            judged = ["text", "colours", "classes"]
            score = min(text["percent"], colours["percent"], classes["percent"])
        else:
            ok = text["percent"] >= 90
            judged = ["text"]
            score = text["percent"]
        note = (
            "Static check of the named files only; it does not render the page. "
            + ("Everything from the mock must be found." if mode == "exact" else
               "Only text is judged; colours and classes are listed for information, "
               "because guide mode maps them onto the project's own tokens and components.")
        )

    report: dict[str, Any] = {
        "scope": scope,
        "mode": mode,
        "ok": ok,
        "score": score,
        "judged": judged,
        "text": text,
        "colours": colours,
        "classes": classes,
        **extra,
        "note": note,
    }
    if target_node:
        report["node"] = target_node
    return report


def fidelity_brief(report: dict[str, Any]) -> dict[str, Any]:
    """The small part of a report that is stored on the frame and sent to the app."""
    brief: dict[str, Any] = {
        "mode": report["mode"],
        "ok": bool(report["ok"]),
        "score": int(report["score"]),
        "text": int(report["text"]["percent"]),
        "colours": int(report["colours"]["percent"]),
        "classes": int(report["classes"]["percent"]),
    }
    if report.get("scope") and report["scope"] != DEFAULT_BUILD_SCOPE:
        brief["scope"] = report["scope"]
    return brief


def summarize_changes(log_entries: list[dict[str, Any]], frame_id: str, since_version: int) -> list[dict[str, Any]]:
    """Ops applied to `frame_id` after `since_version`, reduced to what a code update needs (max 40 rows)."""
    rows: list[dict[str, Any]] = []
    for entry in log_entries:
        if entry.get("kind") != "ops" or entry.get("frame") != frame_id:
            continue
        if int(entry.get("version") or 0) <= since_version:
            continue
        for op in entry.get("ops") or []:
            if not isinstance(op, dict):
                continue
            row: dict[str, Any] = {"op": op.get("op"), "version": int(entry.get("version") or 0)}
            for key in ("node", "anchor", "position"):
                if isinstance(op.get(key), str):
                    row[key] = op[key]
            if isinstance(op.get("text"), str):
                row["text"] = op["text"][:120]
            if isinstance(op.get("html"), str):
                ids = re.findall(ID_ATTR + r'="([^"]+)"', op["html"])
                if ids:
                    row["newNodes"] = ids[:8]
            rows.append(row)
            if len(rows) >= 40:
                return rows
    return rows
