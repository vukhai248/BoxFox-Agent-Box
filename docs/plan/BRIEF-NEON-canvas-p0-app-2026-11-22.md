# Brief: canvas P0, app (Gemini 4 Neon xhigh)

Written 2026-11-22 by Claude, who reviews. No commits.
Read first, in this order:
1. `D:\create\BoxFox-Agent-Box\docs\plan\BRIEF-NEON-canvas-p0-contract-2026-11-22.md`: the API, implement exactly.
2. `D:\create\BoxFox-Agent-Box\docs\plan\REVIEW-design-canvas-2026-11-22.md` sections B and C: why.
3. "Hard rules" in `D:\create\BoxFox-Agent-Box\docs\plan\BRIEF-CODEX-canvas-live-run4-2026-11-17.md`. All apply.
   Extra: never set BypassSandbox, do not run `agy mcp list`, call `pnpm.cmd` on Windows.

Repo: worktree `D:\create\BoxFox-App-canvas`, branch `feat/design-canvas`, canvas work uncommitted: keep it.
The backend is built by another agent at the same time; do not touch `D:\create\BoxFox-Agent-Box`. Test against
the fake/mock client and unit tests, not a running backend.

**The agent animation is the baseline: do not change how agent ops are played** (`player.ts` pacing, staged
inserts, cursors). Only add the owner path next to it.

## Part 1: protocol and client
- `packages/protocol/src/design.ts` (and `work.ts` if needed): `BuildScope = "screen" | "part" | "layout" |
  "style" | "component"`; frame snapshot/event fields `buildScope?`, `buildNode?`; frame event action `"head"`;
  `CanvasMode = "ask" | "auto" | "off"`.
- `packages/client` (`harness/work.ts`, `harness/translate.ts`, `mock/work.ts`, `rpc.ts`, like
  `setMockFrameStatus`): optional methods `applyOwnerMockOps(sessionId, frameId, ops, baseVersion)`,
  `getCanvasSettings(sessionId)`, `setCanvasSettings(sessionId, { canvas })`; `setMockFrameStatus` gains
  `scope` and `node`. Map 409 `VERSION_CONFLICT` / `FRAME_LOCKED` to typed errors the UI can show.
- `canvasStore.applyMockEvent`: handle `action: "head"` (new head + version, re-render the frame document from the
  stored body, no animation); events whose agent id is `owner` are applied at once, never queued to the player and
  never show a cursor.

## Part 2: owner edits on the canvas (no agent, no tokens)
In Select mode, for the picked element (`packages/ui/src/components/canvas/*`, `lib/canvas/frameRuntimeEntry.ts`
and the generated runtime via `apps/desktop/scripts/build-frame-runtime.mjs`):
- **Edit text in place**: double-click an element whose content is text only (no element children, or only
  `<br>`/inline formatting) → the runtime makes just that element editable, focused, text selected. Enter or blur
  commits, Esc cancels, Shift+Enter is a line break only for multi-line blocks. Commit sends one `node.text`.
  Plain text only (paste strips formatting). Elements with children: double-click does nothing.
- **Style panel**: a "Style" button in the element selection bar opens a small popover with: background, text
  colour, font size, font weight, corner radius, padding (one value or 4), hide/show. Current values come from the
  runtime (computed style of the element, posted on request). Colour fields show the frame's CSS custom
  properties that hold colours as swatches first (read from the frame head), then a free colour input. Apply builds
  the merged inline `style` (existing inline style + changed properties, a chosen swatch is written as
  `var(--name)`) and sends one `node.attrs`.
- **Move up / Move down / Delete** buttons in the same bar → `node.move` (before previous / after next element
  sibling) and `node.remove` (confirm in the bar: "Delete? Yes / No").
- Every owner op goes through `applyOwnerMockOps` with the frame's current version. On `VERSION_CONFLICT` reload
  the frame snapshot and show a short notice; on `FRAME_LOCKED` show "<agent> is working on this screen".
  While an agent holds that frame, the edit buttons are disabled with that tooltip; other frames stay editable.
- Keyboard: Enter on a picked text element starts editing; Delete removes (with the same confirm); Esc clears
  the pick. Do not steal keys while the composer or any input has focus.
- After an owner edit the frame status label follows the event (Approved/Implemented → Mock).

## Part 3: how to build in code (scope × mode)
Replace the build-mode `<select>` next to "Build in code" with a split button: the main part does the default
(screen + guide, or part + guide when an element is picked); the arrow opens a menu:
- with a screen selected (or none = all mock screens): "Fit to my project" (screen, guide), "Copy exactly"
  (screen, exact), "Use as layout only" (layout), "Use its style only" (style);
- with an element picked, also: "Build this part" (part, guide), "Make it a component" (component).
Each item calls `setMockFrameStatus(…, "approved", { mode, scope, node })` and prefills the composer with the
contract §2 text, then focuses it. Nothing is sent automatically. Remove the separate "Build this part" button from
the element bar (it moves into the menu) but keep "Ask agent". Keep the narrow-toolbar overflow menu working.

## Part 4: canvas setting and lock scope
- Toolbar control "Agent canvas: Ask first / Auto / Off" (compact select or menu), read with
  `getCanvasSettings` when the canvas opens, saved with `setCanvasSettings`. Tooltip explains in one line each.
  Also show it in the canvas empty state so it can be set before the first frame.
- "Build in code" is disabled only when an agent holds a lock on a target frame (today: whenever any agent works
  anywhere on the canvas).

## Tests (vitest)
Store: owner events applied without player, `head` action. Runtime: text edit commit/cancel, computed-style
request, merged style string (unit test the merge function), text-only detection. UI: style panel apply → one
`node.attrs`, move/delete ops, disabled when locked, conflict notice, split-button menu items per selection and
their exact composer texts (contract §2), setting control calls the client. Client: new methods against the fake
harness, error mapping.

## Done means
- `pnpm.cmd -r typecheck`; canvas vitest files, `startup.test.ts`, `designMock.test.ts`,
  `apps/desktop/src/canvasFrameHeight.test.ts`, `canvasFrames.test.ts`; rebuild the frame runtime; `pnpm.cmd run
  build` in `apps/desktop`. All pass.
- Existing animation tests unchanged and passing (do not edit their expectations; if one must change, say why).
- Report `D:/boxfox-bench/canvas-p0-app-report.txt`: per part, files, tests with counts, and what you did not
  verify. Write each part's section as you finish it.
