# Hydro 4 brief — live design canvas, run 1: playable frames and agent mock tools

Written 2026-11-17 by Claude for Hydro 4. Claude reviews; the owner commits.

Do the three parts **in order, in this one run**. Finish each part (tests green) before starting the next.
Print the report described at the end once all three are done, or as soon as you are blocked.

- **Part C0 — Probe** the custom frame protocol in Electron. Short. Evidence file only.
- **Part C2 — Playable frames**: mock scripts run, buttons and inputs work, links jump between screens.
- **Part C3 — Mock service and agent tools**: the agent edits screens through `mock_*` MCP tools; the canvas
  applies the edits (no animation yet).

Out of scope for this run: the animation player (plan section 5), the file-diff animation (section 6), saving the
canvas, capturing the user's app. Run 2 will do the player. Do not start it. Keep C3 ready for it: every applied
op must reach the app as an event the player can replay (plan 4.4).

## Read first

1. `D:\create\BoxFox-Agent-Box\docs\plan\PLAN-2b-design-canvas-live-2026-11-17.md` — **the plan for this run**
   (Vietnamese). Sections 3 (C2) and 4 (C3), section 7 (stages), section 8 (acceptance).
2. `docs\plan\PLAN-2-design-canvas-2026-11-16.md` sections 4.1 and 4.3 — isolation rules and the original op table.
3. The canvas code that exists (stage C1, built by Claude), in the app worktree:
   `packages/ui/src/lib/canvas/{view,frameDoc,frameRuntime,frames}.ts`,
   `packages/ui/src/state/canvasStore.ts`,
   `packages/ui/src/components/canvas/{CanvasWorkspace,FrameNode,useAgentScreens}.tsx|ts`,
   `packages/ui/src/components/workbench/views/Canvas.tsx`, `packages/ui/src/test/canvas.test.tsx`,
   `apps/desktop/vite.config.ts` (CSP, the `FRAME_RUNTIME` hash).
4. `D:\create\BoxFox-App\docs\ARCHITECTURE.md` — how the app talks to the backend.

Repos:
- App: **worktree `D:\create\BoxFox-App-canvas`, branch `feat/design-canvas`** (pnpm monorepo). Work only here,
  not in `D:\create\BoxFox-App`.
- Backend: `D:\create\BoxFox-Agent-Box\backend\src\agentbox` (Python, aiohttp). Tests in `backend/tests/unit`.
  Branch `design/ui`.
- The worktree's own `electron` package is broken. Run Electron with
  `D:\create\BoxFox-App\apps\desktop\node_modules\electron\dist\electron.exe`.

## Hard rules

