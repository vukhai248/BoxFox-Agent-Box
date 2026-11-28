# Brief: Visuals round 2: expand, draw on its own, diagrams like the owner's video (Gemini 4 Neon)

Written 2026-11-29 by Claude (reviewer, checks live). Anchors already committed: backend `e69b3f50`
(branch `design/ui`), app `9d146b4` (branch `feat/design-canvas`). **Do not commit.**

There are two runs, one per repo. Each run does only its own part:
- **Run A (app)**, Gemini 4 Neon **high**: part A only, in `D:\create\BoxFox-App-canvas`.
- **Run B (backend)**, Gemini 4 Neon **xhigh**: part B only, in `D:\create\BoxFox-Agent-Box\backend`.

## Hard rules (both runs)
- No commits, pushes, stashes, resets, branch switches, or installs. No new npm or pip packages.
- Never edit `backend/src/agentbox/agent_core/**` or `D:\create\BoxFox-Agent-Box\frontend\**`. Never read
  `research_code/`, `.env` or credential files.
- Never set BypassSandbox. Never use `--dangerously-skip-permissions`. Do not run `agy mcp list`.
- Keep each file's line endings (LF in these files). Keep the code style around you. English for code, comments and UI.
- If the sandbox blocks a command, write that in the report and continue. Do not try to work around the sandbox.
  - App: `pnpm.cmd` is blocked. Use `node ./node_modules/typescript/bin/tsc --noEmit -p <pkg>/tsconfig.json` and
    `node ./node_modules/vitest/vitest.mjs run --configLoader native <paths>` from the repo root.
  - Backend: pytest cannot run inside the sandbox. Claude runs it afterwards. Still write the tests.
- Do not copy the look of any other product's code. The owner's reference video is described below in words only.
  Build it from BoxFox tokens.

## What Claude saw live (Claude Code · Haiku 5.5 as the agent; screenshots in `D:\boxfox-bench\visual-review2\`)
1. **Expand is broken** (`exp1.png`, `expRag.png`). The dialog sets the iframe to `height: 100%` of the dialog and the
   iframe document is 1426 px wide. An SVG with `width:100%` then scales up about 2× (axis numbers 28 px tall), the
   bottom of the visual is cut off, and nothing scrolls, because html/body are `overflow: hidden` since round 1.
   On the Agentic RAG flow, the step panel under the diagram cannot be reached at all.
2. **The agent never draws on its own.** "Agentic RAG hoạt động như thế nào? Khác gì RAG thường?" and "Triển khai MCP
   server … local (stdio), 1 EC2 dùng chung Docker, 2 EC2 riêng trong VPC khác nhau thế nào về mạng và bảo mật?"
   got text only (the RAG answer drew a text-art diagram in a code block). A visual appeared only when the prompt said
   "Vẽ …".
3. **Diagrams are correct but small and static** (`mcpdraw-s0.png`, `tab3.png`, `ragdraw-s0.png`). The agent drew
   `viewBox="0 0 900 480"` with 9–12 px text into a 657 px wide frame, so node text renders at about 7–9 px. Edge
   labels sit on top of the lines, there is no motion, and nodes are boxes with empty space. The MCP visual also packed
   long tables and explanations into the frame, making it 1100–1370 px tall. That turn used 38k output tokens.
4. **Charts are square** (`chart-s0.png`): a Chart.js bar chart rendered 657×657 px (default aspect ratio, no sized
   wrapper). Hover tooltips and the month/quarter toggle work.
5. **Keyboard shortcuts die inside a visual.** After clicking inside a visual, Ctrl+N and Ctrl+K do nothing, and Esc
   does not close Expand, because the iframe swallows the keys.
6. **The reply repeats the visual** (the RAG answer listed all 8 steps again in prose) and points to it with
   "khung bên dưới" when the visual is above.

What already works and must keep working: `show_visual` renders in transcript order; sliders, tabs and step buttons;
`bf.ask` puts a note in the queue (never sends); the sandbox blocks fetch, parent and localStorage; there is no
scrollbar track inline.

### The owner's reference (describe-only; frames in `owner-target-1.jpg`, `owner-target-2.jpg`)
A dark card with a segmented control on top (3 equal options: "Local (stdio) / 1 EC2 (Docker) / 2 EC2 (AWS VPC)"; the
active option has a thin light outline). Under it is one diagram per option:
- Nodes are large rounded pills (about 200×84 px) with a 15 px title and a 12 px monospace subtitle. The one node that
  matters most is filled with a deep accent colour.
- Group boundaries ("AWS EC2 Instance", "Docker Internal Network", "Private Subnet · SG-MCP") are dashed rounded
  rectangles with a small italic monospace label at the top-left.
- Edges are thin dotted lines with a small arrowhead. Each edge carries a label in a small monospace pill sitting in a
  gap of the line ("HTTPS :443", "TCP :5432", "HTTP :8000 + Token").
- A small bright dot travels along each edge from source to target, one edge after another, so the data path reads
  in order.
