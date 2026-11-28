"""`mock_lint`: static layout/accessibility checks over a stored frame (HTML + composed head CSS, no rendering).

The resolver understands simple selectors (tag, .class, #id, [attr], :root, `*`) joined by descendant or child
combinators, inline styles, `!important`, CSS variables and inheritance, and composites translucent backgrounds.
Anything it cannot be sure of (other pseudo-classes, sibling combinators, gradients, images, opacity/filters,
positioned overlays, @media rules) makes it skip that check rather than guess.
"""
from __future__ import annotations

from collections import Counter
import colorsys
import re
from typing import Any
import unicodedata

from lxml import html as lxml_html

from .ops import ID_ATTR, _is_element

MAX_ISSUES = 12
MAX_EDIT_ISSUES = 3
MAX_DRIFT = 5
MIN_TAP = 44.0
MIN_FONT = 12.0
MIN_SLIDE_FONT = 20.0
MAX_SLIDE_WORDS = 80
EDIT_LINT_MAX_BATCH = 30 * 1024
EDIT_LINT_MAX_FRAME = 300 * 1024
NOTE = "Static check of the declared HTML/CSS (nothing is rendered); only cases it is sure about are reported."
SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}

_UNSURE = object()
_IMAGE = object()
_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
_COMPOUND_TOKEN_RE = re.compile(r"\*|[A-Za-z][\w-]*|#[\w-]+|\.[\w-]+|\[[^\]]*\]|::?[\w-]+(?:\([^)]*\))?")
_ATTR_SEL_RE = re.compile(r"""^\[\s*([\w:-]+)\s*(?:([~|^$*]?=)\s*(?:"([^"]*)"|'([^']*)'|([^\]\s]*)))?\s*\]$""")
_STATE_PSEUDOS = frozenset({
    "hover", "focus", "active", "focus-visible", "focus-within", "visited", "target", "checked", "disabled",
    "invalid", "placeholder-shown", "autofill",
})
_PSEUDO_ELEMENTS = frozenset({"before", "after", "placeholder", "selection", "marker", "first-line", "first-letter",
                              "backdrop", "file-selector-button"})
_HEX_RE = re.compile(r"#([0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})\b")
_FUNC_COLOR_RE = re.compile(r"\b(rgba?|hsla?)\(\s*([^)]*)\)", re.I)
_NAMED = {
    "white": (255, 255, 255), "black": (0, 0, 0), "red": (255, 0, 0), "green": (0, 128, 0), "blue": (0, 0, 255),
    "gray": (128, 128, 128), "grey": (128, 128, 128), "silver": (192, 192, 192), "yellow": (255, 255, 0),
    "orange": (255, 165, 0), "purple": (128, 0, 128), "navy": (0, 0, 128), "teal": (0, 128, 128),
    "maroon": (128, 0, 0), "olive": (128, 128, 0), "lime": (0, 255, 0), "aqua": (0, 255, 255),
    "fuchsia": (255, 0, 255), "pink": (255, 192, 203), "brown": (165, 42, 42), "lightgray": (211, 211, 211),
    "lightgrey": (211, 211, 211), "darkgray": (169, 169, 169), "darkgrey": (169, 169, 169),
    "whitesmoke": (245, 245, 245), "gainsboro": (220, 220, 220), "dimgray": (105, 105, 105),
}
_NAMED_RE = re.compile(r"(?<![\w#-])(" + "|".join(sorted(_NAMED, key=len, reverse=True)) + r"|transparent)(?![\w-])", re.I)
_LEN_RE = re.compile(r"^(-?\d*\.?\d+)(px|rem|em|%)?$")
_UA_FONT_EM = {"h1": 2.0, "h2": 1.5, "h3": 1.17, "h4": 1.0, "h5": 0.83, "h6": 0.67, "small": 0.83}
_BOLD_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6", "b", "strong", "th"})
_CONTROLS = frozenset({"button", "input", "select", "textarea"})
_INLINE_TEXT_TAGS = frozenset({"span", "b", "strong", "em", "i", "small", "u", "br"})
_SKIP_TEXT_TAGS = frozenset({"script", "style", "svg", "title", "option", "noscript", "head"})
_VIET_TONE_RE = re.compile(r"[\u1ea0-\u1ef9]")
_BAD_VIET_FALLBACKS = frozenset({"georgia", "times new roman", "times", "garamond", "palatino"})
_SYSTEM_FONTS = frozenset({
    "system-ui", "-apple-system", "blinkmacsystemfont",
    "ui-sans-serif", "ui-serif", "ui-monospace", "serif", "sans-serif", "monospace",
    "segoe ui", "arial", "helvetica", "helvetica neue", "tahoma", "verdana", "trebuchet ms",
    "calibri", "roboto", "noto sans", "dejavu sans", "liberation sans",
    "sf pro", "sf pro text", "sf pro display",
    "georgia", "times new roman", "times", "garamond", "palatino", "cambria",
    "noto serif", "dejavu serif", "liberation serif",
    "consolas", "courier new", "courier", "menlo", "monaco", "sf mono",
    "dejavu sans mono", "liberation mono",
})


# ---------------------------------------------------------------- CSS parsing

def _parse_decls(text: str) -> list[tuple[str, str, bool]]:
    out = []
    for part in text.split(";"):
        if ":" not in part:
            continue
        prop, value = part.split(":", 1)
        prop = prop.strip()
        if not prop.startswith("--"):
            prop = prop.lower()
        value = value.strip()
        important = False
        if value.lower().endswith("!important"):
            important = True
            value = value[: -len("!important")].strip()
        if prop and value:
            out.append((prop, value, important))
    return out


def _parse_css(css: str, out: list[tuple[str, list[tuple[str, str, bool]]]]) -> None:
    """Append (selector text, decls) for every plain rule; recurse into @layer/@supports, skip other at-rules."""
    css = _COMMENT_RE.sub("", css)
    idx, n = 0, len(css)
    while idx < n:
        brace = css.find("{", idx)
        if brace < 0:
            return
        prelude = css[idx:brace].strip()
        depth, end = 0, brace
        while end < n:
            if css[end] == "{":
                depth += 1
            elif css[end] == "}":
                depth -= 1
                if depth == 0:
                    break
            end += 1
        block = css[brace + 1: end]
        if prelude.startswith("@"):
            if re.match(r"@(layer|supports)\b", prelude):
                _parse_css(block, out)
        else:
            # A stray `;`-terminated statement (e.g. @import) before the selector.
            prelude = prelude.rsplit(";", 1)[-1].strip()
            if prelude:
                out.append((prelude, _parse_decls(block)))
        idx = end + 1


