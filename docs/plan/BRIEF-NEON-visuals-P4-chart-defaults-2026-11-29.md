# Brief P4: good-looking Chart.js defaults in visual frames (Gemini 4 Neon high)

Written 2026-11-29 by Claude (reviewer). Plan: `docs/plan/PLAN-visuals-motion-quality-2026-11-29.md`, section 3.4 (chart
row) and section 5 "P4". Anchor commit: app `f60e3dc`. **Do not commit.**

Reference: `D:\create\BoxFox-Agent-Box\docs\plan\visual-motion-reference.html`. Read the `buildChart()` function; its
"proposed" branch is the look to reproduce. That page sets these values on one chart. Your job is to make them the
**defaults**, so that every agent chart gets them without writing them.

## Hard rules
- Work only in `D:\create\BoxFox-App-canvas\packages\ui\src\lib\visual`. Files:
  - **create** `chartDefaults.ts`;
  - **create** `chartDefaults.test.ts`;
  - **edit** `doc.ts`, only the library-injection code in `buildVisualDocument` and `buildStandaloneVisualHtml`.
- **Do not edit `bridge.ts`, `visual.test.ts` or `components/**`.** Another Neon run (P1) is editing those files at the same
  time.
- **Do not touch `apps/desktop/**`** (another session works there).
- Never edit `D:\create\BoxFox-Agent-Box\backend\src\agentbox\agent_core\**` or the old `frontend/**`.
- Never read `research_code/`, `.env` or credential files.
- Never set BypassSandbox; never use `--dangerously-skip-permissions`; do not run `agy mcp list`.
- Keep line endings as they are.
- The frame CSP allows inline scripts only: **no `eval`, no `new Function`, no network.**

## What to build

### 1. `chartDefaults.ts`
Export `CHART_DEFAULTS_SCRIPT: string`: a self-contained IIFE (plain ES2017, no imports) that runs inside the frame right
after Chart.js loads and before the agent's code.
- **Guard:** if `typeof Chart === "undefined"`, do nothing.
- Read colours from CSS variables with
  `getComputedStyle(document.documentElement).getPropertyValue(name).trim()`: `--bf-font-sans`, `--bf-text`,
  `--bf-text-2`, `--bf-grid`, `--bf-surface`, `--bf-border-strong`.
- Put the whole setup in `apply()` and call it once at start. If `window.bf && typeof bf.onTheme === "function"`, register
  `bf.onTheme(apply)` **at script time**, so it runs before the agent's own theme listener (listeners fire in
  registration order) and new colours are in place before the agent re-renders.

`apply()` sets these values on `Chart.defaults` and only there; never on chart instances:

| Path | Value |
|---|---|
| `font.family` | the resolved `--bf-font-sans` |
| `font.size` | `12` |
| `color` | `--bf-text-2` |
| `layout.padding` | `{ top: 8, right: 16 }` |
| `animation.duration` | `700` |
| `animation.easing` | `"easeOutQuart"` |
| `animation.delay` | a scriptable function: for `context.type === "data" && context.mode === "default"`, return `Math.min(400, context.dataIndex * 35)` the **first** time a given chart animates a given data index, else `0`. Track this per chart with a `WeakMap<chart, Set<index>>` keyed by `context.chart` |
| `transitions.active.animation.duration` | `150` |
| `interaction` | `{ mode: "index", intersect: false }` |
| `elements.line` | `borderWidth: 2.25`, `borderCapStyle: "round"`, `borderJoinStyle: "round"`, `cubicInterpolationMode: "monotone"` |
| `elements.point` | `radius: 3`, `hoverRadius: 6`, `hitRadius: 10`, `borderWidth: 2`, `borderColor: <--bf-surface>` |
| `elements.bar` | `borderRadius: 6`, `borderSkipped: "start"`, `maxBarThickness: 44` |
| `elements.arc` | `borderWidth: 2`, `borderColor: <--bf-surface>`, `hoverOffset: 6` |
| `plugins.legend.labels` | `usePointStyle: true`, `pointStyle: "circle"`, `boxWidth: 8`, `boxHeight: 8`, `padding: 14`, `color: <--bf-text-2>` |
| `plugins.tooltip` | `backgroundColor: <--bf-surface>`, `titleColor: <--bf-text>`, `bodyColor: <--bf-text-2>`, `borderColor: <--bf-border-strong>`, `borderWidth: 1`, `cornerRadius: 10`, `padding: 10`, `boxPadding: 4`, `usePointStyle: true`, `caretSize: 6` |
| `scale.grid.color` | `--bf-grid` |
| `scale.ticks.color` | `--bf-text-2` |
| `scale.border.display` | `false` |
| line and scatter datasets | `clip: false`, so end points are not cut. Use the Chart.js 4 per-type defaults (`Chart.defaults.datasets.line.clip`, `.scatter.clip`), and **verify** in Chart.js 4.6.1 which path works |

