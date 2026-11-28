# Brief: Slides, a workspace tab of its own (Gemini 4 Neon; backend high, app xhigh)

Written 2026-11-23 by Claude, who reviews and checks live. No commits. Rules: `SUBAGENT-RULES-canvas-2026-11-22.md`
(all apply). agy: never set BypassSandbox, do not run `agy mcp list`. If the sandbox blocks `python`, `pnpm.cmd` or
writes, say so in the report; Claude runs the checks.

Two runs share this brief. **Backend run** (`D:\create\BoxFox-Agent-Box`): Part A only — `design_mock/**`,
`api/routes_design_mock.py`, backend tests and fixtures. **App run** (`D:\create\BoxFox-App-canvas`): Part B only —
protocol, client, `packages/ui` (canvas, workbench, a new slides folder), desktop only if export needs it, tests.
Each run codes against the contract below and must not edit the other repo. Do not touch `player.ts` pacing.

## Why
The owner wants slide decks. Today a slide is only a 1280×720 artboard on the canvas: no order, no notes, no way to
present or export. Slides get their own tab in the side pane. The agent still builds a slide with the same mock ops
(and the canvas keeps the cursor animation, which is the baseline); the Slides tab is where a deck is viewed, ordered,
presented and exported.

## Contract (both runs)
- A **slide** is a frame with `deck` (string `[A-Za-z0-9_-]{1,32}`). `frame.create` accepts `deck`, optional `notes`
  (string ≤ 2,000 chars) and optional `index` (0-based insert position in the deck; default end). A slide is always an
  artboard: if `width`/`height` are missing it gets 1280×720 and preset "Slide"; `height` is required otherwise.
  At most 60 slides per deck, 8 decks per task.
- Frame fields in snapshot / `list_frames` / `frame` events: `deck`, `order` (int, 0..n-1, dense, per deck), `notes`.
  Non-slide frames carry none of them. History restore and duplicate keep `deck`/`notes` (a duplicate goes right after
  its source in the deck).
- New op `frame.notes {op, frame, notes}`: sets notes, bumps version, does **not** reset status, emits
  `{kind:"frame", action:"notes", frame:{id, version, notes}}`.
- New op `deck.order {op, deck, frames:[ids]}`: must be exactly the deck's slide ids in a new order, else
  `INVALID_OP` with the current order in the message. Emits `{kind:"deck", action:"order", deck, frames}`. Removing a
  slide re-densifies `order` and emits the same deck event.
- `frame.resize` on a slide keeps it an artboard (height required).
- Owner ops route: add `frame.notes` and `deck.order` to `OWNER_ALLOWED_OPS`.
- Handoff summary for a slide includes deck, position "3/8" and notes.

## Part A: backend
1. Ops, store, events, history, handoff per the contract. Tool schema: `deck` string, `notes` string, `index`
   integer min 0; op list gains `frame.notes`, `deck.order`. `_EDIT_DESCRIPTION` grows ≤ 120 chars.
2. Gate (`gate.py`): slide requests are explicit canvas requests: slide(s), slide deck, pitch deck, presentation,
   powerpoint/pptx/keynote, Vietnamese "slide", "bài thuyết trình", "thuyết trình", "trình chiếu", "trang chiếu"
   (with and without tone marks). Not: "slider", "slide-in/slide out animation" in a code or bug context, "present the
   results" without a deck/slide word, "deck" alone (card deck, sun deck). Add ≥ 10 prompts (≥ 4 negatives) to
   `tests/unit/fixtures/canvas_gate_prompts.json`; the existing fixture and holdout must still pass 100%.
3. Guide: new topic `slides` (≤ 700 chars), **not** part of the "all" text (keep that ≤ 2,000); the tool description
   names the topic. Content, in short lines: one deck id per deck; 16:9 1280×720 unless asked (1920×1080 for "full HD",
   1080×1350 for a carousel); set the deck theme once with `style.set`; one idea per slide, title ≤ 8 words, body text
   ≥ 24 px, ≤ 40 words per slide, no scrolling; speaker notes in `notes`, not on the slide; 5–12 slides unless asked;
   build slide by slide and reorder with `deck.order`; check `mock_lint`.
4. Lint, slides only, static: `slide-small-text` (declared font-size < 20 px on text), `slide-too-much-text`
   (> 80 visible words), plus the existing artboard "content taller than the artboard" rule.
