"""MCP tool definitions and dispatcher for `show_visual` and `visual_guide`."""
from __future__ import annotations

from typing import Any

from .guide import GUIDE_TOPICS, get_guide
from .lint import lint_visual
from .store import MAX_HEIGHT, MIN_HEIGHT, VisualError, save_visual

TOOL_NAMES = ("show_visual", "visual_guide")

PROMPT_HINT = (
    'Call visual_guide then show_visual for one inline visual (even without "vẽ") when explaining '
    "a flow/pipeline/loop, architecture/deployment, comparison of 2-4 options, timeline, or 6+ numbers. "
    "Skip short, definitions, code-only, small lists/tables, or text-only replies. "
    "Inside: visual + <=1 short panel; long tables/prose go in chat. "
    'Reply in 2-4 takeaway sentences; never repeat steps/labels or say "above"/"below". Never publish externally.'
)

_SHOW_VISUAL_DESCRIPTION = (
    "Render one interactive visual (diagram, chart, math plot, timeline) inline in chat. "
    'Draw on your own (even if the user did not say "vẽ") when explaining: '
    "(1) a flow, pipeline, loop, or algorithm (e.g. agentic RAG, CI/CD, auth flow); "
    "(2) an architecture or deployment (machines, containers, networks, ports, who can reach what); "
    "(3) a comparison of 2-4 setups or options; (4) a timeline; or (5) 6 or more numbers. "
    "Do NOT draw for short answers, definitions, code-only answers, small lists/tables, or text-only requests. "
    "Inside the visual: the diagram/chart plus at most one short detail panel; put long tables and explanations in chat. "
    "Afterward, reply in 2-4 sentences of takeaways or next steps; do not repeat its steps/labels "
    'or point to its position ("above", "below", "khung bên dưới"). '
    "Read visual_guide first; pass id for v2+; fix lint errors and retry at most twice."
)

_VISUAL_GUIDE_DESCRIPTION = (
    "Read BoxFox visual authoring rules, CSS tokens, bf bridge API, bundled libs (chart, d3, katex), "
    "and examples before calling show_visual."
)

TOOLS = [
    {
        "name": "show_visual",
        "description": _SHOW_VISUAL_DESCRIPTION,
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {
                    "type": "string",
                    "description": "Short descriptive title for the visual.",
                },
                "code": {
                    "type": "string",
                    "description": (
                        "SVG or HTML fragment (no <html>/<head> needed). "
                        "Declare libs via <script src=\"bf-lib:chart|d3|katex\"></script>."
                    ),
                },
                "id": {
                    "type": "string",
                    "description": "Existing visual id to update with a new version (v2, v3...).",
                },
                "height": {
                    "type": "integer",
                    "minimum": MIN_HEIGHT,
                    "maximum": MAX_HEIGHT,
                    "description": "Optional initial height in pixels.",
                },
            },
            "required": ["title", "code"],
            "additionalProperties": False,
        },
    },
    {
        "name": "visual_guide",
        "description": _VISUAL_GUIDE_DESCRIPTION,
        "inputSchema": {
            "type": "object",
            "properties": {
                "topics": {
                    "type": "array",
                    "items": {"type": "string", "enum": list(GUIDE_TOPICS)},
                    "description": "Guide topics to load: chart, diagram, interactive, data, math.",
                },
            },
            "additionalProperties": False,
        },
    },
]


def call(store: Any, sid: str, name: str, arguments: dict[str, Any], *, now: float | None = None) -> dict[str, Any]:
    """Dispatch `show_visual` or `visual_guide`; returns `{'error': ...}` on validation or lint failure."""
    try:
        if not isinstance(arguments, dict):
            raise VisualError("INVALID_ARGS", "arguments must be an object.")
        if name == "visual_guide":
            if not set(arguments).issubset({"topics"}):
                raise VisualError("INVALID_ARGS", "visual_guide accepts optional topics only.")
            raw_topics = arguments.get("topics")
            if raw_topics is not None:
                if not isinstance(raw_topics, list) or any(
                    not isinstance(t, str) or t not in GUIDE_TOPICS for t in raw_topics
                ):
                    raise VisualError("INVALID_ARGS", f"topics must be a list of: {', '.join(GUIDE_TOPICS)}.")
            return get_guide(raw_topics)
        if name == "show_visual":
            if not set(arguments).issubset({"title", "code", "id", "height"}):
                raise VisualError("INVALID_ARGS", "show_visual accepts title, code, optional id, and optional height.")
            title = arguments.get("title")
            code = arguments.get("code")
            visual_id = arguments.get("id")
            height = arguments.get("height")
            if not isinstance(title, str) or not title.strip():
                raise VisualError("INVALID_ARGS", "title must be a non-empty string.")
            if not isinstance(code, str) or not code.strip():
                raise VisualError("INVALID_ARGS", "code must be a non-empty string.")
            if visual_id is not None and not isinstance(visual_id, str):
                raise VisualError("INVALID_ARGS", "id must be a string.")
            if height is not None and (type(height) is not int or height < MIN_HEIGHT or height > MAX_HEIGHT):
                raise VisualError("INVALID_ARGS", f"height must be an integer between {MIN_HEIGHT} and {MAX_HEIGHT}.")

            report = lint_visual(code, title=title)
            if report["errors"]:
                return {
                    "error": "Visual blocked by lint checks. Fix the blocking errors and retry (max 2 retries).",
                    "lint": {
                        "errors": report["errors"],
                        "warnings": report["warnings"],
                    },
                }

            saved = save_visual(
                store,
                sid,
                title=title,
                code=code,
                libs=report["libs"],
                lint={"errors": [], "warnings": report["warnings"]},
                visual_id=visual_id,
                height=height,
                now=now,
            )
            result: dict[str, Any] = {
                "id": saved["id"],
                "version": saved["version"],
                "title": saved["title"],
                "lint": saved["lint"],
            }
            if "height" in saved:
                result["height"] = saved["height"]
            return result
        raise VisualError("UNKNOWN_TOOL", f"Unknown tool '{name}'.")
    except VisualError as exc:
        return {"error": exc.message, **({"code": exc.code} if exc.code else {})}
    except KeyError:
        return {"error": f"Unknown session '{sid}'."}