- Never read `D:\create\BoxFox-Agent-Box\research_code\`. Never copy code from `router/`.
- Backend repo has the owner's uncommitted work. Run `git status --short` first; every file it lists is off
  limits (do not edit, stage, stash or revert). In particular `backend/src/agentbox/agent_core/*`, `frontend/**`.
  New backend code goes in the new package `design_mock/`, plus the small hook-ups listed in Part C3.
- No commits, no pushes, no branch switches, in either repo.
- No real model calls (no Claude, Codex, agy or OpenCode turns). Tests use fakes.
- Do not use the owner's backend profile (`%LOCALAPPDATA%/BoxFox/harness`) or ports 3100–3102, 5180, 5193, 9339.
- Never read `.env` or credential files. No keys or tokens in output.
- pytest: `--basetemp D:/boxfox-pytest-tmp/<name>`.
- Record the baseline first: backend `pytest backend/tests/unit -q`, app `pnpm -r typecheck` and
  `pnpm --filter @boxfox/ui test`. List failures that already exist. Do not fix unrelated failures.
- UI text English, short, plain. Code and comments English. Follow existing style (Tailwind tokens,
  `IconButton`, `EmptyState`, `ComposerMenu`).
- No new runtime dependency without saying why in the report. The backend already has `lxml` (5.3) — use
  `lxml.html` for parsing and applying ops.

## What is already known (verify, do not trust)

| Fact | Where |
|---|---|
| Frames are `<iframe sandbox="allow-scripts" srcDoc>`. `srcdoc` inherits the app CSP, so production allows only `FRAME_RUNTIME` by SHA-256. | `FrameNode.tsx:94`, `apps/desktop/vite.config.ts:44` |
| `FRAME_RUNTIME` blocks clicks on `a, button, input` and every form submit; reports height and element rects by `postMessage`, token-gated through `<meta name="bf-token">`. | `lib/canvas/frameRuntime.ts` |
| `sanitizeHtml` drops all `<script>` and `on*` attributes, stamps `data-bf-id`. | `lib/canvas/frameDoc.ts` |
| Electron main has no custom protocol yet. | `apps/desktop/src/main.ts` |
| CLI agents (claude, codex, agy, opencode) get BoxFox's tools through one per-turn MCP bridge: tool list in `delegation/mcp_server.py` (`TOOLS = TOOLS + TODO_TOOLS + BROWSER_TOOLS`), dispatch in `delegation/mcp_bridge.py::TurnBridge._call`, pre-approval lists in `cli_config` (Claude `--allowedTools`, Codex `approval_mode`). | `delegation/` |
| `todos.py` is the model to copy: tool schemas + `PROMPT_HINT` + `call(store, sid, name, arguments)` returning `{'error': ...}` for model mistakes, and `store.emit(sid, 'todo', {...})` to push an event to the task's stream. | `todos.py:81-95` |
| The runner appends tool hints to a CLI turn's prompt (delegate/todo, browser, desktop). Slash-command turns skip them. | `cli_agents/runner.py:237-250` |
| The app turns backend events into app events in `packages/client/src/harness/translate.ts` (`case "todo"` → `todo.update`). `workAreaOf` already maps `design_*` types to the Design area. | `translate.ts:478`, `harness/workLog.ts` |
| The app also mirrors HTML files the agent writes (`useAgentScreens`). Keep it working. | `components/canvas/useAgentScreens.ts` |

---

## Part C0 — Probe (no product code)

Answer, with evidence, in `D:\create\BoxFox-Agent-Box\docs\plan\C0-canvas-frame-probe.md`:

1. A `bf-frame:` scheme registered privileged (`standard`, `secure`) and served with `protocol.handle` — does an
   iframe with `sandbox="allow-scripts"` load it inside the app window, and does the response CSP header apply
   (inline script runs; `fetch("https://example.com")` is blocked)?
2. Does that frame run in a **separate renderer process** from the app? Show how you checked
   (e.g. `webContents.getAllWebContents()`/`webFrameMain` process ids, or `app.getAppMetrics()`).
3. Does `while(true){}` inside the frame freeze the app UI? Keep it short (kill the frame after ~3 s).
4. Can the frame forward `wheel` events to the parent via `postMessage` fast enough for smooth canvas panning?
5. Does `will-frame-navigate` (or the equivalent) catch the frame trying to navigate itself?

Use a throwaway script under `D:\boxfox-bench\canvas-probe\`, not the product code. If an answer is "no", say
what the plan should do instead and continue with the closest working option.

## Part C2 — Playable frames (plan section 3)

1. **Electron main** (`apps/desktop/src/`): register `bf-frame:` before `app.ready`; handle it from an in-memory
   document map. IPC `canvas:frame-put {html} → {url}` and `canvas:frame-drop {url}` through `ipcChannels.ts` and
   `preload.ts`, exposed on the existing platform/host API the UI already uses (find how `workspace.readFile` is
   wired and follow the same path). Cap: 64 documents, 8 MB each; oldest dropped first. Response header = the
   frame CSP in plan 3.1. Block frame navigation away from `bf-frame:` and any network request whose initiator is
   a `bf-frame:` document.
2. **Web build**: keep `srcdoc` (dev only). The platform API says whether `framePut` exists; `FrameNode` picks.
3. **Sanitizer** (plan 3.2): keep inline scripts and `on*`; drop `script[src]`, external stylesheets, `iframe`,
   `object`, `embed`, `base`, `meta[http-equiv]`, `http(s):` URLs in `src`/`srcset`/`url()`. Still stamp ids.
   Update the tests in `canvas.test.tsx` that assert the old behaviour, and add new ones.
4. **Frame runtime**: move `FRAME_RUNTIME` into a real TypeScript file built into one string (a small Vite/esbuild
   step, or `?raw` import of a compiled file — pick the simplest that works in both web and desktop builds, say
   which). It must: report height; answer rect queries; forward `wheel` (and `keydown` of `Space`) to the parent;
   in **Select** mode, swallow clicks and report the clicked element's `data-bf-id` + rect; in **Play** mode, let
   clicks and inputs through but intercept link navigation and `data-bf-goto` and report `{type:"goto", target}`.
   Mode is set by a parent message. Keep the token check. Remove the SHA-256 hash from `vite.config.ts` once the
   desktop no longer uses `srcdoc`.
5. **Canvas UI**: toolbar toggle Play / Select (`P`, `V`), Space-drag to pan in both modes, wheel over a frame
   pans the canvas, Ctrl+wheel zooms. Select mode: selection outline on the element + a small floating bar with
   "Ask agent" (puts `Change <tag> "<short text>" in <frame title>: ` into the composer — find how the composer is
   prefilled elsewhere; if there is no such hook, add a minimal one) . Play mode: `goto` pans smoothly to the
   target frame (match frame `source` file name or title, case-insensitive) and flashes its outline. Reload
   button in each frame title.
6. **Tests**: sanitizer, runtime message handling (unit-test the runtime's message handler in jsdom), mode toggle,
   goto matching, wheel forwarding reaches `setView`. Electron main: unit test for the document map (caps, drop).

**C2 acceptance** (plan 8): run the desktop app with a 4-screen coffee mock that has `+`/`−` quantity buttons
with inline script, category tabs, a promo code input, and an "Add to Cart" link to the cart screen. Verify by
script over CDP (use a free port, not 9339) and save screenshots to `D:\boxfox-bench\canvas-probe\out\`:
buttons change the number, typing works, the link pans to the cart frame, a `fetch` to the internet fails, a
`while(true)` mock does not freeze the canvas. Put the fixture HTML under `packages/ui/src/test/fixtures/canvas/`.

## Part C3 — Mock service and agent tools (plan section 4)

Backend, new package `backend/src/agentbox/design_mock/`:

1. `store.py`: per session, under the store's profile folder `design/<sid>/`: frames (`id, title, width, version,
   head, owner_agent?`), versions as `frames/<id>/v0001.html`, `ops.jsonl`. Frame lock: the agent id holding a
   frame; a second agent editing it gets a clear error; the lock frees when that agent's turn ends (find where a
   CLI turn ends in the runner) or after 10 minutes idle.
2. `ops.py`: validate and apply every op in plan 4.3 with `lxml.html`. Sanitize inserted HTML with the same rules
   as the app (section 3.2) and stamp fresh `data-bf-id` on new elements (ids unique per frame, short:
   `n1, n2…`). Unknown id → error listing up to 5 existing ids with similar tag/text. Max 20 ops per call, max
   200 KB HTML per op, max 2 MB per frame. A batch is atomic: one bad op rejects the whole batch.
3. `tools.py`: `mock_frames`, `mock_outline`, `mock_read`, `mock_edit` with JSON schemas and descriptions.
   `mock_edit`'s description must tell the model to build a screen **section by section, one call per section**,
   and to use `frame.create` first. `mock_outline` returns a compact indented outline (`n12 div.card "Caramel
   Macchiato $4.85"`), never raw HTML, truncated sensibly.
4. `events.py`: after each applied batch, `store.emit(sid, 'design_mock', {...})` with the shape in plan 4.4 —
   ops carry the **sanitized, id-stamped** HTML exactly as stored. Also `kind: "frame"` and `kind: "agent"`.
   The agent id: the session id of the turn that called the tool (helpers have their own session ids).
5. Hook-ups: add the tools to `delegation/mcp_server.py`, dispatch in `mcp_bridge.TurnBridge._call`, pre-approve
   in `cli_config` like `todo_write` (they touch only BoxFox's own store, never the project). Prompt hint in the
   runner, added **only** when the canvas is in use for the task (decide the signal: the session already has
   mock frames, or the prompt starts with `/design`; say which in the report). Route
   `GET /api/design-mock/{sid}/frames` → frames with their current HTML; admin header rules like the other routes.
6. Tests in `backend/tests/unit/test_design_mock.py`: each op, atomic batch, id errors, sanitizer, lock, version
   files, emitted event shape, tool dispatch through `TurnBridge._call` with a fake service.

App:

7. `packages/protocol/src/design.ts`: types for frames, ops, `design_mock` events.
8. `translate.ts`: `design_mock` → an app event; projection keeps nothing big in the message list (the canvas
   store holds frames). `canvasStore`: `applyMockEvent(task, event)` that creates/updates frames from ops
   **by applying ops to the frame's DOM** (DOMParser, not a re-fetch), so run 2's player can animate the same op
   stream; on open, load `GET /api/design-mock/{sid}/frames` (via the client package, follow how other routes are
   called) and replace local state. Agent-made frames show an "Agent" badge as today.
9. Mock engine (`packages/client/src/mockEngine.ts` + `scripts.ts`): a scripted run that emits a few
   `design_mock` events, so the web dev build shows agent-made frames without a backend.
10. Tests: op application in the app gives the same body as the backend for a shared fixture (put one JSON fixture
    of ops + expected HTML in the backend tests and copy it into the app tests; say if they differ and why).

**C3 acceptance**: backend tests green; with a fake MCP call sequence (no model), the desktop app shows a frame
being created and filled section by section as events arrive.

## Report format

Plain text, short:
1. Baseline failures (before your changes).
2. C0 answers, one line each, and any plan change they force.
3. Files changed per part, one line each.
4. Test results after each part (counts) and the C2 acceptance screenshots' paths.
5. Decisions you made where the plan left a choice, and why.
6. Anything not done or not verified, plainly.
7. Questions for the owner (max 3).
