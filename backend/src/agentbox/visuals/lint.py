"""Static security and quality linter for interactive chat visuals."""
from __future__ import annotations

import html
import re
from typing import Any

from .store import MAX_CODE_BYTES, MAX_TOTAL_DOC_BYTES, measure_doc_bytes

ALLOWED_LIBS = frozenset({"chart", "d3", "katex"})
_LIB_ALIASES = {"chart.js": "chart", "chartjs": "chart"}

_ALLOWED_XMLNS = frozenset({
    "http://www.w3.org/2000/svg",
    "https://www.w3.org/2000/svg",
    "http://www.w3.org/1999/xlink",
    "https://www.w3.org/1999/xlink",
    "http://www.w3.org/1999/xhtml",
    "http://www.w3.org/1998/Math/MathML",
})

_SCRIPT_TAG_RE = re.compile(r"<script\b([^>]*)>([\s\S]*?)</script>", re.I)
_STYLE_TAG_RE = re.compile(r"<style\b[^>]*>([\s\S]*?)</style>", re.I)
_ATTR_SRC_RE = re.compile(r"""\bsrc\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.I)
_ATTR_TYPE_RE = re.compile(r"""\btype\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.I)
_ATTR_ID_RE = re.compile(r"""\bid\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.I)
_ATTR_FOR_RE = re.compile(r"""\bfor\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.I)
_ATTR_STYLE_RE = re.compile(r"""\bstyle\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
_INLINE_HANDLER_RE = re.compile(r"""\bon[a-z]+\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
_LINK_HREF_RE = re.compile(r"""<link\b[^>]*\bhref\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.I)

# External URL patterns.
_HTTP_URL_RE = re.compile(r"""https?://[^\s"'`<>)\]]+""", re.I)
_XMLNS_URL_RE = re.compile(r"""\bxmlns(?::[a-z0-9_-]+)?\s*=\s*["'](https?://[^"']+)["']""", re.I)
_PROTO_REL_ATTR_RE = re.compile(
    r"""\b(?:src|href|action|formaction|poster|data|xlink:href|srcset)\s*=\s*["']?\s*//[a-z0-9]""",
    re.I,
)
_CSS_URL_EXTERNAL_RE = re.compile(r"""url\(\s*["']?\s*(?:https?:)?//""", re.I)
_JS_PROTO_REL_STR_RE = re.compile(r"""["'`]//[a-z0-9][a-z0-9.-]*\.[a-z]{2,}(?:[/:?#]|["'`])""", re.I)

# Forbidden JS APIs (blocking).
_JS_BLOCKING_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "no-fetch",
        re.compile(r"\bfetch\s*\(|\b(?:window|globalThis|self)\s*\.\s*fetch\b"),
        "External network calls via fetch() are forbidden; embed data in <script type=\"application/json\" id=\"bf-data\"> instead.",
    ),
    (
        "no-xhr",
        re.compile(r"\bXMLHttpRequest\b"),
        "XMLHttpRequest is forbidden inside visuals.",
    ),
    (
        "no-websocket",
        re.compile(r"\bWebSocket\b"),
        "WebSocket is forbidden inside visuals.",
    ),
    (
        "no-eventsource",
        re.compile(r"\bEventSource\b"),
        "EventSource is forbidden inside visuals.",
    ),
    (
        "no-sendbeacon",
        re.compile(r"\bnavigator\s*\.\s*sendBeacon\b|\bsendBeacon\s*\("),
        "navigator.sendBeacon is forbidden inside visuals.",
    ),
    (
        "no-dynamic-import",
        re.compile(r"(?<![.\w$])import\s*\("),
        "Dynamic import() is forbidden; use <script src=\"bf-lib:chart|d3|katex\"></script>.",
    ),
    (
        "no-eval",
        re.compile(r"(?<![.\w$])eval\s*\(|\b(?:window|globalThis|self)\s*\.\s*eval\b"),
        "eval() is forbidden inside visuals.",
    ),
    (
        "no-new-function",
        re.compile(r"\bnew\s+Function\s*\(|\b(?:window|globalThis|self)\s*\.\s*Function\s*\("),
        "new Function() is forbidden inside visuals.",
    ),
    (
        "no-cookie",
        re.compile(r"\bdocument\s*\.\s*cookie\b"),
        "document.cookie access is forbidden inside visuals.",
    ),
    (
        "no-localstorage",
        re.compile(r"\blocalStorage\b"),
        "localStorage is forbidden; persist widget state with bf.state.get() / bf.state.set().",
    ),
    (
        "no-parent-top",
        re.compile(
            r"(?<![.\w$])(?:top|parent)\s*(?:\.|\[)|\b(?:window|globalThis|self)\s*\.\s*(?:top|parent)\b"
        ),
        "Direct top./parent. access is forbidden; communicate only through the window.bf bridge.",
    ),
)

