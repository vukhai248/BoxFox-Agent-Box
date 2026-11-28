# Brief: Interactive visuals in chat — V0 runtime + V1 agent tool (Gemini 4 Neon xhigh)

Written 2026-11-26 by Claude, who reviews and checks live. No commits. Plan:
`PLAN-interactive-visuals-and-tables-2026-11-26.md` **Phần A** (A1–A9) — read all of it first; this brief does V0 and
V1 of A9. Owner decisions (2026-11-26): `bf.ask` puts text in the notes queue, **never auto-sends**; Visual setting
default **Auto**. Rules: `SUBAGENT-RULES-canvas-2026-11-22.md` (all apply). agy: never set BypassSandbox, never
`--dangerously-skip-permissions`, do not run `agy mcp list`; if the sandbox blocks a command, say so and use
`node ./node_modules/...` for tsc/vitest.

Repos:
- App `D:\create\BoxFox-App-canvas`: `packages/ui/src`, `packages/protocol/src`, `packages/client/src`,
  `apps/desktop/src` (only the frame-protocol serving code), `THIRD_PARTY_NOTICES.md`, `packages/ui/package.json`.
  Do not touch `apps/mobile`.
- Backend `D:\create\BoxFox-Agent-Box\backend`: new `src/agentbox/visuals/`, `src/agentbox/api/routes_visuals.py`,
  and the small hooks in `delegation/mcp_server.py`, `delegation/mcp_bridge.py`, `cli_agents/runner.py` (or wherever
  the canvas tool flag `BOXFOX_CANVAS_TOOLS` is set — mirror it), `api/server.py` (route registration), tests in
  `tests/unit/`. **Never edit `src/agentbox/agent_core/*` or the old `frontend/**`. Never read `research_code/`.**
Your sandbox has no network and `pnpm.cmd` is blocked there, so Claude already installed in `packages/ui`: `chart.js@4.6.1` (MIT, `dist/chart.umd.min.js`) and `d3@7.9.2` (ISC, `dist/d3.min.js` — full bundle; use it as is, report size). Do not add other packages; if you truly need one, stop and say so in the report. Add both to `THIRD_PARTY_NOTICES.md`. Use `node ./node_modules/typescript/bin/tsc` and `node ./node_modules/vitest/vitest.mjs run --configLoader native` if pnpm is blocked. No real model calls in tests.
pytest: `python -m pytest <tests> --basetemp D:/boxfox-pytest-tmp/visuals -p no:cacheprovider`.

## Study first (and say in the report what you found)
- How the canvas tools reach CLI agents: `delegation/mcp_server.py` `_current_tools()` + `BOXFOX_CANVAS_TOOLS`,
  `delegation/mcp_bridge.py` dispatch to `design_mock/tools.py`, `design_mock/gate.py`, `design_mock/lint.py`,
  `design_mock/store.py`, `design_mock/guide.py` (on-demand guide). Visuals copy this shape.
- How a CLI tool call appears in the conversation in the app (`packages/client/src/harness/translate.ts`,
  `components/conversation/parts.tsx` / `steps.ts`). **Preferred design:** the chat renders the `show_visual` tool call
  item itself as a `VisualBlock` (in transcript order, no new event stream), loading the stored visual by the id in the
  tool result; plus a `visual.updated` notification on the existing SSE so an open chat refreshes when a new version
  lands. If the transcript shape makes this impossible, choose the smallest alternative and explain.
- Sandboxed frames: `packages/ui/src/lib/canvas/frameDoc.ts` (CSP, `bf-frame://` on desktop, `srcdoc` on web),
  `components/canvas/FrameNode.tsx`, `lib/canvas/liveFrames.ts` (live cap + stills), `canvasFrameHeight` logic,
  `components/canvas/ownerEdit/*` and `state/contextQueueStore.ts` (notes queue).

## V0 — runtime in the chat
1. `lib/visual/doc.ts`: build the visual document from `{code, libs, theme}`: SVG or HTML fragment wrapped in a full
   document; CSP `default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:;
   font-src data:; connect-src 'none'; form-action 'none'; base-uri 'none'` (same delivery as frames: header on desktop,
   meta on web). Inject the BoxFox visual CSS (tokens for light/dark, typography with Vietnamese-safe font stack,
   styled `input[type=range]`, buttons, selects, tables, chart text colours) and the requested libraries inline.
2. `lib/visual/libs.ts`: library registry, loaded as raw text at build time (Vite `?raw`), only those a visual names:
   `chart` (Chart.js 4.x UMD), `d3` (a d3 bundle limited to array, scale, shape, axis, selection, format,
   interpolate — build one small UMD or use the official d3 UMD if a subset is impractical; report the size), `katex`
   (reuse the app's KaTeX + its CSS, fonts as data URIs or system math fallback). Visual code declares libs with
   `<script src="bf-lib:chart"></script>` lines which the doc builder replaces; unknown `bf-lib:` → lint error.
3. `lib/visual/bridge.ts`: `window.bf` inside the frame (injected script) and the host side. Messages checked by
   source window + a per-frame random nonce; schema-validated; size-capped. API: `bf.resize(px)` (also automatic via
   ResizeObserver inside the frame), `bf.state.get()/set(obj)` (≤ 16 KB JSON, persisted per visual id+version via the
   backend `PUT` below; restored on remount), `bf.theme` + `bf.onTheme(cb)`, `bf.ask(text)` → adds a quote item to the
   notes queue of the current task with the visual title as source (≤ 2,000 chars; **never sends**). Nothing else.
4. Watchdog: if the frame does not answer a heartbeat for 5 s after load, replace it with "Visual stopped — Reload".
5. `components/conversation/VisualBlock.tsx`: card in the message: title, frame (lazy: mounts when near viewport),
   toolbar: Expand (full-window dialog with only the visual, same dialog primitive as the table expand if it exists by
   then, else `components/common/Dialog.tsx`), Download PNG (still capture), Download HTML (the built document), View
   code (read-only code view), version picker when > 1 version, "View data" if the visual declared
   `<script type="application/json" id="bf-data">` (render it as a table). Live cap: at most 4 live visual frames;
   others show a still (reuse the still-capture/cache approach from `liveFrames.ts` / `FrameStillCache`).
6. Fallback fenced block: ```` ```bf-visual ```` (optional first line `title: …`) renders as a VisualBlock with no
   versions (`CodeBlock` stays for every other language).
7. Desktop: serve visual docs through the same `bf-frame://` mechanism with the CSP header (find where frames are
   registered in `apps/desktop/src`); a visual must not be able to read canvas frames or vice versa.

