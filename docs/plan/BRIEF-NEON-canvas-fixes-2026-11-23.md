# Brief: canvas fixes from the live check (Gemini 4 Neon high)

Written 2026-11-23 by Claude. Rules: `SUBAGENT-RULES-canvas-2026-11-22.md` (all apply). agy: never set BypassSandbox,
do not run `agy mcp list`; if the sandbox blocks `python`/`pnpm.cmd`, say so (Claude runs the checks).
Both repos; each fix names its files. No commits.

## Fix 1 (app): prefilled prompts go to a hidden composer
When the Design canvas pane is maximized (the pane's maximize button), the chat composer is hidden. "Ask agent",
"Edit", the Build menu items and "Send open comments to agent" then prefill a composer the owner cannot see.
Wanted: every canvas action that prefills the composer first restores the pane from maximized to the normal split
(use the workbench store's existing maximize state; find it from the pane header's maximize button), then prefills
and focuses the composer. Files: `packages/ui/src/components/canvas/CanvasWorkspace.tsx`, the workbench store / pane
header component that owns the maximized flag. Test: with the pane maximized, each of the four actions leaves it
un-maximized and the composer focused with the text.

## Fix 2 (backend): lint warns about fonts that render Vietnamese badly
Seen live: the project's display font "Fraunces" is not installed and the mock cannot load web fonts (no network),
so Chromium falls back to Georgia, which draws Vietnamese tone marks detached ("Đơn gâ`n đây").
In `design_mock/lint.py` add a rule: for elements whose text contains Vietnamese letters with tone marks
(e.g. ạ ả ấ ầ ẩ ẫ ậ ắ ằ ẳ ẵ ặ ẹ ẻ ẽ ế ề ể ễ ệ ỉ ị ọ ỏ ố ồ ổ ỗ ộ ớ ờ ở ỡ ợ ụ ủ ứ ừ ử ữ ự ỳ ỵ ỷ ỹ and capitals) and whose
resolved `font-family` stack (through CSS variables) starts with a family that is not a common installed system font,
and whose first system fallback is Georgia, "Times New Roman", Times, Garamond or Palatino: one issue per frame (not per
element), severity medium, message: the web font is not available in the mock and the fallback draws Vietnamese tone
marks badly; add a fallback with good Vietnamese support (e.g. "Noto Serif", "Segoe UI", or the project's sans font)
before Georgia. Keep the known-installed list small and explicit. Tests with the stack from the live run:
`--font-display: "Fraunces", Georgia, "Times New Roman", serif;`.

## Fix 3 (backend): fewer project file reads after mock_context
Seen live: after `mock_guide` and `mock_context`, the agent still read 12 project files before drawing two screens
(82k input + 563k cached tokens). In `design_mock/guide.py` (`workflow` topic): say that `mock_context` already gives the
tokens, components and folders; read at most 2 project files, only when a screen must match an existing one, and prefer
`mock_context` with `refresh: true` over reading files. Keep the full guide ≤ 2,000 characters (shorten elsewhere).
Update the guide tests for the new text and size.

## Done means
- App: `pnpm.cmd -r typecheck`, `pnpm.cmd exec vitest run packages/ui/src/test packages/client/src` pass (known flaky
  under load: conversation-motion.test.tsx).
- Backend: `python -m pytest backend/tests/unit/test_design_mock*.py backend/tests/unit/test_canvas_gate.py
  --basetemp D:/boxfox-pytest-tmp/fix3 -p no:cacheprovider -q` passes.
- Report `D:/boxfox-bench/canvas-fixes-2026-11-23-report.txt`: per fix, files, tests, sizes (guide), not verified.