class _Selector:
    __slots__ = ("compounds", "combinators", "spec", "unsure", "key_kind", "key")

    def __init__(self) -> None:
        self.compounds: list[dict[str, Any]] = []
        self.combinators: list[str] = []
        self.spec = (0, 0, 0)
        self.unsure = False
        self.key_kind = "*"
        self.key = ""


def _parse_compound(text: str, sel: _Selector) -> dict[str, Any] | None:
    """Parse one compound; None when the rule never applies at rest (state pseudo-class or pseudo-element)."""
    comp: dict[str, Any] = {"tag": None, "ids": [], "classes": [], "attrs": []}
    pos = 0
    ids = classes = tags = 0
    while pos < len(text):
        m = _COMPOUND_TOKEN_RE.match(text, pos)
        if not m:
            sel.unsure = True
            return comp
        tok = m.group(0)
        pos = m.end()
        if tok == "*":
            continue
        if tok.startswith("#"):
            comp["ids"].append(tok[1:])
            ids += 1
        elif tok.startswith("."):
            comp["classes"].append(tok[1:])
            classes += 1
        elif tok.startswith("["):
            am = _ATTR_SEL_RE.match(tok)
            if not am:
                sel.unsure = True
            else:
                value = next((g for g in am.group(3, 4, 5) if g is not None), None)
                if am.group(2) not in (None, "="):
                    sel.unsure = True
                comp["attrs"].append((am.group(1).lower(), value))
            classes += 1
        elif tok.startswith("::"):
            return None
        elif tok.startswith(":"):
            name = tok[1:].split("(", 1)[0].lower()
            if name in _PSEUDO_ELEMENTS:
                return None
            if name in _STATE_PSEUDOS:
                return None
            if name == "root":
                comp["tag"] = "html"
                classes += 1
            else:
                sel.unsure = True
                classes += 1
        else:
            comp["tag"] = tok.lower()
            tags += 1
    sel.spec = (sel.spec[0] + ids, sel.spec[1] + classes, sel.spec[2] + tags)
    return comp


def _parse_selector(text: str) -> _Selector | None:
    sel = _Selector()
    tokens = re.sub(r"\s*([>+~])\s*", r" \1 ", text.strip()).split()
    expect_compound = True
    for tok in tokens:
        if tok in (">", "+", "~"):
            if expect_compound:
                return None
            sel.combinators.append(tok)
            if tok != ">":
                sel.unsure = True
            expect_compound = True
            continue
        if not expect_compound:
            sel.combinators.append(" ")
        comp = _parse_compound(tok, sel)
        if comp is None:
            return None
        sel.compounds.append(comp)
        expect_compound = False
    if not sel.compounds or expect_compound:
        return None
    subject = sel.compounds[-1]
    if subject["ids"]:
        sel.key_kind, sel.key = "id", subject["ids"][0]
    elif subject["classes"]:
        sel.key_kind, sel.key = "class", subject["classes"][0]
    elif subject["tag"]:
        sel.key_kind, sel.key = "tag", subject["tag"]
    return sel


def _match_compound(el: Any, comp: dict[str, Any]) -> bool:
    if comp["tag"] and el.tag.lower() != comp["tag"]:
        return False
    if comp["ids"] and any(el.attrib.get("id") != i for i in comp["ids"]):
        return False
    if comp["classes"]:
        have = set((el.attrib.get("class") or "").split())
        if not set(comp["classes"]) <= have:
            return False
    for name, value in comp["attrs"]:
        if name not in el.attrib or (value is not None and el.attrib.get(name) != value):
            return False
    return True


def _match(el: Any, sel: _Selector, idx: int | None = None) -> bool:
    idx = len(sel.compounds) - 1 if idx is None else idx
    if not _match_compound(el, sel.compounds[idx]):
        return False
    if idx == 0:
        return True
    comb = sel.combinators[idx - 1]
    parent = el.getparent()
    if comb == ">":
        return parent is not None and _is_element(parent) and _match(parent, sel, idx - 1)
    if comb == " ":
        while parent is not None and _is_element(parent):
            if _match(parent, sel, idx - 1):
                return True
            parent = parent.getparent()
        return False
    # Sibling combinators: only the subject is checked; the selector is marked unsure.
    return True


# ---------------------------------------------------------------- colours and lengths

def _clamp(v: float) -> float:
    return max(0.0, min(255.0, v))


def _parse_num(tok: str, scale: float = 255.0) -> float | None:
    tok = tok.strip()
    try:
        if tok.endswith("%"):
            return float(tok[:-1]) / 100.0 * scale
        return float(tok)
    except ValueError:
        return None


def parse_color(text: str) -> tuple[float, float, float, float] | None:
    """A single colour value (hex, rgb[a], hsl[a], named, transparent) as RGBA floats; None when not one."""
    t = text.strip().lower()
    if t == "transparent":
        return (0.0, 0.0, 0.0, 0.0)
    if t in _NAMED:
        r, g, b = _NAMED[t]
        return (float(r), float(g), float(b), 1.0)
    m = _HEX_RE.fullmatch(t)
    if m:
        h = m.group(1)
        if len(h) in (3, 4):
            h = "".join(c * 2 for c in h)
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        a = int(h[6:8], 16) / 255.0 if len(h) == 8 else 1.0
        return (float(r), float(g), float(b), a)
    m = _FUNC_COLOR_RE.fullmatch(t)
    if m:
        parts = [p for p in re.split(r"[\s,/]+", m.group(2).strip()) if p]
        if len(parts) not in (3, 4):
            return None
        alpha = _parse_num(parts[3], 1.0) if len(parts) == 4 else 1.0
        if alpha is None:
            return None
        if m.group(1).startswith("rgb"):
            vals = [_parse_num(p) for p in parts[:3]]
            if any(v is None for v in vals):
                return None
            return (_clamp(vals[0]), _clamp(vals[1]), _clamp(vals[2]), max(0.0, min(1.0, alpha)))
        try:
            hue = float(parts[0].replace("deg", "")) / 360.0
            sat = float(parts[1].rstrip("%")) / 100.0
            light = float(parts[2].rstrip("%")) / 100.0
        except ValueError:
            return None
        r, g, b = colorsys.hls_to_rgb(hue % 1.0, max(0.0, min(1.0, light)), max(0.0, min(1.0, sat)))
        return (r * 255.0, g * 255.0, b * 255.0, max(0.0, min(1.0, alpha)))
    return None


