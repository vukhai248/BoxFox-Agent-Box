# Brief: Visuals V0–V1, review fixes round 1 (Gemini 4 Neon high)

Written 2026-11-29 by Claude (reviewer). No commits. Same rules as
`BRIEF-NEON-visuals-V0-V1-2026-11-26.md` and `SUBAGENT-RULES-canvas-2026-11-22.md`: never edit
`backend/src/agentbox/agent_core/*` or the old `frontend/**`, never read `research_code/`, `.env` or credential files,
never set BypassSandbox, never `--dangerously-skip-permissions`, do not run `agy mcp list`, keep line endings.
Repos: app `D:\create\BoxFox-App-canvas`, backend `D:\create\BoxFox-Agent-Box\backend`.

Claude ran the app live (Claude Code · Haiku 5.5). `show_visual` renders in chat, sliders work, the frame sandbox
blocks fetch / parent / localStorage. Three problems to fix:

## 1. Claude Code publishes to claude.ai instead of using `show_visual` (most important)
Live: prompt "Vẽ giúp tôi phân phối chuẩn (Gaussian) có thanh kéo μ và σ…" → Claude Code called its own built-in
`Artifact` tool (quickstart, Write, then Artifact publish) and answered with a `https://claude.ai/artifact/...` link.
The visual left the machine and nothing showed in BoxFox. Only when told "dùng show_visual, không dùng Artifact" did it
call `mcp__boxfox__show_visual`.

Fix, in `delegation/mcp_bridge.py` `cli_config()` (claude branch) and the runner's hint:
- For `cli == 'claude'`, always add `Artifact`, `ArtifactComments`, `ArtifactData` to `--disallowedTools` (merge with
  the existing `TodoWrite` via `merge_list_flag`). BoxFox shows things in its own app; a CLI must not publish pages to
  an outside service from a BoxFox task. Do this whether or not visual tools are on.
- When visual tools are on for the turn (`_visualTools`), append a short visual hint next to the other hints in
  `runner.submit` (where `JOB_HINT` / browser hints are added; supports_mcp only). Put the text in
  `visuals/tools.py` as `PROMPT_HINT`, under 350 characters, e.g.: "To show a chart, diagram, formula or small
  interactive widget, call the BoxFox show_visual tool (read visual_guide first); it appears in the chat. Never
  publish pages or artifacts to outside sites." Keep it identical for all CLIs.
- Tests: `cli_config('claude', …)` disallow list contains the three Artifact tools plus `TodoWrite` exactly once each
  (and still merges an adapter-provided list); hint present only when visual tools are on; hint length < 350.

## 2. Empty scrollbar track on every visual (app)
Live: the visual card shows a grey vertical scrollbar track on the right of the frame. Inside the frame
`document.documentElement.clientWidth` is 703 while the iframe is 718 wide; body computed `overflow-y: auto` because
`VISUAL_THEME_CSS` in `packages/ui/src/lib/visual/doc.ts` sets `overflow-x: hidden` on body (which forces the other
axis to `auto`), and body height is 697.575px against a 698px frame.
Fix: the frame auto-resizes to its content, so it must never scroll itself: use `overflow-x: clip` (not hidden) or set
`overflow: hidden` on html/body, and make sure `bf.resize` rounds up (`Math.ceil`) so content is never cut. Add a
test on the generated CSS (no `overflow-x: hidden`; no `overflow-y: auto` on html/body).

## 3. Two tests do not pass outside the sandbox
- `backend/tests/unit/test_visuals.py::test_visual_http_routes_auth_and_sse`: `pytest-asyncio` is not installed here.
  Claude already changed it to `def test_…(tmp_path): asyncio.run(_visual_http_routes_auth_and_sse(tmp_path))`.
  It still fails: `GET /api/agent/visual-settings` returns 403 because the test invents its own admin headers. Rewrite
  it the way `tests/unit/test_routes_wake.py` does (use `app_api_helpers.ADMIN`, `run_fake`, a
  `BOXFOX_HARNESS_TOKEN` via `monkeypatch` and `Authorization: Bearer …`). Keep every assertion it has now.
- `apps/desktop/src/visualCsp.test.ts`: launching headless `msedge` on this machine fails mid-test with
  "Target page, context or browser has been closed". Make the test skip (with `it.skipIf` / a clear skip reason) when
  no browser can be launched or the page closes during launch, so the suite stays green; keep the real assertions for
  machines where it works. Claude checked the same guarantees live in Electron.

## Run (outside-sandbox commands are Claude's; run what you can)
- `python -m pytest tests/unit/test_visuals.py tests/unit/test_delegation_mcp.py --basetemp D:/boxfox-pytest-tmp/visuals-fix1 -p no:cacheprovider -q`
- `node ./node_modules/vitest/vitest.mjs run --configLoader native` on `packages/ui/src/lib/visual`,
  `VisualBlock.test.tsx`, and in `apps/desktop` with `--root .` on `visualCsp canvasFrames`.
- `node ./node_modules/typescript/bin/tsc --noEmit` per touched package.

## Report
Write `D:\boxfox-bench\visuals-fix1-report.txt`: changed files, what you ran and the summary lines, what you could not
run.