# Warning helpers.
_CSS_COMMENT_RE = re.compile(r"/\*[\s\S]*?\*/")
_CSS_ROOT_BLOCK_RE = re.compile(r"(?::root|\[data-theme[^\]]*\])\s*\{[^}]*\}", re.I)
_CSS_CUSTOM_PROP_RE = re.compile(r"--[a-z0-9_-]+\s*:[^;{}]+;?", re.I)
_COLOR_LITERAL_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?)\s*\([^)]*\)", re.I)
_FONT_FAMILY_RE = re.compile(r"font-family\s*:\s*([^;{}]+)", re.I)
_BAD_VIET_FIRST_FONTS = frozenset({
    "georgia",
    "times new roman",
    "times",
    "garamond",
    "palatino",
    "serif",
})
_INPUT_RANGE_RE = re.compile(r"""<input\b[^>]*\btype\s*=\s*(?:"range"|'range'|range\b)[^>]*>""", re.I)
_LABEL_BLOCK_RE = re.compile(r"<label\b([^>]*)>([\s\S]*?)</label>", re.I)
_CHART_NEW_RE = re.compile(r"\bnew\s+(?:window\.)?Chart\s*\(", re.I)
_CHART_NON_AXIS_TYPE_RE = re.compile(r"""\btype\s*:\s*['"](?:pie|doughnut|polarArea|radar)['"]""", re.I)
_CHART_SCALES_TITLE_RE = re.compile(r"\bscales\s*:\s*\{[\s\S]*?\btitle\s*:\s*\{[\s\S]*?\btext\s*:", re.I)
_CHART_MAINTAIN_ASPECT_FALSE_RE = re.compile(
    r"""(?:['"]?maintainAspectRatio['"]?\s*:\s*false\b|\bmaintainAspectRatio\s*=\s*false\b)"""
)
_SVG_TAG_TOKEN_RE = re.compile(r"</?svg\b[^>]*>", re.I)
_ATTR_VIEWBOX_RE = re.compile(r"""\bviewBox\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.I)
_SVG_FONT_SIZE_ATTR_RE = re.compile(r"""(?<![-\w])font-size\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.I)
_PX_NUMBER_RE = re.compile(r"^(\d+(?:\.\d+)?)(?:\s*px)?$", re.I)
_CSS_FONT_SIZE_PX_RE = re.compile(r"(?<![-\w])font-size\s*:\s*(\d+(?:\.\d+)?)\s*px\b", re.I)
_HTML_COMMENT_RE = re.compile(r"<!--[\s\S]*?-->")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_JS_COMMENT_LINE_RE = re.compile(r"(?m)//[^\n]*")
_JS_COMMENT_BLOCK_RE = re.compile(r"/\*[\s\S]*?\*/")


def _attr_val(match: re.Match[str] | None) -> str:
    if not match:
        return ""
    for group in match.groups():
        if group is not None:
            return group.strip()
    return ""