## V1 — agents create visuals
1. Backend `visuals/store.py`: per session `{id, versions:[{n, title, code, libs, createdAt, lint}], state}` under
   the session's data dir like `design_mock/store.py`; atomic writes; code ≤ 200 KB, embedded data ≤ 2 MB total doc.
2. `visuals/lint.py` (blocking errors returned to the agent; max 2 retries noted in the guide): external URLs
   (`http(s)://`, `//`, `url(http`), `fetch`, `XMLHttpRequest`, `WebSocket`, `EventSource`, `navigator.sendBeacon`,
   `import(`, `eval`, `new Function`, `document.cookie`, `localStorage`, `top.`/`parent.` access other than via `bf`,
   unknown `bf-lib:` names, size limits. Warnings: hard-coded colours instead of tokens (count), missing title, chart
   without axis labels (Chart.js options check is best-effort), Georgia/serif-first font stack (reuse the
   `font-fallback` rule idea from `design_mock/lint.py`), range inputs without a visible label/value.
3. `visuals/guide.py` → `visual_guide({topics})` topics `chart | diagram | interactive | data | math`: how to write a
   visual for BoxFox (tokens list, libs and how to declare them, `bf` API, size budget, accessibility, Vietnamese text,
   "cite the data source under the chart", short examples: Gaussian with μ/σ sliders and μ±kσ shading, bar chart from
   embedded JSON, CrCl dose ladder with a weight slider). Keep each topic ≤ ~1,200 tokens.
4. `visuals/tools.py`: MCP tools `show_visual({title, code, id?})` (with `id` → new version) returning
   `{id, version, lint: {errors, warnings}}` or the blocking errors; `visual_guide`. Tool descriptions carry the
   when-to-use / when-not-to-use rules of plan A6 (short).
5. Exposure: `BOXFOX_VISUAL_TOOLS=1` env flag set per turn like `BOXFOX_CANVAS_TOOLS`, from the Visual setting
   `auto | on_request | off` (default `auto`): `auto` → tools listed every turn; `on_request` → listed only when the
   prompt explicitly asks for a visual/chart/plot/diagram/"vẽ"/"trực quan"/"biểu đồ" (simple keyword classifier, vi +
   en, with tests); `off` → never. Store the setting where the design gate's setting lives and expose it in the app
   Settings (one select, next to the canvas/design settings) via the existing settings route pattern.
6. `api/routes_visuals.py`: `GET /api/sessions/{sid}/visuals/{id}` (all versions' metadata + latest code),
   `GET …/{id}/versions/{n}`, `PUT …/{id}/state` (≤ 16 KB). Publish `visual.updated {sessionId, id, version}` on the
   agent SSE stream. Add the new routes to the remote gateway policy table (`apps/desktop/src/remote/policy.ts`, scope
   `tasks:read` for GETs, `tasks:operate` for state PUT) and its route fixture so the coverage test stays green.
7. App: protocol type `VisualRef {id, version}`, client API methods, translate the tool call into a visual part,
   VisualBlock loads by id.

## Tests
- Backend: store (versions, atomic, size caps), lint (each blocking rule + no false positive on the three guide
  examples), guide topics, tools (create, new version, blocked by lint), env-flag exposure for the three settings +
  keyword classifier (vi/en, 10 positive / 10 negative), routes (auth reused, state cap).
- App (vitest/jsdom): doc builder (CSP present, libs injected only when named, unknown lib rejected), bridge (wrong
  source / wrong nonce / oversize ignored; `ask` adds to the queue and never calls send; state round trip),
  VisualBlock (lazy mount, live cap → still, version picker, View data), fenced `bf-visual` block, translate of the
  tool call, remote policy coverage.
- A browser-level check that `fetch('https://example.com')` inside a visual is blocked by CSP: if Chromium tests are
  blocked by the sandbox, write the test anyway and say so — Claude runs it.

Commands: app `pnpm.cmd -r typecheck`; `pnpm.cmd exec vitest run packages/ui/src packages/client/src
apps/desktop/src` (known load-flaky suites: rerun alone); backend pytest for `tests/unit/test_visuals*.py` plus
`test_design_mock*.py test_canvas_gate.py test_delegation_mcp.py`.
Report `D:/boxfox-bench/visuals-V0V1-report.txt`: design choice for the chat part (tool-call rendering vs other),
libs + sizes + licences, each module, test results, what Claude must check live, anything not done.

## Done when
Tests pass; in the lab app a hand-written ```` ```bf-visual ```` Gaussian runs with working sliders in light and dark;
a Claude Code (Haiku) or agy turn asked "vẽ phân phối Gaussian tương tác" calls `show_visual` and the chat shows it;
asking for a change yields v2 with a version picker; `bf.ask` puts text in the notes queue without sending.
