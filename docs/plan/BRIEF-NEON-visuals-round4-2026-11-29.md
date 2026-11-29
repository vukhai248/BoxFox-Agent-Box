# Brief: Visuals round 4: findings from the Codex and Antigravity runs (Gemini 4 Neon high)

Written 2026-11-29 by Claude (reviewer). Round 3 is committed: backend `024166ea`, app `b2325a6`. **Do not commit.**
The hard rules in `BRIEF-NEON-visuals-round2-2026-11-29.md` ("Hard rules") all apply. In short: never edit
`backend/src/agentbox/agent_core/**` or the old `frontend/**`; never read `research_code/`, `.env` or credential files;
never set BypassSandbox or use `--dangerously-skip-permissions`; do not run `agy mcp list`; keep line endings.

Two runs, one per repo:
- **Run A (app):** part A, in `D:\create\BoxFox-App-canvas`, files under `packages/ui/src`.
- **Run B (backend):** part B, in `D:\create\BoxFox-Agent-Box\backend`, files under `src/agentbox/visuals`.

## What Claude saw live
Claude ran four questions with Codex (GPT-6.2-Sol, Medium) and Antigravity (Gemini 4 Neon, Medium). The questions
were Agentic RAG theory, MCP deployment options, shared vs dedicated EC2, and a 12-month revenue trend. All eight
answers drew a visual without being asked. Three problems remain:

1. **A wide diagram hides half its content in a narrow chat column.** Codex opened the Browser pane, so the chat
   column shrank to about 400 px. The diagram follows the recipe (`svg{min-width:640px}` inside
   `overflow-x:auto`), so it scrolled sideways. Only the left-hand nodes were visible, and nothing told the reader
   that more was off to the right. Screenshot: `D:\boxfox-bench\c6\out\cx-mcp-page.png`.
2. **Flow dots run over edge-label text.** In Antigravity's EC2 diagram a dot sat on top of the `:443` pill. The
   recipe does not say what order to draw things in. Screenshot: `D:\boxfox-bench\c6\out\ag-ec2-v0.png`.
3. **The last point of a line chart is cut.** In Codex's revenue line chart the December point was cut off at the
   right edge. Screenshot: `D:\boxfox-bench\c6\out\cx-rev-v0.png`.

---

## Part A (app): show that a visual is wider than its frame

### A1. The bridge reports width overflow (`lib/visual/bridge.ts`)
Add a boolean `wide` to every `resize` message, and to the `ready` message. It is `true` when either of these holds:
- `document.documentElement.scrollWidth > window.innerWidth + 1`, or
- some element inside `body` has a computed `overflow-x` of `auto` or `scroll` and
  `scrollWidth > clientWidth + 1`. Check at most the first 400 elements of `document.body.querySelectorAll('*')`, so
  that big documents stay cheap.

Compute it in the same place that measures the height (`_emitResize` and `_boot`), so it updates whenever the frame
resizes. Send a `resize` when `wide` changes, even if the height did not change.

On the parent side, extend the message type to `{ type: "resize"; height: number; wide?: boolean }` and
`{ type: "ready"; height?: number; wide?: boolean }`. Pass `wide` through only when it is a real boolean, and drop
any other value.

### A2. A small "expand" chip on the inline card (`components/conversation/VisualBlock.tsx`)
- Keep a `wide` state per inline frame, set from `ready` and `resize`.
- When `wide` is true and the visual is inline (not in the expanded dialog), show a pill button over the frame's
  bottom-right corner (12 px inset). It reads **"Wider than the chat · Expand"** with the same expand icon as the
  header button, and it opens the expanded dialog, exactly like the header "Expand visual" button.
- Style it with the app's existing small button tokens: surface background with a border, 12 px text, a subtle
  shadow. It must not cover the frame's horizontal scrollbar: place it 14 px above the frame's bottom edge.
- Hide it in the expanded dialog, and while the still image is shown instead of the live frame.
- Do not change how the frame scales. The agent's own `overflow-x:auto` still scrolls; the chip only tells the reader
  that there is more.

### A3. Tests
- `visual.test.ts` (or the bridge tests): the message parser keeps `wide: true` and `wide: false`, and drops
  `wide: "yes"`.
- The bridge script source contains the overflow check (a string assertion on `scrollWidth` and `overflow`), if the
  existing tests check the bridge that way.
- `VisualBlock.test.tsx`: after a `resize` message with `wide: true`, the chip is visible and clicking it opens the
  expanded dialog. After `wide: false`, the chip is gone.

### A4. Run and report
Run `node ./node_modules/typescript/bin/tsc --noEmit -p packages/ui/tsconfig.json`, and
`node ./node_modules/vitest/vitest.mjs run --configLoader native packages/ui/src/lib/visual packages/ui/src/components/conversation/VisualBlock.test.tsx`
(if `pnpm.cmd` or `node` is blocked in the sandbox, say so). Write `D:\boxfox-bench\visuals-round4-app-report.txt`
with the changed files, the summary lines, and anything you could not run.

---

## Part B (backend): two recipe rules

The diagram recipe (`_DIAGRAM_RECIPE` in `guide.py`) is 2 439 characters now and must stay at or under 2 600.
Shorten other lines if you need room. Do not drop any existing number or rule.

### B1. Paint order (diagram recipe)
Add one rule: **"Paint order: groups → edges → flow dots → edge-label pills → nodes, so pills and nodes cover the
dots."** `EXAMPLE_ARCH_TABS` already draws in this order. Check that it does, and do not change it otherwise.

### B2. Chart edges (chart topic in `TOPICS["chart"]`)
Add one line: **"Set `layout: { padding: { top: 8, right: 16 } }` so end points and the last tick label are not cut,
and for line charts `clip: false` on the dataset."** Add `layout: { padding: { top: 8, right: 16 } }` to the
`options` of `EXAMPLE_BAR_DATA` too.

### B3. Tests (`tests/unit/test_visuals.py`)
- The diagram recipe contains "Paint order" and is ≤ 2 600 characters.
- The chart topic contains `padding` and `clip: false`.
- `EXAMPLE_BAR_DATA` and `EXAMPLE_ARCH_TABS` still lint clean (there is an existing lint test pattern; follow it).

### B4. Report
pytest cannot run in the sandbox (conda is denied), so do not try. Claude runs it. Write
`D:\boxfox-bench\visuals-round4-backend-report.txt` with the changed files, the new recipe length, and the tests you
added.