def find_colors(text: str) -> list[str]:
    """Every literal colour token in a CSS value (hex, rgb/hsl functions, named)."""
    found = [m.group(0) for m in _HEX_RE.finditer(text)]
    found += [m.group(0) for m in _FUNC_COLOR_RE.finditer(text)]
    found += [m.group(0) for m in _NAMED_RE.finditer(text) if m.group(0).lower() != "transparent"]
    return found


def color_key(rgba: tuple[float, float, float, float]) -> str:
    r, g, b, a = (round(rgba[0]), round(rgba[1]), round(rgba[2]), rgba[3])
    return f"#{r:02x}{g:02x}{b:02x}" if a >= 0.999 else f"rgba({r},{g},{b},{round(a, 2):g})"


def _blend(top: tuple[float, ...], bottom: tuple[float, ...]) -> tuple[float, float, float, float]:
    a = top[3]
    return (top[0] * a + bottom[0] * (1 - a), top[1] * a + bottom[1] * (1 - a), top[2] * a + bottom[2] * (1 - a), 1.0)


def _luminance(rgb: tuple[float, ...]) -> float:
    def ch(v: float) -> float:
        v = v / 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(rgb[0]) + 0.7152 * ch(rgb[1]) + 0.0722 * ch(rgb[2])


def contrast_ratio(fg: tuple[float, ...], bg: tuple[float, ...]) -> float:
    l1, l2 = _luminance(fg), _luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def _resolve_vars(value: str, variables: dict[str, Any], depth: int = 0) -> str | None:
    """Substitute var(--x[, fallback]); None when a variable is unknown/unsure and has no fallback."""
    if "var(" not in value:
        return value
    if depth > 8:
        return None
    start = value.find("var(")
    pos, level = start + 4, 1
    while pos < len(value) and level:
        if value[pos] == "(":
            level += 1
        elif value[pos] == ")":
            level -= 1
        pos += 1
    if level:
        return None
    inner = value[start + 4: pos - 1]
    name, _, fallback = inner.partition(",")
    name = name.strip()
    sub = variables.get(name)
    if sub is _UNSURE:
        return None
    if sub is None:
        if not fallback.strip():
            return None
        sub = fallback.strip()
    sub = _resolve_vars(str(sub), variables, depth + 1)
    if sub is None:
        return None
    return _resolve_vars(value[:start] + sub + value[pos:], variables, depth + 1)


def _px(value: str, font_size: float | None, root_fs: float, percent_of: float | None = None) -> float | None:
    m = _LEN_RE.match(value.strip().lower())
    if not m:
        return None
    num = float(m.group(1))
    unit = m.group(2)
    if unit == "px" or (unit is None and num == 0):
        return num
    if unit == "rem":
        return num * root_fs
    if unit == "em":
        return num * font_size if font_size is not None else None
    if unit == "%":
        return num / 100.0 * percent_of if percent_of is not None else None
    return None


# ---------------------------------------------------------------- cascade

