"""Rule-based canvas gate: prompt classification, per-turn level, and per-task canvas setting."""
from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any
import unicodedata

CANVAS_MODES = ("ask", "auto", "off")
DEFAULT_CANVAS_MODE = "ask"
CANVAS_LEVELS = ("full", "offer", "off")
QUICK_EDITS_MODES = ("auto", "off")
DEFAULT_QUICK_EDITS = "off"
_UNSET = object()

_DESIGN_SLASH_RE = re.compile(r"^\s*/design(?:\s|$)", re.I)
_CANVAS_BUTTON_RE = re.compile(r"\bframe\s+f\d+\b|\bmock_handoff\b", re.I)
_FRAME_ID_RE = re.compile(r"(?<![A-Za-z0-9_-])f\d+(?![A-Za-z0-9_-])", re.I)
_CANVAS_OR_MOCK_RE = re.compile(r"\b(?:canvas|mock(?:up)?s?)\b", re.I)

# Strong explicit requests for BoxFox Canvas that win even if technical words also appear.
_STRONG_EXPLICIT_FOLDED_RE = re.compile(
    r"\bcanvas\b"
    r"|\bwireframes?\b|\bwireframing\b"
    r"|\bphac(?:\s+thao)?\b"
    r"|\bve\s+mock(?:up)?s?\b",
    re.I,
)
_STRONG_EXPLICIT_NFC_RE = re.compile(
    r"(?<![a-zà-ỹ])phác(?:\s+thảo)?(?![a-zà-ỹ])"
    r"|(?<![a-zà-ỹ])vẽ\s+mock(?:up)?s?(?![a-zà-ỹ])",
    re.I,
)

# External reference to an existing mockup (e.g. Figma), not asking BoxFox to draw one.
_EXTERNAL_MOCKUP_FOLDED_RE = re.compile(
    r"\bfigma\b"
    r"|\blike\s+(?:the\s+|this\s+|that\s+)?mock(?:up)?s?\b"
    r"|\bfrom\s+(?:the\s+|this\s+|that\s+)?mock(?:up)?s?\b"
    r"|\bgiong\s+(?:anh\s+|hinh\s+)?mock(?:up)?s?\b"
    r"|\banh\s+mock(?:up)?s?\b",
    re.I,
)

# None-overrides: non-UI engineering tasks, bug fixes, tests, backend/ops, explicit file paths.
_FILE_EXT_RE = re.compile(
    r"(?<![\w/\\])[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*\."
    r"(?:css|scss|sass|less|js|jsx|ts|tsx|mjs|cjs|py|md|json|ya?ml|toml|sql|sh|go|rs|java|rb|php|vue|svelte|txt|log|cfg|ini|xml)\b",
    re.I,
)
_CODE_PATH_RE = re.compile(
    r"(?:^|[\s'\"(`])(?:src|backend|frontend|packages|apps|tests?)/[\w./-]+"
    r"|\b(?:thu\s+muc|folder|directory)\s+src\b",
    re.I,
)
_NONE_OVERRIDE_FOLDED_RE = re.compile(
    r"\bdesign\s+patterns?\b"
    r"|\bmau\s+thiet\s+ke\b"
    r"|\bgiao\s+dien\s+dong\s+lenh\b"
    r"|\bcommand[\s-]line\b"
    r"|\bcli\b"
    r"|\bscreen\s+reader\b"
    r"|\bscreen\s+time\b"
    r"|\b(?:bugs?|crash(?:es|ed|ing)?|fix(?:es|ed|ing)?|breaks?|broken|fails?|failed|failing"
    r"|errors?|exceptions?|stacktraces?|tracebacks?"
    r"|tests?|unittests?|pytest|vitest|ci|cd"
    r"|logs?|logging|schemas?|databases?|sql|apis?|endpoints?"
    r"|back[\s-]?end|queues?|workers?|deploys?|deployment|staging"
    r"|commits?|push|rebase|merge|readme|refactors?|refactoring|cach(?:e|es|ing))\b"
    r"|\btang\s+toc\b"
    r"|\bgiai\s+thich\b"
    r"|\bdoc\s+file\b",
    re.I,
)
# Careful NFC check for Vietnamese "lỗi" (error/bug) and unaccented "loi", avoiding "lời"/"lối"/"lợi".
_VI_BUG_NFC_RE = re.compile(
    r"(?<![a-zà-ỹ])(?:lỗi|loi)(?![a-zà-ỹ])",
    re.I,
)

