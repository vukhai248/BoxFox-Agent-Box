# Brief: from canvas mock to project code, step 1 (handoff package + "Build in code")

Written 2026-11-17 by Claude for Gemini 4 Argon (High) through `agy`. Claude reviews; no commits.
Read first: the "Hard rules" section of `BRIEF-CODEX-canvas-live-run4-2026-11-17.md` (same folder). All apply.
Extra rules for agy: never set BypassSandbox; on Windows call `pnpm.cmd`; do not run `agy mcp list`.

Repos:
- App: worktree `D:\create\BoxFox-App-canvas`, branch `feat/design-canvas` (canvas work is uncommitted; keep it).
- Backend: `D:\create\BoxFox-Agent-Box`, branch `design/ui`. You may edit `backend/src/agentbox/design_mock/`,
  `delegation/mcp_bridge.py`, `delegation/mcp_server.py`, `api/routes_design_mock.py` and their tests. Nothing else.

## Why

The canvas now lets an agent design screens as real HTML/CSS (`mock_frames`, `mock_outline`, `mock_read`,
`mock_edit`). The owner's question: after the design is right, can the agent carry it into the project's real
code? Today there is no path: no approval step, no package that tells the agent what the design consists of, and
no rule that the mock is only the target (the project has its own framework, components and tokens).
This step adds the smallest working path: **approve a screen → the agent gets a handoff package → it writes
project code → the screen is marked implemented.** Capturing the running app and comparing screenshots come later.

## Part 1 (backend): `mock_handoff` and frame status

New file `design_mock/handoff.py`, pure functions over the stored frame HTML (use `lxml`, as `ops.py` does).

`build_handoff(store, sid, frame_id, node=None, part="summary")` returns JSON. Resolve the root task the same
way the other tools do, so helpers can call it.

`part="summary"` (default, must stay small: target under 6 KB for a typical screen):
- `frame`: id, title, width, version, status.
- `sections`: the top-level visual blocks in document order (skip `<style>`, `<script>`): `id` (data-bf-id),
  `tag`, `classes`, a short `text` sample, `children` count, and a `kind` guess from tag/class/role
  (`header`, `nav`, `hero`, `list`, `grid`, `card`, `form`, `footer`, `bar`, `section`). Go two levels deep, cap 60 rows.
- `tokens`, extracted from all `<style>` text and inline `style` attributes, each value with a use count, most
  used first, capped at 12 per group: `colors` (normalised to lower-case hex or rgba; split by where they are
  used: `background`, `text`, `border`), `fontFamilies`, `fontSizes`, `fontWeights`, `radii`, `spacing`
  (padding/margin/gap values), `shadows`. CSS custom properties (`--name: value`) are listed as they are under
  `variables`.
- `interactions`: elements with `on*` handlers or `data-bf-goto` or `<a href>` to another screen
  (`id`, event, a 120-character sample of the handler or the target), and whether the frame has inline
  `<script>` (with its length).
- `assets`: counts of inline `<svg>`, `<img>` (with `data:` or dropped sources), emoji used as icons.
- `instructions`: a fixed text (keep it as a module constant, about 10 lines), saying:
  the mock shows the target look and behaviour, not the code to paste; first find how this project builds UI
  (framework, styling, existing components, design tokens, routing) and reuse them; map each section to an
  existing component where one fits and create new ones in the project's own style where not; use the
  project's tokens when a mock colour or size is close to one, and say where you had to add a new value; keep
  the mock's text, order and states; wire real data and handlers where the project has them and leave a clear
  TODO where it does not; do not copy `data-bf-id` attributes; when done call `mock_mark` with
  `status: "implemented"` and the files you changed, then tell the owner what differs from the mock.
- `next`: how to get the rest: `part: "html"` or `part: "css"`, optionally with `node`.

`part="html"`: the frame body (or the `node` subtree) with `data-bf-id` kept (the agent may ask about a node),
`<style>`/`<script>` removed, capped at 60 KB with `truncated: true`.
`part="css"`: all style text joined, same cap. `part="script"`: inline scripts, same cap.

Unknown frame or node: the same error style as `mock_read` (code + a few nearest ids).

Status: frames get `status` in their meta: `mock` (default), `approved`, `implemented`.
- `set_frame_status(store, sid, frame_id, status, files=None, by=None)` saves it, records an entry in
  `ops.jsonl`, and emits a `design_mock` event `{"kind": "frame", "action": "status", "frame": {…with status,
  files}, "agent": …}`. Any later `mock_edit` on an `approved` or `implemented` frame sets it back to `mock`
  (the design changed after approval) and the event stream must show that.