def _strip_js_comments(js: str) -> str:
    # Preserve string literals while stripping /* */ and // comments so // in URLs inside strings stays inspectable.
    out: list[str] = []
    i, n = 0, len(js)
    while i < n:
        ch = js[i]
        if ch in ("'", '"', "`"):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                c = js[i]
                out.append(c)
                if c == "\\" and i + 1 < n:
                    i += 1
                    out.append(js[i])
                elif c == quote:
                    i += 1
                    break
                i += 1
        elif ch == "/" and i + 1 < n and js[i + 1] == "/":
            i += 2
            while i < n and js[i] != "\n":
                i += 1
        elif ch == "/" and i + 1 < n and js[i + 1] == "*":
            end = js.find("*/", i + 2)
            i = n if end < 0 else end + 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def extract_libs(code: str) -> tuple[list[str], list[str], list[str]]:
    """Return `(valid_libs, unknown_libs, external_script_srcs)` declared on `<script src=...>` tags."""
    valid: list[str] = []
    unknown: list[str] = []
    external: list[str] = []
    for match in _SCRIPT_TAG_RE.finditer(code):
        attrs = match.group(1) or ""
        src = _attr_val(_ATTR_SRC_RE.search(attrs))
        if not src:
            continue
        if src.lower().startswith("bf-lib:"):
            raw_name = src.split(":", 1)[1].strip().lower()
            name = _LIB_ALIASES.get(raw_name, raw_name)
            if name in ALLOWED_LIBS:
                if name not in valid:
                    valid.append(name)
            elif raw_name not in unknown:
                unknown.append(raw_name or "(empty)")
        else:
            external.append(src)
    return valid, unknown, external


def _is_bf_data_script(attrs: str) -> bool:
    script_type = _attr_val(_ATTR_TYPE_RE.search(attrs)).lower()
    script_id = _attr_val(_ATTR_ID_RE.search(attrs))
    return script_type == "application/json" and script_id == "bf-data"


def _extract_js_segments(code: str) -> list[str]:
    segments: list[str] = []
    for match in _SCRIPT_TAG_RE.finditer(code):
        attrs = match.group(1) or ""
        if _attr_val(_ATTR_SRC_RE.search(attrs)):
            continue
        script_type = _attr_val(_ATTR_TYPE_RE.search(attrs)).lower()
        if script_type in ("application/json", "application/ld+json", "text/plain"):
            continue
        body = match.group(2) or ""
        if body.strip():
            segments.append(body)
    for match in _INLINE_HANDLER_RE.finditer(code):
        body = match.group(1) if match.group(1) is not None else (match.group(2) or "")
        if body.strip():
            segments.append(body)
    return segments


def _strip_bf_data_blocks(code: str) -> str:
    def repl(match: re.Match[str]) -> str:
        return "" if _is_bf_data_script(match.group(1) or "") else match.group(0)
    return _SCRIPT_TAG_RE.sub(repl, code)


def _check_external_urls(code: str, js_code: str, errors: list[dict[str, str]]) -> None:
    # Remove safe W3C xmlns attributes before scanning for http(s)://.
    def drop_safe_xmlns(match: re.Match[str]) -> str:
        return "" if match.group(1) in _ALLOWED_XMLNS else match.group(0)

    cleaned = _XMLNS_URL_RE.sub(drop_safe_xmlns, _strip_bf_data_blocks(code))
    if _CSS_URL_EXTERNAL_RE.search(cleaned):
        errors.append({
            "rule": "external-url",
            "msg": "External CSS url(http.../...) references are forbidden; use inline SVG, data URIs, or CSS tokens.",
        })
    http_hits = [m.group(0) for m in _HTTP_URL_RE.finditer(cleaned) if m.group(0) not in _ALLOWED_XMLNS]
    if http_hits:
        errors.append({
            "rule": "external-url",
            "msg": f"External URLs are forbidden inside visuals (found {http_hits[0][:80]}).",
        })
    if _PROTO_REL_ATTR_RE.search(cleaned) or _JS_PROTO_REL_STR_RE.search(js_code):
        errors.append({
            "rule": "external-url",
            "msg": "Protocol-relative URLs (//host/...) are forbidden inside visuals.",
        })
    if _LINK_HREF_RE.search(cleaned):
        errors.append({
            "rule": "external-link",
            "msg": "<link href=...> tags are forbidden; use BoxFox CSS tokens or inline <style>.",
        })


def _root_svg_viewbox_widths(markup: str) -> list[float]:
    widths: list[float] = []
    depth = 0
    for match in _SVG_TAG_TOKEN_RE.finditer(markup):
        tag = match.group(0)
        if tag.startswith("</"):
            if depth > 0:
                depth -= 1
            continue
        self_closing = tag.rstrip().endswith("/>")
        if depth == 0:
            vb = _attr_val(_ATTR_VIEWBOX_RE.search(tag))
            if vb:
                parts = [p for p in re.split(r"[\s,]+", vb.strip()) if p]
                if len(parts) >= 4:
                    try:
                        widths.append(float(parts[2]))
                    except ValueError:
                        pass
        if not self_closing:
            depth += 1
    return widths


