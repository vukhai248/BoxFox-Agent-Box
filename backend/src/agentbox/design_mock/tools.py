"""MCP tools and prompt hint for the live canvas design mock service."""

from __future__ import annotations

import asyncio
from typing import Any

from .context import get_context, write_design_md
from .gate import classify_prompt
from .guide import GUIDE_TOPICS, guide
from .lint import EDIT_LINT_MAX_BATCH, EDIT_LINT_MAX_FRAME, lint_frame, lint_report, new_issues
from .handoff import HANDOFF_PARTS, build_handoff
from .ops import (
    DesignMockError,
    MAX_FRAME_HEIGHT,
    MAX_FRAME_WIDTH,
    MAX_NOTES_LEN,
    MAX_OPS_PER_BATCH,
    MAX_PRESET_LEN,
    MIN_FRAME_HEIGHT,
    MIN_FRAME_WIDTH,
    POSITIONS,
)
from .fidelity import (
    BUILD_MODES,
    BUILD_SCOPES,
    NODE_REQUIRED_SCOPES,
    check_fidelity,
    fidelity_brief,
    normalize_mode,
    normalize_scope,
    read_project_files,
)
from .comments import MAX_RESOLVE, open_comment_counts, tool_call as comments_tool_call
from .store import (
    MAX_IMPLEMENTED_FILES,
    _design_root,
    apply_ops,
    get_frame,
    get_outline,
    get_shared_style_bytes,
    list_frames,
    read_frame,
    resolve_task_sid,
    set_frame_build_prefs,
    set_frame_status,
)

TOOL_NAMES = (
    "mock_frames", "mock_outline", "mock_read", "mock_edit", "mock_handoff", "mock_check", "mock_mark",
    "mock_context", "mock_guide", "mock_lint", "mock_comments", "mock_compare",
)

PROMPT_HINT = (
    "For UI mocks on the BoxFox Canvas use the mock_* tools, not HTML files. Call mock_guide once before designing "
    "and follow it (mock_context, then style.set from its styleHead). To edit, inspect with mock_outline and "
    "mock_edit only the target node. Delegate only for 5+ screens or when the owner asks: create all frames first, "
    "delegate_task (wait: false) with each helper's frame id and a 2-4 line spec, build the first screen yourself, "
    "do not edit frames you gave away; before finishing, check child_status and build any screen yourself if a "
    "helper failed or left it empty. When the owner points at canvas comments, use mock_comments (mock_guide edit)."
)

OFFER_HINT = (
    "A quick UI mock on the BoxFox Canvas may help here; ask the owner one short question before opening the canvas "
    "unless they already asked to go ahead."
)


def wants_design_hint(prompt: object) -> bool:
    """Thin wrapper kept for existing callers/tests: True when the canvas gate classifies `prompt` above `'none'`."""
    return classify_prompt(prompt) != "none"


_EDIT_DESCRIPTION = (
    "Edit canvas frames atomically. Put shared CSS in style.set first, frame.create (title, width 320-2560, optional "
    "height=artboard, preset, head; frame.resize changes size), then build in 4-6 calls of ~1.5-3 KB (anchor='body' "
    "position='append', chain n1, n2…). node.move reorders; input.fill sets sample input. Inline <script>/on* run "
    "sandboxed; external scripts/links/URLs are stripped. Reserve frame.regenerate for full rewrites. "
    "Slides: frame.create with deck (1280x720 default), notes, index; frame.notes sets notes; deck.order reorders."
)

_POS = {"type": "string", "enum": list(POSITIONS)}

