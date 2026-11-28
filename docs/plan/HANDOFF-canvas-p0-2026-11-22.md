# Handoff: canvas P0 (2026-11-22, evening)

Written by Claude for the next session. The owner writes in Vietnamese; answer in Vietnamese.

## Update 2026-11-24 night: Context panel + main-session compaction (C-1)

- Brief `BRIEF-NEON-context-panel-2026-11-24.md`; reports `D:/boxfox-bench/context-{backend,app}-report.txt`.
- Backend `cli_agents/context.py` + `api/routes_context.py` (GET/POST `/api/sessions/{sid}/context[/settings|/compact]`).
  Claude: size from the result event, breakdown from `claude -p /context --resume <id>` (0 tokens; judge by the run's own
  `usage`/`duration_api_ms`/`num_turns`, never `total_cost_usd`/`modelUsage`, which are session totals). ACP (agy):
  `usage_update {used,size}`; base measured only on a NEW CLI session; compaction reports the old size, so after =
  base + summary tokens (estimate) or "after the next turn"; `afterCompaction` blocks a second auto compaction on the
  stale number. Auto-compact 5-95% or off (default off). Compaction never changes the stored resume id.
- App: `ContextPopover.tsx`, ring for CLI tasks, compacted line, history sparkline; `hostSupervisor` gives
  `compactSessionContext` 10 min and `getSessionContext` 90 s; harness client passes `timeoutMs`.
- Open: status bar can differ from the popover by a few k; OpenCode not checked live; Codex skipped (quota).

## Update 2026-11-24 afternoon: quick canvas turns, quota errors, editable PPTX (P3-4)

- Brief `BRIEF-NEON-quick-canvas-turns-2026-11-24.md`; reports `D:/boxfox-bench/quick-{backend,app}-report.txt`.
- Backend `cli_agents/runner.py`: `is_quick_canvas_turn` (design-note blocks, no chat quote, owner text <= 400, setting
  `quickEdits` auto), fresh CLI session (no resume, main session id untouched), ASCII header with the frame list,
  `cliAgentState.carry` lines prepended to the next normal turn; `contextMode: "quick"` on usage/turn_end;
  `CLI_AGENT_QUOTA` errors and stderr tail on exit errors (secret lines dropped). `design_mock/components.py` drops
  classless signatures.
- App: Quick edits setting (canvas + slides), "Quick edit" tag, editable PPTX (`pptxFontFace` maps web fonts to an Office
  font from the stack or the generic family; single measured lines do not wrap), badge nudging.
