# Brief P2: soft runtime inside visual frames (Gemini 4 Neon high)

Written 2026-11-29 by Claude (reviewer). Plan: `docs/plan/PLAN-visuals-motion-quality-2026-11-29.md`, section 3.4
(motion numbers), section 3.1 (kind colours) and section 5 "P2". Anchor commit: app `558c0ad` (P1 and P4 are merged).
**Do not commit.**

Design reference, read it first:
- `D:\create\BoxFox-Agent-Box\docs\plan\visual-motion-reference.html`: the "proposed" mode, with tab thumb, view
  cross-fade, entrance, KPI count-up and status tiles.
- `docs/plan/visual-kit-prototype.html`: the colour-by-kind tokens.

These files are design prototypes. Port the behaviour and the numbers, not the code style.

## Goal
Every visual, old or new, gets these without the agent writing them: smooth transitions, a gentle entrance, tabs that do
not make the chat jump, and soft KPI and status tiles.
- **Opt-in by markup:** tabs, count-up and status.
- **Automatic:** transitions and entrance, which can be turned off.

## Hard rules
**Allowed files:**
- `packages/ui/src/lib/visual/doc.ts`: theme CSS and the kit injection.
- `packages/ui/src/lib/visual/kit/**`: new; the runtime written in TypeScript.
- `packages/ui/src/lib/visual/visualKit.generated.ts`: new, generated; commit it like `lib/canvas/frameRuntime.generated.ts`.
- `packages/ui/src/lib/visual/chartDefaults.ts`: only the fix in P2-g.
- `packages/ui/src/components/conversation/MessageList.tsx`: only the fix in P2-h.
- Tests next to these files.
- `apps/desktop/scripts/build-visual-kit.mjs`: new, a copy of the `build-frame-runtime.mjs` pattern.
- `apps/desktop/scripts/build.mjs` and `apps/desktop/scripts/dev.mjs`: add one import and one `await` line each, next to `buildFrameRuntime()`.

**Not allowed:**
- **`apps/desktop/src/**`.** Another session is fixing a window bug there. Do not touch `bridge.ts`, `VisualBlock.tsx` or
  `libs.ts` unless a test proves it is unavoidable; then explain why in the report.
- Never edit `D:\create\BoxFox-Agent-Box\backend\src\agentbox\agent_core\**` or the old `frontend/**`.
- Never read `research_code/`, `.env` or credential files.
- Never set BypassSandbox; never use `--dangerously-skip-permissions`; do not run `agy mcp list`.

**Constraints:**
- Keep line endings as they are.
- The frame CSP allows inline scripts and styles only: no `eval`, no `new Function`, no network.
- **Every new CSS rule is wrapped in `:where(...)`** so it has zero specificity and the agent's own CSS always wins.

## Tokens
Add these to both theme blocks of `VISUAL_THEME_CSS`. Keep all existing tokens.
- Motion (same in light and dark):
  - `--bf-dur-fast: 120ms; --bf-dur: 180ms; --bf-dur-slow: 240ms; --bf-dur-enter: 320ms;`
  - `--bf-ease: cubic-bezier(.2,0,0,1); --bf-ease-enter: cubic-bezier(.05,.7,.1,1); --bf-ease-exit: cubic-bezier(.3,0,.8,.15);`
- Kind colours:
  - Light: `--bf-k-io:#8a857c; --bf-k-compute:#6a5ae0; --bf-k-transform:#1f8a63; --bf-k-service:#2f74c9; --bf-k-store:#b7801b; --bf-k-security:#c4473c;`
  - Dark: `--bf-k-io:#9b968c; --bf-k-compute:#8b7cf6; --bf-k-transform:#34b386; --bf-k-service:#5b9cf0; --bf-k-store:#e0a63a; --bf-k-security:#e2675c;`

**Reduced motion:** `html[data-motion="reduced"]`, set by the P1 bridge from the app setting. In that mode:
- no translate or scale;
- no stagger;
- fades last 120 ms;
- no count-up animation.

Also honour `@media (prefers-reduced-motion: reduce)` when `data-motion` is not set yet.

## Tasks

### P2-a. Runtime package and build
- Write the runtime as TypeScript modules in `packages/ui/src/lib/visual/kit/`:
  - `entry.ts` exports `attachVisualKit(win: Window, doc: Document)`, which unit tests can import;
  - `boot.ts` calls it.