_OP_SCHEMA = {
    "type": "object",
    "properties": {
        "op": {
            "type": "string",
            "enum": [
                "style.set",
                "frame.create",
                "frame.resize",
                "frame.rename",
                "frame.remove",
                "frame.notes",
                "deck.order",
                "frame.regenerate",
                "node.insert",
                "node.replace",
                "node.remove",
                "node.text",
                "node.attrs",
                "node.move",
                "node.copy",
                "input.fill",
            ],
        },
        "frame": {"type": "string", "description": "Frame id (overrides top-level frame parameter)."},
        "title": {"type": "string", "description": "Frame title (frame.create / frame.rename)."},
        "width": {"type": "integer", "minimum": MIN_FRAME_WIDTH, "maximum": MAX_FRAME_WIDTH, "description": "Width (px)."},
        "height": {"type": "integer", "minimum": MIN_FRAME_HEIGHT, "maximum": MAX_FRAME_HEIGHT, "description": "Fixed artboard height (px); omit for screen."},
        "preset": {"type": "string", "maxLength": MAX_PRESET_LEN, "description": "Size label."},
        "deck": {"type": "string", "description": "Slide deck id (frame.create / deck.order)."},
        "notes": {"type": "string", "maxLength": MAX_NOTES_LEN, "description": "Speaker notes for a slide (frame.create / frame.notes)."},
        "index": {"type": "integer", "minimum": 0, "description": "0-based slide position in deck (frame.create)."},
        "frames": {"type": "array", "items": {"type": "string"}, "description": "Ordered slide ids for deck.order."},
        "head": {"type": "string", "description": "Shared <style>/inline <script> for style.set or frame <head>."},
        "anchor": {"type": "string", "description": "Existing data-bf-id, or 'body' for top-level append/prepend."},
        "position": _POS,
        "node": {"type": "string", "description": "Existing element data-bf-id."},
        "html": {"type": "string", "description": "HTML snippet (or full document for frame.regenerate)."},
        "text": {"type": "string", "description": "Replacement text content for node.text."},
        "class": {"type": "string", "description": "Replacement class attribute for node.attrs."},
        "style": {"type": "string", "description": "Replacement inline style attribute for node.attrs."},
        "attrs": {"type": "object", "description": "Attribute map (null removes an attribute)."},
        "value": {"type": "string", "description": "Input/textarea value for input.fill."},
        "from": {
            "type": "object",
            "properties": {"frame": {"type": "string"}, "node": {"type": "string"}},
            "required": ["node"],
            "additionalProperties": False,
        },
        "to": {
            "type": "object",
            "properties": {"frame": {"type": "string"}, "anchor": {"type": "string"}, "position": _POS},
            "required": ["anchor", "position"],
            "additionalProperties": False,
        },
    },
    "required": ["op"],
    "additionalProperties": False,
}

TOOLS = [
    {
        "name": "mock_frames",
        "description": "List all mock frames in this task (id, title, width, version, active lock owner, open comments).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "mock_outline",
        "description": "Inspect a frame's element tree as a compact indented outline with data-bf-id, tags, classes, and short text.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "frame": {"type": "string", "description": "Frame id from mock_frames."},
                "node": {"type": "string", "description": "Optional element id to inspect only its subtree."},
                "maxLines": {"type": "integer", "minimum": 10, "maximum": 300},
            },
            "required": ["frame"],
            "additionalProperties": False,
        },
    },
    {
        "name": "mock_read",
        "description": "Read the current sanitized HTML of a frame (or one element subtree).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "frame": {"type": "string", "description": "Frame id."},
                "node": {"type": "string", "description": "Optional element data-bf-id to read only that node."},
            },
            "required": ["frame"],
            "additionalProperties": False,
        },
    },
    {
        "name": "mock_edit",
        "description": _EDIT_DESCRIPTION,
        "inputSchema": {
            "type": "object",
            "properties": {
                "frame": {"type": "string", "description": "Default target frame id for ops that omit their own frame."},
                "ops": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": MAX_OPS_PER_BATCH,
                    "items": _OP_SCHEMA,
                },
            },
            "required": ["ops"],
            "additionalProperties": False,
        },
    },
    {
        "name": "mock_handoff",
        "description": (
            "Extract a handoff package from a canvas frame before building it in code. "
            "Start with part='summary' (sections, tokens, interactions, assets, instructions), then fetch 'html', 'css', or 'script'."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "frame": {"type": "string", "description": "Frame id."},
                "node": {"type": "string", "description": "Element data-bf-id (required for part/component)."},
                "part": {"type": "string", "enum": list(HANDOFF_PARTS), "description": "'summary', 'html', 'css', or 'script'."},
                "scope": {"type": "string", "enum": list(BUILD_SCOPES), "description": "Build scope (default: frame's or 'screen')."},
                "mode": {"type": "string", "enum": list(BUILD_MODES), "description": "'guide' (fit project) or 'exact' (copy as-is)."},
            },
            "required": ["frame"],
            "additionalProperties": False,
        },
    },
    {
        "name": "mock_check",
        "description": (
            "Static fidelity check of project files against a canvas frame for the chosen scope/mode. "
            "Run before mock_mark and fix what is missing."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "frame": {"type": "string", "description": "Frame id."},
                "files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": MAX_IMPLEMENTED_FILES,
                    "description": "Project-relative file paths.",
                },
                "scope": {"type": "string", "enum": list(BUILD_SCOPES), "description": "Build scope (defaults to frame's)."},
                "mode": {"type": "string", "enum": list(BUILD_MODES), "description": "'guide' or 'exact'."},
                "node": {"type": "string", "description": "Element data-bf-id (for part/component)."},
            },
            "required": ["frame", "files"],
            "additionalProperties": False,
        },
    },
    {
        "name": "mock_mark",
        "description": "Mark a canvas frame as implemented after building it in code, listing changed files.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "frame": {"type": "string", "description": "Frame id."},
                "status": {"type": "string", "enum": ["implemented"], "description": "'implemented'."},
                "files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": MAX_IMPLEMENTED_FILES,
                    "description": "Project-relative changed file paths (max 50).",
                },
                "scope": {"type": "string", "enum": list(BUILD_SCOPES), "description": "Build scope used."},
                "mode": {"type": "string", "enum": list(BUILD_MODES), "description": "'guide' or 'exact'."},
                "node": {"type": "string", "description": "Element data-bf-id (for part/component)."},
            },
            "required": ["frame", "status", "files"],
            "additionalProperties": False,
        },
    },
]


