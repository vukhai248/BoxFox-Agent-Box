# Brief: edit slides in the Slides tab like the Design canvas (Gemini 4 Neon xhigh)

Written 2026-11-23 by Claude, who reviews and checks live. No commits. Rules: `SUBAGENT-RULES-canvas-2026-11-22.md`
(all apply). agy: never set BypassSandbox, do not run `agy mcp list`; if the sandbox blocks a command, say so in the
report. App repo only (`D:\create\BoxFox-App-canvas`): `packages/ui` (canvas, slides, frame runtime), tests. Backend is
not needed (owner ops `node.text`, `node.attrs`, `node.move`, `node.remove`, comments already exist). Do not touch
`player.ts` pacing.

## Why
The Slides tab (built today: `components/slides/*`) shows the selected slide read-only. The owner wants to work on a
slide there the way they do on the canvas: pick an element, edit its text in place, change its style, move or delete it,
comment, and pick a **group** of elements and send them to the agent with a request.

## 1. Share the canvas owner-edit engine (refactor, no behaviour change on the canvas)
`CanvasWorkspace.tsx` (2,100+ lines) holds picking, text edit, style panel, move up/down, select parent, delete with
confirm, comments, "Ask agent" prefill and the owner ops runner. Move this into reusable pieces, e.g.
`components/canvas/ownerEdit/useOwnerEditing.ts` (state + actions + keyboard: Enter/F2 text edit, Alt+↑ parent,
Delete, Esc) and `PickedToolbar.tsx` (the picked-element bar + StylePanel + comment box), and use them in the canvas.
All existing canvas tests must pass unchanged (only import paths may change). The live check will compare the canvas
before/after.

## 2. Edit mode on the slide stage
- Header gets a View / Edit switch (`slides-mode-view`, `slides-mode-edit`; key `E` toggles). View = today's read-only
  stage. Edit = the stage frame is an owner-editable frame (same runtime bridge as `FrameNode`: hover outline, click to
  pick, double-click or Enter to edit text in place, commit on blur/Enter, Esc cancels) using the shared engine.
- Picked toolbar on the stage, positioned next to the element and kept inside the stage: Ask agent, Comment, Style,
  Move up/down, Select parent, Delete (confirm). Text/style/move/delete go through the owner ops route like the canvas
  (optimistic + roll back + notify), bump the version, and the rail thumbnail refreshes (existing still logic).
- Locked while an agent works on that slide (same rule and message as the canvas). Follow agent turns off when the owner
  enters Edit mode.
- Comment pins show on the stage in Edit mode for that slide.
- Still exactly one live frame for the stage (P2-13 budget unchanged).

## 3. Pick a group and send it to the agent (canvas and slides)
- Shift+click adds/removes an element to the selection (all in one frame; Shift+click in another frame starts a new
  selection there). Each selected element has the pick outline and a small index badge; the toolbar shows "3 selected".
  Esc clears. Text edit/Style/Move apply only with one element; Delete and Ask agent work for the group.
- "Ask agent" with a group prefills the composer with one message naming the frame (slide: deck + position, e.g.
  `deck boxfox-pitch slide 3/6, frame f3`) and every node id with a short text excerpt, ending with a blank line for the
  owner's request (same style as `editPartPrompt`; add `editGroupPrompt`). Keep it short: ≤ 12 nodes listed, then
  "+N more".
- Slide-level "Ask agent about this slide" button in the stage header (prefill like `editFramePrompt`, with deck and
  position), and "Add slide after" which prefills "Add a slide after slide 3 of deck boxfox-pitch: " for the owner to
  finish.
- Runtime: the frame runtime needs a way to show several selected outlines (`setSelection(ids)` message) and to report a
  shift-click as an add/remove; rebuild `frameRuntime.generated.ts` if the runtime changes.

## 4. Tests (vitest)
Engine: canvas behaviour unchanged (existing tests). Slides: View/Edit switch and `E`; edit mode mounts the owner bridge
and still one live frame; text commit sends `node.text` for the slide frame and rolls back on error; style/move/delete
send the right ops; locked slide disables editing; Follow agent turns off on Edit. Group: shift-click adds/removes,
badge count, Esc clears, group Delete sends one batch, `editGroupPrompt` text (deck/position, ids, cap +N more), only one
frame per selection. Runtime: `setSelection` outlines.
Commands: `pnpm.cmd -r typecheck`; `pnpm.cmd exec vitest run packages/ui/src/test packages/client/src apps/desktop/src`
(known load-flaky: conversation-motion, cards, shell, canvasFrameHeight — rerun alone). Report
`D:/boxfox-bench/slides-edit-report.txt` with a section per part and anything not done.
