# Brief P8-b: the agent places each visual with a marker (Gemini 4 Neon high)

Written 2026-12-01 by Claude (reviewer). Plan: `docs/plan/PLAN-visuals-motion-quality-2026-11-29.md`, section 5, row
P8-b. **Do not commit.**

## Why
Claude Code calls `show_visual` first and writes all of its prose afterwards, in one text block. The app shows parts in
event order, so the visual lands at the top of the answer even though the agent meant it for the middle. Live evidence
(Haiku, 2026-11-30/12-01): Fourier, consistent hashing and KV cache answers open with the visual. In the KV cache answer
Haiku wrote `{{visual:vis-1}}` in the middle of its text by itself, to say where the visual belongs; the app printed that
marker as raw text.

The owner wants: explain A, visual A, explain B, visual B, in the right place, decided by the agent, with no extra token
cost when nothing is drawn.

Design:
- The backend tells the agent, **in the `show_visual` result only** (not in the prompt hint), to put `[[visual:<id>]]`
  in its reply where the visual belongs.
- The app renders the visual **at the marker** and hides it at its original position. No marker: nothing changes.

## Hard rules
- Backend part works only in `D:\create\BoxFox-Agent-Box\backend\src\agentbox\visuals\tools.py` and
  `D:\create\BoxFox-Agent-Box\backend\tests\unit\test_visuals.py`. Do **not** change `PROMPT_HINT` or
  `_SHOW_VISUAL_DESCRIPTION` (both are at their length limits and were just tuned).
- App part works only in `D:\create\BoxFox-App-canvas\packages\ui\src\components\conversation\`:
  `Messages.tsx`, a **new** `visualMarkers.ts`, a **new** `visualMarkers.test.ts`, and a **new**
  `Messages.visualMarkers.test.tsx`. Do not edit `VisualBlock.tsx`, `Markdown.tsx`, `packages/client/**` or
  `packages/protocol/**`.
- Never edit `backend/src/agentbox/agent_core/**`, the old `frontend/**`, `backend/requirements*.txt`, or `apps/desktop/**`.
- Never read `research_code/`, `.env` or credential files.
- Never set BypassSandbox; never use `--dangerously-skip-permissions`; do not run `agy mcp list`.
- Read files with `view_file` / `grep_search`. Do not run pytest or vitest (Claude runs them). Keep line endings.
  Do not commit.

## Part 1: backend, `show_visual` result (`tools.py`)
In `call()`, the success `result` dict for `show_visual` gets one more key, `"place"`:

```python
result["place"] = f"Put [[visual:{saved['id']}]] on its own line in your reply where this visual belongs; it renders there."
```

Use the real id (e.g. `vis-2`). Keep every existing key. Lint-error results do not get `"place"`.

Tests in `test_visuals.py` (next to the existing `show_visual` call tests; reuse their store/fixture pattern):
- a successful `show_visual` result has `"place"` containing `[[visual:<that id>]]`;
- an update (`id` passed, v2) has `"place"` with the same id;
- a lint-blocked result has no `"place"`.

## Part 2: app, render at the marker
### 2a. Pure helper `visualMarkers.ts`
```ts
export type MarkerSegment = { kind: "text"; text: string } | { kind: "marker"; id: string };
export function splitVisualMarkers(text: string): MarkerSegment[];
export function stripVisualMarkers(text: string): string;
export function markerIds(text: string): Set<string>;
```
- Marker forms (case-insensitive `visual`, optional spaces): `[[visual:vis-3]]` and `{{visual:vis-3}}`
  (Haiku invented the second; accept it). Id pattern: `vis-\d+`.
- Ignore markers inside fenced code blocks (between lines starting with ```` ``` ```` or `~~~`) and inside inline code
  (single backticks on the same line). Those stay as plain text.
- `splitVisualMarkers` returns text and marker segments in order. Drop the whitespace/newlines that only surrounded a
  marker, so no empty paragraphs remain; never return an empty text segment.
- A half-typed marker at the very end of the text while streaming (e.g. ends with `[[visu` or `[[visual:vis-1`) is
  dropped from the trailing text segment so it never flashes as raw text.
- `stripVisualMarkers` removes markers (same rules) and collapses the blank lines left behind.

### 2b. `Messages.tsx` (`AssistantReply`)
- Build `placed = Set` of visual ids referenced by markers in this message's text parts, but only ids that exist as a
  `kind: "visual"` part **in this same message** (`part.visual.id`).
- Visual parts whose id is in `placed` are **not** rendered at their own position.
- Each text part is split with `splitVisualMarkers`:
  - text segments render as the existing `TextPart` (keys `t${index}-${n}`); only the last segment of the last item gets
    `caret`;
  - a marker whose id is in `placed` renders that visual's `VisualBlock` (use the **latest** visual part with that id in
    this message: highest `visual.version`, else last in order) with the same props as today; key `vm-${id}-${index}-${n}`;
  - a marker with an unknown id renders nothing (no raw text).
  - If the same id appears in several markers, render the visual only at the **first** marker.
- `finalText` (used for copy/share) must use `stripVisualMarkers`.
- Do not change anything else (pending cards, tool runs, ordering of other parts).

### 2c. Tests
`visualMarkers.test.ts` (vitest):
- splits `"A\n\n[[visual:vis-1]]\n\nB"` into text A, marker vis-1, text B;
- accepts `{{visual:vis-2}}` and `[[ Visual : vis-3 ]]`;
- leaves markers inside ``` fences and inside `inline code` as text;
- drops a trailing half marker (`"abc [[visual:vi"` → text `"abc"`);
- `stripVisualMarkers` and `markerIds` basics.

`Messages.visualMarkers.test.tsx` (render `AssistantReply`; follow how `MessageList.test.tsx` builds messages and mocks
`VisualBlock` / stores, mock `VisualBlock` to a simple element with `data-testid="visual-block"` and the id):
- parts `[visual vis-1, text "A\n\n[[visual:vis-1]]\n\nB"]` → DOM order is text A, visual vis-1, text B, and the visual
  appears exactly once;
- no marker → visual stays at its original position (current behaviour);
- unknown marker id → no visual rendered for it and no `[[visual` text visible;
- two visuals with markers after paragraphs A and B → order A, vis-1, B, vis-2.

## Done when
- The new tests are written and the existing ones are untouched except for additions.
- `git diff` shows changes only in the files listed above.