TOOLS += [
    {
        "name": "mock_context",
        "description": (
            "Scan this task's project folder (cached): framework, styling, tokens, components, screens folder, "
            "conventions, and styleHead to pass to style.set. write: true also saves .boxfox/DESIGN.md."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "refresh": {"type": "boolean", "description": "Rescan even if nothing changed."},
                "write": {"type": "boolean", "description": "Also write .boxfox/DESIGN.md into the project."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "mock_guide",
        "description": "The canvas design guide; read once before designing (pass topic='slides' for slide decks).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "topic": {
                    "type": "string",
                    "enum": list(GUIDE_TOPICS),
                    "description": "Omit for general topics; pass 'slides' for slide decks.",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "mock_lint",
        "description": "Static check of a frame: contrast, text < 12px, tap targets < 44px, img alt, overflow, off-token colours.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "frame": {"type": "string", "description": "Frame id."},
                "node": {"type": "string", "description": "Optional element data-bf-id to check only its subtree."},
            },
            "required": ["frame"],
            "additionalProperties": False,
        },
    },
]


TOOLS.append({
    "name": "mock_comments",
    "description": "Owner comments on canvas elements. No args: list open ones. resolve: mark ids done. reply: answer one.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "frame": {"type": "string", "description": "Only this frame."},
            "resolve": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_RESOLVE},
            "reply": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "text": {"type": "string"}},
                "required": ["id", "text"],
                "additionalProperties": False,
            },
        },
        "additionalProperties": False,
    },
})

TOOLS.append({
    "name": "mock_compare",
    "description": "Compare a built localhost page in the in-app browser with a mock frame (structure and text, not pixels).",
    "inputSchema": {
        "type": "object",
        "properties": {
            "frame": {"type": "string", "description": "Frame id."},
            "url": {"type": "string", "description": "Local URL (http://localhost or http://127.0.0.1 only)."},
            "width": {"type": "integer", "description": "Optional viewport width (e.g. 390, 768, 1280)."},
            "screenshot": {"type": "boolean", "description": "Include page PNG (costs image tokens)."},
        },
        "required": ["frame", "url"],
        "additionalProperties": False,
    },
})


def _cache_dir(store, sid: str):
    store.get(sid)
    return _design_root(store, resolve_task_sid(store, sid))


def _frame_size(frame: dict[str, Any]) -> int:
    return len(str(frame.get("body") or "").encode("utf-8")) + len(str(frame.get("head") or "").encode("utf-8"))


def _batch_bytes(ops: Any) -> int:
    if not isinstance(ops, list):
        return 0
    return sum(
        len(str(op.get(key) or "").encode("utf-8"))
        for op in ops if isinstance(op, dict) for key in ("html", "head", "text", "value", "notes")
    )


