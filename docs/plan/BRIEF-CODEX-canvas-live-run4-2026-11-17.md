# Codex brief: live canvas run 4 (bugs found in real Gemini 3.8 Flash runs)

Written 2026-11-17 by Claude for Codex (gpt-6.1-sol, xhigh). Claude reviews; no commits.
Background: `docs/plan/HANDOFF-canvas-live-2026-11-17.md` and `PLAN-2b-design-canvas-live-2026-11-17.md`.

Repos:
- App: worktree `D:\create\BoxFox-App-canvas`, branch `feat/design-canvas` (all canvas work is uncommitted there; keep it).
- Backend: `D:\create\BoxFox-Agent-Box`, branch `design/ui`.

## Hard rules
- Never read `D:\create\BoxFox-Agent-Box\research_code\`. Never copy code from `router/`.
- Backend: do not edit `backend/src/agentbox/agent_core/*`, `frontend/**`, `backend/tests/unit/test_design_canvas_seed.py`.
  You may edit `design_mock/`, `delegation/`, `cli_agents/runner.py`, `api/routes_design_mock.py` and their tests.
- No commits, pushes, branch switches, stashes or resets. No real model calls. Never read `.env` or credential files.
- Do not use ports 3100-3102, 3140, 5180, 5193, 9339, 9451, and do not touch `D:\boxfox-bench\c6\` except to read.
- pytest needs `--basetemp D:/boxfox-pytest-tmp/r4`. On Windows call `pnpm.cmd`.
- Keep changes small and in the existing style. No new runtime dependencies.

## Evidence (read only)
- Real recorded op logs: `D:\boxfox-bench\c6\agent-data\design\<session>\ops.jsonl` and `frames\fN\vNNNN.html`.
  Runaway height case: session `bfaf9574cd9849bea6b65912ed5490fa`, frame `f1`. Slow creep case:
  `af2a2aee1956444f84d08fdc754117c7`, frame `f2`.
- Run log with per-400 ms canvas state: `D:\boxfox-bench\c6\out\live8.log`.

## Part 1 (app, top priority): a frame's height grows without end

Seen live: frame `f1` grew about 100 px every 400 ms until it hit `MAX_HEIGHT` (20,000). Another frame crept 1 px
per second for minutes. The canvas then zooms out until the screens are unreadable.

Cause (verified by reading the code): the frame is as tall as its content, and the content is measured inside the
frame (`reportSize` in `packages/ui/src/lib/canvas/frameRuntimeEntry.ts`). Real mocks size themselves from the
viewport: `min-height: 100vh` plus padding, `height: 100vh`, `html, body { height: 100% }` with a padded child.
Then content height = viewport height + something, the parent makes the iframe taller, and the loop repeats.
The 1 px creep is `Math.ceil` on a fractional height (the display scale here is 1.25).
The runtime style in `frameDoc.ts` (`html,body{min-height:100vh}`) is part of the same loop.

Required behaviour:
1. A frame's height is the height the document has when laid out in a viewport of exactly the device height
   (`deviceHeight(width)`: 844, 1024 or 800). It never depends on the frame's current height.
2. With no change to the document, the reported height does not change. Not by 1 px either.
3. A screen shorter than the device height stays at the device height. `position: fixed; bottom: 0` bars sit at
   the bottom of the frame.
4. The stored document and the DOM parity check (`matches` message, `canvasPlaybackRegression.test.ts`) stay
   byte-exact. Do not rewrite the stored HTML or the `<style>` text nodes.

Suggested design (change it if you find a better one, and say why):
- In the frame runtime, resolve viewport units against the device height through the CSSOM
  (`document.styleSheets` rules: `vh`, `svh`, `lvh`, `dvh`, and `vmin`/`vmax` where they resolve to height), and
  redo it when a `<style>` is added or changed. Editing CSSOM rules does not change the DOM text.
  Pass the device height to the runtime in the frame document (for example a `<meta>` next to `bf-token`).
- Replace the runtime's own `min-height:100vh` with the device height in px.
- Handle percent-height chains on `html`/`body` so they cannot loop.
- Backstop in `reportSize`: report a larger height only after a real content change (MutationObserver, a play
  step, image load, load). A resize alone must never produce a larger height. Use `Math.round`, and ignore
  differences under 2 px.
- Inline `style="height:100vh"` attributes: cover them if you can do it without breaking parity; otherwise the
  backstop must keep them stable. Say which.

Tests:
- Unit tests for the runtime with: `body{min-height:100vh;padding-bottom:90px}`, `.app{height:100vh}` plus a
  footer, `html,body{height:100%}` with a padded `min-height:100%` child, a fixed bottom bar, and a fractional
  height. Each must settle after one report and stay there over 20 simulated resize rounds.
- A regression test that replays a real log: copy the two `ops.jsonl` files above (trimmed if large) into
  `packages/ui/src/test/fixtures/` and check final heights are stable and below 4,000 px.
- In the desktop acceptance script (`D:\boxfox-bench\canvas-probe\c4-accept.mjs`, CDP 9450, Vite 5190), add a
  case that loads the real `f1` HTML of session `bfaf…` and samples the frame height for 10 s: at most one change.

## Part 2 (backend): helpers cannot build screens, so there is never more than one cursor

Seen live (session `e44bd9c9…` in `D:\boxfox-bench\c6\agent-data\sessions.sqlite`, read only): the main agent
created four frames, then called `delegate_task` four times in parallel, one screen each. All four helpers ended
without a single `mock_edit`. The main agent then built everything alone.

Two causes:
1. **Frame lock.** `frame.create` gives the lock to the creator (`design_mock/ops.py`, `_require_unlocked`).
   A helper is another session id, so its `mock_edit` on that frame is refused for 600 s.
   Fix: a session may take over a frame locked by its own ancestor in the delegation tree (parent or
   grandparent). The lock then belongs to the helper. Two siblings still cannot edit the same frame, and an
   unrelated session is still refused. When the helper's turn ends its locks are released (already done by
   `release_locks`), and the parent may edit again. Events must carry the helper's own agent id and a label
   that tells helpers apart (for example "Gemini · 2"), and must reach the root task's stream. Check that this
   is true and add a test.
2. **The helper answers with a plan and stops.** The helper prompt is only goal + context
   (`delegation/service.py`, about line 268). Add a short fixed line for delegated work: this is a delegated
   job, do it now with the tools, do not present a plan and do not ask for confirmation; if blocked, say what
   blocked you. When the parent task has canvas frames, the helper must also get the design hint
   (`design_mock.PROMPT_HINT` path in `cli_agents/runner.py`): check that `has_frames` looks at the root task,
   not the helper's own empty session.

Also tighten `PROMPT_HINT` in `design_mock/tools.py` (keep it short): for three or more screens, first create
all frames and one shared style block, then give each screen to its own helper with `delegate_task` and
`wait: false`, naming the frame id in the goal; build the first screen yourself; do not edit a frame you gave away.

Tests (pytest, fake store, no CLI): child takes over the parent's lock; sibling refused; unrelated session
refused; parent can edit again after the child's `release_locks`; events of the child land in the root task
with the child's agent id; helper prompt contains the fixed line; helper turn of a task with frames gets the hint.

## Part 3 (app, small): after sending from "New task" the app must show that task

Seen with Playwright on the desktop build: after typing in the New task composer and pressing Enter, the app
sometimes stays on the "What should we build" page for several seconds or shows another task, while the new task
is already running in the sidebar. Find the cause in `packages/ui/src/state/appStore.ts` (send from the new-task
view) and make the selection move to the created task at once. Add a vitest case. If you cannot reproduce it in
tests, say so and describe what you checked.

## Done means
- `pnpm.cmd -r typecheck` passes; canvas vitest files and `designMock.test.ts` pass; desktop `pnpm.cmd run build`
  in `apps/desktop` passes; `pytest backend/tests/unit/test_design_mock.py` and the delegation tests pass.
- `c4-accept.mjs` still passes, with the new height case.
- Write a report to `D:/boxfox-bench/canvas-r4-report.txt`: per part, what was wrong, what changed (files), tests
  run with results, and anything not verified.
