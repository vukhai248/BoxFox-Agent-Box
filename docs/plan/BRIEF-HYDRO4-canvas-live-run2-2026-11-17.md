# Hydro 4 brief — live design canvas, run 2: the animation player

Written 2026-11-17 by Claude for Hydro 4, after reviewing run 1 (C0, C2, C3). Same repos, same hard rules as
`BRIEF-HYDRO4-canvas-live-2026-11-17.md` (no commits, owner's dirty files off limits, no real model calls,
pytest `--basetemp D:/boxfox-pytest-tmp/<name>`, ports 3100–3102 / 5180 / 5193 / 9339 off limits).

Plan: `docs/plan/PLAN-2b-design-canvas-live-2026-11-17.md` **section 5** (player) and **section 6** (file path).
Acceptance: the owner's animation spec (section 11 of the spec quoted in PLAN-2b, ten criteria) + PLAN-2b section 8 "C4".

## Review of run 1 (Claude, 2026-11-17)

Verified by Claude in the built desktop app (mock backend, script `D:\boxfox-bench\canvas-probe\claude-check.mjs`):
frames load from `bf-frame://f-N/doc` with opaque origin; `+` clicks run the mock's own script (qty 1 → 3);
`fetch("https://example.com")` fails; typing into the promo input works; the mock-engine design script puts an
agent frame on the canvas. Backend `test_design_mock.py`: 6/7 pass. App canvas + designMock tests: 26/26 pass.
C0 evidence is good. Run 1 is accepted, with these fixes to do **first** in this run:

| # | Fix | Where |
|---|---|---|
| R1 | `pnpm -r typecheck` fails: `canvas.test.tsx:526` assigns `listMockFrames` on `MockWorkApi`, which does not declare it. Make the type allow it (or give `MockWorkApi` the method), no `any`. | `packages/ui/src/test/canvas.test.tsx`, `packages/client/src/mock/work.ts` |
| R2 | `test_frame_locks_turn_end_and_idle_ttl` fails: the lock is taken at `now=1000.0`, the second call uses real time, so the lock has expired. Test bug, not code: pass a consistent clock through `mock_tool_call` (add an optional `now` used only by tests) or take the lock with real time. | `backend/tests/unit/test_design_mock.py`, `design_mock/tools.py` |
| R3 | Canvas toolbar overflows in a narrow workbench pane: horizontal scrollbar, buttons cut off (`H…`). Keep the essentials visible (Add screens, width, Play/Select, zoom, Fit); move HTML/PNG/Remove into a `…` menu when narrow (ResizeObserver or container query). | `CanvasWorkspace.tsx` |
| R4 | `FrameDocumentStore` evicts the oldest document even when its frame is still on screen, so Reload of that frame 404s. Evict only documents that were dropped or not requested for the longest time **and** not currently mounted (track mounted URLs via put/drop), or re-put on Reload. Add a test. | `apps/desktop/src/canvasFrames.ts` |
| R5 | `c2-accept.mjs` / `c3-accept.mjs` never open a task, so `canvas-file-input` is missing and the script dies at step 1. Either fix them (start a task first: type "design a coffee app" in the composer, Enter — the mock engine opens the canvas) or delete them; Claude's `claude-check.mjs` covers the same checks. | `D:\boxfox-bench\canvas-probe\` |

## Part C4 — The player (PLAN-2b section 5)

Build what section 5 describes. Concretely:

1. **Frame runtime gains an animation API** (`frameRuntimeEntry.ts`, built by `build-frame-runtime.mjs`):
   messages `{type:"play", step}` where `step` is one of: `focus {id}`, `insert {anchor, position, html, id}`,
   `replace {id, html}`, `remove {id}`, `text {id, text, typing}`, `fill {id, value}`, `attrs {id, ...}`,
   `move {id, anchor, position}`, `regenerate {html}`, `finish`. Each step animates **inside the frame's real DOM**
   (Web Animations API, FLIP for siblings that shift) and replies `{type:"played", step, rects}` with the rects
   the cursor needs. The DOM after every step must equal what a plain apply would give (strip temporary styles
   and wrappers when done). `prefers-reduced-motion` or `{instant:true}` applies with no animation.