def _collect_font_sizes(markup: str, css_no_comments: str) -> list[float]:
    sizes: list[float] = []
    for match in _SVG_FONT_SIZE_ATTR_RE.finditer(markup):
        raw = _attr_val(match)
        num = _PX_NUMBER_RE.fullmatch(raw)
        if num:
            sizes.append(float(num.group(1)))
    if css_no_comments:
        for match in _CSS_FONT_SIZE_PX_RE.finditer(css_no_comments):
            sizes.append(float(match.group(1)))
    return sizes


def _visible_text_len(code: str) -> int:
    cleaned = _SCRIPT_TAG_RE.sub(" ", code)
    cleaned = _STYLE_TAG_RE.sub(" ", cleaned)
    cleaned = _HTML_COMMENT_RE.sub(" ", cleaned)
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    cleaned = html.unescape(cleaned)
    return len(_WS_RE.sub(" ", cleaned).strip())


def _check_warnings(code: str, title: str | None, libs: list[str], js_code: str) -> list[dict[str, str]]:
    warnings: list[dict[str, str]] = []
    if not isinstance(title, str) or not title.strip() or title.strip().lower() in ("untitled", "visual", "chart"):
        warnings.append({
            "rule": "missing-title",
            "msg": "Provide a descriptive title for the visual.",
        })

    # Hard-coded colours in <style> or inline style="..." (outside token definitions).
    css_chunks = [m.group(1) or "" for m in _STYLE_TAG_RE.finditer(code)]
    css_chunks += [m.group(1) if m.group(1) is not None else (m.group(2) or "") for m in _ATTR_STYLE_RE.finditer(code)]
    joined_css = "\n".join(css_chunks)
    no_comments = _CSS_COMMENT_RE.sub("", joined_css) if joined_css else ""
    if joined_css:
        no_root = _CSS_ROOT_BLOCK_RE.sub("", no_comments)
        no_custom_props = _CSS_CUSTOM_PROP_RE.sub("", no_root)
        color_hits = _COLOR_LITERAL_RE.findall(no_custom_props)
        if color_hits:
            warnings.append({
                "rule": "hardcoded-colors",
                "msg": f"Found {len(color_hits)} hard-coded colour value(s); prefer BoxFox var(--bf-...) tokens so light and dark themes stay legible.",
            })

        # Vietnamese-unsafe serif-first font stack (mirroring design_mock/lint.py font-fallback rule).
        for fm in _FONT_FAMILY_RE.finditer(no_comments):
            raw_stack = fm.group(1)
            if "var(" in raw_stack:
                continue
            families = [part.strip().strip("'\"").lower() for part in raw_stack.split(",") if part.strip()]
            if families and families[0] in _BAD_VIET_FIRST_FONTS:
                warnings.append({
                    "rule": "font-fallback",
                    "msg": f"Font stack starts with '{families[0]}', which renders Vietnamese diacritics poorly; use var(--bf-font-sans) or a sans-serif stack.",
                })
                break

    # Small text or oversized root viewBox that shrinks text below 11px in chat.
    markup_no_data = _HTML_COMMENT_RE.sub("", _strip_bf_data_blocks(code))
    font_sizes = _collect_font_sizes(markup_no_data, no_comments)
    viewbox_widths = _root_svg_viewbox_widths(markup_no_data)
    if any(s < 11 for s in font_sizes) or (
        any(w > 900 for w in viewbox_widths) and font_sizes and max(font_sizes) < 14
    ):
        warnings.append({
            "rule": "small-text",
            "msg": "Text renders below 11px in chat; use viewBox width ≈ 720 and font-size ≥ 11.",
        })

    # Chart.js aspect ratio & axis labels (best-effort for Cartesian charts).
    if "chart" in libs and not _CHART_MAINTAIN_ASPECT_FALSE_RE.search(js_code):
        warnings.append({
            "rule": "chart-aspect",
            "msg": "Wrap the canvas in a fixed-height div (240–380px) and set maintainAspectRatio:false.",
        })
    if "chart" in libs and _CHART_NEW_RE.search(js_code):
        if not _CHART_NON_AXIS_TYPE_RE.search(js_code) and not _CHART_SCALES_TITLE_RE.search(js_code):
            warnings.append({
                "rule": "chart-axis-labels",
                "msg": "Chart.js chart appears to be missing axis title labels (scales.x.title.text / scales.y.title.text).",
            })

    # Range inputs without a visible label or value display.
    ranges = list(_INPUT_RANGE_RE.finditer(code))
    if ranges:
        label_fors = {
            _attr_val(_ATTR_FOR_RE.search(m.group(1) or ""))
            for m in _LABEL_BLOCK_RE.finditer(code)
            if _attr_val(_ATTR_FOR_RE.search(m.group(1) or ""))
        }
        wrapped_spans = [(m.start(), m.end()) for m in _LABEL_BLOCK_RE.finditer(code)]
        has_output_display = bool(
            re.search(r"<output\b|class\s*=\s*['\"][^'\"]*\b(?:val|value|readout|bf-val)\b|id\s*=\s*['\"][^'\"]*(?:val|out|readout|display)", code, re.I)
        )
        missing_label = 0
        for rm in ranges:
            tag = rm.group(0)
            rid = _attr_val(_ATTR_ID_RE.search(tag))
            has_aria = bool(re.search(r"\baria-label(?:ledby)?\s*=", tag, re.I))
            in_label = any(start <= rm.start() and rm.end() <= end for start, end in wrapped_spans)
            if not (has_aria or in_label or (rid and rid in label_fors)):
                missing_label += 1
        if missing_label > 0 or not has_output_display:
            warnings.append({
                "rule": "range-label",
                "msg": "Every range slider (<input type=\"range\">) should have a visible <label> and live numeric value readout (<output>).",
            })

    # Dense prose or large tables inside the visual instead of the chat reply.
    if _visible_text_len(code) > 2500:
        warnings.append({
            "rule": "dense-visual",
            "msg": "Move long explanations and tables into the chat reply.",
        })

    return warnings