class _Cascade:
    def __init__(self, doc: Any, css: str) -> None:
        rules: list[tuple[str, list[tuple[str, str, bool]]]] = []
        _parse_css(css, rules)
        self.index: dict[tuple[str, str], list[tuple[_Selector, int, list[tuple[str, str, bool]]]]] = {}
        for order, (prelude, decls) in enumerate(rules):
            if not decls:
                continue
            for part in prelude.split(","):
                sel = _parse_selector(part)
                if sel is not None:
                    self.index.setdefault((sel.key_kind, sel.key), []).append((sel, order, decls))
        self.doc = doc
        # Memo keys use id(el): keep every lxml proxy alive so ids are never reused for another element.
        self._alive = list(doc.iter())
        self._decl: dict[int, tuple[dict[str, Any], dict[str, Any]]] = {}
        self._memo: dict[tuple[str, int], Any] = {}

    def declared(self, el: Any) -> tuple[dict[str, tuple[tuple, str]], dict[str, tuple]]:
        """(winners: prop -> (key, value), unsure: prop -> best key of rules that may or may not apply)."""
        cached = self._decl.get(id(el))
        if cached is not None:
            return cached
        candidates = list(self.index.get(("*", ""), ()))
        candidates += self.index.get(("tag", el.tag.lower()), ())
        if el.attrib.get("id"):
            candidates += self.index.get(("id", el.attrib["id"]), ())
        for cls in set((el.attrib.get("class") or "").split()):
            candidates += self.index.get(("class", cls), ())
        winners: dict[str, tuple[tuple, str]] = {}
        unsure: dict[str, tuple] = {}
        for sel, order, decls in candidates:
            if not _match(el, sel):
                continue
            for prop, value, important in decls:
                key = (important, 0, sel.spec, order)
                if sel.unsure:
                    if prop not in unsure or key > unsure[prop]:
                        unsure[prop] = key
                elif prop not in winners or key > winners[prop][0]:
                    winners[prop] = (key, value)
        for order, (prop, value, important) in enumerate(_parse_decls(el.attrib.get("style") or "")):
            key = (important, 1, (0, 0, 0), order)
            if prop not in winners or key > winners[prop][0]:
                winners[prop] = (key, value)
        self._decl[id(el)] = (winners, unsure)
        return winners, unsure

    def get(self, el: Any, *props: str) -> Any:
        """Winning (prop, value) among `props`, None when none is declared, `_UNSURE` when it may be overridden."""
        winners, unsure = self.declared(el)
        best = None
        for prop in props:
            if prop in winners and (best is None or winners[prop][0] > best[0]):
                best = (winners[prop][0], prop, winners[prop][1])
        for prop in props:
            if prop in unsure and (best is None or unsure[prop] > best[0]):
                return _UNSURE
        return None if best is None else (best[1], best[2])

    def _parent(self, el: Any) -> Any:
        parent = el.getparent()
        return parent if parent is not None and _is_element(parent) else None

    def variables(self, el: Any) -> dict[str, Any]:
        key = ("vars", id(el))
        if key in self._memo:
            return self._memo[key]
        parent = self._parent(el)
        out = dict(self.variables(parent)) if parent is not None else {}
        winners, unsure = self.declared(el)
        for prop, (k, value) in winners.items():
            if prop.startswith("--"):
                out[prop] = value
        for prop, k in unsure.items():
            if prop.startswith("--") and (prop not in winners or k > winners[prop][0]):
                out[prop] = _UNSURE
        self._memo[key] = out
        return out

    def value(self, el: Any, *props: str) -> Any:
        """Declared value with variables resolved: None (not declared), `_UNSURE`, or (prop, text)."""
        got = self.get(el, *props)
        if got is None or got is _UNSURE:
            return got
        resolved = _resolve_vars(got[1], self.variables(el))
        return _UNSURE if resolved is None else (got[0], resolved)

    def root_font(self) -> float:
        key = ("rootfs", 0)
        if key not in self._memo:
            html_el = self.doc
            got = self.value(html_el, "font-size")
            size = 16.0
            if isinstance(got, tuple):
                px = _px(got[1], 16.0, 16.0, 16.0)
                size = px if px is not None else 16.0
            self._memo[key] = size
        return self._memo[key]

    def font_size(self, el: Any) -> float | None:
        key = ("fs", id(el))
        if key in self._memo:
            return self._memo[key]
        parent = self._parent(el)
        parent_fs = self.font_size(parent) if parent is not None else 16.0
        got = self.value(el, "font-size", "font")
        tag = el.tag.lower()
        size: float | None
        if got is _UNSURE:
            size = None
        elif got is None:
            if tag in _CONTROLS:
                size = 13.333
            elif tag in _UA_FONT_EM:
                size = _UA_FONT_EM[tag] * parent_fs if parent_fs is not None else None
            else:
                size = parent_fs
        else:
            prop, text = got
            if prop == "font":
                m = re.search(r"(?:^|\s)(-?\d*\.?\d+(?:px|rem|em|%))(?:\s*/\s*\S+)?\s", text + " ")
                text = m.group(1) if m else ""
            size = _px(text, parent_fs, self.root_font(), parent_fs) if text else None
            if text.lower() in ("inherit", "unset"):
                size = parent_fs
        self._memo[key] = size
        return size

    def font_family(self, el: Any) -> list[str] | None:
        key = ("ff", id(el))
        if key in self._memo:
            return self._memo[key]
        parent = self._parent(el)
        got = self.value(el, "font-family", "font")
        tag = el.tag.lower()
        out: list[str] | None
        if got is _UNSURE:
            out = None
        elif got is None:
            if tag in _CONTROLS:
                out = None
            else:
                out = self.font_family(parent) if parent is not None else None
        else:
            prop, text = got
            if prop == "font":
                m = re.search(r"(?:^|\s)(-?\d*\.?\d+(?:px|rem|em|%))(?:\s*/\s*\S+)?\s+(.+)$", text.strip())
                text = m.group(2) if m else ""
            low = text.strip().lower()
            if not low or low in ("initial", "revert"):
                out = None
            elif low in ("inherit", "unset"):
                out = self.font_family(parent) if parent is not None else None
            else:
                out = _parse_font_stack(text) or None
        self._memo[key] = out
        return out

    def bold(self, el: Any) -> bool | None:
        key = ("bold", id(el))
        if key in self._memo:
            return self._memo[key]
        got = self.value(el, "font-weight")
        parent = self._parent(el)
        if got is _UNSURE:
            out = None
        elif got is None:
            out = True if el.tag.lower() in _BOLD_TAGS else (self.bold(parent) if parent is not None else False)
        else:
            text = got[1].strip().lower()
            if text in ("bold", "bolder"):
                out = True
            elif text in ("normal", "lighter"):
                out = False
            elif text.isdigit():
                out = int(text) >= 700
            else:
                out = self.bold(parent) if parent is not None else False
        self._memo[key] = out
        return out

    def color(self, el: Any) -> tuple[float, ...] | None:
        key = ("color", id(el))
        if key in self._memo:
            return self._memo[key]
        parent = self._parent(el)
        got = self.value(el, "color")
        tag = el.tag.lower()
        out: tuple[float, ...] | None
        if got is _UNSURE:
            out = None
        elif got is None or got[1].strip().lower() in ("inherit", "unset"):
            if got is None and tag == "a" and el.attrib.get("href") is not None:
                out = (0.0, 0.0, 238.0, 1.0)
            elif got is None and tag in _CONTROLS:
                out = None
            else:
                out = self.color(parent) if parent is not None else (0.0, 0.0, 0.0, 1.0)
        elif got[1].strip().lower() == "currentcolor":
            out = self.color(parent) if parent is not None else (0.0, 0.0, 0.0, 1.0)
        else:
            out = parse_color(got[1])
        self._memo[key] = out
        return out

    def background(self, el: Any) -> Any:
        """Own background layer: None (transparent), RGBA, `_IMAGE`, or `_UNSURE`."""
        got = self.value(el, "background", "background-color", "background-image")
        if got is None:
            return _UNSURE if el.tag.lower() in _CONTROLS else None
        if got is _UNSURE:
            return _UNSURE
        prop, text = got
        low = text.strip().lower()
        if prop == "background-image":
            return None if low == "none" else _IMAGE
        if "gradient(" in low or "url(" in low or "image(" in low:
            return _IMAGE
        if low in ("none", "initial", "unset", "transparent"):
            return None
        if low == "currentcolor":
            return self.color(el) or _UNSURE
        if prop == "background-color":
            return parse_color(text) or _UNSURE
        colors = find_colors(text)
        if len(colors) == 1:
            return parse_color(colors[0]) or _UNSURE
        return _UNSURE

    def hidden(self, el: Any) -> bool:
        key = ("hidden", id(el))
        if key in self._memo:
            return self._memo[key]
        got = self.value(el, "display")
        vis = self.value(el, "visibility")
        out = (isinstance(got, tuple) and got[1].strip().lower() == "none") or (
            isinstance(vis, tuple) and vis[1].strip().lower() == "hidden") or "hidden" in el.attrib
        if not out:
            parent = self._parent(el)
            out = self.hidden(parent) if parent is not None else False
        self._memo[key] = out
        return out

    def length(self, el: Any, prop: str, percent_of: float | None = None) -> Any:
        """Declared length in px; None when not declared, `_UNSURE` when not resolvable."""
        got = self.value(el, prop)
        if got is None or got is _UNSURE:
            return got
        px = _px(got[1], self.font_size(el), self.root_font(), percent_of)
        return _UNSURE if px is None else px

    def box_side(self, el: Any, shorthand: str, side: str, default: float = 0.0) -> float | None:
        """padding/border width for one side (top/right/bottom/left) in px; None when unsure."""
        longhand = f"{shorthand}-{side}" if shorthand == "padding" else f"border-{side}-width"
        props = (shorthand, longhand) if shorthand == "padding" else ("border", "border-width", f"border-{side}", longhand)
        got = self.value(el, *props)
        if got is None:
            return default
        if got is _UNSURE:
            return None
        prop, text = got
        fs, rfs = self.font_size(el), self.root_font()
        parts = text.split()
        if prop in ("padding", "border-width"):
            if not 1 <= len(parts) <= 4:
                return None
            idx = {"top": 0, "right": 1, "bottom": 2, "left": 3}[side]
            pick = {1: [0, 0, 0, 0], 2: [0, 1, 0, 1], 3: [0, 1, 2, 1], 4: [0, 1, 2, 3]}[len(parts)][idx]
            return _px(parts[pick], fs, rfs)
        if prop in ("border", f"border-{side}"):
            if text.strip().lower() in ("none", "0"):
                return 0.0
            for part in parts:
                px = _px(part, fs, rfs)
                if px is not None:
                    return px
            return None
        return _px(text, fs, rfs)