# UI objects used by both "design/thiết kế + UI object" and probable rules.
_UI_OBJECT_PATTERN = (
    r"(?:"
    r"apps?|ui|ux|dashboards?|layouts?|landings?(?:\s+page)?|onboardings?"
    r"|screens?|pages?|views?|panels?|modals?|dialogs?|drawers?|popups?"
    r"|headers?|navbars?|navs?|footers?|sidebars?|toolbars?|tabs?|cards?|forms?"
    r"|buttons?|toggles?|dropdowns?|banners?|heros?|menus?|carts?|checkouts?"
    r"|signups?|logins?|settings|profiles?|pricings?|websites?|sites?|interfaces?"
    r"|home\s?pages?|man\s+hinh|giao\s+dien|bo\s+cuc|ho\s+so|gio\s+hang|thanh\s+toan"
    r"|dang\s+nhap|dang\s+ky|cai\s+dat|trang\s+chu"
    r")"
)
_UI_OBJECT_FOLDED_RE = re.compile(r"\b" + _UI_OBJECT_PATTERN + r"\b", re.I)
# Separate NFC checks for Vietnamese UI words that collide when stripped:
# "trang" (page) vs "trắng" (white); "nút" (button) vs "nứt" (crack).
_UI_OBJECT_NFC_RE = re.compile(
    r"(?<![a-zà-ỹ])(?:trang|nút|nut)(?![a-zà-ỹ])",
    re.I,
)

# Soft explicit signals (evaluated after none-overrides).
_SOFT_EXPLICIT_MOCK_RE = re.compile(r"\bmock(?:up)?s?\b", re.I)
_SOFT_EXPLICIT_VARIANTS_RE = re.compile(r"\b(?:phuong\s+an|variants?)\b", re.I)
_SOFT_EXPLICIT_SLIDES_RE = re.compile(
    r"\bslides?\b(?![-\s](?:in|out|up|down|left|right|over|toggle|animation|transition)\b)"
    r"|\b(?:slide|pitch)\s+decks?\b"
    r"|\bpresentations?\b"
    r"|\b(?:powerpoint|pptx|keynote)\b"
    r"|\b(?:bai\s+)?thuyet\s+trinh\b"
    r"|\b(?:trinh|trang)\s+chieu\b",
    re.I,
)
# A slide word in a coding or file-processing request ("python script that writes a pptx", "convert the keynote
# transcript") is file work, not a deck to draw.
_SLIDE_FILE_WORK_RE = re.compile(
    r"\b(?:script|python|node|library|package|api|parse|parser|read|convert|transcript|python-pptx|pptxgenjs"
    r"|function|module|endpoint|bang\s+code|doc\s+file|chuyen\s+doi)\b",
    re.I,
)
# "design" / "redesign" / "thiết kế" followed within 0..5 words by a UI object (including "trang"/"nút").
_DESIGN_FOLLOWED_BY_UI_FOLDED_RE = re.compile(
    r"\b(?:(?:re)?design(?:s|ed|ing)?|thiet\s+ke(?:\s+lai)?)\b"
    r"(?:\s+[^\s,.;:!?]+){0,5}\s+"
    r"(?:" + _UI_OBJECT_PATTERN + r"|trang|nut|variants?|phuong\s+an)\b",
    re.I,
)

# Ask to show several design alternatives: "show/give/propose ... N options/concepts/variants".
_SHOW_CHOICES_FOLDED_RE = re.compile(
    r"\b(?:show|give|propose|suggest|generate|draw|sketch|offer|present|explore|compare|come\s+up\s+with"
    r"|cho\s+xem|dua\s+ra|de\s+xuat|goi\s+y)\b"
    r"(?:\s+[^\s,.;:!?]+){0,6}\s+"
    r"(?:options?|concepts?|variants?|alternatives?|directions?|ideas?|phuong\s+an)\b",
    re.I,
)
# English "draw"/"sketch" as a design verb followed within a few words by a UI object.
_DRAW_UI_FOLDED_RE = re.compile(
    r"\b(?:draw|sketch)\b(?:\s+[^\s,.;:!?]+){0,5}\s+" + _UI_OBJECT_PATTERN + r"\b",
    re.I,
)
# "vẽ" (draw) as a design verb, followed within a few words by a UI object (checked on NFC: "ve" collides with "về"/"vé").
_VE_VERB_NFC_RE = re.compile(r"(?<![a-zà-ỹ])vẽ(?![a-zà-ỹ])(?P<rest>(?:\s+[^\s,.;:!?]+){1,6})", re.I)

