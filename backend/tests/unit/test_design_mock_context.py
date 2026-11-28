"""Unit tests for `mock_context` (project scan, cache, DESIGN.md, styleHead), `mock_guide`, and the handoff `project`."""
from __future__ import annotations

import json
import os
from pathlib import Path

from agentbox.design_mock import TOOLS, apply_ops, build_handoff, call as mock_tool_call, get_shared_style_bytes
from agentbox.design_mock.context import MAX_CONTEXT_BYTES, css_root_vars, tailwind_tokens
from agentbox.design_mock.guide import GUIDE, GUIDE_TOPICS
from agentbox.design_mock.tools import OFFER_HINT, PROMPT_HINT, TOOL_NAMES
from agentbox.memory.session_store import SessionStore

README = """# Shop app

Screens live in `src/screens/` (one file per route); shared components go in `src/components/`.
Run `npm run dev` to start.
"""

TAILWIND = """/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ['./src/**/*.{js,jsx,ts,tsx}'], // https://tailwindcss.com
  theme: {
    extend: {
      colors: {
        primary: { DEFAULT: '#2563eb', 600: '#1d4ed8' },
        ink: '#0f172a',
      },
      fontFamily: { sans: ['Inter', 'sans-serif'] },
      borderRadius: { card: '12px' },
    },
  },
  plugins: [require('@tailwindcss/forms')],
}
"""


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _react_project(root: Path, *, screens_dir: bool = True) -> Path:
    _write(root / "package.json", json.dumps({
        "name": "shop",
        "dependencies": {"react": "^18.3.1", "react-dom": "^18.3.1", "react-router-dom": "^6.26.0"},
        "devDependencies": {"tailwindcss": "^3.4.10", "vite": "^5.4.0"},
    }))
    _write(root / "tailwind.config.js", TAILWIND)
    _write(root / "src" / "index.css", "@tailwind base;\n/* tokens */\n:root {\n  --color-bg: #ffffff;\n  --color-text: #0f172a;\n  --radius-md: 8px;\n}\n.dark { --color-bg: #000; }\n")
    _write(root / "src" / "components" / "Button.jsx", "export default function Button({ children }) { return <button>{children}</button>; }\n")
    _write(root / "src" / "components" / "Card.tsx", "export const Card = () => null;\nexport function CardHeader() { return null; }\n")
    _write(root / "src" / "components" / "ui" / "Badge.tsx", "const Badge = () => null;\nexport { Badge };\n")
    _write(root / "src" / "components" / "Button.test.jsx", "export function ButtonTest() {}\n")
    _write(root / "node_modules" / "lib" / "components" / "Hidden.jsx", "export function Hidden() {}\n")
    if screens_dir:
        _write(root / "src" / "screens" / "Home.jsx", "export default function Home() { return null; }\n")
    _write(root / "README.md", README)
    return root


def _store(tmp_path: Path):
    store = SessionStore(tmp_path / "sessions.sqlite")
    return store, store.create({"route": {"cli": "claude"}})["id"]


def test_mock_context_scans_react_tailwind_project(tmp_path):
    store, sid = _store(tmp_path)
    project = _react_project(tmp_path / "proj")
    ctx = mock_tool_call(store, sid, "mock_context", {}, workspace=str(project))
    assert "error" not in ctx
    assert ctx["framework"] == "react" and ctx["routing"] == "react-router"
    assert ctx["styling"][0] == "tailwind"
    tokens = ctx["tokens"]
    assert tokens["--color-bg"] == "#ffffff" and tokens["--radius-md"] == "8px"
    assert tokens["--color-primary"] == "#2563eb" and tokens["--color-primary-600"] == "#1d4ed8"
    assert tokens["--color-ink"] == "#0f172a" and tokens["--font-sans"] == "Inter, sans-serif"
    assert tokens["--radius-card"] == "12px"
    assert set(ctx["tokenFiles"]) == {"src/index.css", "tailwind.config.js"}
    comps = ctx["components"]
    assert comps["Button"] == "src/components/Button.jsx"
    assert comps["Card"] == comps["CardHeader"] == "src/components/Card.tsx"
    assert comps["Badge"] == "src/components/ui/Badge.tsx"
    assert "Hidden" not in comps and "ButtonTest" not in comps
    assert ctx["screensDir"] == "src/screens" and ctx["screens"] == ["Home.jsx"]
    assert any("src/screens/" in line for line in ctx["conventions"])
    assert ctx["hasUI"] is True and ctx["cached"] is False
    head = ctx["styleHead"]
    assert head.startswith("<style>:root{") and "--color-primary:#2563eb" in head and head.endswith("</style>")
    assert "body{" in head and "font-family:var(--font-sans)" in head and "background:var(--color-bg)" in head
    assert len(json.dumps(ctx, ensure_ascii=False, separators=(",", ":")).encode()) <= MAX_CONTEXT_BYTES
    # Default: nothing is written into the project.
    assert not (project / ".boxfox").exists()

    # The styleHead goes straight into style.set.
    apply_ops(store, sid, [{"op": "style.set", "head": head}], now=1.0)
    assert get_shared_style_bytes(store, sid) > 50