def _edit_with_lint(store, sid: str, ops: Any, frame_id: str | None, now: float | None) -> dict[str, Any]:
    """Apply a mock_edit batch; add `lint` with up to 3 issues the batch introduced (skipped for big batches/frames)."""
    if _batch_bytes(ops) > EDIT_LINT_MAX_BATCH:
        return apply_ops(store, sid, ops, frame_id=frame_id, now=now)
    existing = {f["id"] for f in list_frames(store, sid)}
    referenced: list[str] = []
    for op in ops if isinstance(ops, list) else []:
        fid = op.get("frame") if isinstance(op, dict) and isinstance(op.get("frame"), str) else frame_id
        if fid and fid in existing and fid not in referenced:
            referenced.append(fid)
    before: dict[str, list[dict[str, Any]] | None] = {}
    for fid in referenced[:3]:
        frame = get_frame(store, sid, fid)
        before[fid] = lint_frame(frame) if _frame_size(frame) <= EDIT_LINT_MAX_FRAME else None
    result = apply_ops(store, sid, ops, frame_id=frame_id, now=now)
    touched = result.get("frames") or []
    fresh: list[dict[str, Any]] = []
    more = 0
    linted = 0
    for fid in touched:
        if linted >= 3:
            break
        if fid in before:
            prior = before[fid]
        elif fid not in existing:
            prior = []  # Created in this batch: everything in it is new.
        else:
            continue  # Touched indirectly (e.g. by a shared style.set) without a before-state.
        if prior is None:
            continue
        try:
            frame = get_frame(store, sid, fid)
        except DesignMockError:
            continue  # Removed in this batch.
        if _frame_size(frame) > EDIT_LINT_MAX_FRAME:
            continue
        linted += 1
        issues, hidden = new_issues(prior, lint_frame(frame))
        more += hidden
        fresh.extend({**issue, "frame": fid} if len(touched) > 1 else issue for issue in issues)
    if fresh:
        result["lint"] = fresh[:3]
        more += len(fresh) - len(result["lint"])
        if more:
            result["lintMore"] = more
    return result


def _files_arg(files: Any) -> list[str]:
    if not isinstance(files, list) or len(files) > MAX_IMPLEMENTED_FILES or any(not isinstance(f, str) or not f.strip() for f in files):
        raise DesignMockError("INVALID_ARGS", f"files must be a list of up to {MAX_IMPLEMENTED_FILES} project-relative path strings.")
    return [f.strip() for f in files]


def _mode_arg(mode: Any) -> str | None:
    if mode is None:
        return None
    if not isinstance(mode, str) or mode not in BUILD_MODES:
        raise DesignMockError("INVALID_ARGS", f"mode must be one of {', '.join(BUILD_MODES)}.")
    return mode


def _scope_arg(scope: Any) -> str | None:
    if scope is None:
        return None
    if not isinstance(scope, str) or scope not in BUILD_SCOPES:
        raise DesignMockError("INVALID_ARGS", f"scope must be one of {', '.join(BUILD_SCOPES)}.")
    return scope


def _node_arg(node: Any) -> str | None:
    if node is None:
        return None
    if not isinstance(node, str) or not node.strip():
        raise DesignMockError("INVALID_ARGS", "node must be a non-empty string.")
    return node.strip()


def _fidelity(
    store,
    sid: str,
    frame_id: str,
    files: list[str],
    mode: str | None,
    scope: str | None,
    node: str | None,
    workspace: str | None,
    *,
    remember: bool = False,
) -> dict[str, Any]:
    frame = get_frame(store, sid, frame_id)
    eff_mode = normalize_mode(mode if mode is not None else frame.get("buildMode"))
    eff_scope = normalize_scope(scope if scope is not None else frame.get("buildScope"))
    eff_node = node if node is not None else (frame.get("buildNode") if eff_scope in NODE_REQUIRED_SCOPES else None)
    if eff_scope in NODE_REQUIRED_SCOPES and not eff_node:
        raise DesignMockError("INVALID_ARGS", f"scope '{eff_scope}' requires a node id.")
    code, read, skipped = read_project_files(workspace, files)
    report = check_fidelity(frame, code, mode=eff_mode, scope=eff_scope, node=eff_node, files_read=read)
    if remember and (mode is not None or scope is not None or node is not None):
        set_frame_build_prefs(store, sid, frame_id, mode=mode, scope=scope, node=node)
    report["frame"] = frame_id
    report["filesRead"] = read
    if skipped:
        report["filesNotRead"] = skipped
    if not read:
        report["ok"] = False
        report["note"] = "None of the named files could be read from the project folder, so nothing was checked. " + report["note"]
    return report