# Probable make/change/style intent words.
_MAKE_CHANGE_EN_RE = re.compile(
    r"\b(?:build|create|make|add|restyle|style|redesign|revamp|refresh|improve|polish"
    r"|rearrange|arrange|reorganize|beautify|nicer|cleaner|prettier)\b",
    re.I,
)
# Vietnamese make/change words checked on NFC to avoid collisions ("thêm" vs English "them",
# "sửa" vs "sữa", "tạo" vs "táo", "làm" vs generic English/other words).
_MAKE_CHANGE_VI_NFC_RE = re.compile(
    r"(?<![a-zà-ỹ])(?:"
    r"tạo|thêm|sửa|chỉnh|đổi|đẹp|thoáng|gọn|dựng|vẽ|làm"
    r"|làm\s+lại|làm\s+cho|sắp\s+xếp|cải\s+thiện|nâng\s+cấp"
    r"|lam\s+lai|lam\s+cho|sap\s+xep|cai\s+thien|nang\s+cap|lam\s+dep"
    r"|tao\s+(?:trang|man\s+hinh|giao\s+dien|nut|bo\s+cuc|form|app|card|menu)"
    r"|them\s+(?:trang|man\s+hinh|giao\s+dien|nut|bo\s+cuc|form|card|menu)"
    r"|sua\s+(?:trang|man\s+hinh|giao\s+dien|nut|bo\s+cuc)"
    r"|lam\s+(?:trang|man\s+hinh|giao\s+dien|nut|bo\s+cuc|form|app|card|menu)"
    r"|dep\s+hon|thoang\s+hon"
    r")(?![a-zà-ỹ])",
    re.I,
)


def _fold_vi(text: str) -> str:
    """Lowercase and strip Vietnamese diacritics (including `đ` -> `d`)."""
    decomposed = unicodedata.normalize("NFD", text.lower())
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return stripped.replace("đ", "d")


def is_design_slash(text: object) -> bool:
    """True when `text` invokes the `/design` slash command."""
    return isinstance(text, str) and bool(_DESIGN_SLASH_RE.match(text))


def is_canvas_button_text(text: object) -> bool:
    """True when `text` looks like a canvas action composer text naming a frame or `mock_handoff`."""
    return isinstance(text, str) and bool(_CANVAS_BUTTON_RE.search(text[:4000]))


def classify_prompt(text: object) -> str:
    """Classify a user prompt as `'explicit'`, `'probable'`, or `'none'` without model calls."""
    if not isinstance(text, str) or not text.strip():
        return "none"
    sample = text[:4000]
    nfc = unicodedata.normalize("NFC", sample).lower()
    folded = _fold_vi(nfc)

    # 1. Strong explicit canvas triggers always win.
    if is_design_slash(sample) or is_canvas_button_text(sample):
        return "explicit"
    if _STRONG_EXPLICIT_NFC_RE.search(nfc) or _STRONG_EXPLICIT_FOLDED_RE.search(folded):
        return "explicit"

    # 2. None-overrides win over probable and over generic "design" / bare "mock".
    if (
        _FILE_EXT_RE.search(sample)
        or _CODE_PATH_RE.search(folded)
        or _NONE_OVERRIDE_FOLDED_RE.search(folded)
        or _VI_BUG_NFC_RE.search(nfc)
    ):
        return "none"

    # 3. Soft explicit signals (mockup/mock creation, variants, slides, design + UI object).
    if _SOFT_EXPLICIT_MOCK_RE.search(folded) and not _EXTERNAL_MOCKUP_FOLDED_RE.search(folded):
        return "explicit"
    if _SOFT_EXPLICIT_VARIANTS_RE.search(folded):
        return "explicit"
    if _SOFT_EXPLICIT_SLIDES_RE.search(folded) and not _SLIDE_FILE_WORK_RE.search(folded):
        return "explicit"
    if _DESIGN_FOLLOWED_BY_UI_FOLDED_RE.search(folded):
        return "explicit"

    ve_match = _VE_VERB_NFC_RE.search(nfc)
    if ve_match:
        rest = _fold_vi(ve_match.group("rest"))
        if _UI_OBJECT_FOLDED_RE.search(rest) or re.search(r"\btrang\b", rest) and _UI_OBJECT_NFC_RE.search(ve_match.group("rest")):
            return "explicit"
    if _DRAW_UI_FOLDED_RE.search(folded):
        return "explicit"
    if _SHOW_CHOICES_FOLDED_RE.search(folded) and (
        _UI_OBJECT_FOLDED_RE.search(folded) or _UI_OBJECT_NFC_RE.search(nfc)
    ):
        return "explicit"

    # 4. Probable UI work: a UI object plus a make/change/restyle intent.
    has_ui = bool(_UI_OBJECT_FOLDED_RE.search(folded) or _UI_OBJECT_NFC_RE.search(nfc))
    if has_ui and (_MAKE_CHANGE_EN_RE.search(folded) or _MAKE_CHANGE_VI_NFC_RE.search(nfc)):
        return "probable"

    return "none"


