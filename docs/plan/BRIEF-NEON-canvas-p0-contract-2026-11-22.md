# Canvas P0: shared contract (backend ↔ app)

Written 2026-11-22 by Claude. Both P0 briefs (`BRIEF-NEON-canvas-p0-backend-2026-11-22.md`,
`BRIEF-NEON-canvas-p0-app-2026-11-22.md`) implement exactly this. Neither side may change it alone; if
something here cannot work, stop and write why in your report.
Background: `REVIEW-design-canvas-2026-11-22.md` (same folder), sections C, D, G and 5 (P0).

## 1. Owner edits (no agent, no tokens)

`POST /api/design-mock/{sid}/frames/{fid}/ops`
Body: `{"ops": [ ... ], "baseVersion": <int>}`
- Allowed ops: `node.text`, `node.attrs`, `node.move` (same frame only), `node.remove`. Any other op →
  400 `INVALID_OP`. At most 20 ops.
- `baseVersion` must equal the frame's current version, else 409 `VERSION_CONFLICT` with
  `{"version": <current>}` in the body.
- If an agent holds an active lock on that frame → 409 `FRAME_LOCKED` with `{"owner": "<agent label>"}`.
  The owner does not take a lock.
- Applied through the same path as `mock_edit` (sanitising, version files, `ops.jsonl`, events). The event's
  agent is `{"id": "owner", "label": "Owner", "cli": "owner"}`.
- An approved or implemented frame goes back to `mock` exactly as with an agent edit (builtFiles kept).
- Response: the same object `mock_edit` returns (`ok`, `frame`, `version`, `createdIds`, ...).
- `node.attrs` with `style` replaces the inline style attribute: the app sends the whole merged style string.

## 2. How a design is carried into code: scope × mode

- `scope`: `screen` (default) | `part` | `layout` | `style` | `component`.
- `mode`: `guide` (default: fit the project's own components and tokens) | `exact` (copy as it is).
- `part` and `component` need a `node`.
- `POST /api/design-mock/{sid}/frames/{fid}/status` body gains optional `scope` and `node` next to `status`
  and `mode`. Stored on the frame as `buildScope`, `buildNode` (and `buildMode` as today).
- `mock_handoff` takes optional `scope` (and `node`); the summary returns `scope`, `mode`, and the
  `instructions` for that pair. Defaults come from the frame's stored values.
- Frame snapshots and `frame` events carry `buildScope` and `buildNode` when set.

Meaning (the instruction texts live in the backend):
| scope | what the agent takes from the mock | what `mock_check` judges |
|---|---|---|
| screen | the whole screen | as today (guide: text; exact: text, colours, classes) |
| part | one element subtree into the existing screen | the same, limited to that subtree |
| layout | regions, their order, grid/flex structure and proportions only. Content, components and styles come from the project. | section count and order only (no text, no colours) |
| style | colours, type, radii, shadows, spacing → into the project's theme/tokens. No markup. | colours (and font families) found in the named files |
| component | one subtree → a reusable component in the project's component folder, with props for its text/data | the subtree's text found, and the component file exists |

Composer texts (the app builds them; the backend does not parse them, but the canvas gate must see them as
`explicit`, see §3). `<intent>` is one of the phrases below:
`Build screen "<title>" (frame <id>) in this project's code. <intent>. Start with mock_handoff (scope: <scope>, mode: <mode>).`
For part/component add `(node <nodeId>)` after the frame id.
Intent phrases:
- screen+guide: `Fit it to this project's components and tokens`
- screen+exact: `Copy the design exactly`
- layout: `Use only its layout; keep this project's content, components and styles`
- style: `Use only its visual style; apply it to this project's theme`
- component: `Turn the selected part into a reusable component in this project`
- part+guide / part+exact: as screen, for the selected part.

## 3. When the canvas is offered to the agent

Per-task setting `canvas`: `ask` (default) | `auto` | `off`.
- `GET /api/design-mock/{sid}/settings` → `{"canvas": "ask"}`.
- `POST /api/design-mock/{sid}/settings` body `{"canvas": "auto"}` → same shape back. Stored in the session
  config as `canvasMode` (pattern: `pull_requests/service.py` `set_mode` → `runtime.store.update_config`).
- `GET /api/design-mock/{sid}/frames` also returns `"settings": {"canvas": ...}`.

Per turn the backend picks a level: `full` | `offer` | `off`.
- `full`: canvas MCP tools listed, full hint (plus "call mock_guide first" once that tool exists; not in P0).
- `offer`: tools listed, one-sentence hint: a mock may help; ask the owner one short question before using it,
  unless the owner already said to go ahead.
- `off`: no `mock_*` tools in the MCP tool list and no canvas hint.
Rules (setting → level):
| prompt class | ask | auto | off |
|---|---|---|---|
| explicit | full | full | full only for `/design` and canvas-button texts (they name a frame); else off |
| probable | offer | full | off |
| none | off | off | off |
| none, but the previous turn of this task was full/offer | offer | offer | off |
| none, task has frames and the prompt names a frame id (`f1`…) or says canvas/mock | full | full | full |
Prompt classes are defined by the labelled set `backend/tests/unit/fixtures/canvas_gate_prompts.json`
(written by Claude; do not edit the labels).

## 4. Shared style for the whole task

- New op `style.set` in `mock_edit`: `{"op": "style.set", "head": "<style>…</style>"}`. Replaces the task's
  shared head (sanitised like a frame head). Empty string clears it.
- Every frame renders `sharedHead` then its own `head`. Snapshots and events send the **composed** head in the
  existing `head` field, so a loaded snapshot needs no change in the app. When the shared head changes, every
  frame gets a new version and a `design_mock` event `{"kind": "frame", "action": "head", "frame": {"id",
  "version", "head": <composed>}, "agent": …}`. The app applies it at once (no animation): new head, new
  version, the frame document is re-rendered with the stored body.
- `frame.create` without `head` is valid and renders the shared style.
- `mock_frames` result includes `sharedStyleBytes`.