# ---------------------------------------------------------------- checks

def _doc_for(frame: dict[str, Any]) -> Any:
    html_attrs = str(frame.get("htmlAttrs") or "")
    body_attrs = str(frame.get("bodyAttrs") or "")
    text = f"<!doctype html><html{html_attrs}><head></head><body{body_attrs}>{frame.get('body') or ''}</body></html>"
    return lxml_html.document_fromstring(text)


def _css_of(frame: dict[str, Any], doc: Any) -> str:
    blocks = re.findall(r"<style[^>]*>(.*?)</style>", str(frame.get("head") or ""), re.S | re.I)
    body = doc.find("body")
    if body is not None:
        blocks += [el.text or "" for el in body.iter("style")]
    return "\n".join(blocks)


def _bf(el: Any) -> str:
    return el.attrib.get(ID_ATTR) or el.tag.lower()


def _parse_font_stack(text: str) -> list[str]:
    out: list[str] = []
    for part in text.split(","):
        name = part.strip()
        if len(name) >= 2 and name[0] == name[-1] and name[0] in ("'", '"'):
            name = name[1:-1].strip()
        if name:
            out.append(name)
    return out


def _own_text(el: Any) -> str:
    parts = [el.text or ""]
    parts.extend(ch.tail or "" for ch in el)
    return "".join(parts)


def _has_viet_tone_marks(text: str) -> bool:
    return bool(_VIET_TONE_RE.search(unicodedata.normalize("NFC", text)))


def _bad_viet_font_fallback(stack: list[str] | None) -> tuple[str, str] | None:
    """Return (requested_font, drawn_font) when the first installed font in the stack draws Vietnamese tone marks badly.

    Covers a web font that falls back to Georgia/Times and a stack that starts with Georgia itself (Windows draws
    stacked marks such as "ố" apart in both). requested_font == drawn_font in the second case.
    """
    if not stack:
        return None
    for family in stack:
        low = family.lower()
        if low in _SYSTEM_FONTS:
            return (stack[0], family) if low in _BAD_VIET_FALLBACKS else None
    return None


def _has_own_text(el: Any) -> bool:
    if (el.text or "").strip():
        return True
    return any((ch.tail or "").strip() for ch in el)


def _in_svg(el: Any) -> bool:
    node = el
    while node is not None and _is_element(node):
        if node.tag.lower() == "svg":
            return True
        node = node.getparent()
    return False


def _backdrop(cas: _Cascade, el: Any) -> tuple[float, ...] | None:
    """The solid colour behind `el` (compositing translucent layers), or None when not sure."""
    layers: list[tuple[float, ...]] = []
    node = el
    positioned = False
    while node is not None and _is_element(node):
        for prop in ("opacity", "filter", "mix-blend-mode", "backdrop-filter"):
            got = cas.value(node, prop)
            if got is _UNSURE:
                return None
            if isinstance(got, tuple):
                low = got[1].strip().lower()
                if prop == "opacity":
                    try:
                        if float(low) < 1:
                            return None
                    except ValueError:
                        return None
                elif low not in ("none", "normal"):
                    return None
        layer = cas.background(node)
        if layer is _UNSURE or layer is _IMAGE:
            return None
        if layer is not None:
            if positioned:
                return None  # A positioned box may sit over something other than its parent.
            layers.append(layer)
            if layer[3] >= 0.999:
                break
        pos = cas.value(node, "position")
        if pos is _UNSURE:
            return None
        if isinstance(pos, tuple) and pos[1].strip().lower() in ("absolute", "fixed", "sticky"):
            positioned = True
        node = node.getparent()
    else:
        layers.append((255.0, 255.0, 255.0, 1.0))
    result: tuple[float, ...] = layers[-1] if layers[-1][3] >= 0.999 else _blend(layers[-1], (255.0, 255.0, 255.0, 1.0))
    for layer in reversed(layers[:-1]):
        result = _blend(layer, result)
    return result


def _issue(rule: str, severity: str, node: str, msg: str, key: Any = None) -> dict[str, Any]:
    return {"rule": rule, "severity": severity, "node": node, "msg": msg, "_key": key or (rule, node)}