- `list_frames` and the frame snapshot route include `status` and `implementedFiles`.

MCP tools (add to `design_mock/tools.py`, list them in `mcp_server.py`, pre-allow them in `mcp_bridge.py`
exactly like the other mock tools; remember Gemini rejects integer enums, so string enums only):
- `mock_handoff`: `frame` (required), `node?`, `part?` (`summary`|`html`|`css`|`script`).
- `mock_mark`: `frame`, `status` (`implemented` only for agents), `files` (list of project-relative paths, max 50).

Route (in `api/routes_design_mock.py`, same auth boundary as the read route):
- `POST /api/design-mock/{sid}/frames/{fid}/status` body `{"status": "approved" | "mock"}` for the app.
- `GET /api/design-mock/{sid}/frames/{fid}/handoff?part=summary` returns the same package (for the app and tests).

Tests (`backend/tests/unit/test_design_mock.py` or a new `test_design_mock_handoff.py`): token extraction on a
fixture built from a real recorded frame (copy one `vNNNN.html` from
`D:\boxfox-bench\c6\agent-data\design\7d7b700d4f7b4712bcfe0ac42d342908\frames\f2\` into
`backend/tests/unit/fixtures/`), section kinds, interactions, size of the summary, html/css parts and caps,
node narrowing, unknown ids, status transitions and events, edit-after-approve resets status, helper session
resolves to the root task, tool schemas have no integer enums, tool list test updated.

## Part 2 (app): approve and build

Protocol/client: add `status?: "mock" | "approved" | "implemented"` and `implementedFiles?: string[]` to the mock
frame snapshot and the `frame` event (`packages/protocol/src/design.ts`, `client/src/harness/translate.ts`,
`work.ts`, mock, rpc); add `work.setMockFrameStatus(sessionId, frameId, status)` (optional method, like
`listMockFrames`). `canvasStore.applyMockEvent` handles `action: "status"`; `frameFromSnapshot` maps status to
`CanvasFrame.status` (`STATUS_LABEL` already has `approved` and `implemented`).

UI (`packages/ui/src/components/canvas/`):
- Frame title strip: the status label shows Mock / Approved / Implemented. Approved uses the accent colour,
  Implemented the success colour. For Implemented, the tooltip lists the files.
- Toolbar: a primary button **Build in code**. With one frame selected it is for that frame; with none
  selected it is for all mock frames of the task ("Build all in code"). Disabled while the agent is working
  on the canvas, with a tooltip saying why.
- Element selection bar (next to "Ask agent"): **Build this part**.
- Click: (1) call `setMockFrameStatus(…, "approved")` for the frame(s); (2) prefill the task's composer
  (existing `prefillComposer`) with one short message and focus it, so the owner can add notes and press Enter.
  Nothing is sent automatically. Message text:
  one frame: `Build screen "<title>" (frame <id>) in this project's code. Start with mock_handoff.`
  a part: `Build the selected part (<tag> "<short text>", node <nodeId>) of screen "<title>" (frame <id>) in this project's code. Start with mock_handoff.`
  all: `Build these screens in this project's code: "<t1>" (<id1>), "<t2>" (<id2>) …. Start with mock_handoff for each.`
- A frame that was approved and then edited goes back to Mock (comes from the event; no client logic).
- Keep copy short and plain. Follow the existing toolbar style and narrow-toolbar overflow menu.

Tests (vitest): event/status mapping in the store, the three message texts, button enabled/disabled states,
status label rendering, client method against the fake harness.

## Done means
- `pnpm.cmd -r typecheck`; the canvas vitest files, `startup.test.ts`, `designMock.test.ts`,
  `apps/desktop/src/canvasFrameHeight.test.ts`; `pnpm.cmd run build` in `apps/desktop`;
  `python -m pytest backend/tests/unit/test_design_mock*.py backend/tests/unit/test_delegation*.py
  --basetemp D:/boxfox-pytest-tmp/h1 -p no:cacheprovider -q`. All pass.
- Report to `D:/boxfox-bench/canvas-handoff-report.txt`: what was built (files), an example `summary` package
  for the fixture frame (paste the JSON), tests with results, and what was not verified.
- Do Part 1 first and write its section of the report before starting Part 2, so a stop in the middle leaves
  usable work.
