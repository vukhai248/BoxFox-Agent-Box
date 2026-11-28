# Handoff — live design canvas (for the next Claude session)

Written 2026-11-17 by Claude. The owner writes in Vietnamese; answer in Vietnamese.
Read this file first, then `PLAN-2b-design-canvas-live-2026-11-17.md` (same folder).

## Update 2026-11-17 (afternoon session): read this before the sections below

Still nothing committed in either repo. Backup of the state before run 4: `D:\boxfox-bench\r4-backup\`.

| Run | Who | Result |
|---|---|---|
| 4 | Codex xhigh | Frame height no longer grows without end (`frameViewport.ts`: viewport units resolved against the device height through CSSOM; `reportSize` only grows after a real content change). Helpers can take over a frame locked by their parent; helper prompt says "do it now"; helper labels "Antigravity · 1". Sending from New task keeps the new task selected. Brief `BRIEF-CODEX-canvas-live-run4-2026-11-17.md`, report `D:/boxfox-bench/canvas-r4-report.txt`. |
| 5 part 1 | Codex xhigh (quota ran out after it) | ACP sessions must confirm the BoxFox MCP server before the first prompt (one retry, then a clear error). A helper that reports "blocked", or was given a frame and applied no edit, ends as `blocked`. Hint: check helpers with `child_status`. Root cause of the lost MCP server in the third parallel agy session is **not found** (fake agents all get it). |
| 5 part 2 | Hydrogen xhigh (quota ran out near the end) + Claude (one test's time window) | Large inserts are built child by child (`planInsertSteps` in `player.ts`, `insert_step` in the frame runtime), 0.9–6 s by size, catch-up limit 12 s. No coder report exists. `c4-accept.mjs` has no case for it yet. Brief `BRIEF-CODEX-canvas-live-run5-2026-11-17.md`. |
| Handoff step 1 | Argon High via agy (done) | `design_mock/handoff.py`, MCP tools `mock_handoff` and `mock_mark`, frame status Mock / Approved / Implemented (an edit after approval resets to Mock), routes `POST …/frames/{fid}/status` and `GET …/frames/{fid}/handoff`, toolbar button "Build in code" / "Build all in code", "Build this part" on a selected element (prefills the composer, does not send). Report `D:/boxfox-bench/canvas-handoff-report.txt`. Claude ran: 83 backend tests, 112 app tests, typecheck, desktop build, all pass. Live trial (Argon Low, sample React project seeded in `C:\Users\Admin\boxfox\workspace`): design one cart screen, click the button, Enter; the agent called `mock_handoff` three times, wrote `CartScreen.jsx`/`.css`, wired `App.jsx`, ran `vite build`, called `mock_mark`; the frame went Mock → Approved → Implemented. It reused `Button` and `Card` and the theme variables (70 uses, 4 hard-coded colours) but put the screen in `src/components/` although the README says `src/screens/`. Video `docs/plan/canvas-build-in-code-2026-11-17.mp4`; recorder `c6/rec_build.mjs`. Not checked: "Build this part", several frames at once, the look of the built page against the mock. |

Checks Claude ran after run 5: 77 backend tests (design_mock, delegation, ACP), 110 canvas tests in the app,
`pnpm.cmd -r typecheck`, desktop build. All pass.

Live runs (recorder `D:\boxfox-bench\c6\rec3.mjs`: screencast from typing the prompt; `MAX=1` maximises the canvas pane):
- `live9` (Flash, after run 4): 3 parallel cursors, stable heights, screen 4 empty (helper without tools).
- `live12` (Antigravity · Gemini 4 Argon · Low, after run 5): four screens built by four cursors, four "Done"
  chips, staged build visible. Video sent to the owner: `docs/plan/canvas-live-argon-2026-11-17.mp4`.
- Do **not** call `page.screenshot` while a run is animating: with out-of-process frames it takes seconds and
  the cursors disappear. Use the screencast recorder and `page.evaluate` only.

Quotas on 2026-11-17: Codex out until about 14:41. Gemini 4 Hydrogen and 3.8 Flash through agy out for about
130 h. Gemini 4 Argon works; the owner now wants Argon Medium or High as the coder (by difficulty).
OpenCode with `deepseek-v4.1-flash-free` works but is slow and weak (it only inserted CSS).

Owner's direction now: the design part is good enough. Next is **carrying a design into project code**
(Plan 2, D5–D6). Agreed order: (1) handoff package + "Build in code" (in progress), (2) capture the running app
into the canvas so mocks start from the real UI (D2), (3) compare the built page with the mock.

Open items:
- Criterion 8 (pan/zoom keeps the cursor on its element) is verified only in mock mode (run 3), not in a live run.
- After an app restart the Design canvas tab opens on "Agent sketches" with "Could not load design runs".
- The user bubble text looked doubled in one recording while the canvas pane opened; not confirmed outside it.
- "CLI is unavailable; scan installed CLI agents again" appeared once after a stuck run; a restart cleared it.
- An empty file `nul` appeared in `C:\Users\Admin\boxfox\workspace` (11:53), not removed.
- Drag and drop is animated only when the agent sends `node.move`; live agents have only inserted so far.

## Owner's goal and working rules

- Goal: the Design canvas should feel like Google Stitch (not a clone: same ideas, own direction later). The agent
  must be seen working: cursor moving, components added step by step, drag and drop, text typed. Components inside
  a screen must be interactive, not pasted HTML.
- Claude reviews and directs. Coders: Codex `gpt-6.1-sol` xhigh (slightly preferred) or Gemini 4 Hydrogen xhigh
  through `agy`. **Only light work goes to coders; Claude writes the code that matters for quality.**
- If a review needs more than 2 rounds: tell the owner and finish it yourself.
- Live tests use **Gemini 3.8 Flash through agy** (not Claude models). After testing, **record a video** for the owner.
- Never commit or push without being asked. The owner's uncommitted backend files (`agent_core/*`, backend-repo
  `frontend/**`) are off limits. Do not use ports 3100–3102, 5180, 5193, 9339 or the profile
  `%LOCALAPPDATA%/BoxFox/harness`. Never read `research_code/`. pytest needs `--basetemp D:/boxfox-pytest-tmp/<name>`.
- Codex command:
  `codex exec -m gpt-6.1-sol -c model_reasoning_effort='"xhigh"' -s workspace-write -C <repo> --add-dir D:/boxfox-bench -o <final.txt> "<task>" < /dev/null`.
  On Windows, Codex must call `pnpm.cmd`.

## Where the code is (nothing committed, nothing pushed)

- App: worktree `D:\create\BoxFox-App-canvas`, branch `feat/design-canvas`. All canvas UI work is uncommitted here.
- Backend: `D:\create\BoxFox-Agent-Box`, branch `design/ui`. New `backend/src/agentbox/design_mock/`,
  `api/routes_design_mock.py`; edits in `delegation/mcp_server.py`, `mcp_bridge.py`, `cli_agents/runner.py`,
  `api/server.py`; tests in `backend/tests/unit/test_design_mock.py`.
- Tags `canvas-live-r1-base` exist in both repos (state before run 1).
- Lab scripts and evidence: `D:\boxfox-bench\canvas-probe\` (mock mode) and `D:\boxfox-bench\c6\` (live runs).

## What is done

| Run | Who | Result |
|---|---|---|
| 1 (C0, C2, C3) | Hydrogen | `bf-frame:` protocol, one process per frame, sandboxed playable frames, mock service and MCP tools `mock_frames`, `mock_outline`, `mock_read`, `mock_edit`. |
| 2 (C4, C5) | Codex | Animation player inside the frame DOM, agent cursors, insert build-up, typing, drag, copy, regenerate, file-diff animation ("From file"). |
| 2 fix | Codex | No white flash when playback ends (iframe is kept); frames only grow. |
| 3 (look) | Codex | Device-height frames (390 → 844 and so on), no canvas jump while building, dotted canvas in light and dark, bigger cursor in 4 colours on a curved path, thinking dots, "Done" chip, frame clickable between batches. Report: `D:/boxfox-bench/canvas-r3-report.txt`. Claude looked at `canvas-probe/out-run3/*.png` only; **not yet reviewed in code**. |

Claude's own changes after the first live run with Gemini 3.8 Flash:

1. `design_mock/tools.py`: `width` had an integer `enum`. Gemini rejects that and the whole turn fails with HTTP 400.
   The enum is removed (validation stays in `ops.py`). Test: `test_tool_schemas_only_use_string_enums`.
2. `design_mock/tools.py` and `runner.py`: new `wants_design_hint(prompt)`. Plain prompts containing design, mockup,
   wireframe, prototype, "thiết kế", "giao diện" or "màn hình" now get the canvas hint. Before, only `/design` or a
   task that already had frames got it. Test: `test_design_hint_fires_on_plain_design_prompts`.
3. App `packages/client/src/harness/translate.ts`: the first `frame.create` of a task stream also emits a
   `ui.intent` for the canvas, so the canvas tab opens by itself with the real backend. Test updated in
   `designMock.test.ts`.
4. App `player.ts` (`setWatchedTask`, `isWatching`), `canvasStore.ts`, `CanvasWorkspace.tsx`: events are animated
   only for the task whose canvas is on screen; otherwise they are applied at once. This fixes a cursor and a dimmed
   frame that stayed forever when the canvas was opened after the agent had finished. Two tests at the end of
   `canvasPlayer.test.ts`.

Checks after these changes:
- `pnpm.cmd -r typecheck` passes.
- Canvas vitest files and `designMock.test.ts` pass. One timing test in `canvasFrameDocument.test.tsx` failed once
  under load and passed when run alone: treat it as flaky and look at it.
- `pytest backend/tests/unit/test_design_mock.py`: 9 passed.
- Desktop app rebuilt (`pnpm.cmd run build` in `apps/desktop`).

## Live test (C6): state when this was written

Setup that works (real backend, throwaway profile; scripts in `D:\boxfox-bench\c6\`):
- `node launch.mjs` starts Electron with CDP **9451** and the harness on **3140**; data in `c6/agent-data`, profile in
  `c6/profile`. Antigravity is already connected in that profile and Gemini 3.8 Flash · Medium is selected.
- `restart.sh` kills the app and harness and relaunches. Restart after backend edits; rebuild the app after UI edits.
- `node shot.mjs <name> "<playwright js>"` saves a screenshot to `c6/out/`.
- `node rec.mjs <name> <maxSecs> "<prompt>"` records frames and `list.txt`. Make the video with
  `ffmpeg -y -f concat -safe 0 -i list.txt -vf "fps=30,format=yuv420p" -c:v libx264 -crf 20 out.mp4`.
- The task's project folder is the empty default `C:\Users\Admin\boxfox\workspace`. Check that it stays empty.

Live run 1 (before fixes 3 and 4, old look): Flash received the hint and planned. After "ok, làm luôn" it built
**4 screens with 20 `mock_edit` batches and wrote no HTML files**. It used one agent only (no delegation), so one
cursor builds the screens one after another. Evidence: `c6/out/live3-canvas.png`; events in
`c6/agent-data/sessions.sqlite` (table `events`, `kind='design_mock'`).

Live run 2 (`rec.mjs live4`, new build): **the recording stopped after 27 s because of a bug in `rec.mjs`**. Its idle
check reads the composer placeholder, which does not say "working" at the start. The agent turn may have continued
in the app. **No video of a live run exists yet.**

Seen right after (`c6/out/live4-now.png`): the new task is running (blue dot in the sidebar) but the app still shows
the "New task" page, so the canvas cannot open. When a prompt is sent through Playwright from "New task", the app
does not switch to the created task. Check whether a real user sees the same; in `rec.mjs`, click the new task in
the sidebar after sending. The app and harness from this run were left running (pid in `c6/pid.txt`, harness on 3140).

## Next steps, in order

1. Fix the idle detection in `rec.mjs`: wait until the canvas has frames, then stop only after there is no cursor and
   no change for about 8 s, or a maximum time. Rerun the live prompt
   "thiết kế app cà phê 4 màn hình: menu, chi tiết món, giỏ hàng, thanh toán. Làm luôn, không cần hỏi lại." and record.
2. Confirm in that run: the canvas tab opens by itself; the cursor and build-up animate with real batches; no stale
   cursor at the end; the "Done" chip shows; screens are interactive afterwards.
3. Review Codex run 3 in code, not just in screenshots.
4. Score the live video against the 10 criteria in the owner's animation spec (quoted in PLAN-2b) and send the video
   with `SendUserFile`. The earlier mock-mode video is `docs/plan/canvas-animation-2026-11-17.mp4`.
5. Known gaps to raise or fix:
   - Flash does not delegate, so live runs have no parallel cursors. Options: a stronger hint, or splitting screens
     across helpers automatically.
   - Real batches are large (about 5 per screen). Check that the player keeps them readable (catch-up rule over 4 s).
   - The chat does not scroll to the latest message when a follow-up is sent ("Jump to latest" stays).
   - Coders ran acceptance with Electron flags `--no-sandbox --disable-gpu`; the native sandbox was verified only in C0.
6. Later plan, not started: pass the selected element to the agent; version history, undo and variants; flow arrows
   between screens; more than 2 screens in the mock script. Also open: owner questions Q7–Q9 in PLAN-2b, merging
   `feat/design-canvas`, and Plan 1 S3 (slash commands for Codex, Antigravity, OpenCode).

## Critique already given to the owner (9 points)

1. No real-model run (now started).
2. No device frame (fixed in run 3).
3. Canvas jumped while building (fixed in run 3).
4. No dotted background (fixed in run 3).
5. Cursor too small and stiff (fixed in run 3).
6. Only 2 screens in the mock script and no done state ("Done" chip added in run 3).
7. "Ask agent" only prefills text.
8. No history or variants.
9. No flow arrows between screens.

## Added later on 2026-11-17: edit a design, build modes, fidelity check (Claude wrote this code)

The other account added "Build in code" (`mock_handoff`, `mock_mark`, frame status Mock / Approved / Implemented).
On top of that:

- **Two build modes** (`design_mock/fidelity.py`): `guide` (default: the design shows the direction, the agent uses the
  project's own components and tokens) and `exact` (copy structure, text and CSS values unchanged; for a new project).
  `mock_handoff` takes `mode` and returns instructions for it; the mode is stored on the frame. The canvas toolbar has
  a select next to "Build in code" ("Fit my project's style" / "Copy the design exactly"); the mode goes into the
  prefilled message and the status route (`POST …/status` body `mode`).
- **`mock_check`** (new MCP tool) and an automatic check inside `mock_mark`: reads the named project files and reports
  how much of the mock's text, colours and class names is found. Guide mode judges text only (text with digits that
  is missing counts as "computed", not as missing); exact mode needs all three at 100%. The result is stored on the
  frame and shown in the title strip ("Implemented · text 100%" or "· 80% match", details in the tooltip).
  It is a static check: it does not render the page.
- **Editing a design**: the prompt hint now tells the agent to change the existing element in place (`node.text`,
  `node.attrs`, …) and to say when built code now differs. "Ask agent" on an element and the new toolbar "Edit"
  button prefill a message that names the frame id and node id. The canvas tab comes forward on the first canvas
  change of every turn, not only on the first `frame.create`.
- **Edit after build**: an edit to an implemented frame sets it back to Mock but keeps `builtFiles` and
  `builtVersion`. The next `mock_handoff` summary carries `previousBuild` (files + the ops since that version) and
  tells the agent to update those files, not rebuild.

Tests: `backend/tests/unit/test_design_mock_fidelity.py` (6), plus updated handoff / MCP tests: 55 passed.
App: canvas vitest files + `designMock.test.ts` + `startup.test.ts` pass, typecheck passes, desktop app rebuilt.

Live check (c6 setup, model was **Gemini 4 Argon · Low**, the model selected in that profile, not 3.8 Flash):
1. "đổi chữ nút đặt hàng thành Thanh toán ngay, nền xanh lá đậm, chỉ sửa thiết kế" → two ops on node `n91`
   (`node.text`, `node.attrs`), frame back to Mock, code untouched, agent told the owner the code now differs.
2. "Build all in code" (guide) → the agent updated `CartScreen.jsx/.css` and `Card.jsx` only, ran `mock_check` twice,
   then `mock_mark`: text 100%, classes 95%, colours 50% (it did not list `theme.css` in `mock_mark`).
Video: `docs/plan/canvas-edit-then-update-code-2026-11-17.mp4` (part 1 was recorded before the "canvas comes
forward on edit" fix, so the canvas is not visible in it).

Measured on the earlier build made by the other account (before any of this): colours 100%, classes 92%,
literal text 71% (the rest is prices and counts computed from data).

Not done / not verified: `exact` mode has unit tests only, no live run. No pixel comparison of the running app
against the mock. `mock_mark` checks only the files the agent names. Note for scripts: the Bash tool here halves
backslashes inside heredocs; write scripts that contain backslashes with the Write tool.