2. **Player** (`packages/ui/src/lib/canvas/player.ts`, new): one queue per agent id. Turns each `design_mock` op
   into the sequence `cursor_move → element_focus → element_create | content_update | layout_update → element_complete`
   (names from the spec, section 9), with the timings in PLAN-2b 5.2 (cursor 250–700 ms, outline 150–250,
   expand 250–500, group reveal 150–350 per group, typing 20–35 ms/char capped at 900 ms, drag 400–900).
   Catch-up rule: a frame's pending animation over 4 s → shorten middle steps, keep the last. The canvas store
   stays the source of truth: the store applies the op immediately (as run 1 does); the player only animates the
   live frame toward that state and snaps to it on finish, skip, or user click on that frame.
3. **Cursor layer** (`AgentCursorLayer.tsx`, new): one cursor per agent in world coordinates, scaled by `1/zoom`,
   purple arrow + dark purple pill with two white dots (spec section 3; BoxFox purple tones, not a copy of Stitch's
   shape). Position from rects the runtime reports, converted with the frame's x/y and the view. Idle ("thinking")
   state: pill dots pulse slowly while the agent's turn runs and no op is playing. Fades out on `agent completed`.
   Pan/zoom during an animation must not detach the cursor from its element.
4. **Frame states** (spec sections 4, 7, 9): working frame = gradient purple-pink edge glow + outline; waiting
   frame (agent attached, not its turn) = dim overlay 200–350 ms; done = normal; regenerate = whole-frame outline +
   dim + old content fades to placeholder blocks + new blocks build top-down + overlay removed.
5. **Insert build-up** (spec section 5): empty white box with thin purple outline opens at the slot, siblings
   below slide down, frame height grows smoothly (animate the frame node's height in the canvas, not a jump),
   then children appear in document order in groups (structure/backgrounds → text/icons → buttons/badges),
   fade + scale 0.98 → 1. Only the main heading and short button labels type; long text reveals by line.
6. **Drag (`node.move`, `node.copy`)**: cursor goes to the block, the block lifts (shadow, scale 1.02), its old
   slot closes, it travels with the cursor along the same path and duration, the target slot opens, it drops.
   `node.copy` across frames: a ghost travels between frames in world space.
7. **Input fill**: cursor to the input, outline, caret, characters appear one by one in the real input value.
8. **Demo script** (`packages/ui/src/lib/canvas/demoOps.ts`): 4 coffee screens, 4 agents, 6–10 batches each,
   covering insert, text, fill, move, copy, regenerate. A "Run demo" button in the canvas toolbar **only in dev
   builds**. The mock engine's design script should emit ops in several batches with realistic gaps (0.5–2 s) so the
   web dev build shows the build-up without a backend.
9. **Tests**: player sequencing and catch-up (fake timers); runtime steps in jsdom produce the same final DOM as
   instant apply for every op type (parametrized, using the shared parity fixture plus new cases for move/fill);
   reduced-motion path; cursor world-position math under pan/zoom.

## Part C5 — Animation for agents that only write files (PLAN-2b section 6)

`useAgentScreens` currently replaces a frame's HTML in place. Instead:
- **New file**: build the screen top-down as a sequence of synthetic `node.insert` steps of top-level blocks,
  with that agent's cursor, capped at 6 s per screen.
- **Rewritten file**: diff old vs new DOM (by `data-bf-id` if both have ids, else by position + tag + text
  similarity), produce insert/remove/text/replace steps, play them.
- Label the frame "From file" (small, in the title strip). Same honesty rules: final DOM = the file.
- Tests for the diff on a few realistic pairs (added card, removed row, changed heading, reordered list).

## Acceptance for this run (prove each one; screenshots or short frame sequences)

Build the desktop app and drive it in mock mode over CDP on port 9450 with a throwaway profile (copy the start of
`D:\boxfox-bench\canvas-probe\claude-check.mjs`). Save to `D:\boxfox-bench\canvas-probe\out-run2\`:
1. Running "design a coffee app" in the composer: capture a frame every 250 ms for 12 s (`page.screenshot`, small
   size is fine). The sequence must show: an empty outlined box before content, a purple cursor per screen at the
   element being changed, content appearing in groups, the frame growing taller, a waiting frame dimmed.
2. "Run demo": the same, plus a visible drag and a visible typed input.
3. Reduced motion (`page.emulateMedia({reducedMotion: "reduce"})`): final DOM identical, no animation.
4. Zoom and pan during the demo: cursor stays on its element (assert cursor screen position vs the element's
   screen rect within 4 px at three moments).
Also: `pnpm -r typecheck`, the ui/client/desktop vitest projects you touched, `pytest backend/tests/unit/test_design_mock.py`.

## Report format

Same as run 1: baseline, fixes R1–R5 done or not, files per part, test counts, acceptance artifacts with paths,
decisions, not done / not verified, max 3 questions.