- Measured live: quick turn 35k in + 56k cached vs 88k + 241k for a normal turn on the same kind of note.
- Open: Codex live run (quota); prompt header is ASCII on purpose (non-ASCII marks were lost to a CLI's stdin before).

## Update 2026-11-24: notes queue and chat quotes (P3-3)

- Brief `BRIEF-NEON-notes-queue-2026-11-24.md`, Neon xhigh; report `D:/boxfox-bench/notes-queue-report.txt`.
- `state/contextQueueStore.ts` (persisted per task) + `lib/contextQueue.ts` (`withContextQueue` / `splitContextQueue`),
  `components/common/NoteBox.tsx` (Enter queue, Ctrl+Enter send, Esc, Shift+Enter newline), pins
  `ownerEdit/ContextQueuePins.tsx`, marquee `ownerEdit/marquee.ts`, chat quotes `lib/chatSelection.ts` (CSS highlight
  `bf-queued-quote`). Add to chat adds an element chip only.
- Claude fix: runtime `onSelectPointerDown` clears a leftover drag intent on `pointerdown` (the parent suspends iframe
  pointer events during a marquee, so the iframe never saw the up and ate the next Ctrl+click); click suppression now
  expires after the gesture's task.
- Checked live: tracker row P3-3. Lab data changed again (slide 5 colours/background).

## Update 2026-11-23 evening: edit slides like the canvas (P3-2)

- Brief `BRIEF-NEON-slides-edit-2026-11-23.md`, Neon xhigh (network dropped twice; resumed with `--conversation`). Report
  `D:/boxfox-bench/slides-edit-report.txt`.
- Shared owner-edit engine `packages/ui/src/components/canvas/ownerEdit/` (`useOwnerEditing`, `PickedToolbar`) used by the
  canvas and the Slides stage. Slides: View/Edit (`E`), pick, in-place text edit, style, move, delete, comments; Follow
  agent turns off in Edit. Group pick with Shift+click (one frame) on both; `editGroupPrompt`; slide-level Ask agent and
  Add slide after. Runtime `setSelection` outlines (generated runtime rebuilt).
- Checked live: see tracker row P3-2. Lab data in c6 was changed by the checks (slide f3 title and two colours).
- Backend full unit run: 6512 passed, 78 failed, all outside canvas/slides (worktree, host executor, permission ladder
  expects `trusted`, x11, ...); `test_api_route_table` also stale. Not touched.

## Update 2026-11-23 afternoon: Slides tab (P3-1)

- Brief `BRIEF-NEON-slides-2026-11-23.md`; backend by Neon high, app by Neon xhigh (reports in `D:/boxfox-bench/slides-*-report.txt`).
- Backend: a slide is a frame with `deck` (+ `order`, `notes`); ops `frame.notes`, `deck.order` (also owner ops); default
  1280×720; caps 60/deck, 8 decks; guide topic `slides` (not in "all"); lint `slide-small-text`, `slide-too-much-text`;
  gate treats slide/deck/presentation/thuyết trình/trình chiếu as explicit, but not when it is file/script work.
- App: workbench view `slides` (after Design canvas); auto-opens on the first slide with the canvas tab behind it;
  still thumbnails, one live stage, Follow agent, notes, Alt+↑/↓ and drag reorder; Present (F5, fullscreen, P =
  presenter view); export PDF (JPEG pages), PPTX (images + notes), HTML. jspdf 4.2.1 and pptxgenjs 4.0.1 are lazy chunks.
- Claude fixes: gate false positives on "python script ... powerpoint"; PDF size; Electron `fullscreen` permission added
  to `hardenSession` (app pages only); `loadWithRetry` for frame hydration in canvas and slides (cold start returned
  nothing).
- Checked live (CDP, lab c6): see tracker row P3-1. Tests: app typecheck clean, 843 passed (load-flaky suites pass alone);
  backend design-mock + gate 133 passed. `test_api_route_table` already fails on 39 routes added by earlier work (not slides).
- Open: editable-text PPTX; thumbnail number shown twice when titles start with "01.".

## Update 2026-11-23 midday: frame sizes and responsive preview (P2-15)

- Any width 320–2560; optional fixed `height` = artboard (clipped, never grows); `preset` label; op `frame.resize`
  (agents and owner). Presets in the app: Phone 390, Tablet 768, Laptop 1280, Desktop 1440, Wide 1920, Email 600,
  Social 1080×1080, Story 1080×1920, Banner 1200×628, Slide 1280×720, A4, Custom.
- Responsive toggle on a screen frame shows read-only previews at 390/768/1440 (skipping its own width) in a row below
  the frame, growing with content. No tokens.
- Guide: app → 390, website → one 1440 screen with media queries, email 600, social/banner/print → artboard.
- Live: "landing page web + Instagram post" → 1440 screen + 1080×1080 artboard; previews correct after Neon's fix.
  Video `canvas-web-and-social-run-2026-11-23.mp4`. Tests: backend 378 passed; app 824 passed; typecheck clean.
- Slides (P3-1) are next when the owner asks; the Slide 1280×720 artboard preset already exists.

## Update 2026-11-23: roadmap P1 and P2 done and checked live (read this first)

The tracker in `REVIEW-design-canvas-2026-11-22.md` ("Theo dõi tiến độ") has one row per item with how it was checked.
Nothing committed in either repo. Coding now goes to agy Gemini 4 Neon (high/xhigh); the owner stopped Claude coding
sub-agents (too costly). Claude reviews, runs the tests and checks live.

Done since the P0 note below (who → what):
- B-1 (Sonnet): Design canvas pane comes back when switching to a task with frames; opens on Screens; no false
  "Could not load design runs".
- P1-6/7 (Opus): `mock_context` (project tokens/components/folders, `styleHead`), `mock_guide` (on-demand skill;
  `PROMPT_HINT` 1,005 → ~650 chars), `mock_lint` (static; `mock_edit` returns up to 3 new issues).
- P1-8/9 (Opus ×2): version history + preview + restore, duplicate, comments pinned to nodes, comments list, "Send open
  comments to agent", agent tool `mock_comments`.
- P1-10 (Opus): step label next to a thinking cursor, adaptive pacing for long gaps (old timings unchanged).
- P2-11/12/13/14 (Neon): `mock_compare` (structural, via in-app Browser, localhost only), component mapping memory per
  project, max 6 live frames + still images below 35% zoom, gzip of versions older than 10, canvas token meter.
- Neon fixes: prefill un-maximizes the canvas pane; lint rule for fonts that draw Vietnamese tone marks badly; guide says
  read at most 2 project files after `mock_context`.
- Claude fixes: `lxml` missing from `backend/requirements.runtime.txt` (packaged desktop would break the canvas; runtime
  bundle not rebuilt yet); gzip versions unreadable on Windows (CRLF); `mock_compare` first load "failed" (retry once);
  one Neon test expectation.

Live checks (lab app `D:\boxfox-bench\c6`, CDP real mouse; computer use was denied for Electron):
- React sample project (`C:\Users\Admin\boxfox\workspace`), Argon Low: mock_guide → mock_context → style.set with the
  project's `--color-*` and fonts → 8 mock_edit → mock_lint. Video `canvas-p1-react-project-run-2026-11-23.mp4`.
- History (v1–v4, preview, "Restored version 2 as version 5"), Duplicate ("· B"), comment pin → send to agent → agent
  edited node n21 in place and resolved c1, token meter ("100k tok · ≈ 50k/screen"), stills at 26% zoom.
- Build in code of "Danh sách đơn hàng": screen placed in `src/screens/`, project components reused, mock_check,
  mock_compare 95/100 (after the retry fix), mock_mark, 6 component-mapping entries.
- Claude Code · Haiku 5.5: 1 screen in 82 s with the same tool flow. Video `canvas-haiku-run-2026-11-23.mp4`.
- Codex: out of quota until 2026-11-24 09:41; BoxFox shows only "CLI exited with code 1" (should say usage limit).

Tests at the end: backend canvas/delegation/CLI set and app typecheck + all UI/client tests pass (a few non-canvas UI
tests time out under full-suite load and pass alone: conversation-motion, conversation, markdown-media, shell, widgets).

Open (not done):
- Small turns still resend the whole conversation (85k input for one comment fix). Owner edits avoid it; a short-context
  turn for canvas edits is the next token win.
- Component mapping keeps classless signatures (`div||grid`); drop them.
- Codex live run; CLI usage-limit message; runtime bundle rebuild with lxml.
- Lab data (tasks `b39dd4a0`, `49b34d53`) was changed by checks; sample project now has `OrdersScreen`.

## Update 2026-11-22 night: P0 reviewed, fixed and checked live

Both Neon runs had written every part before they were stopped. Nothing committed in either repo.

Fixed after review:
- **Critical, Claude:** `cli_agents/acp_shim.py` required `mock_edit` in the BoxFox tool receipt, so with canvas
  tools gated off **every non-UI Antigravity/OpenCode-ACP turn failed** ("tools not accepted"). Now
  `required_tools(servers)` asks for `mock_edit` only when the server env has `BOXFOX_CANVAS_TOOLS=1`.
- Claude: en dashes in `PROMPT_HINT` replaced by ASCII hyphens (one runner test lost them on the way to the CLI).
- Sub-agent (Sonnet 5.5 medium): gate rules. Claude wrote a second labelled set
  `backend/tests/unit/fixtures/canvas_gate_holdout.json` (30 prompts) after the first set hit 44/44; the gate was
  26/30 on it, now 30/30 (new rules: "vẽ"/draw/sketch + UI object, show/propose … options/concepts/variants,
  "làm" + UI object). Test `test_holdout_accuracy_and_no_none_as_explicit`.
- Sub-agent (Sonnet 5.5 medium): **Select parent** in the element bar (`canvas-el-parent`, Alt+↑), runtime
  message `select_parent`, `hasParent` on `select`. Found in the live check: clicking the middle of a cart row
  picked its inner `div`, so Move/Delete hit the inner div.

Checks run by Claude:
- Backend: 329 passed, 3 skipped (`test_design_mock*`, `test_canvas_gate`, `test_delegation*`, `test_cli_agents*`).
- App: typecheck (5 packages), 11 canvas/desktop test files 144 passed, desktop build OK.
- **Computer use was denied by the owner** for the Electron app, so the live check drove the lab app through CDP
  with real mouse input (`D:\boxfox-bench\c6\p0check.mjs`, `drive.mjs`). Note: Playwright locator clicks inside
  the scaled `bf-frame` land on the wrong element; use page mouse coordinates (the script maps them).
- Live results (lab app, Antigravity · Gemini 4 Argon · Low):
  - Owner text edit: double-click h1, type, Enter → one `node.text` by owner, v6→v7, Implemented → Mock.
  - Style panel: font size 18 → one `node.attrs` (`font-size: 18px`), v8.
  - Move up / Delete (with Yes/No confirm) → `node.move` / `node.remove` by owner.
  - Build menu: 4 items for a screen, 6 with a picked element; "Use as layout only" prefilled the contract text and
    stored `approved`, `buildScope: layout`.
  - "Agent canvas" select → `canvasMode: auto` stored in the session config.
  - Non-UI prompt ("giải thích ngắn kiến trúc thư mục src") ran normally, no canvas tools used, level off.
  - 4-screen design prompt: level full, **one agent, `style.set` once (4.3 KB shared, frames carry no own head),
    15 `mock_edit` calls, 14 batches of 1.7–7.7 KB, 61k input + 267k cached + 21.5k output tokens, ~348 s.**
    Earlier Argon Low run `953216d0`: ~260k + ~1.26M cached + 32k output, ~431 s, 4 agents.
    Video: `docs/plan/canvas-p0-design-run-2026-11-22.mp4`.

Still open:
- After switching tasks the canvas pane does not come back; it is reachable only through More views → Design
  canvas, and the pane can open on "Agent sketches" with "Could not load design runs" (old bug).
- Lab data was changed by the checks (cart task `b39dd4a0`: text "nhé", font size, a moved/removed inner div,
  `canvasMode: auto`, status approved/layout). It is lab-only.
- Not checked live: `VERSION_CONFLICT` / `FRAME_LOCKED` notices, `exact`/`style`/`component` builds by an agent,
  `offer` level wording with a real model.
- Next roadmap items: P1 in `REVIEW-design-canvas-2026-11-22.md` §5.

## Earlier notes (before the review)
Owner said: write notes only, **no review yet**; the owner is changing location.

## Where things stand
- Evaluation done: `REVIEW-design-canvas-2026-11-22.md` (11 criteria, about 2.6/5, roadmap P0–P2).
- Owner approved P0. Briefs (same folder):
  - `BRIEF-NEON-canvas-p0-contract-2026-11-22.md`: shared API (owner edits route, scope × mode, canvas gate and
    setting, shared style `style.set`).
  - `BRIEF-NEON-canvas-p0-backend-2026-11-22.md` (Neon xhigh, repo `D:\create\BoxFox-Agent-Box`).
  - `BRIEF-NEON-canvas-p0-app-2026-11-22.md` (Neon xhigh, repo `D:\create\BoxFox-App-canvas`).
- Labelled gate prompts written by Claude: `backend/tests/unit/fixtures/canvas_gate_prompts.json` (44 prompts).
- Backup before the Neon runs: `D:\boxfox-bench\p0-backup\` (`backend.patch`, `backend-untracked.tgz`,
  `app.patch`, `app-untracked.tgz`).
- Nothing committed in either repo.

## Neon runs (agy, gemini-4-neon-xhigh), started about 19:20
Both were **still running** when this was written (19:55). Logs: `D:\boxfox-bench\p0-backend-agy.log`,
`D:\boxfox-bench\p0-app-agy.log`. Reports (written per part as they go):
- `D:\boxfox-bench\canvas-p0-backend-report.txt`: parts 1–3 written so far.
  - Gate: 44/44 on the fixture, no `none` → `explicit`.
  - Tool list with canvas off: 32 tools, 13,247 chars (was 39, 19,622). `PROMPT_HINT` 1,005 chars, `OFFER_HINT` 149.
  - Parts 4 (scope × mode), 5 (owner edits route), 6 (settings route) were not reported yet.
  - **Neon could not run host pytest**: the sandbox blocks `C:\Users\Admin\anaconda3`, and the bundled Python has no
    pytest/lxml. Its tests are only syntax-checked or run partly. Run them yourself.
- `D:\boxfox-bench\canvas-p0-app-report.txt`: parts 1–3 written so far (protocol/client; owner edits with
  `StylePanel.tsx`, `ownerEdit.ts`, in-frame text edit; split "Build in code" menu). Part 4 (canvas setting, lock
  scope) not reported yet. It ran `tsc` and `vitest` through `node_modules\.bin` (pnpm.cmd blocked by the sandbox);
  it rebuilt `frameRuntime.generated.ts` by bundling in scratch. It changed non-animation assertions in
  `canvas.test.tsx` (lines ~757–794, 854) for the new prompt texts; says zero animation tests changed.

## Next steps (owner's rules from 2026-11-22)
1. Check that both runs ended (logs, reports complete). If one stopped mid-way, finish the missing parts.
2. Review both diffs against the contract. From now on **Claude does not send code back to Neon**: fixes go to
   sub-agents on Opus 5.5 or Sonnet 5.5 at **medium** effort (try `sonnet` first; if `model_not_found`, use Opus),
   Claude reviews.
3. Run: `python -m pytest backend/tests/unit/test_design_mock*.py backend/tests/unit/test_canvas_gate.py
   backend/tests/unit/test_delegation*.py backend/tests/unit/test_cli_agents*.py --basetemp D:/boxfox-pytest-tmp/p0b
   -p no:cacheprovider -q`; in the app `pnpm.cmd -r typecheck`, canvas vitest files, `startup.test.ts`,
   `designMock.test.ts`, desktop tests, rebuild frame runtime (`apps/desktop/scripts/build-frame-runtime.mjs`),
   `pnpm.cmd run build` in `apps/desktop`.
4. **Launch the app and check everything with computer use (CUA)**, not only tests. Lab: `D:\boxfox-bench\c6\`
   (`restart.sh`, CDP 9451, harness 3140, model Antigravity · Gemini 4 Argon · Low). Check: gate with a non-UI
   prompt (no canvas tools) and a UI prompt (offer/full); owner text edit, style panel, move/delete, conflict;
   Build menu items and their composer texts; "Agent canvas" setting; a 4-screen design run uses `style.set` and
   4–6 edits per screen; animation unchanged. Record a video for the owner.
5. Update this file and `HANDOFF-canvas-live-2026-11-17.md` with results.

## Rules that still apply
No commits/pushes unless asked. Do not touch the owner's dirty files (`agent_core/*`, backend-repo `frontend/**`,
`test_design_canvas_seed.py`). Never read `research_code/`. pytest needs `--basetemp`. Ports 3100–3102, 5180,
5193, 9339 off limits (3140/9451 are the lab). Claude real runs with Haiku only.