def call(
    store, sid: str, name: str, arguments: dict[str, Any], *, now: float | None = None, workspace: str | None = None,
) -> dict[str, Any]:
    """Dispatch one `mock_*` tool call; returns `{'error': ...}` on validation or lock failure."""
    try:
        if name == "mock_frames":
            if arguments:
                raise DesignMockError("INVALID_ARGS", "mock_frames takes no arguments.")
            counts = open_comment_counts(store, sid)
            return {
                "frames": [{**f, "openComments": counts.get(f["id"], 0)} for f in list_frames(store, sid, now=now)],
                "sharedStyleBytes": get_shared_style_bytes(store, sid),
            }
        if name == "mock_outline":
            if not set(arguments).issubset({"frame", "node", "maxLines"}) or not isinstance(arguments.get("frame"), str):
                raise DesignMockError("INVALID_ARGS", "mock_outline requires frame (and optional node, maxLines).")
            max_lines = arguments.get("maxLines", 120)
            if type(max_lines) is not int or max_lines < 10 or max_lines > 300:
                raise DesignMockError("INVALID_ARGS", "maxLines must be an integer between 10 and 300.")
            return {
                "frame": arguments["frame"],
                "outline": get_outline(store, sid, arguments["frame"], node_id=arguments.get("node"), max_lines=max_lines),
            }
        if name == "mock_read":
            if not set(arguments).issubset({"frame", "node"}) or not isinstance(arguments.get("frame"), str):
                raise DesignMockError("INVALID_ARGS", "mock_read requires frame (and optional node).")
            return read_frame(store, sid, arguments["frame"], node_id=arguments.get("node"))
        if name == "mock_edit":
            if not set(arguments).issubset({"frame", "ops"}) or "ops" not in arguments:
                raise DesignMockError("INVALID_ARGS", "mock_edit requires ops (and optional frame).")
            frame_id = arguments.get("frame")
            if frame_id is not None and not isinstance(frame_id, str):
                raise DesignMockError("INVALID_ARGS", "frame must be a string.")
            return _edit_with_lint(store, sid, arguments["ops"], frame_id, now)
        if name == "mock_handoff":
            if not set(arguments).issubset({"frame", "node", "part", "mode", "scope"}) or not isinstance(arguments.get("frame"), str) or not arguments["frame"]:
                raise DesignMockError("INVALID_ARGS", "mock_handoff requires frame (and optional node, part, mode, scope).")
            node = _node_arg(arguments.get("node"))
            part = arguments.get("part") or "summary"
            if not isinstance(part, str) or part not in HANDOFF_PARTS:
                raise DesignMockError("INVALID_ARGS", f"part must be one of {', '.join(HANDOFF_PARTS)}.")
            return build_handoff(
                store,
                sid,
                arguments["frame"],
                node=node,
                part=part,
                mode=_mode_arg(arguments.get("mode")),
                scope=_scope_arg(arguments.get("scope")),
                workspace=workspace,
            )
        if name == "mock_context":
            if not set(arguments).issubset({"refresh", "write"}) or any(
                not isinstance(value, bool) for value in arguments.values()
            ):
                raise DesignMockError("INVALID_ARGS", "mock_context takes optional boolean refresh and write.")
            if not workspace:
                return {"error": "This task has no project folder, so there is no project context; invent a small token set."}
            try:
                ctx = get_context(workspace, _cache_dir(store, sid), refresh=bool(arguments.get("refresh")))
                if arguments.get("write"):
                    ctx["wrote"] = write_design_md(workspace, ctx)
            except (OSError, ValueError) as exc:
                return {"error": f"Could not read the project folder: {exc}"}
            return ctx
        if name == "mock_guide":
            topic = arguments.get("topic")
            if not set(arguments).issubset({"topic"}) or (topic is not None and topic not in GUIDE_TOPICS):
                raise DesignMockError("INVALID_ARGS", f"topic must be one of {', '.join(GUIDE_TOPICS)}.")
            return guide(topic)
        if name == "mock_lint":
            if not set(arguments).issubset({"frame", "node"}) or not isinstance(arguments.get("frame"), str) or not arguments["frame"]:
                raise DesignMockError("INVALID_ARGS", "mock_lint requires frame (and optional node).")
            frame = get_frame(store, sid, arguments["frame"])
            node = _node_arg(arguments.get("node"))
            if node and f'data-bf-id="{node}"' not in str(frame.get("body") or ""):
                raise DesignMockError("UNKNOWN_ID", f"Unknown element '{node}' in frame '{arguments['frame']}'.")
            return lint_report(frame, node=node)
        if name == "mock_comments":
            return comments_tool_call(store, sid, arguments, now=now)
        if name == "mock_check":
            if not set(arguments).issubset({"frame", "files", "mode", "scope", "node"}) or not isinstance(arguments.get("frame"), str) or not arguments["frame"]:
                raise DesignMockError("INVALID_ARGS", "mock_check requires frame and files (and optional mode, scope, node).")
            return _fidelity(
                store,
                sid,
                arguments["frame"],
                _files_arg(arguments.get("files")),
                _mode_arg(arguments.get("mode")),
                _scope_arg(arguments.get("scope")),
                _node_arg(arguments.get("node")),
                workspace,
                remember=True,
            )
        if name == "mock_mark":
            if not set(arguments).issubset({"frame", "status", "files", "mode", "scope", "node"}):
                raise DesignMockError("INVALID_ARGS", "mock_mark requires frame, status, and files.")
            frame_id = arguments.get("frame")
            status = arguments.get("status")
            files = arguments.get("files")
            if not isinstance(frame_id, str) or not frame_id:
                raise DesignMockError("INVALID_ARGS", "mock_mark requires a non-empty frame id.")
            if status != "implemented":
                raise DesignMockError("INVALID_STATUS", "mock_mark only supports status 'implemented'.")
            files = _files_arg(files)
            mode = _mode_arg(arguments.get("mode"))
            scope = _scope_arg(arguments.get("scope"))
            node = _node_arg(arguments.get("node"))
            # The check runs on the design as it is now, before the status changes, and is stored with the frame.
            report = _fidelity(store, sid, frame_id, files, mode, scope, node, workspace) if workspace else None
            result = set_frame_status(
                store,
                sid,
                frame_id,
                "implemented",
                files=files,
                now=now,
                mode=report["mode"] if report else mode,
                scope=report["scope"] if report else scope,
                node=report.get("node") if report else node,
                fidelity=fidelity_brief(report) if report and report.get("filesRead") else None,
            )
            if workspace and files:
                try:
                    from .components import record_mark_components
                    record_mark_components(store, workspace, get_frame(store, sid, frame_id), files, now=now)
                except (DesignMockError, OSError, ValueError):
                    pass
            if report:
                result["fidelity"] = report
                if not report["ok"]:
                    result["warning"] = (
                        "Marked implemented, but the check found parts of the design missing in the code. "
                        "Fix them and call mock_mark again, or tell the owner exactly what differs and why."
                    )
            return result
        if name == "mock_compare":
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                return asyncio.run(call_async(store, sid, name, arguments, now=now, workspace=workspace))
            return {"error": "mock_compare must be awaited via call_async inside an active event loop."}
        raise DesignMockError("UNKNOWN_TOOL", f"Unknown tool '{name}'.")
    except DesignMockError as exc:
        return {"error": exc.message}
    except KeyError:
        return {"error": f"Unknown session '{sid}'."}


async def call_async(
    store,
    sid: str,
    name: str,
    arguments: dict[str, Any],
    *,
    now: float | None = None,
    workspace: str | None = None,
    mode: str = "ask",
    notes_dir: str | None = None,
    turn: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Async dispatch for `mock_*` tools (used by `mock_compare` which awaits `browser_bridge`)."""
    if name != "mock_compare":
        return call(store, sid, name, arguments, now=now, workspace=workspace)
    try:
        if not isinstance(arguments, dict) or not set(arguments).issubset({"frame", "url", "width", "screenshot"}):
            raise DesignMockError("INVALID_ARGS", "mock_compare requires frame and url (and optional width, screenshot).")
        from .compare import compare_frame

        return await compare_frame(
            store,
            sid,
            arguments.get("frame"),
            arguments.get("url"),
            width=arguments.get("width"),
            screenshot=arguments.get("screenshot"),
            mode=mode,
            workspace=workspace,
            notes_dir=notes_dir,
            turn=turn,
        )
    except DesignMockError as exc:
        return {"error": exc.message}
    except KeyError:
        return {"error": f"Unknown session '{sid}'."}
