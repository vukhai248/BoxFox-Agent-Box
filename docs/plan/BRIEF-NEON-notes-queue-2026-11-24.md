# Brief: notes on design elements and chat quotes, sent as one batch (Gemini 4 Neon xhigh)

Written 2026-11-24 by Claude, who reviews and checks live. No commits. Rules: `SUBAGENT-RULES-canvas-2026-11-22.md`
(all apply). agy: never set BypassSandbox, do not run `agy mcp list`; if the sandbox blocks a command, say so in the
report and use `node ./node_modules/...` for tsc/vitest. App repo only (`D:\create\BoxFox-App-canvas`): `packages/ui`
(canvas, slides, ownerEdit, conversation/Composer/Messages, state, lib), protocol types if needed, frame runtime, tests.
Backend not needed. Do not touch `player.ts` pacing.

## What the owner asked (agreed wording)
1. "Add to chat" / Ask agent on a picked element must add **the element itself** to the composer as a small chip, not a
   whole prompt sentence. The prompt text is built only when the message is sent.
2. Pick an element (or a group), or highlight text inside a text element, and a small floating **Quote** button
   appears. Clicking it opens a note box: the quoted element/text at the top, an input below.
   - **Enter** saves the note: it becomes a chip in the composer queue ("element + note"), and a numbered **pin** stays
     on that element on the slide/canvas.
   - **Ctrl+Enter** saves the note and sends the whole queue now (with whatever text is in the composer).
   - Many notes on many elements (and many slides) can wait together; one Send gives the agent everything in one
     message so it fixes it all in one turn.
   - Pins and chips survive switching slides, switching tabs/tasks and reloading the app; they go away when sent.
     Clicking a chip opens that slide/frame and flashes the element; clicking a pin opens its note to edit or delete.
3. Picking several elements: **drag a box** (marquee) or **Ctrl+click** to add/remove (Shift+click stays as an alias).
   In Edit/Select mode a drag that starts inside a text-only element selects text (for a text quote); any other drag
   (on a non-text element or empty space) draws the box and picks the elements it touches (all inside one frame; the
   frame where the drag started). A group gets one shared note.
4. Chat: highlight text in an agent reply (markdown, code, LaTeX) → the same Quote button → same note box with the
   quoted text on top. Enter = queue it as a quote chip (the quoted range stays highlighted in the message until sent);
   Ctrl+Enter = send now. Quotes and element notes share one queue and go in the same message.
5. Same keys everywhere: in every note box Enter saves to the queue, Ctrl+Enter sends now, Esc closes without saving,
   Shift+Enter is a newline. The main composer keeps its current keys.

## Design
- One store `state/contextQueueStore.ts` keyed by workbench task key (like `webElementStore`), **persisted** (local
  storage via the app's existing storage helper; cap 30 items per task, text capped). Item kinds:
  - `element`: `{id, frameId, frameTitle, deck?, slideIndex?, slideCount?, nodeIds[], excerpt, tag, note}`
  - `text`: same plus `quote` (the highlighted text) and its node id
  - `chat`: `{id, messageId, quote, note}` (store enough to re-find and highlight the range: message id + text offset)
  Actions: add, update note, remove, take (on send), restore (on failed send), focus (open + flash).
- Composer: render the queue as chips above the input (reuse the web-element chip look; icon by kind; label = slide
  "3/6 · h2 "Vấn đề…"" or "Quote "…"" with the note shown after a dot, truncated; × removes; click focuses). Send is
  enabled with only chips. On send, `withContextQueue(text, items)` appends one compact block per item (frame/slide,
  node ids, excerpt, note; chat: quoted text + note) under a short intro the agent understands
  ("Notes on the design (fix all of them):", "Quoted from your reply:"). `splitContextQueue` turns a sent message back
  into the owner text + chips in `Messages.tsx` (like `splitWebElements`). Keep each block short; no HTML dumps.
- Replace the current Ask agent/"editPartPrompt"/"editGroupPrompt" prefill for picked elements with "Add to chat"
  (adds an `element` item with an empty note and focuses the composer). Slide-level Ask agent and "Add slide after" may
  keep their prefill text.
- Pins: in the canvas and the Slides stage, pending queue items draw numbered pins (different colour from saved
  comments) at the element rect; a group shows one pin on the first element and outlines on the others when hovered.
  The Slides rail shows a small count badge on thumbnails that have pending notes.
- Frame runtime: text range selection inside a text-only element in select mode (report the selected text + node id),
  marquee is done in the parent overlay using element rects from the runtime (`queryRects` of candidate ids or a new
  `queryAllRects`), Ctrl+click toggles like Shift+click. Rebuild `frameRuntime.generated.ts`.
- Chat selection: a selection listener on the message list for assistant messages only; Quote button near the end of
  the selection; highlight queued ranges with a `<mark>`-style overlay that does not break markdown/LaTeX rendering
  (CSS Highlight API if available, else ranges wrapped at render time — your call, keep it robust).

## Also fix (found in live checks)
- The picked toolbar covers the group number badges 1–2 when elements sit close together: place the toolbar so it never
  covers the selection badges (above the group's bounding box, or below if there is no room).
- Slide rail shows the number twice when the agent's title starts with a number ("1  01. BoxFox…"): strip a leading
  "01." / "1." / "1 -" from the displayed title.
- Ctrl+wheel zoom on the canvas drifts away from the pointer; zoom must keep the point under the pointer fixed.
- Responsive preview labels ("390", "768px") touch at very low zoom (5%): hide or shorten labels when they would overlap.

## Tests (vitest)
Queue store (add/update/remove/take/restore, persistence, caps); Add to chat adds a chip and no prompt text; note box
keys (Enter queues + pin, Ctrl+Enter sends everything, Esc, Shift+Enter newline); pins persist across slide switch and
reload and disappear after send; chip click focuses the element; marquee picks the touched elements of one frame;
Ctrl+click toggles; text-range quote from a text element; chat quote (Enter queues and keeps the highlight, Ctrl+Enter
sends) on markdown and LaTeX messages; `withContextQueue`/`splitContextQueue` round trip; failed send restores the queue;
the four fixes above. Existing canvas/slides/composer tests must keep passing.
Commands: `pnpm.cmd -r typecheck`; `pnpm.cmd exec vitest run packages/ui/src/test packages/client/src apps/desktop/src`
(known load-flaky: conversation-motion, cards, shell, canvasFrameHeight, browser widgets — rerun alone).
Report `D:/boxfox-bench/notes-queue-report.txt`, a section per item, and anything not done and why.