def _resolve_task_sid(store: Any, sid: str) -> str:
    if store is None or not sid:
        return sid
    visited: set[str] = set()
    cur = sid
    while cur and cur not in visited:
        visited.add(cur)
        try:
            session = store.get(cur)
        except KeyError:
            return cur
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


def _is_helper_session(store: Any, sid: str) -> bool:
    if store is None or not sid:
        return False
    try:
        session = store.get(sid)
    except KeyError:
        return False
    if session.get("parent_id"):
        return True
    config = session.get("config") or {}
    return bool(config.get("delegation"))


def _task_frame_ids(store: Any, task_sid: str) -> tuple[str, ...]:
    if store is None or not task_sid:
        return ()
    store_path = getattr(store, "path", None)
    if store_path is None:
        return ()
    meta_path = Path(store_path).parent / "design" / task_sid / "meta.json"
    if not meta_path.exists():
        return ()
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    frames = data.get("frames") if isinstance(data, dict) else None
    if not isinstance(frames, dict):
        return ()
    return tuple(str(fid) for fid in frames.keys() if isinstance(fid, str) and fid)


def _names_frame_id(text: str, frame_ids: tuple[str, ...]) -> bool:
    if _FRAME_ID_RE.search(text):
        return True
    for fid in frame_ids:
        if re.search(r"(?<![A-Za-z0-9_-])" + re.escape(fid) + r"(?![A-Za-z0-9_-])", text, re.I):
            return True
    return False


def get_canvas_mode(store: Any, sid: str) -> str:
    """Read the per-task `canvasMode` setting (`'ask'`, `'auto'`, or `'off'`)."""
    if store is None or not sid:
        return DEFAULT_CANVAS_MODE
    task_sid = _resolve_task_sid(store, sid)
    try:
        session = store.get(task_sid)
    except KeyError:
        return DEFAULT_CANVAS_MODE
    config = session.get("config") or {}
    mode = config.get("canvasMode")
    return mode if mode in CANVAS_MODES else DEFAULT_CANVAS_MODE


def set_canvas_mode(store: Any, sid: str, mode: Any) -> dict[str, str]:
    """Persist `canvasMode` on the root task session config (raises KeyError on unknown sid, ValueError on bad mode)."""
    if not isinstance(mode, str) or mode not in CANVAS_MODES:
        raise ValueError(f"canvas must be one of {', '.join(CANVAS_MODES)}.")
    # Ensure sid exists before resolving to root task.
    store.get(sid)
    task_sid = _resolve_task_sid(store, sid)
    session = store.get(task_sid)
    config = dict(session.get("config") or {})
    config["canvasMode"] = mode
    updater = getattr(store, "update_config", None)
    if callable(updater):
        updater(task_sid, config)
    else:
        session["config"] = config
    return {"canvas": mode}


def get_quick_edits_mode(store: Any, sid: str) -> str:
    """Read the per-task `quickEdits` setting (`'auto'` or `'off'`; missing defaults to `'off'`)."""
    if store is None or not sid:
        return DEFAULT_QUICK_EDITS
    task_sid = _resolve_task_sid(store, sid)
    try:
        session = store.get(task_sid)
    except KeyError:
        return DEFAULT_QUICK_EDITS
    config = session.get("config") or {}
    mode = config.get("quickEdits")
    return mode if mode in QUICK_EDITS_MODES else DEFAULT_QUICK_EDITS


def set_quick_edits_mode(store: Any, sid: str, mode: Any) -> dict[str, str]:
    """Persist `quickEdits` on the root task session config (raises KeyError on unknown sid, ValueError on bad mode)."""
    if not isinstance(mode, str) or mode not in QUICK_EDITS_MODES:
        raise ValueError(f"quickEdits must be one of {', '.join(QUICK_EDITS_MODES)}.")
    store.get(sid)
    task_sid = _resolve_task_sid(store, sid)
    session = store.get(task_sid)
    config = dict(session.get("config") or {})
    config["quickEdits"] = mode
    updater = getattr(store, "update_config", None)
    if callable(updater):
        updater(task_sid, config)
    else:
        session["config"] = config
    return {"quickEdits": mode}


def get_canvas_settings(store: Any, sid: str) -> dict[str, str]:
    """Return both per-task canvas settings: `{'canvas': ..., 'quickEdits': ...}`."""
    return {
        "canvas": get_canvas_mode(store, sid),
        "quickEdits": get_quick_edits_mode(store, sid),
    }


