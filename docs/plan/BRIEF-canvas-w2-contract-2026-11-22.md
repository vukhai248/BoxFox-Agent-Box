# Canvas wave 2 contract: versions, variants, comments (2026-11-22)

Written by Claude. The backend agent and the app agent implement exactly this, at the same time. If something
cannot work, stop and say why in the report; do not change it on one side only.
Existing APIs: `BRIEF-NEON-canvas-p0-contract-2026-11-22.md`. Rules: `SUBAGENT-RULES-canvas-2026-11-22.md`.
All routes sit under the same auth boundary as the other `/api/design-mock/...` routes.

## 1. Version history and restore (roadmap P1-8)

- `GET /api/design-mock/{sid}/frames/{fid}/versions` → `{"versions": [{"version": 7, "ts": 1795..., "by": "Owner" | "<agent label>",
  "summary": ["node.text n4", "node.attrs n15"], "bytes": 25123}, ...]}` newest first, at most 100. `summary` at most 5
  short items built from `ops.jsonl` entries for that version (frame events such as status are not versions).
- `GET /api/design-mock/{sid}/frames/{fid}/versions/{v}` → `{"version": v, "head": <composed head>, "body": <body html>}`
  from the stored version file. 404 `UNKNOWN_VERSION` if missing.
- `POST /api/design-mock/{sid}/frames/{fid}/restore` body `{"version": v, "baseVersion": <current>}` → the frame's
  content becomes that version's content as a **new** version (history is never rewritten). Same refusals as owner ops:
  409 `VERSION_CONFLICT` `{version}`, 409 `FRAME_LOCKED` `{owner}`. Logged in `ops.jsonl` as `{"kind": "ops", "by":
  "owner", "ops": [{"op": "frame.restore", "version": v}]}`. Status goes back to `mock` like any edit.
  Event: `{"kind": "frame", "action": "replace", "frame": {"id", "version", "head", "body"}, "agent": owner}`. The app
  applies it at once, no animation.
- `POST /api/design-mock/{sid}/frames/{fid}/duplicate` body `{"title"?: str}` → new frame with the same head (own head;
  shared style still composes), body and width, title default `"<title> · B"` (then C, D… if taken), placed right of
  the last frame. Response `{"frame": <public frame>}`. Event: the existing `frame` `create` event, with `body` filled.
  The app must render a created frame's body without playing an insert animation when the agent is `owner`.
- Agents: `mock_guide` `edit` topic gets one line: for variants, create new frames (or ask the owner to duplicate) and
  never overwrite the chosen one. No new agent tool for versions.

## 2. Comments pinned to elements (roadmap P1-9)

Stored in the task meta: `comments: [{"id": "c1", "frame": "f1", "node": "n4" | null, "text": str (≤ 500),
"status": "open" | "done", "ts": float, "by": "Owner" | "<agent label>"}]`, ids `c1, c2…` per task.
- `GET /api/design-mock/{sid}/comments` → `{"comments": [...]}` (all, oldest first).
- `POST /api/design-mock/{sid}/comments` body `{"frame", "node"?, "text"}` → `{"comment": {...}}`. 404 for an unknown frame,
  400 `UNKNOWN_NODE` (with nearest ids, like `mock_read`) for a node that does not exist.
- `POST /api/design-mock/{sid}/comments/{cid}` body `{"status"?, "text"?}` → `{"comment"}`.
- `DELETE /api/design-mock/{sid}/comments/{cid}` → `{"ok": true}`.
- Events: `{"kind": "comment", "action": "add" | "update" | "remove", "comment": {...}}`.
- If a node is removed later, its comments keep the node id; the app shows them on the frame without a pin.
- Agent side:
  - `mock_frames` adds `openComments` (count) per frame.
  - `mock_outline` puts ` 💬c3 "<text, ≤ 60 chars>"` at the end of the line of a node with open comments, and a
    `Comments without element:` list at the end for frame-level/orphan ones.
  - New tool `mock_comments` (canvas-gated like the others): args `frame?`, `resolve?: [ids]` (max 20), `reply?:
    {id, text}`. Without args it lists open comments (compact). `resolve` marks them done (by the agent label).
  - `PROMPT_HINT` must not grow by more than 120 characters for this; put the details in `mock_guide` (`edit` topic).
- App side:
  - Element bar gets "Comment" (`canvas-el-comment`): a small input under the bar; Enter adds the comment.
  - Pins: numbered badges on the frame at each open comment's node (position from the frame runtime; add a runtime
    message `get_rects` `{ids: [...]}` → `{type: "rects", rects: {id: rect}}` if none exists). Click a pin → shows text,
    Done, Delete.
  - A "Comments (N)" toolbar toggle opens a list of the task's comments (open first, then done), each with frame title,
    text, Done/Reopen, Delete; and a button "Send open comments to agent" that prefills the composer with:
    `Address the open canvas comments: c1 (frame f1 "<title>", node n4): <text>; c2 …. Edit the elements in place, then
    resolve each with mock_comments.` and focuses it (no auto send).
  - Comment events update the list and pins live (also when the agent resolves them).
- Versions UI (app): a "History" button on the frame title strip (`canvas-frame-history`) opens a panel: list from
  `/versions` (version, time, who, summary). Click shows a preview of that version (render it in a non-interactive
  preview frame or image) with "Restore this version". Also "Duplicate" (`canvas-frame-duplicate`) on the title strip or
  in the frame's menu.