- **Reduced motion.** If `document.documentElement.dataset.motion === "reduced"` or
  `matchMedia("(prefers-reduced-motion: reduce)").matches`, set `Chart.defaults.animation = false` instead of the
  animation values. If `window.bf && typeof bf.onMotion === "function"` exists (the P1 run adds it), also register
  `bf.onMotion(apply)`. Feature-detect it, because P1 may not be merged yet.
- **Gradient helper:** `window.bfKit = window.bfKit || {}; bfKit.fill = function (ctx, color, alpha)`.
  - It returns a vertical `CanvasGradient` from `color` at `alpha` (default 0.24) at the top to fully transparent at the
    bottom, for `backgroundColor` with `fill: true`.
  - Accept `#rrggbb` and `rgb()`/`rgba()` colours. Return `color` unchanged if it cannot be parsed.
  - `ctx` is a Chart.js scriptable context or a 2D canvas context; use `ctx.chart.chartArea` when there is one.
- **Never override what the agent sets.** Only touch `Chart.defaults`; anything the agent passes in its options must still
  win. Do not monkey-patch `Chart` or its constructor.

### 2. `doc.ts`
- In `buildVisualDocument` and `buildStandaloneVisualHtml`, when `libs` contains `"chart.js"`, push
  `<script data-bf-chart-defaults>${CHART_DEFAULTS_SCRIPT}</script>` **immediately after** the Chart.js lib script and
  before `extraHead` and the body.
- Do not change anything else in `doc.ts`.

## Tests: `chartDefaults.test.ts` (vitest, jsdom)
- `buildVisualDocument` with `<script src="bf-lib:chart"></script>` includes `data-bf-chart-defaults` after the
  `data-bf-lib="chart.js"` script. A document without chart has no such script. The same holds for the standalone export.
- Run `CHART_DEFAULTS_SCRIPT` in jsdom against a fake global `Chart` whose `defaults` is a nested plain object with the
  needed sub-objects. Set CSS variables on `document.documentElement.style`. Then assert:
  - the values in the table;
  - the `delay` function returns 35 × index the first time and 0 the second time for the same chart and index;
  - with `dataset.motion = "reduced"`, `animation === false`.
- With a stub `window.bf.onTheme` that records its callback: calling the callback after changing a CSS variable updates
  `tooltip.backgroundColor`.
- `bfKit.fill` returns the input for an unparseable colour. With a stubbed `createLinearGradient`, it adds two colour stops.

## Run and report
Run from `D:\create\BoxFox-App-canvas`:
- `node ./node_modules/typescript/bin/tsc --noEmit -p packages/ui/tsconfig.json`
- `node ./node_modules/vitest/vitest.mjs run --configLoader native packages/ui/src/lib/visual/chartDefaults.test.ts`

Write `D:\boxfox-bench\visuals-p4-report.txt` with:
- the changed files;
- the summary lines;
- which `clip` path you used and why;
- anything you could not verify. Claude checks the look live.