5. Tests: create with/without size, defaults, caps, index insert, order density after remove, notes op (no status
   reset), deck.order validation, owner route accepts both ops, events, handoff fields, restore/duplicate keep deck,
   guide sizes (slides ≤ 700, all ≤ 2,000), lint rules, gate fixtures.
   Command: `python -m pytest backend/tests/unit/test_design_mock*.py backend/tests/unit/test_canvas_gate.py
   --basetemp D:/boxfox-pytest-tmp/slides -p no:cacheprovider -q`.
   Report: `D:/boxfox-bench/slides-backend-report.txt`.

## Part B: app
1. Protocol/client/canvas store: frame fields `deck`, `order`, `notes`; apply `frame` action `notes` and `deck` event
   `order` at once (no animation). Owner actions `setNotes(taskKey, frameId, notes)` and
   `reorderDeck(taskKey, deck, ids)` go through the owner ops route (optimistic, roll back on error, notify).
2. Workbench: new view `slides`, label "Slides", description "Presentation decks the agent builds", section
   `computer`, right after `canvas`. Empty state "No slides yet — Appears when the agent builds a presentation."
   Auto-open like `showCanvas`: when a task's first slide appears, open the pane on Slides unless the owner closed the
   pane or closed the Slides tab for this task (own `slidesClosed` flag, persisted like `canvasClosed`); also add the
   Design canvas tab behind it (not active) so the owner can switch to watch the cursor. Restores on task switch (B-1).
3. Slides tab (`packages/ui/src/components/slides/`):
   - Header: deck picker when the task has more than one deck; "Present" (F5); "Export" menu: PDF, PPTX, HTML.
   - Left rail: numbered thumbnails in deck order. Thumbnails are **stills** (reuse `framePng`, cached by frame id +
     version, regenerated 400 ms after the last version change, one at a time) — never live iframes. Drag to reorder
     (→ `reorderDeck`), keyboard Alt+↑/↓ moves the selected slide. Item menu: Open on canvas (switches to the canvas
     tab and focuses the frame), Duplicate, Delete (confirm).
   - Stage: the selected slide as one live frame, scaled to fit with letterbox, read-only. "Follow agent" (on by
     default): the stage shows the slide the agent is editing; picking a slide turns follow off; the toggle turns it on.
   - Notes: textarea under the stage, saved 600 ms after typing stops (→ `setNotes`), shows agent updates when not
     focused.
   - Counts against the live-frame cap (P2-13): the stage is 1 live frame; when the Slides tab is hidden it renders none.
4. Present mode: an overlay that requests fullscreen on itself (falls back to a fixed full-window overlay), black
   background, slide scaled to fit. Keys: →/Space/PageDown/Enter next; ←/PageUp/Backspace previous; Home/End; a number
   then Enter jumps; Esc leaves. Click right/left half = next/previous. The pointer hides after 2 s still. `P` toggles
   presenter view: current slide large, next slide (still), notes, elapsed timer, "3 / 8". At most 2 live frames
   (current; next is a still).
5. Export (lazy-loaded, so the main bundle does not grow; pin exact versions; add each library to
   `THIRD_PARTY_NOTICES.md` with license):
   - PDF with `jspdf`: one page per slide at the slide's size, image from `framePng(frame, 2)`.
   - PPTX with `pptxgenjs`: custom layout with the slide's aspect, one full-bleed image per slide, speaker notes from
     `notes`. Menu label says "PPTX (images)" — editable text is a later step.
   - HTML: one self-contained file, all slides in order, same keys as Present mode.
   File name from the deck id. Progress "Exporting 3/8…" with Cancel. Uses the existing `download` helper; check it
   works in the desktop build (`pnpm.cmd -r build` or the desktop build script used before).
6. Tests (vitest): view registered and ordered after canvas; auto-open rules (first slide opens Slides + canvas behind;
   closed tab stays closed); deck ordering from `order`; `deck`/`notes` events applied; reorder and notes send owner ops
   and roll back on error; thumbnails are stills keyed by version; follow-agent behaviour; present-mode keys, jump,
   Esc, presenter view; export builds call the libraries with one page/slide per slide and notes (mock the libraries).
   Commands: `pnpm.cmd -r typecheck`; `pnpm.cmd exec vitest run packages/ui/src/test packages/client/src`
   (known load-flaky: conversation-motion, cards, shell — rerun alone). Report `D:/boxfox-bench/slides-app-report.txt`.

## Done
Every item above, tests green, report written with a section per part and anything not done and why.
