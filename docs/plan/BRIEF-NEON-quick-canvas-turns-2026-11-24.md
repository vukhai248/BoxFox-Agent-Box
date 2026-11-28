# Brief: quick canvas turns, clear quota errors, small canvas fixes (Gemini 4 Neon xhigh)

Written 2026-11-24 by Claude, who reviews and checks live. No commits. Rules: `SUBAGENT-RULES-canvas-2026-11-22.md`
(all apply). agy: never set BypassSandbox, do not run `agy mcp list`; if the sandbox blocks a command, say so in the
report. Two runs share this brief: **Backend run** (`D:\create\BoxFox-Agent-Box`, Part A: `cli_agents/runner.py`,
`cli_agents/adapters.py` if needed, `design_mock/**`, `api/routes_design_mock.py`, backend tests) and **App run**
(`D:\create\BoxFox-App-canvas`, Part B). Each run codes against the contract and does not edit the other repo. Never edit
`agent_core/*`, backend-repo `frontend/**`, or `test_design_canvas_seed.py`.

## Why (measured)
Every chat turn resumes the CLI's own session, so the CLI resends the whole conversation. Fixing two slide notes cost
**78k input + 212k cached** tokens on agy (Argon Low), most of it old chat history the edit does not need. Guidance for
coding agents (2026) is the same: a small, self-contained follow-up is cheaper in a fresh context that carries only what
it needs; keep the main session for real work. A fresh agy turn with BoxFox tools costs roughly 17–25k input.

## Contract
- Per-task canvas setting `quickEdits`: `"auto"` (default) or `"off"`, stored on the root task config like
  `canvasMode`; `GET/POST /api/design-mock/{sid}/settings` carry it next to `canvas` (missing = `"auto"`).
- A turn is a **quick canvas turn** when `quickEdits == "auto"`, the prompt contains at least one `<design-note` block
  (the app's notes queue format, see `packages/ui/src/lib/contextQueue.ts` in the app repo), contains **no**
  `<chat-quote` block, and the owner's own text outside the blocks is ≤ 400 characters. Slash commands never are.
- The turn's `usage` event `target` and its `turn_end` data carry `"contextMode": "quick"`; normal turns carry nothing.

## Part A: backend
1. Quick turn in `runner.py`: start the CLI **without** `resume_id` and do **not** store the new CLI session id as the
   task's main session (`cliAgentState.sessions` stays as it was). The prompt is a compact header plus the owner's
   message: one line saying this is a quick canvas edit in a fresh context; the project path; the task's frames as one
   line each (`id · title · width×height · deck slide i/n`, at most 30); "Read the frames named in the notes with
   mock_read, fix exactly what each note asks with mock_edit, do not redesign or touch other frames, then reply in 1–3
   sentences." Then the usual tool hints with canvas level `full`. Keep the header ≤ 1,200 characters.
2. Carry-over: after a quick turn ends (any status), append one line to `cliAgentState.carry` (cap 10 lines, each
   ≤ 300 chars): `Quick canvas edit: <owner notes, compressed> → <agent's final reply, first 200 chars>`. The next
   **normal** turn prepends `Since your last turn (separate quick edits):\n<lines>` to its prompt and clears `carry`.
3. Settings route: read/write `quickEdits`; reject other values (400).
4. Clear quota errors: keep the last ~20 stderr lines of a CLI turn. When the CLI exits non-zero or reports failure and
   those lines (or a result/error event) match a usage/quota limit (`usage limit`, `quota`, `rate limit`, `429`,
   `RESOURCE_EXHAUSTED`, `hit your limit`, `limit reached`, `try again at`, case-insensitive), raise
   `CliAgentError('CLI_AGENT_QUOTA', '<CLI name> is out of quota: <first matching line, ≤ 200 chars>')`. Otherwise the
   generic exit error adds the last non-empty stderr line (≤ 200 chars): `CLI exited with code 1: <line>`. Never include
   tokens or secrets: drop lines with `key`, `token`, `Bearer`, `sk-`.
5. Component memory: record and match a section only when it has at least one class of length ≥ 2 (drop classless
   signatures such as `div||grid`); on load, ignore stored entries whose signature has no classes.
6. Tests: detection rules (note only → quick; with chat quote → normal; long owner text → normal; setting off →
   normal; slash → normal); quick turn argv has no resume and leaves `sessions` unchanged; header content and cap;
   carry append/cap and prepend-then-clear on the next normal turn; usage/turn_end carry `contextMode`; settings
   round trip and 400; quota detection per pattern, secret lines dropped, generic exit adds the stderr line (use the
   fake coding CLI / existing runner test helpers, no real model calls); classless signatures not recorded/matched.
   Command: `python -m pytest backend/tests/unit/test_design_mock*.py backend/tests/unit/test_canvas_gate.py
   backend/tests/unit/test_cli_agents*.py --basetemp D:/boxfox-pytest-tmp/quick -p no:cacheprovider -q`.
   Report `D:/boxfox-bench/quick-backend-report.txt`.

## Part B: app
1. Protocol/client: `quickEdits` in canvas settings; `contextMode` on usage/turn_end data.
2. Canvas settings UI: next to "Agent canvas" (Ask first / Auto / Off) add "Quick edits: Auto / Off" with tooltip
   "Notes-only messages run in a fresh, short context to save tokens". Same in the Slides tab header overflow menu.
3. Turn meta line: when a turn has `contextMode: "quick"`, show a small "Quick edit" tag before the model label, with
   tooltip "Ran in a fresh context with only the canvas notes".
4. Editable PPTX: "PPTX" export writes real text boxes, not only images. For each slide: a background image of the slide
   **with text hidden** (render via the frame runtime with a style that sets `color: transparent; text-shadow: none`
   on text-only elements, or equivalent), then one text box per visible text-only element at its rect (px → inches at
   96 dpi), with font family (first family name), size (px → pt ×0.75), weight, italic, colour, alignment, line height,
   and the text. Notes as today. Keep the old image-only export as "PPTX (images)" in the menu; the new one is "PPTX".
   Fall back to image-only per slide if measuring fails, and say so in the progress line.
5. Group badges overlap when selected elements sit right above each other: nudge a badge right (by its width + 2px)
   when it would overlap an earlier badge (canvas and slides).
6. Tests: settings control round trip; Quick edit tag; PPTX builds text boxes with the right positions/sizes from
   mocked rects (mock pptxgenjs), falls back to images; badge nudging.
   Commands: `pnpm.cmd -r typecheck`; `pnpm.cmd exec vitest run packages/ui/src/test packages/client/src
   apps/desktop/src` (known load-flaky: conversation-motion, cards, shell, canvasFrameHeight, browser widgets — rerun
   alone). If pnpm.cmd is blocked use `node ./node_modules/...`. Report `D:/boxfox-bench/quick-app-report.txt`.

## Done
Every item, tests green, report with a section per item and anything not done and why.
