"""Visual tool exposure gate: `auto | on_request | off` setting and VI/EN keyword classifier."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import threading
from typing import Any
import unicodedata

from .store import resolve_task_sid

VISUAL_MODES = ("auto", "on_request", "off")
DEFAULT_VISUAL_MODE = "auto"

_SETTINGS_LOCK = threading.RLock()

# Negative contexts where words like "plot", "visual", "chart", "draw" are NOT asking to draw a visual.
_NEGATIVE_FOLDED_RE = re.compile(
    r"\bplot\s+twists?\b"
    r"|\b(?:the|a|this|that)\s+plot\s+of\b"
    r"|\bstory\s+plot\b"
    r"|\bvisual\s+studio\b|\bvscode\b|\bvs\s+code\b"
    r"|\btop\s+of\s+the\s+charts?\b"
    r"|\bchart\s+of\s+accounts?\b"
    r"|\b(?:fix|debug|refactor|lint|test|install|upgrade|remove|delete)\b.{0,40}\b(?:chart|plot|diagram|visual|graph)s?\b"
    r"|\b(?:chart|plot|diagram|visual)\.(?:tsx?|jsx?|py|css|json|md|svg)\b"
    r"|\b(?:matplotlib|chart\.js|d3\.js|recharts|plotly)\s+(?:install|version|error|bug|docs?)\b"
    r"|\bve\s+(?:nha|que|som|muon|van\s+de|chuyen|viec|co\s+ban|ly\s+thuyet)\b"
    r"|\b(?:mua|dat|gia)\s+ve\b",
    re.I,
)
# Explicit Vietnamese NFC negative checks for "về" / "vé" when no visual word is present.
_VI_VE_DRAW_NFC_RE = re.compile(r"(?<![a-zà-ỹ])vẽ(?![a-zà-ỹ])", re.I)

# Positive explicit requests for a visual / chart / plot / diagram (EN + VI).
_POSITIVE_EN_RE = re.compile(
    r"\b(?:visuali[sz](?:e|ing|ation|ations)|interactive\s+(?:visual|chart|plot|graph|diagram|calculator|simulator|widget))\b"
    r"|\b(?:bar|line|pie|donut|doughnut|area|radar|bubble|scatter|gantt|funnel)\s+(?:chart|plot|graph)s?\b"
    r"|\b(?:chart|charts|plot|plots|plotting|diagram|diagrams|flowchart|flow\s+chart|histogram|heatmap|heat\s+map|infographic|sparkline)s?\b"
    r"|\b(?:draw|plot|sketch|show|create|make|build|render|generate|simulate)\s+(?:me\s+)?(?:a|an|the|some)?\s*"
    r"(?:interactive\s+)?(?:visual|chart|plot|graph|curve|distribution|diagram|matrix|timeline|ladder|heatmap|histogram|slider\s+widget|simulator)\b",
    re.I,
)
_POSITIVE_VI_FOLDED_RE = re.compile(
    r"\btruc\s+quan(?:\s+hoa)?\b"
    r"|\bbieu\s+do\b"
    r"|\bdo\s+thi\b"
    r"|\bso\s+do\b"
    r"|\bhinh\s+(?:anh\s+)?tuong\s+tac\b"
    r"|\bminh\s+hoa\b"
    r"|\bmo\s+phong\b"
    r"|\bve\s+(?:bieu\s+do|do\s+thi|so\s+do|phan\s+phoi|ham\s+so|duong\s+cong|thang\s+lieu|ma\s+tran|hinh|truc\s+quan|heatmap|histogram|gaussian)\b",
    re.I,
)
# Standalone "visual" when used as a noun requesting one ("make a visual", "show visual", "visual for ...", "tạo visual").
_STANDALONE_VISUAL_RE = re.compile(
    r"\b(?:show|create|make|build|add|give|draw|render|generate|tao|lam|hien|cho\s+xem|dung)\b.{0,24}\bvisuals?\b"
    r"|\bvisual\s+(?:for|of|explaining|showing|cho|ve|minh\s+hoa)\b",
    re.I,
)
# "vẽ" (with diacritic) followed by non-trivial content (not a code/bug fix request).
_VI_VE_OBJECT_RE = re.compile(
    r"(?<![a-zà-ỹ])vẽ(?![a-zà-ỹ])\s+\S+",
    re.I,
)


def _fold_vi(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.lower())
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return stripped.replace("đ", "d")


def wants_visual(prompt: object) -> bool:
    """True when `prompt` explicitly asks for a visual, chart, plot, diagram, or Vietnamese equivalent."""
    if not isinstance(prompt, str) or not prompt.strip():
        return False
    sample = prompt[:4000]
    nfc = unicodedata.normalize("NFC", sample).lower()
    folded = _fold_vi(nfc)

    if _NEGATIVE_FOLDED_RE.search(folded):
        # Allow override only if user explicitly wrote Vietnamese "trực quan" / "biểu đồ" / "vẽ biểu đồ".
        if not (_POSITIVE_VI_FOLDED_RE.search(folded) or _VI_VE_DRAW_NFC_RE.search(nfc)):
            return False

    if _POSITIVE_VI_FOLDED_RE.search(folded):
        return True
    if _VI_VE_OBJECT_RE.search(nfc):
        return True
    if _POSITIVE_EN_RE.search(folded):
        return True
    if _STANDALONE_VISUAL_RE.search(folded):
        return True
    return False


def _global_settings_path(store: Any) -> Path | None:
    store_path = getattr(store, "path", None)
    if store_path is None:
        return None
    return Path(store_path).parent / "visual_settings.json"


def get_global_visual_mode(store: Any) -> str:
    """Read profile-level default Visual mode (`auto` | `on_request` | `off`), defaulting to `auto`."""
    path = _global_settings_path(store)
    if path is None or not path.exists():
        return DEFAULT_VISUAL_MODE
    with _SETTINGS_LOCK:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return DEFAULT_VISUAL_MODE
    mode = data.get("visual") if isinstance(data, dict) else None
    return mode if mode in VISUAL_MODES else DEFAULT_VISUAL_MODE


def set_global_visual_mode(store: Any, mode: Any) -> dict[str, str]:
    """Persist profile-level default Visual mode (`auto` | `on_request` | `off`)."""
    if not isinstance(mode, str) or mode not in VISUAL_MODES:
        raise ValueError(f"visual must be one of {', '.join(VISUAL_MODES)}.")
    path = _global_settings_path(store)
    if path is not None:
        with _SETTINGS_LOCK:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps({"visual": mode}, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(path)
    return {"visual": mode}


def get_visual_mode(store: Any, sid: str) -> str:
    """Read the per-task `visualMode` setting (falls back to profile default, then `'auto'`)."""
    if store is None or not sid:
        return DEFAULT_VISUAL_MODE
    try:
        task_sid = resolve_task_sid(store, sid)
        session = store.get(task_sid)
    except KeyError:
        return get_global_visual_mode(store)
    config = session.get("config") or {}
    mode = config.get("visualMode")
    if mode in VISUAL_MODES:
        return mode
    return get_global_visual_mode(store)


def set_visual_mode(store: Any, sid: str, mode: Any) -> dict[str, str]:
    """Persist `visualMode` on the root task session config (same location as `canvasMode`)."""
    if not isinstance(mode, str) or mode not in VISUAL_MODES:
        raise ValueError(f"visual must be one of {', '.join(VISUAL_MODES)}.")
    store.get(sid)
    task_sid = resolve_task_sid(store, sid)
    session = store.get(task_sid)
    config = dict(session.get("config") or {})
    config["visualMode"] = mode
    updater = getattr(store, "update_config", None)
    if callable(updater):
        updater(task_sid, config)
    else:
        session["config"] = config
    return {"visual": mode}


def visual_tools_enabled(store: Any, sid: str, prompt: object) -> bool:
    """Decide whether `BOXFOX_VISUAL_TOOLS=1` is enabled for this turn."""
    mode = get_visual_mode(store, sid)
    if mode == "off":
        return False
    if mode == "auto":
        return True
    return wants_visual(prompt)
