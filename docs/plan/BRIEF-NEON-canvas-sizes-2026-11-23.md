# Brief: canvas frame sizes, artboards and responsive preview (Gemini 4 Neon xhigh)

Written 2026-11-23 by Claude, who reviews and checks live. No commits.
Rules: `SUBAGENT-RULES-canvas-2026-11-22.md` (all apply). agy: never set BypassSandbox, do not run `agy mcp list`.
If the sandbox blocks `python`, `pnpm.cmd` or writes, say so in the report; Claude runs the checks.
Both repos: backend `D:\create\BoxFox-Agent-Box` (design_mock/**, api/routes_design_mock.py, tests) and app
`D:\create\BoxFox-App-canvas` (protocol, client, ui canvas files, frame runtime, tests). Do not touch `player.ts` pacing.

## Why
Today a frame is one of three widths (390 / 768 / 1280) and grows in height with its content. Web pages at 1440,
email (600), social posts, banners and other fixed-size artboards cannot be made, and a responsive page has to be drawn
three times. Slides come later; this work must not block them (a slide will be a fixed artboard, e.g. 1280×720).

## Part 1: sizes (backend + app)
- `frame.create` and a new op `frame.resize` (`{op, frame, width, height?}`) accept any integer `width` 320–2560 and an
  optional integer `height` 200–4000. No `height` = a **screen** (as today: grows with content, minimum = device height
  for its width). With `height` = an **artboard**: fixed size, content outside is clipped, never grows.
  Optional `preset` string (label only, ≤ 24 chars) stored for display.
- Remove the fixed width list on both sides (`VALID_WIDTHS` in `ops.py`; `FRAME_WIDTHS` in the app stays only as
  presets). Tool schema: plain integers with min/max, no enums. Update `_EDIT_DESCRIPTION` in a few words (measure;
  the tool list may grow ≤ 150 chars).
- `frame.resize`: allowed for agents and in the owner ops route (contract of `BRIEF-NEON-canvas-p0-contract`: add it
  to the allowed owner ops). It bumps the version, keeps body and ids, emits a `frame` event the app applies at once
  (add action `"resize"` with `{id, version, width, height?}`), and resets status to mock like any edit.
- Device height for a screen: width < 600 → 844, < 1000 → 1024, else 800 (replace `deviceHeight` thresholds on the app
  side to match; keep 390/768/1280 results identical). For an artboard the runtime uses `height` for `vh` resolution
  (`frameViewport.ts`, meta `bf-device-height`) and does not report growth.
- Snapshot/events/handoff summary carry `width`, `height` (artboards only) and `preset`. PNG/HTML export use the size.
- Presets (app toolbar select for new screens and a "Size" item in the frame menu that sends `frame.resize`):
  Phone 390, Tablet 768, Laptop 1280, Desktop 1440, Wide 1920, Email 600, Social 1080×1080, Story 1080×1920,
  Banner 1200×628, Slide 1280×720, A4 794×1123, Custom… (width, optional height).
- Lint: overflow rule uses the frame width; for artboards add "content taller than the artboard" (static estimate only
  when declared heights make it certain; otherwise skip).

## Part 2: responsive preview (app, no agent, no tokens)
- On a screen frame's title strip, a "Responsive" toggle (`canvas-frame-responsive`) shows read-only previews of the same
  document at the other common widths (390, 768, 1440 — skip the frame's own width) side by side to its right, each
  labelled with its width. Same HTML, so the page's own media queries apply. Previews are not stored frames, not
  editable, follow the frame's version live, and count against the live-frame cap (P2-13: they become stills first).
- Close with the same toggle. State per frame in memory only.

## Part 3: agent guidance (backend, short)
- `mock_guide` (`build`/`workflow` topic, keep the whole guide ≤ 2,000 chars): pick the size from the request: app →
  390 (tablet 768); website → one 1440 screen with responsive CSS (media queries at 768 and 390) instead of three frames;
  email 600; social/banner/print → artboard with height. The owner checks other widths with Responsive.
- `mock_context` hint: if the project is a website (no mobile framework), suggest 1440.

## Tests
Backend: create/resize limits, artboard vs screen, events, owner resize, handoff fields, lint overflow at custom width,
schema has no enums for width/height. App: presets → create/resize calls, deviceHeight thresholds (390/768/1280 unchanged),
artboard height fixed and clipped, `resize` event applied without animation, responsive previews render at the right
widths, are read-only, update with the version, and respect the live cap.
Commands: `python -m pytest backend/tests/unit/test_design_mock*.py backend/tests/unit/test_canvas_gate.py
--basetemp D:/boxfox-pytest-tmp/sizes -p no:cacheprovider -q`; `pnpm.cmd -r typecheck`; `pnpm.cmd exec vitest run
packages/ui/src/test packages/client/src`; rebuild the frame runtime if changed.
Report `D:/boxfox-bench/canvas-sizes-report.txt`, a section per part as you finish it.