def test_mock_context_cache_follows_mtimes_and_refresh(tmp_path):
    store, sid = _store(tmp_path)
    project = _react_project(tmp_path / "proj")
    first = mock_tool_call(store, sid, "mock_context", {}, workspace=str(project))
    again = mock_tool_call(store, sid, "mock_context", {}, workspace=str(project))
    assert first["cached"] is False and again["cached"] is True
    assert {k: v for k, v in again.items() if k != "cached"} == {k: v for k, v in first.items() if k != "cached"}

    css = project / "src" / "index.css"
    css.write_text(css.read_text(encoding="utf-8").replace("#ffffff", "#fafafa"), encoding="utf-8")
    stat = css.stat()
    os.utime(css, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    changed = mock_tool_call(store, sid, "mock_context", {}, workspace=str(project))
    assert changed["cached"] is False and changed["tokens"]["--color-bg"] == "#fafafa"

    # A new component file changes its folder's mtime.
    _write(project / "src" / "components" / "Avatar.jsx", "export function Avatar() {}\n")
    comp_dir = project / "src" / "components"
    st = comp_dir.stat()
    os.utime(comp_dir, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    added = mock_tool_call(store, sid, "mock_context", {}, workspace=str(project))
    assert added["cached"] is False and added["components"]["Avatar"] == "src/components/Avatar.jsx"

    refreshed = mock_tool_call(store, sid, "mock_context", {"refresh": True}, workspace=str(project))
    assert refreshed["cached"] is False
    assert mock_tool_call(store, sid, "mock_context", {"refresh": "yes"}, workspace=str(project))["error"]
    assert mock_tool_call(store, sid, "mock_context", {"other": 1}, workspace=str(project))["error"]


def test_mock_context_writes_design_md_only_when_asked(tmp_path):
    store, sid = _store(tmp_path)
    project = _react_project(tmp_path / "proj")
    ctx = mock_tool_call(store, sid, "mock_context", {"write": True}, workspace=str(project))
    assert ctx["wrote"] == ".boxfox/DESIGN.md"
    text = (project / ".boxfox" / "DESIGN.md").read_text(encoding="utf-8")
    assert text.startswith("---\nframework: \"react\"\n")
    front = text.split("---")[1]
    assert '"--color-primary": "#2563eb"' in front and 'screensDir: "src/screens"' in front
    assert "## Components" in text and "- Button: `src/components/Button.jsx`" in text
    assert "## Conventions (from README/AGENTS.md)" in text
    # The written file is not scanned back in as part of the project.
    again = mock_tool_call(store, sid, "mock_context", {"refresh": True}, workspace=str(project))
    assert ".boxfox/DESIGN.md" not in json.dumps(again)


def test_mock_context_without_ui_or_workspace(tmp_path):
    store, sid = _store(tmp_path)
    assert "no project folder" in mock_tool_call(store, sid, "mock_context", {})["error"]
    empty = tmp_path / "empty"
    _write(empty / "notes.txt", "hello")
    ctx = mock_tool_call(store, sid, "mock_context", {}, workspace=str(empty))
    assert ctx["hasUI"] is False and ctx["framework"] is None and ctx["tokens"] == {} and ctx["styleHead"] == ""
    missing = mock_tool_call(store, sid, "mock_context", {}, workspace=str(tmp_path / "nope"))
    assert "error" in missing


def test_screens_dir_falls_back_to_readme_and_caps_hold(tmp_path):
    store, sid = _store(tmp_path)
    project = _react_project(tmp_path / "proj", screens_dir=False)
    for i in range(70):
        _write(project / "src" / "components" / f"Widget{i:02d}.jsx",
               f"export function Widget{i:02d}LongComponentNameForSizeChecks() {{ return null; }}\n")
    ctx = mock_tool_call(store, sid, "mock_context", {}, workspace=str(project))
    assert ctx["screensDir"] == "src/screens" and ctx["screens"] == []
    assert len(ctx["components"]) <= 40
    assert len(json.dumps(ctx, ensure_ascii=False, separators=(",", ":")).encode()) <= MAX_CONTEXT_BYTES


def test_scan_never_leaves_workspace_and_parsers(tmp_path):
    outside = tmp_path / "outside"
    _write(outside / "components" / "Secret.jsx", "export function Secret() {}\n")
    project = _react_project(tmp_path / "proj")
    try:
        os.symlink(outside, project / "src" / "linked", target_is_directory=True)
    except (OSError, NotImplementedError):
        pass
    store, sid = _store(tmp_path)
    ctx = mock_tool_call(store, sid, "mock_context", {}, workspace=str(project))
    assert "Secret" not in ctx["components"]

    assert css_root_vars("@theme { --color-brand: oklch(0.6 0.2 250); }\n:root{--gap: 4px}") == {
        "--color-brand": "oklch(0.6 0.2 250)", "--gap": "4px"}
    assert tailwind_tokens("theme: { colors: { ...defaults, brand: '#f00', gray: { 100: '#eee' } } }") == {
        "--color-brand": "#f00", "--color-gray-100": "#eee"}


def test_handoff_summary_gets_project_field(tmp_path):
    store, sid = _store(tmp_path)
    project = _react_project(tmp_path / "proj")
    apply_ops(store, sid, [{"op": "frame.create", "frame": "f1", "title": "Home", "width": 390},
                           {"op": "node.insert", "frame": "f1", "anchor": "body", "position": "append",
                            "html": "<main><h1>Hi</h1></main>"}], now=1.0)
    plain = build_handoff(store, sid, "f1")
    assert "project" not in plain
    summary = mock_tool_call(store, sid, "mock_handoff", {"frame": "f1"}, workspace=str(project))
    proj = summary["project"]
    assert proj["framework"] == "react" and proj["screensDir"] == "src/screens" and "tailwind" in proj["styling"]
    assert 1 <= len(proj["components"]) <= 10 and "src/screens/" in proj["note"]
    html_part = mock_tool_call(store, sid, "mock_handoff", {"frame": "f1", "part": "html"}, workspace=str(project))
    assert "project" not in html_part


def test_mock_guide_topics_sizes_and_hint():
    full = mock_tool_call(None, "s", "mock_guide", {})
    assert full["topic"] == "all" and len(full["guide"]) <= 2000
    for topic in GUIDE_TOPICS:
        assert mock_tool_call(None, "s", "mock_guide", {"topic": topic})["guide"] == GUIDE[topic]
    assert "mock_context" in GUIDE["workflow"] and "mock_lint" in GUIDE["workflow"]
    assert "tokens, components and folders" in GUIDE["workflow"]
    assert "at most 2 project files" in GUIDE["workflow"]
    assert "refresh: true" in GUIDE["workflow"]
    assert "44px" in GUIDE["quality"] and "4.5:1" in GUIDE["quality"]
    assert "node.move" in GUIDE["edit"] and "input.fill" in GUIDE["edit"]
    assert all(scope in GUIDE["build"] for scope in ("screen", "part", "layout", "style", "component"))
    assert "error" in mock_tool_call(None, "s", "mock_guide", {"topic": "colors"})
    assert len(PROMPT_HINT) <= 700 and "mock_guide" in PROMPT_HINT and "mock_context" in PROMPT_HINT
    assert len(OFFER_HINT) <= 300


def test_new_tools_registered_with_string_enums_only():
    from agentbox.delegation import mcp_server

    names = {tool["name"] for tool in TOOLS}
    assert {"mock_context", "mock_guide", "mock_lint"} <= names == set(TOOL_NAMES)
    assert set(TOOL_NAMES) == set(mcp_server._CANVAS_TOOL_NAMES)

    def walk(node):
        if isinstance(node, dict):
            if "enum" in node:
                assert node.get("type") == "string" and all(isinstance(v, str) for v in node["enum"]), node
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(TOOLS)