- `apps/desktop/scripts/build-visual-kit.mjs` bundles `boot.ts` with esbuild (iife, minified, target chrome140, the same
  `</script` escaping as `build-frame-runtime.mjs`) into `packages/ui/src/lib/visual/visualKit.generated.ts`, exporting
  `VISUAL_KIT_RUNTIME`.
  - Run it with `node apps/desktop/scripts/build-visual-kit.mjs`. `node` is allowed in the sandbox.
  - Hook it into `build.mjs` and `dev.mjs`.
- `doc.ts` injects `<script data-bf-kit>${VISUAL_KIT_RUNTIME}</script>`:
  - right after the bridge script and before the library scripts, in both `buildVisualDocument` and
    `buildStandaloneVisualHtml`;
  - in every document, including SVG-only ones.
- Size budget: the generated runtime is **≤ 24 KB**. Report the size.
- **Init timing:** run the passes on `DOMContentLoaded`, which comes after the agent's inline body scripts. A
  `MutationObserver` on `body` re-runs the declarative passes (tabs, count, status) for nodes added later, debounced
  50 ms. Expose `window.bfKit.refresh(root?)` and keep the existing `bfKit.fill` from `chartDefaults`; merge, never
  overwrite. Do not add keys to `window.bf`.

### P2-b. Default transitions and focus
In the theme CSS, under `:where(...)`:
- `button, [role=tab], select, input, textarea, .bf-tile, .bf-badge, [data-bf-focusable]` get
  `transition: color, background-color, border-color, opacity, transform, box-shadow` over `var(--bf-dur-fast)`
  `var(--bf-ease)`.
- Hover lift of 1 px (`translateY(-1px)`) only for `.bf-tile[data-bf-detail]` and `[data-bf-focusable]`.
- `:focus-visible` ring: `outline: 2px solid color-mix(in srgb, var(--bf-accent) 70%, transparent); outline-offset: 2px`.
- None of this applies to SVG geometry: no transitions on `path`, `rect` or `circle`, which would make agent redraws lag.

### P2-c. Gentle entrance (automatic)
- On first load, the entering blocks are:
  - the direct children of `body`;
  - or, when `body` has exactly one element child that is a `.bf-card` or a `div`, that element's direct children.
- They fade and rise in: `opacity 0→1`, `translateY(6px)→0`, over `var(--bf-dur-enter)` with `var(--bf-ease-enter)`.
- Index *i* gets an `animation-delay` of `i × 40 ms`, with *i* capped at 14 so the total stays ≤ 700 ms.
- Use a class on `html` (for example `bf-entering`) plus a `--bf-i` index. **Remove the class when the entrance ends**, so
  later DOM changes and re-renders never replay it.
- Opt out with `data-bf-enter="off"` on `body` or on any element (that element and its subtree).
- Never hide content permanently: if the class is still present 1 500 ms after boot, remove it.
- Reduced motion: a single 120 ms fade, no stagger.

### P2-d. Declarative tabs (`data-bf-tabs`)
Markup:
```html
<div data-bf-tabs="mode">                      <!-- value = bf.state key; empty value means "tab" -->
  <div role="tablist"><button role="tab">Local</button><button role="tab">1 EC2</button></div>
  <div data-bf-views>
    <section data-bf-view>…</section><section data-bf-view>…</section>
  </div>
</div>
```
Views may also be `<g data-bf-view>` inside one `<svg data-bf-views>`.

The runtime handles:
- **ARIA:**
  - ids, `aria-controls` and `aria-labelledby`;
  - `aria-selected`;
  - roving `tabindex`;
  - keys ←/→/Home/End move and activate;
  - Enter and Space activate.
- **State:**
  - restore the index from `bf.state.get()[key]` on load;
  - on change, `bf.state.set({ ...bf.state.get(), [key]: index })`.
- **Segmented look** (`:where`):
  - pill track: `--bf-surface-2` background, 1 px `--bf-border`, `border-radius: 999px`, `padding: 3px`;
  - equal-width tabs;
  - a sliding thumb element `.bf-tab-thumb` inserted by the runtime: surface background, 1 px `--bf-accent` border,
    `transform` and `width` transitions over `var(--bf-dur-slow)`.