- Text is readable at a glance: nothing smaller than about 11 px on screen. There is no text block inside the diagram
  card.

---

## Part A (app, Run A, Neon high): `D:\create\BoxFox-App-canvas`

Files: `packages/ui/src/components/conversation/VisualBlock.tsx`, `packages/ui/src/lib/visual/bridge.ts`,
`packages/ui/src/lib/visual/doc.ts`, tests next to them (`VisualBlock.test.tsx`, `lib/visual/visual.test.ts`). Do not
touch other areas.

### A1. Expand that fits and scrolls
Today (`VisualBlock.tsx` around line 446): `frameStyle = expanded ? { height: "100%", minHeight: … } : { height }`.
Change it so that:
- In the expanded dialog, the iframe's **layout width** is `min(dialogBodyWidth − 32, 1040)` px, centered
  (`mx-auto`). Measure the body with a `ResizeObserver`.
- The iframe's **height** is the content height that the frame reports through `resize` messages, with no 1 400 px
  clamp in expanded mode (allow up to 6 000). It is never less than the visible body height.
- The **dialog body scrolls vertically** (`overflow-y: auto`). The frame document itself still never scrolls.
- The bridge (`bridge.ts` `_emitResize`) must report the real content height:
  `Math.ceil(max(document.documentElement.scrollHeight, document.body.scrollHeight))`. It must keep reporting after
  the iframe width changes, so the ResizeObserver also observes `document.body`.
- Inline (not expanded) behaviour stays as it is now.

Accept when:
- Gaussian visual expanded: the curve and the 4 stat boxes are fully visible by scrolling, and axis text is at most
  1.5× its inline size.
- Agentic RAG expanded: the step panel and the Prev/Next buttons are reachable by scrolling.
- Unit tests: expanded frame width is capped at 1040; the expanded height follows a `resize` message of 2 400; inline
  stays clamped.

### A2. Shortcuts keep working inside a visual
- In `bridge.ts`, add a `keydown` listener in the frame. Forward **only** these to the parent:
  - keys with Ctrl or Meta held, except Ctrl/Meta + C, V, X, A, Z, Y (keep copy/paste working inside the frame);
  - Escape.
  Send `{ch, nonce, type: "key", key, code, ctrlKey, metaKey, shiftKey, altKey}`. Call `preventDefault()` only for
  forwarded keys.
- In `VisualBlock.tsx`, validate the message with the existing `parseVisualMessage` (add the `key` type with strict
  field checks: `key` ≤ 32 chars, booleans only). Then dispatch
  `new KeyboardEvent("keydown", {...same fields, bubbles: true, cancelable: true})` on `window`.
- Never forward plain typing, Tab or arrow keys (sliders need arrows).

Accept when tests show:
- a forwarded Ctrl+N from a visual reaches a `window` keydown listener;
- the letter "a", Ctrl+C and ArrowRight are not forwarded;
- Escape inside the expanded visual closes the dialog;
- a message with a wrong nonce is ignored.

### A3. Report
Write `D:\boxfox-bench\visuals-round2-app-report.txt` with the changed files, the tsc and vitest summary lines, and
anything you could not run.

---

## Part B (backend, Run B, Neon xhigh): `D:\create\BoxFox-Agent-Box\backend`

Files: `src/agentbox/visuals/guide.py`, `tools.py`, `lint.py`, tests in `tests/unit/test_visuals.py`. Do not change
`gate.py`'s modes or the store.

### B1. Draw without being asked (Auto mode)
Rewrite `_SHOW_VISUAL_DESCRIPTION` and `PROMPT_HINT` in `tools.py`. Description ≤ 900 chars; hint ≤ 450 chars.
They must say:
- **When to draw on your own:** when the answer explains
  - a flow, pipeline, loop or algorithm (e.g. agentic RAG, CI/CD, an auth flow);
  - an architecture or deployment (machines, containers, networks, ports, who can reach what);
  - a comparison of 2–4 setups or options;
  - a timeline;
  - or 6 or more numbers.
  Draw **one** visual next to a short text answer. Do this even if the user did not say "vẽ".
- **When not to draw:** short answers, definitions, code-only answers, small lists or tables, or when the user asked
  for text only.
- **After the visual:** the reply gives 2–4 sentences of takeaways or what to do next. It must not repeat the
  visual's steps or labels, and must not say where the visual is ("above", "below", "khung bên dưới").
- **What goes inside the visual:** the diagram or chart plus at most one short detail panel. Long tables and long
  explanations go in the chat reply, not inside the visual.

Tests:
- both strings contain the trigger words "flow", "architecture", "compare" (or "comparison") and "6";
- both stay within their length caps;
- the hint is still added only when visual tools are on (the existing test).

### B2. A real diagram recipe in `visual_guide` (topic `diagram`)
Replace the 4-line `diagram` topic with a concrete recipe (≤ 2 600 chars) plus one worked, lint-clean example
`EXAMPLE_ARCH_TABS` (≤ 9 KB) added to `GUIDE_EXAMPLES` and shown in the topic. The recipe states these numbers:

- **Canvas:** SVG `viewBox` width **720** (1 unit ≈ 1 px in the chat card), height 300–460 per view. Wrap it in
  `<div style="overflow-x:auto">` with `svg{min-width:640px;width:100%;height:auto}`, so text never renders below
  about 11 px on a narrow chat.
- **Text sizes (viewBox units):** node title 15 / weight 600 / `var(--bf-text)`; node subtitle 12 /
  `var(--bf-font-mono)` / `var(--bf-text-2)`; edge label 11.5 mono; group label 11 mono italic `var(--bf-text-3)`.
  Nothing below 11.
- **Nodes:** pill `rx = height/2`, size 170–210 × 64–84, fill `var(--bf-surface-2)`, stroke `var(--bf-border-strong)`
  1.25. The one focus node: fill `color-mix(in srgb, var(--bf-accent) 28%, var(--bf-surface))`, stroke
  `var(--bf-accent)`. At most 7 nodes per view.
- **Groups:** `rect rx=14`, `fill:none`, stroke `var(--bf-border)` with `stroke-dasharray:5 4`, padding ≥ 16, label
  inside the top-left corner.
- **Edges:** orthogonal or straight paths with ≥ 20 px clearance from nodes; stroke `var(--bf-text-3)` 1.4 with
  `stroke-dasharray:2 4`; arrowhead `<marker>` filled `var(--bf-text-3)`.
- **Edge labels:** a pill `rect` (height 20, `rx 10`, fill `var(--bf-surface)`, stroke `var(--bf-border)`) centred on
  the path midpoint, so it covers the line. Short text: "HTTPS :443", "TCP :5432".
- **Flow motion:** one `circle r=3.2 fill var(--bf-accent)` per edge with
  `<animateMotion dur="1.8s" repeatCount="indefinite" begin="{i*0.45}s"><mpath href="#edge-i"/></animateMotion>`, in
  data-flow order. Add `@media (prefers-reduced-motion: reduce){ .bf-flow-dot{display:none} }`.
- **Options/modes:** a segmented control above the SVG (`role="tablist"`, equal-width buttons, radius 999, active =
  1 px `var(--bf-accent)` outline and `var(--bf-text)`, inactive `var(--bf-text-2)`). Each mode is a `<g>` that is
  shown or hidden. Save the active tab with `bf.state.set({tab})` and restore it on load.
- **Steps:** when nodes are steps, clicking one highlights its incoming and outgoing edges (solid, accent) and dims
  the rest to 0.35. A detail panel of ≤ 3 lines shows the step, with one `bf.ask("Giải thích sâu hơn: …")` button.
- **Dark and light:** only `var(--bf-*)` colours. Call `bf.onTheme` only when colours are computed in JS.

`EXAMPLE_ARCH_TABS` follows this recipe with three tabs: "Local (stdio)" / "1 máy chủ (Docker)" / "2 máy chủ (VPC)".
Use generic labels such as "Agent", "MCP server", "Reverse proxy", "Database", and ports 443 / 8000 / 5432. Put the
dashed groups as the reference does. Vietnamese labels must render correctly.

Also tighten the `chart` topic:
- Always put a Chart.js `<canvas>` inside `<div style="position:relative;height:300px">` (240–380), with
  `maintainAspectRatio:false`.
- Start the y axis at 0 for bar charts.
- Show at most 12 categories before grouping.
- Update `EXAMPLE_BAR_DATA` to match.

Tests:
- `EXAMPLE_ARCH_TABS` lints with zero errors and zero warnings, contains `animateMotion`, `prefers-reduced-motion`,
  `role="tablist"`, `bf.state.set`, and `viewBox="0 0 720`;
- the diagram topic text contains "720", "11", "animateMotion";
- `EXAMPLE_BAR_DATA` contains `maintainAspectRatio:false` (any spacing).

### B3. Lint warnings that catch what Claude saw (warnings, not errors)
In `lint.py` `_check_warnings`, add:
- `small-text`: any SVG `font-size` attribute or CSS `font-size` in px below 11. Also warn when a root `viewBox` width
  is > 900 and the largest font-size found is < 14 (the text will shrink below 11 px in the chat).
  Message: "Text renders below 11px in chat; use viewBox width ≈ 720 and font-size ≥ 11."
- `chart-aspect`: code uses `bf-lib:chart` and has no `maintainAspectRatio` set to `false`.
  Message: "Wrap the canvas in a fixed-height div (240–380px) and set maintainAspectRatio:false."
- `dense-visual`: the visible text inside the visual (tags stripped, scripts and `#bf-data` excluded) is over
  2 500 characters. Message: "Move long explanations and tables into the chat reply."

Tests:
- one positive and one negative case for each warning;
- all `GUIDE_EXAMPLES` produce zero warnings.

### B4. Report
Write `D:\boxfox-bench\visuals-round2-backend-report.txt` with the changed files, the new description and hint text
in full, the size of each guide topic in chars, and the tests you added. pytest cannot run in the sandbox; say so.