def _check_contrast(cas: _Cascade, el: Any, issues: list[dict[str, Any]]) -> None:
    fg = cas.color(el)
    if fg is None:
        return
    bg = _backdrop(cas, el)
    if bg is None:
        return
    if fg[3] < 0.999:
        fg = _blend(fg, bg)
    ratio = contrast_ratio(fg, bg)
    if ratio >= 4.5 or ratio < 1.1:
        return  # Below 1.1:1 the text is hidden on purpose (e.g. an unticked check mark).
    size = cas.font_size(el)
    bold = cas.bold(el)
    if ratio >= 3.0:
        # 3:1 is enough for large text; report only when the text is known not to be large.
        if size is None or bold is None or size >= 24 or (bold and size >= 18.66):
            return
        need = 4.5
    else:
        need = 3.0 if size is not None and bold is not None and (size >= 24 or (bold and size >= 18.66)) else 4.5
    issues.append(_issue(
        "contrast", "high" if ratio < 3.0 else "medium", _bf(el),
        f"text contrast {ratio:.1f}:1 ({color_key(fg)} on {color_key(bg)}), needs {need:g}:1",
    ))


def _check_tap(cas: _Cascade, el: Any, issues: list[dict[str, Any]]) -> None:
    tag = el.tag.lower()
    if tag == "input" and (el.attrib.get("type") or "").lower() == "hidden":
        return
    if tag == "a":
        display = cas.value(el, "display")
        parent = el.getparent()
        if display is None and parent is not None and _has_own_text(parent):
            return  # An inline link inside a sentence.
    fs = cas.font_size(el)
    sizes: dict[str, float] = {}
    for axis, (lo, hi) in (("height", ("top", "bottom")), ("width", ("left", "right"))):
        decl = cas.length(el, axis)
        min_decl = cas.length(el, f"min-{axis}")
        if decl is _UNSURE or min_decl is _UNSURE:
            continue
        pads = [cas.box_side(el, "padding", lo), cas.box_side(el, "padding", hi)]
        borders = [cas.box_side(el, "border", lo, 2.0 if tag == "button" else 0.0),
                   cas.box_side(el, "border", hi, 2.0 if tag == "button" else 0.0)]
        extra = None if any(v is None for v in pads + borders) else sum(pads) + sum(borders)
        sizing = cas.value(el, "box-sizing")
        if sizing is _UNSURE:
            continue
        border_box = (isinstance(sizing, tuple) and sizing[1].strip().lower() == "border-box") or (
            sizing is None and tag == "button")
        if isinstance(decl, float):
            if not border_box:
                if extra is None:
                    continue
                decl += extra
            size = max(decl, min_decl if isinstance(min_decl, float) else 0.0)
        elif axis == "height" and fs is not None and extra is not None and all(
            _is_element(ch) and ch.tag.lower() in _INLINE_TEXT_TAGS and not cas.get(ch, "font-size", "font", "height", "padding")
            for ch in el
        ) and tag not in ("input", "select", "textarea"):
            lh = cas.value(el, "line-height")
            if lh is _UNSURE:
                continue
            line = 1.2 * fs
            if isinstance(lh, tuple):
                text = lh[1].strip().lower()
                try:
                    line = float(text) * fs
                except ValueError:
                    px = _px(text, fs, cas.root_font(), fs)
                    if px is None and text != "normal":
                        continue
                    line = px if px is not None else line
            size = max(line + extra, min_decl if isinstance(min_decl, float) else 0.0)
        else:
            continue
        sizes[axis] = size
    small = {axis: v for axis, v in sizes.items() if v < MIN_TAP - 0.01}
    if small:
        dims = " x ".join(f"{sizes[a]:g}" if a in sizes else "?" for a in ("width", "height") if a in sizes)
        issues.append(_issue("tap-target", "medium", _bf(el), f"{tag} tap target {dims}px, needs >= 44px"))


def _scrolls_or_clips(cas: _Cascade, el: Any) -> bool:
    node = el.getparent()
    while node is not None and _is_element(node):
        for prop in ("overflow", "overflow-x"):
            got = cas.value(node, prop)
            if got is _UNSURE or (isinstance(got, tuple) and got[1].split()[0].lower() in ("auto", "scroll", "hidden", "clip")):
                return True
        node = node.getparent()
    return False


def _scrolls_or_clips_y(cas: _Cascade, el: Any) -> bool:
    """True when an ancestor strictly inside <body> clips or scrolls vertical overflow."""
    node = el.getparent()
    while node is not None and _is_element(node) and node.tag.lower() not in ("body", "html"):
        for prop in ("overflow", "overflow-y"):
            got = cas.value(node, prop)
            if got is _UNSURE:
                return True
            if isinstance(got, tuple):
                parts = got[1].split()
                val = (parts[1] if prop == "overflow" and len(parts) > 1 else parts[0]).lower()
                if val in ("auto", "scroll", "hidden", "clip"):
                    return True
        node = node.getparent()
    return False


def _declared_height(cas: _Cascade, el: Any, artboard_height: float, *, flex_column: bool = False) -> tuple[str, float] | None:
    """Definite minimum rendered height of `el` in px when declared heights make it certain, else None."""
    cap = cas.length(el, "max-height")
    if cap is _UNSURE:
        return None
    best_prop: str | None = None
    best_px: float | None = None
    min_h = cas.length(el, "min-height")
    if isinstance(min_h, float) and min_h > 0:
        best_prop, best_px = "min-height", min_h
    if not flex_column:
        h = cas.length(el, "height")
        if isinstance(h, float) and h > 0:
            if isinstance(cap, float) and cap < h:
                h = cap
            if best_px is None or h > best_px:
                best_prop, best_px = "height", h
    else:
        shrink = cas.value(el, "flex-shrink")
        flex_short = cas.value(el, "flex")
        no_shrink = (
            (isinstance(shrink, tuple) and shrink[1].strip() in ("0", "0.0"))
            or (isinstance(flex_short, tuple) and flex_short[1].strip().lower() == "none")
        )
        if no_shrink:
            h = cas.length(el, "height")
            if isinstance(h, float) and h > 0:
                if isinstance(cap, float) and cap < h:
                    h = cap
                if best_px is None or h > best_px:
                    best_prop, best_px = "height", h
    if best_px is None or best_prop is None:
        return None
    if isinstance(cap, float) and best_prop == "height" and cap < best_px:
        best_px = cap
    return (best_prop, best_px)


