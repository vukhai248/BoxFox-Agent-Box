# Brief: Visuals round 3: polish found by the independent review (Gemini 4 Neon)

Written 2026-11-29 by Claude (reviewer). Round 2 is committed: backend `b234ae53`, app `0b63b55`. **Do not commit.**
Hard rules are the same as `BRIEF-NEON-visuals-round2-2026-11-29.md` (read its "Hard rules" section; all of them
apply).

Two runs, one per repo:
- **Run A (app, Neon high):** part A, in `D:\create\BoxFox-App-canvas`.
- **Run B (backend, Neon high):** part B, in `D:\create\BoxFox-Agent-Box\backend`.

## Where things stand (live, Claude Code · Haiku 5.5)
- Agents now draw by themselves for the Agentic RAG theory question, the MCP deployment comparison and a revenue trend
  question.
- Diagrams use pill nodes, edge-label pills, dashed groups, flow dots and a segmented tab bar.
- Expand fits at 1040 px and scrolls. Ctrl+K works from inside a visual.

These items are still wrong. They come from Claude's live checks and from an independent Neon xhigh review
(`D:\boxfox-bench\visual-review2\neon-xhigh-review.md`; read sections D–E).

---

## Part A (app): `packages/ui/src`

### A1. Shared Dialog body cannot scroll (`components/common/Dialog.tsx`)
**Problem.** When `fullSize` is set, the body div gets `overflow-hidden`, and `bodyClassName` is appended with `cx()`,
which joins class names and does not merge them. A caller that passes `overflow-auto` (for example `VisualDataDialog`
in `VisualBlock.tsx`, `bodyClassName="overflow-auto p-4"`) ends up with both classes. In the built CSS
`.overflow-hidden` comes after `.overflow-auto`, so a long View data table is cut off.

**Fix.**
- Add a prop `bodyScroll?: boolean` (default `false`). When true, the full-size body uses
  `min-h-0 flex-1 overflow-y-auto` instead of `overflow-hidden`.
- Use `bodyScroll` in `VisualDataDialog`.
- Do not change the behaviour of other callers (`TableExpandDialog`, Expand visual and others keep their current
  look).

**Test.** A full-size dialog with `bodyScroll` renders a body with `overflow-y-auto` and without `overflow-hidden`;
without the prop it is unchanged.

### A2. Double frame around every visual (`lib/visual/doc.ts`)
**Problem.** The chat card already draws a border (`VisualBlock` surface: `rounded-xl border`). Inside it the document
adds `body{padding:14px 16px}`, and the guide wraps content in `.bf-card`, which has its own border and padding. This
costs about 60 px of width and shows a box inside a box (`mcpdraw-s0.png`, `chart-s0.png`).

**Fix** (inline and expanded documents only; the standalone HTML export keeps its look):
- `body` padding becomes `12px`.
- `.bf-card` gets `border:0; background:transparent; padding:0` in the chat document.

**Test.** The generated CSS for the chat document has `.bf-card` with `border: 0` (or `border:0`) and body padding
`12px`. The standalone export still has its card border.

### A3. Active tab text contrast (`lib/visual/doc.ts`)
**Problem.** `button.primary, button[data-active="true"]` uses a hard-coded `color:#ffffff` on `var(--bf-accent)`.
That is about 2.9:1 in light mode.

**Fix.** Use `color: var(--bf-on-accent)`.

**Test.** A CSS string assertion.

### A4. Height limits agree with the backend (`lib/visual/bridge.ts`)
**Problem.** The inline limit is `VISUAL_MAX_HEIGHT = 1400`, but the backend store allows up to 1600.

**Fix.** Make the inline limit 1600, so an agent-set height of 1500 is not cut.

**Test.** Update the existing clamp tests.

### A5. Still image taken before charts finish animating (`components/conversation/VisualBlock.tsx`)
**Problem.** The cached still (used when more than 4 visuals are live) is captured about 450 ms after `ready`.
Chart.js animates for 1000 ms, so the still can show half-grown bars.

**Fix.** Capture the still after 1 200 ms instead. If a `resize` or `state` message arrives in that window, start the
1 200 ms wait again, up to a maximum of 3 s.

**Test.** Fake timers: no capture at 500 ms, capture at 1 200 ms, and the wait restarts after a resize at 1 000 ms.

### A6. PNG export loses colours and controls (`lib/visual/bridge.ts` `_captureSvgElement`, `_captureDocument`)
**Problem.** An SVG is serialised to `data:image/svg+xml` without resolving `var(--bf-*)`, so token colours drop out
in the PNG. When the document has exactly one `<svg>` or `<canvas>`, only that element is captured, and the tabs,
sliders, KPI row and the source line are dropped.

