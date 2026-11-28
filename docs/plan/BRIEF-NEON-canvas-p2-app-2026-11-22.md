# Brief: canvas P2, app (Gemini 4 Neon high)

Written 2026-11-22 by Claude, who reviews and checks live. No commits.
Read first: `D:\create\BoxFox-Agent-Box\docs\plan\SUBAGENT-RULES-canvas-2026-11-22.md` (all rules apply to you too),
then `REVIEW-design-canvas-2026-11-22.md` §3 E and the P2 rows. Extra rules for agy: never set BypassSandbox, do not
run `agy mcp list`, call `pnpm.cmd` on Windows (if the sandbox blocks `pnpm.cmd`, use `node_modules\.bin\tsc.CMD` and
`vitest.CMD --configLoader native`, and say so).

App repo only (`D:\create\BoxFox-App-canvas`). Do not change `packages/ui/src/lib/canvas/player.ts` pacing or
`AgentCursorLayer.tsx` (animation baseline). The backend part of P2 is built at the same time by another agent.

## Part 1 (P2-13): many frames stay fast
Today every on-screen frame mounts a live `bf-frame` iframe (one renderer process each). With 15–30 frames this costs a
lot of memory.
- At most 6 live frames at once. Which ones: frames being animated or locked by an agent, the selected frame, hovered
  frame, then the ones nearest the viewport centre. The others show a still image of their last rendered state.
- Below 35% zoom every frame that is not animating, selected or hovered shows its still image.
- The still image: reuse the existing PNG export path (`framePng` in `CanvasWorkspace.tsx` or wherever it lives) or
  capture when a live frame is about to be unmounted; cache per frame+version in memory (LRU, ~40 images). While no
  image exists yet, show the frame's title and a light placeholder of the right height (no layout jump).
- Switching a frame from still to live must not flash white and must keep its height.
- Tests (vitest): the selection rule (which frames are live) as a pure function with many cases; cache eviction; no
  live iframe for still frames in the rendered tree; animating frames are always live.

## Part 2 (P2-14, app): token meter
`GET /api/design-mock/{sid}/usage` (backend contract below) via a new optional client method `getCanvasUsage(sid)`
(follow `getCanvasSettings`). Show a compact meter in the canvas toolbar: total tokens of canvas turns for this task
(input + output, cached in the tooltip) and "≈ per screen". Refresh when a turn ends. Hidden when the method is absent
or returns nothing.
Contract: `{"turns": n, "input": int, "cached": int, "output": int, "frames": k, "perFrame": {"input": int, "output": int}}`.
Tests: client method against the fake harness, meter formatting (k/M), hidden when absent.

## Done means
`pnpm.cmd -r typecheck`; `pnpm.cmd exec vitest run packages/ui/src/test packages/client/src` all pass (known flaky
under load: conversation-motion.test.tsx; rerun alone). Rebuild the frame runtime only if you change it. Do not run the
desktop build. Report `D:/boxfox-bench/canvas-p2-app-report.txt`, a section per part as you finish it.