_BLOCK_FLOW_TAGS = frozenset({
    "div", "section", "header", "footer", "main", "nav", "article", "aside",
    "ul", "ol", "dl", "form", "fieldset", "p", "h1", "h2", "h3", "h4", "h5", "h6",
    "hr", "figure", "figcaption", "table", "blockquote", "pre", "address",
})


def _check_overflow(cas: _Cascade, el: Any, frame_width: float, issues: list[dict[str, Any]]) -> None:
    for prop in ("width", "min-width"):
        px = cas.length(el, prop)
        if not isinstance(px, float) or px <= frame_width:
            continue
        cap = cas.length(el, "max-width")
        if cap is _UNSURE or (isinstance(cap, float) and cap <= frame_width) or _scrolls_or_clips(cas, el):
            return
        issues.append(_issue("overflow", "high", _bf(el), f"fixed {prop} {px:g}px is wider than the {frame_width:g}px frame"))
        return


def _check_artboard_el_height(cas: _Cascade, el: Any, artboard_height: float, issues: list[dict[str, Any]]) -> bool:
    if _scrolls_or_clips_y(cas, el):
        return False
    for prop in ("height", "min-height"):
        px = cas.length(el, prop)
        if not isinstance(px, float) or px <= artboard_height:
            continue
        cap = cas.length(el, "max-height")
        if cap is _UNSURE or (prop == "height" and isinstance(cap, float) and cap <= artboard_height):
            return False
        issues.append(_issue(
            "overflow", "high", _bf(el),
            f"fixed {prop} {px:g}px is taller than the {artboard_height:g}px artboard",
            ("overflow-height", _bf(el)),
        ))
        return True
    return False


def _check_artboard_stack(cas: _Cascade, container: Any, artboard_height: float, issues: list[dict[str, Any]]) -> None:
    """Flag stacked vertical children whose certain declared heights sum above `artboard_height`."""
    disp = cas.value(container, "display")
    if disp is _UNSURE:
        return
    disp_val = disp[1].strip().lower() if isinstance(disp, tuple) else "block"
    flex_column = False
    if disp_val == "flex":
        fdir = cas.value(container, "flex-direction")
        if not isinstance(fdir, tuple) or fdir[1].strip().lower() not in ("column", "column-reverse"):
            return
        flex_column = True
    elif disp_val not in ("block", "flow-root", "list-item"):
        return

    visible_children = [
        ch for ch in container
        if _is_element(ch) and ch.tag.lower() not in _SKIP_TEXT_TAGS and not cas.hidden(ch)
    ]
    if not visible_children:
        return

    # Single wrapper child inside body: descend when it does not scroll/clip internally.
    if container.tag.lower() == "body" and len(visible_children) == 1:
        only = visible_children[0]
        ov = cas.value(only, "overflow", "overflow-y")
        clips_inner = ov is _UNSURE or (
            isinstance(ov, tuple) and ov[1].split()[-1].lower() in ("auto", "scroll", "hidden", "clip")
        )
        if not clips_inner:
            _check_artboard_stack(cas, only, artboard_height, issues)
            return

    total = 0.0
    crossing_node: str | None = None
    counted = 0
    for ch in visible_children:
        pos = cas.value(ch, "position")
        if pos is _UNSURE or (isinstance(pos, tuple) and pos[1].strip().lower() in ("absolute", "fixed")):
            continue
        flt = cas.value(ch, "float")
        if flt is _UNSURE or (isinstance(flt, tuple) and flt[1].strip().lower() not in ("none", "")):
            continue
        ch_disp = cas.value(ch, "display")
        if ch_disp is _UNSURE:
            continue
        ch_disp_val = ch_disp[1].strip().lower() if isinstance(ch_disp, tuple) else None
        if ch_disp_val is not None:
            if ch_disp_val.startswith("inline") or ch_disp_val in ("table-cell", "contents", "none"):
                continue
        elif not flex_column and ch.tag.lower() not in _BLOCK_FLOW_TAGS:
            continue
        got = _declared_height(cas, ch, artboard_height, flex_column=flex_column)
        if got is None:
            continue
        _, px = got
        counted += 1
        total += px
        if total > artboard_height and crossing_node is None:
            crossing_node = _bf(ch)

    if counted >= 2 and total > artboard_height and crossing_node is not None:
        issues.append(_issue(
            "overflow", "high", crossing_node,
            f"content is taller than the {artboard_height:g}px artboard (declared heights sum to {total:g}px)",
            ("overflow-height-stack", _bf(container)),
        ))


def _visible_word_count(cas: _Cascade, root: Any) -> int:
    """Count visible words inside `root` (skipping hidden nodes, style/script/svg, and bare punctuation)."""
    words = 0
    for el in root.iter():
        if not _is_element(el):
            continue
        tag = el.tag.lower()
        if tag in _SKIP_TEXT_TAGS or _in_svg(el) or cas.hidden(el):
            continue
        text = _own_text(el)
        if not text:
            continue
        for tok in text.split():
            if any(ch.isalnum() for ch in tok):
                words += 1
    return words