**Fix.**
- **(a)** Before serialising an SVG, copy each computed `fill`, `stroke`, `color`, `font-family`, `font-size`,
  `font-weight` and `opacity` onto the cloned elements as inline attributes or styles (walk the clone together with
  the live nodes).
- **(b)** Use the single-element shortcut only when the visible text outside that element is under 40 characters.
  Otherwise use the whole-document path (`foreignObject`).
- **(c)** If the whole-document capture fails because the canvas is tainted, fall back to the single-element path
  and say so in the console.

**Test.**
- A document with an SVG `rect` filled `var(--bf-accent)` serialises with the resolved colour value, and no `var(`
  remains in the fill.
- A document with tabs plus one SVG takes the whole-document path.

### A7. Report
Write `D:\boxfox-bench\visuals-round3-app-report.txt` with the changed files, the tsc and vitest summary lines (run
`packages/ui/src/lib/visual`, `components/conversation/VisualBlock.test.tsx`, the Dialog tests and the `tableExpand`
tests), and anything you could not run.

---

## Part B (backend): `src/agentbox/visuals`

### B1. Visual ids look like versions (`store.py`)
**Problem.** New visuals get ids `v1`, `v2`… while versions are also shown as `v1`, `v2`. The agent then wrote "Sơ đồ
… đã hiển thị (v2)" about a new visual whose version was 1.

**Fix.** New ids are `vis-<seq>` (`vis-1`, `vis-2`…). Existing stored ids keep working: do not migrate, and keep
lookups by any id.

**Test.** A new visual's id starts with `vis-`. A visual saved with an old `v3` id can still be read and updated.

### B2. Diagram recipe additions (`guide.py`, `_DIAGRAM_RECIPE`; the recipe stays ≤ 2 600 chars, so shorten
elsewhere if needed)
Add these three rules, with their numbers:
- **Fit text in nodes.** Node width ≥ (longest line chars × 8.2 for 15 px titles, × 7.4 for 12 px mono subtitles) +
  40. Keep subtitles ≤ 24 characters and split longer ones into two lines. Live, "lập kế hoạch · chọn tool" overflowed
  a 210 px pill.
- **Edges never cross text.** Group labels sit in the top-left corner. An edge entering a group comes in ≥ 28 px to
  the right of the label's end, or from another side. Live, an edge cut through "VPC A · Public subnet".
- **No dead space.** viewBox height = content bottom + 20. The first row starts ≤ 24 units from the top. Live, a
  diagram had about 90 px of empty space above the first node.

Also make `EXAMPLE_ARCH_TABS` follow the first two rules if it does not already.

**Test.** The recipe contains "8.2", "28" and "+ 20". `EXAMPLE_ARCH_TABS` still lints clean and stays ≤ 9 KB.

### B3. Report
Write `D:\boxfox-bench\visuals-round3-backend-report.txt` with the changed files, the recipe size, and the tests you
added. pytest cannot run in the sandbox; say so.

---

## Addendum A8 (app, Neon high): frames never shrink to their content
Live, the EC2 comparison visual was 420 px tall (the agent's `height`) while its content (body box) was 348 px, so the
frame showed about 70 px of empty space at the bottom.

**Cause.** `bridge.ts` measures `max(document.documentElement.scrollHeight, document.body.scrollHeight, …)`. The
root's `scrollHeight` is never smaller than the current viewport, so the reported height can grow but never shrink.
Round 2's brief asked for this measurement, and it is wrong.

**Fix.** Report the content height from the body box:
`Math.ceil(document.body.getBoundingClientRect().height + marginTop + marginBottom)`, where the margins come from
`getComputedStyle(document.body)`. If any element is positioned outside the body box (an absolutely positioned
tooltip, for example), extend the height to the largest `getBoundingClientRect().bottom` among `body > *`.

**After the first `ready`,** the frame height follows this value in both directions: it shrinks as well as grows. In
inline mode the agent's `height` is only the placeholder height used before `ready`. The expanded dialog keeps
`max(content, visible body)`.

**Tests.**
- A document whose body is 348 px tall inside a 420 px iframe reports 348 (± 1).
- A later 600 px body reports 600.
- An absolutely positioned child that ends at 700 px reports 700.

Add the result to `D:\boxfox-bench\visuals-round3-app-report.txt` under a heading "A8".