- **No height jump:** an HTML `[data-bf-views]` becomes `display:grid`, and every view gets `grid-area: 1 / 1`. The
  container is therefore as tall as the tallest view, and switching tabs changes the frame height by 0 px.
  - Inactive views: `opacity:0; visibility:hidden; pointer-events:none`.
  - Outgoing view: fades out over 120 ms with `var(--bf-ease-exit)`.
  - Incoming view: fades in over 200 ms and rises 4 px with `var(--bf-ease-enter)`, delayed 60 ms.
  - For SVG views, use the same opacity and pointer-events; they already overlap.
- **Dispatch:** emit a `bf:tab` CustomEvent on the root (`detail: { key, index }`) so agent code can react.

### P2-e. KPI count-up and status
- **Count-up:** `<span data-bf-count="2191" data-bf-decimals="0" data-bf-prefix="" data-bf-suffix=" tr">`.
  - During the entrance the runtime counts from 0 to the value over 600 ms, ease-out-cubic, formatting with
    `Intl.NumberFormat(document.documentElement.lang || "vi-VN", { minimumFractionDigits: d, maximumFractionDigits: d })`.
  - The final text equals the formatted value with its prefix and suffix.
  - Reduced motion writes the final text at once.
  - If the element already has text, it is the fallback before the kit runs.
- **Status:** `[data-status="ok|warn|down|off"]` on `.bf-tile`, `.bf-badge`, `.bf-node` and buttons.
  - Tint the background with `color-mix(in srgb, var(--bf-ok|--bf-warn|--bf-danger) 14%, var(--bf-surface))`, the border
    at 55%, and the text colour for `down`. `off` uses `opacity: .55`.
  - Changes animate through the P2-b transitions.
- **Ready-made soft pieces** (`:where`):
  - `.bf-tile`: radius 12, 1 px `--bf-border`, `--bf-surface-2` background, padding 10 × 12.
  - `.bf-kpis`: a grid of tiles, `repeat(auto-fit, minmax(140px, 1fr))`, gap 10.
  - `.bf-badge`: a 10.5 px semibold pill.

### P2-f. Docs in code
Add a short header comment in `kit/entry.ts` listing the markup contract: tabs, count, status, enter opt-out and
`bfKit.refresh`. P5 will copy it into the agent guide.

### P2-g. Fix left from P4 (`chartDefaults.ts`)
When reduced motion turns **off** again, restore Chart.js's **original** `Chart.defaults.animation` object, saved before
the first time it is set to `false`. Do not create a fresh `{}`. Add a test.

### P2-h. Fix left from P1 (`MessageList.tsx`)
P1 found a race in `onScroll`: it sets `stick=false` whenever the gap to the bottom is over 48 px, including right after a
programmatic `scrollToBottom()` while content is growing.
- Only clear `stick` when **the user** scrolled up: `scrollTop` decreased since the previous scroll event, by more than
  1 px.
- Set `stick` to true again when the gap is ≤ 48 px.
- Add a test: content grows by 400 px in one step while stuck, and the list stays stuck.

## Tests (vitest, jsdom)
- **`kit/entry.test.ts`:**
  - tabs: initial state from `bf.state`; a click switches and persists; arrow keys; ARIA attributes; the thumb exists;
    inactive views get the inactive state; the `bf:tab` event fires;
  - entrance: the class is added, then removed after the run (fake timers); the 1 500 ms safety; opt-out;
  - count-up: the final text with locale formatting; reduced motion goes straight to the final text;
  - `refresh()` wires tabs that are added later.
- **`doc.ts` tests:**
  - the kit script is injected after the bridge, in both builders;
  - `VISUAL_THEME_CSS` contains the tokens, and every new rule is inside `:where(`;
  - the existing assertions still pass.
- **P2-g and P2-h tests** as described above.

## Run and report
Run from `D:\create\BoxFox-App-canvas`:
- `node apps/desktop/scripts/build-visual-kit.mjs`
- `node ./node_modules/typescript/bin/tsc --noEmit -p packages/ui/tsconfig.json`
- `node ./node_modules/vitest/vitest.mjs run --configLoader native packages/ui/src/lib/visual packages/ui/src/components/conversation`

Write `D:\boxfox-bench\visuals-p2-report.txt` with:
- the changed and new files;
- the generated runtime size;
- the summary lines;
- anything you could not do.