def set_canvas_settings(
    store: Any,
    sid: str,
    *,
    canvas: Any = _UNSET,
    quick_edits: Any = _UNSET,
) -> dict[str, str]:
    """Persist `canvasMode` and/or `quickEdits` on the root task session config and return both settings."""
    if canvas is _UNSET and quick_edits is _UNSET:
        raise ValueError("Provide 'canvas' and/or 'quickEdits'.")
    if canvas is not _UNSET and (not isinstance(canvas, str) or canvas not in CANVAS_MODES):
        raise ValueError(f"canvas must be one of {', '.join(CANVAS_MODES)}.")
    if quick_edits is not _UNSET and (not isinstance(quick_edits, str) or quick_edits not in QUICK_EDITS_MODES):
        raise ValueError(f"quickEdits must be one of {', '.join(QUICK_EDITS_MODES)}.")
    store.get(sid)
    task_sid = _resolve_task_sid(store, sid)
    session = store.get(task_sid)
    config = dict(session.get("config") or {})
    if canvas is not _UNSET:
        config["canvasMode"] = canvas
    if quick_edits is not _UNSET:
        config["quickEdits"] = quick_edits
    updater = getattr(store, "update_config", None)
    if callable(updater):
        updater(task_sid, config)
    else:
        session["config"] = config
    eff_canvas = config.get("canvasMode")
    eff_quick = config.get("quickEdits")
    return {
        "canvas": eff_canvas if eff_canvas in CANVAS_MODES else DEFAULT_CANVAS_MODE,
        "quickEdits": eff_quick if eff_quick in QUICK_EDITS_MODES else DEFAULT_QUICK_EDITS,
    }


def get_last_canvas_level(store: Any, sid: str) -> str | None:
    """Return the recorded canvas level of the previous turn for this task, if any."""
    if store is None or not sid:
        return None
    task_sid = _resolve_task_sid(store, sid)
    try:
        session = store.get(task_sid)
    except KeyError:
        return None
    config = session.get("config") or {}
    level = config.get("lastCanvasLevel")
    return level if level in CANVAS_LEVELS else None


def record_canvas_level(store: Any, sid: str, level: str) -> None:
    """Persist the last turn's canvas level on the root task session for the previous-turn rule."""
    if store is None or not sid or level not in CANVAS_LEVELS:
        return
    # Helper turns should not overwrite the root task's conversational gate state.
    if _is_helper_session(store, sid):
        return
    task_sid = _resolve_task_sid(store, sid)
    try:
        session = store.get(task_sid)
    except KeyError:
        return
    config = dict(session.get("config") or {})
    prev = config.get("lastCanvasLevel")
    if prev == level or (prev is None and level == "off"):
        return
    config["lastCanvasLevel"] = level
    updater = getattr(store, "update_config", None)
    if callable(updater):
        updater(task_sid, config)
    else:
        session["config"] = config


def canvas_level(store: Any, sid: str, prompt: object) -> str:
    """Return the canvas gate level for one turn: `'full'`, `'offer'`, or `'off'`."""
    if not isinstance(prompt, str) or not prompt.strip():
        return "off"
    sample = prompt[:4000]
    task_sid = _resolve_task_sid(store, sid) if store is not None else sid
    setting = get_canvas_mode(store, task_sid) if store is not None else DEFAULT_CANVAS_MODE
    frame_ids = _task_frame_ids(store, task_sid) if store is not None else ()
    has_existing_frames = bool(frame_ids)

    # Delegated helper whose goal names a frame id gets full.
    if _is_helper_session(store, sid) and _names_frame_id(sample, frame_ids):
        return "full"

    # Contract §3 row 5: task has frames and prompt names a frame id or says canvas/mock -> full in all settings.
    if has_existing_frames and (_names_frame_id(sample, frame_ids) or bool(_CANVAS_OR_MOCK_RE.search(sample))):
        return "full"

    pclass = classify_prompt(sample)

    if pclass == "explicit":
        if setting in ("ask", "auto"):
            return "full"
        # setting == "off": full only for /design and canvas-button texts (they name a frame); else off.
        if is_design_slash(sample) or is_canvas_button_text(sample):
            return "full"
        return "off"

    if pclass == "probable":
        if setting == "auto":
            return "full"
        if setting == "ask":
            return "offer"
        return "off"

    # pclass == "none"
    if setting == "off":
        return "off"
    prev = get_last_canvas_level(store, task_sid) if store is not None else None
    if prev in ("full", "offer"):
        return "offer"
    return "off"