def lint_visual(code: Any, *, title: str | None = None) -> dict[str, Any]:
    """Run static security + quality checks on visual HTML/SVG code.

    Returns `{"ok": bool, "libs": [...], "errors": [...], "warnings": [...]}`.
    """
    errors: list[dict[str, str]] = []
    if not isinstance(code, str) or not code.strip():
        return {
            "ok": False,
            "libs": [],
            "errors": [{"rule": "empty-code", "msg": "Visual code must be a non-empty HTML or SVG string."}],
            "warnings": [],
        }

    code_bytes, total_bytes = measure_doc_bytes(code)
    if code_bytes > MAX_CODE_BYTES:
        errors.append({
            "rule": "code-size",
            "msg": f"Visual code ({code_bytes} bytes) exceeds the {MAX_CODE_BYTES // 1024} KB limit.",
        })
    if total_bytes > MAX_TOTAL_DOC_BYTES:
        errors.append({
            "rule": "doc-size",
            "msg": f"Visual total document ({total_bytes} bytes) exceeds the {MAX_TOTAL_DOC_BYTES // (1024 * 1024)} MB limit.",
        })

    libs, unknown_libs, external_srcs = extract_libs(code)
    for bad in unknown_libs:
        errors.append({
            "rule": "unknown-lib",
            "msg": f"Unknown visual library 'bf-lib:{bad}'. Allowed: {', '.join(sorted(ALLOWED_LIBS))}.",
        })
    for src in external_srcs:
        errors.append({
            "rule": "external-script",
            "msg": f"External <script src=\"{src[:80]}\"> is forbidden; only bf-lib:chart, bf-lib:d3, bf-lib:katex are allowed.",
        })

    js_raw = "\n".join(_extract_js_segments(code))
    js_clean = _strip_js_comments(js_raw)

    _check_external_urls(code, js_clean, errors)

    seen_rules = {e["rule"] for e in errors}
    for rule, pattern, msg in _JS_BLOCKING_RULES:
        if rule not in seen_rules and pattern.search(js_clean):
            errors.append({"rule": rule, "msg": msg})
            seen_rules.add(rule)

    warnings = _check_warnings(code, title, libs, js_clean)
    return {
        "ok": len(errors) == 0,
        "libs": libs,
        "errors": errors,
        "warnings": warnings,
    }