def lint_frame(frame: dict[str, Any], *, node: str | None = None) -> list[dict[str, Any]]:
    """All issues (with internal `_key`) for a frame dict whose `head` is already composed."""
    doc = _doc_for(frame)
    cas = _Cascade(doc, _css_of(frame, doc))
    body = doc.find("body")
    if body is None:
        return []
    root = body
    if node:
        root = next((el for el in body.iter() if _is_element(el) and el.attrib.get(ID_ATTR) == node), None)
        if root is None:
            return []
    frame_width = float(frame.get("width") or 390)
    raw_height = frame.get("height")
    artboard_height = float(raw_height) if type(raw_height) is int else None
    is_slide = isinstance(frame.get("deck"), str) and bool(frame["deck"].strip())
    issues: list[dict[str, Any]] = []
    reported_font_fallback = False
    reported_height_overflow = False
    for el in root.iter():
        if not _is_element(el) or el is body:
            continue
        tag = el.tag.lower()
        if tag in _SKIP_TEXT_TAGS or _in_svg(el) or cas.hidden(el):
            continue
        if tag == "img" and "alt" not in el.attrib:
            issues.append(_issue("img-alt", "medium", _bf(el), "img has no alt (use alt=\"\" if decorative)"))
        _check_overflow(cas, el, frame_width, issues)
        if artboard_height is not None and _check_artboard_el_height(cas, el, artboard_height, issues):
            reported_height_overflow = True
        if tag in ("button", "a", "input", "select", "textarea") or "onclick" in el.attrib:
            _check_tap(cas, el, issues)
        if _has_own_text(el) and tag not in ("input", "textarea", "select"):
            size = cas.font_size(el)
            if is_slide:
                if size is not None and size < MIN_SLIDE_FONT - 0.05:
                    issues.append(_issue("slide-small-text", "medium", _bf(el), f"slide text {size:g}px is below 20px"))
            elif size is not None and size < MIN_FONT - 0.05:
                issues.append(_issue("font-size", "medium", _bf(el), f"text {size:g}px is below 12px"))
            _check_contrast(cas, el, issues)
            if not reported_font_fallback and _has_viet_tone_marks(_own_text(el)):
                bad = _bad_viet_font_fallback(cas.font_family(el))
                if bad is not None:
                    web_font, fallback = bad
                    if web_font.lower() == fallback.lower():
                        message = (f'"{fallback}" draws Vietnamese tone marks apart (e.g. "ố"); put a font with good '
                                   f'Vietnamese support first (e.g. "Noto Serif", "Segoe UI", or the project\'s sans font)')
                    else:
                        message = (f'web font "{web_font}" is not available in the mock and fallback "{fallback}" draws '
                                   f'Vietnamese tone marks badly; add a fallback with good Vietnamese support (e.g. '
                                   f'"Noto Serif", "Segoe UI", or the project\'s sans font) before {fallback}')
                    issues.append(_issue("font-fallback", "medium", _bf(el), message, ("font-fallback",)))
                    reported_font_fallback = True
    if artboard_height is not None and not reported_height_overflow:
        _check_artboard_stack(cas, root, artboard_height, issues)
    if is_slide:
        word_count = _visible_word_count(cas, root)
        if word_count > MAX_SLIDE_WORDS:
            issues.append(_issue(
                "slide-too-much-text",
                "medium",
                _bf(root),
                f"slide has {word_count} visible words (keep <= {MAX_SLIDE_WORDS})",
                ("slide-too-much-text",),
            ))
    issues.extend(_drift(frame, doc, root, cas))
    return issues


def _drift(frame: dict[str, Any], doc: Any, root: Any, cas: _Cascade) -> list[dict[str, Any]]:
    """Opaque colours used in body styles that match none of the frame's CSS variables."""
    html_el = doc
    token_values: set[str] = set()
    variables = cas.variables(html_el)
    body = doc.find("body")
    if body is not None:
        variables = {**variables, **cas.variables(body)}
    for name, value in variables.items():
        if value is _UNSURE:
            continue
        resolved = _resolve_vars(str(value), variables)
        for tok in find_colors(resolved or ""):
            rgba = parse_color(tok)
            if rgba is not None:
                token_values.add(color_key(rgba))
    if not token_values:
        return []
    counts: Counter[str] = Counter()
    first: dict[str, str] = {}
    sources: list[tuple[str, str]] = []
    for el in root.iter():
        if not _is_element(el):
            continue
        if el.tag.lower() == "style":
            sources.append((_bf(el), re.sub(r"--[\w-]+\s*:[^;{}]*", "", _COMMENT_RE.sub("", el.text or ""))))
        elif el.attrib.get("style") and not _in_svg(el):
            sources.append((_bf(el), re.sub(r"--[\w-]+\s*:[^;]*", "", el.attrib["style"])))
    for node_id, text in sources:
        for tok in find_colors(text):
            rgba = parse_color(tok)
            if rgba is None or rgba[3] < 0.999:
                continue
            key = color_key(rgba)
            if key in token_values or key in ("#ffffff", "#000000"):
                continue
            counts[key] += 1
            first.setdefault(key, node_id)
    out = []
    for key, count in counts.most_common():
        issue = _issue("token-drift", "low", first[key], f"{key} used {count}x but is not a frame token", ("token-drift", key))
        issue["_summary"] = f"{key} x{count} ({first[key]})"
        out.append(issue)
    return out


def _public(issues: list[dict[str, Any]], limit: int) -> tuple[list[dict[str, Any]], int]:
    """Up to `limit` public issues sorted by severity (drift colours folded into one), plus how many are hidden."""
    ordered = sorted(enumerate(issues), key=lambda pair: (SEVERITY_ORDER[pair[1]["severity"]], pair[0]))
    plain = [{k: v for k, v in issue.items() if not k.startswith("_")} for _, issue in ordered if issue["rule"] != "token-drift"]
    drift = [issue for _, issue in ordered if issue["rule"] == "token-drift"]
    out = plain[:limit]
    shown = len(out)
    if drift and len(out) < limit:
        top = drift[:MAX_DRIFT]
        out.append({
            "rule": "token-drift", "severity": "low", "node": top[0]["node"],
            "msg": "colours not in the frame tokens: " + ", ".join(d["_summary"] for d in top),
        })
        shown += len(top)
    return out, len(issues) - shown


def lint_report(frame: dict[str, Any], *, node: str | None = None) -> dict[str, Any]:
    issues = lint_frame(frame, node=node)
    counts = Counter(issue["rule"] for issue in issues)
    report: dict[str, Any] = {
        "frame": str(frame.get("id") or ""),
        "issues": _public(issues, MAX_ISSUES)[0],
        "counts": dict(sorted(counts.items())),
        "total": len(issues),
        "note": NOTE,
    }
    if node:
        report["node"] = node
    return report


def new_issues(before: list[dict[str, Any]], after: list[dict[str, Any]], limit: int = MAX_EDIT_ISSUES) -> tuple[list[dict[str, Any]], int]:
    """Issues present after a batch that were not there before (by rule + node, or rule + colour)."""
    seen = Counter(issue["_key"] for issue in before)
    fresh: list[dict[str, Any]] = []
    for issue in after:
        if seen[issue["_key"]] > 0:
            seen[issue["_key"]] -= 1
            continue
        fresh.append(issue)
    return _public(fresh, limit)
