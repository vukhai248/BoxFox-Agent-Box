"""Live canvas design mock store, HTML/DOM ops, agent tools, and events."""
from __future__ import annotations

from .compare import compare_frame, compare_page_with_frame
from .components import lookup_known_components, record_mark_components
from .context import get_context, project_brief, write_design_md
from .gate import (
    CANVAS_LEVELS,
    CANVAS_MODES,
    DEFAULT_CANVAS_MODE,
    DEFAULT_QUICK_EDITS,
    QUICK_EDITS_MODES,
    canvas_level,
    classify_prompt,
    get_canvas_mode,
    get_canvas_settings,
    get_last_canvas_level,
    get_quick_edits_mode,
    record_canvas_level,
    set_canvas_mode,
    set_canvas_settings,
    set_quick_edits_mode,
)
from .comments import add_comment, delete_comment, list_comments, update_comment
from .guide import GUIDE_TOPICS, guide
from .history import duplicate_frame, list_versions, read_version, restore_version
from .lint import lint_report
from .handoff import HANDOFF_INSTRUCTIONS, HANDOFF_PARTS, build_handoff, handoff_from_frame
from .ops import DesignMockError
from .store import (
    FRAME_LOCK_TTL,
    OWNER_AGENT,
    OWNER_ALLOWED_OPS,
    apply_ops,
    apply_owner_ops,
    get_outline,
    get_shared_style_bytes,
    has_frames,
    list_frames,
    read_frame,
    release_locks,
    resolve_task_sid,
    set_frame_status,
)
from .tools import OFFER_HINT, PROMPT_HINT, TOOL_NAMES, TOOLS, call, call_async, wants_design_hint
from .usage import canvas_usage, extract_usage_tokens

__all__ = [
    "call_async",
    "canvas_usage",
    "compare_frame",
    "compare_page_with_frame",
    "extract_usage_tokens",
    "lookup_known_components",
    "record_mark_components",
    "update_comment",
    "restore_version",
    "read_version",
    "list_versions",
    "list_comments",
    "duplicate_frame",
    "delete_comment",
    "add_comment",
    "CANVAS_LEVELS",
    "CANVAS_MODES",
    "DEFAULT_CANVAS_MODE",
    "DEFAULT_QUICK_EDITS",
    "DesignMockError",
    "FRAME_LOCK_TTL",
    "GUIDE_TOPICS",
    "HANDOFF_INSTRUCTIONS",
    "HANDOFF_PARTS",
    "OFFER_HINT",
    "OWNER_AGENT",
    "OWNER_ALLOWED_OPS",
    "PROMPT_HINT",
    "QUICK_EDITS_MODES",
    "TOOL_NAMES",
    "TOOLS",
    "apply_ops",
    "apply_owner_ops",
    "build_handoff",
    "call",
    "canvas_level",
    "classify_prompt",
    "get_canvas_mode",
    "get_canvas_settings",
    "get_context",
    "get_last_canvas_level",
    "get_outline",
    "get_quick_edits_mode",
    "get_shared_style_bytes",
    "guide",
    "handoff_from_frame",
    "has_frames",
    "lint_report",
    "list_frames",
    "project_brief",
    "read_frame",
    "record_canvas_level",
    "release_locks",
    "resolve_task_sid",
    "set_canvas_mode",
    "set_canvas_settings",
    "set_frame_status",
    "set_quick_edits_mode",
    "wants_design_hint",
    "write_design_md",
]
