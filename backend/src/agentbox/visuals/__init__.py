"""Interactive chat visuals: storage, static lint, on-demand guide, exposure gate, and MCP tools."""
from __future__ import annotations

from .gate import (
    DEFAULT_VISUAL_MODE,
    VISUAL_MODES,
    get_global_visual_mode,
    get_visual_mode,
    set_global_visual_mode,
    set_visual_mode,
    visual_tools_enabled,
    wants_visual,
)
from .guide import GUIDE_EXAMPLES, GUIDE_TOPICS, get_guide
from .lint import ALLOWED_LIBS, extract_libs, lint_visual
from .store import (
    MAX_CODE_BYTES,
    MAX_STATE_BYTES,
    MAX_TOTAL_DOC_BYTES,
    VisualError,
    get_visual,
    get_visual_version,
    list_visuals,
    put_visual_state,
    save_visual,
    set_notifier,
)
from .tools import PROMPT_HINT, TOOL_NAMES, TOOLS, call

__all__ = [
    "ALLOWED_LIBS",
    "DEFAULT_VISUAL_MODE",
    "GUIDE_EXAMPLES",
    "GUIDE_TOPICS",
    "MAX_CODE_BYTES",
    "MAX_STATE_BYTES",
    "MAX_TOTAL_DOC_BYTES",
    "PROMPT_HINT",
    "TOOL_NAMES",
    "TOOLS",
    "VISUAL_MODES",
    "VisualError",
    "call",
    "extract_libs",
    "get_global_visual_mode",
    "get_guide",
    "get_visual",
    "get_visual_mode",
    "get_visual_version",
    "lint_visual",
    "list_visuals",
    "put_visual_state",
    "save_visual",
    "set_global_visual_mode",
    "set_notifier",
    "set_visual_mode",
    "visual_tools_enabled",
    "wants_visual",
]
