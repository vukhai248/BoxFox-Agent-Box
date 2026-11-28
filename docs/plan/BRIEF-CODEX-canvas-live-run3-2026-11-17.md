# Coder brief — live design canvas, run 3: look and feel (light work)

Written 2026-11-17 by Claude. Coder: Codex gpt-6.1 xhigh (or Hydrogen 4 xhigh). Repo: `D:/create/BoxFox-App-canvas`
(branch `feat/design-canvas`, run 1+2 work is uncommitted: keep it). Hard rules: same as
`D:/create/BoxFox-Agent-Box/docs/plan/BRIEF-HYDRO4-canvas-live-2026-11-17.md` (no commits, pushes or branch
switches; no real model calls; never read `research_code/`; ports 3100–3102, 5180, 5193, 9339 off limits).
**Do not edit anything in `D:/create/BoxFox-Agent-Box` in this run** (Claude is editing the backend at the same time).

Goal: the canvas should read like Stitch's canvas (same ideas, BoxFox's own look). Evidence of the current state:
`D:/boxfox-bench/canvas-probe/video/canvas-animation.mp4` and `video/frames/`.

| # | Change | Details |
|---|---|---|
| V1 | **Device-height frames** | A frame starts at its device height, not 1 px: 390 → 844, 768 → 1024, 1280 → 800 (`min-height` of the frame node; the mock's `html, body` get `min-height: 100vh` equivalent so the page background fills the frame). Content taller than that grows the frame smoothly as today. Empty area shows the mock's own background, not white-on-grey. Never shrink below device height. |
| V2 | **No canvas jump while building** | The view must not re-fit or re-centre when a frame's height changes during playback. Fit only: when the canvas first opens, when a frame is created (animate, 300–450 ms, ease-out, and only if the new frame is not already fully visible), and when the user presses Fit. Frames are top-anchored: the top edge never moves when height grows. User pan/zoom during playback is never overridden. |
| V3 | **Dotted canvas background** | Canvas surface: dotted grid in world space (dots follow pan and zoom, spacing 24 world px, fade out below 35% zoom). Dark canvas in the app's dark theme (near-black with faint dots), soft grey with slightly darker dots in light theme. Use existing theme tokens; add tokens if needed. |
| V4 | **Cursor readable at any zoom** | Cursor arrow about 18 px and label pill 12 px text at screen size regardless of zoom (already `1/zoom`; raise the base size). Each agent keeps one colour from a 4-tone purple/pink/blue/teal set so four agents are distinguishable; the element outline uses the same colour. Cursor movement: ease-in-out along a slight arc (quadratic curve, bulge ≤ 24 px), not a straight linear slide. |
| V5 | **Thinking and done states** | While an agent's turn runs and no op is playing: the two dots in its pill pulse (already specified in run 2: verify it is visible; make it so). When an agent completes: its frame shows a small "Done" check chip in the title strip for 2.5 s, glow fades over 400 ms, cursor fades. |
| V6 | **Frame stays usable** | Today a frame has `pointer-events: none` for the whole playback. Keep that only while a step is animating inside that frame; between batches (agent thinking) the frame is clickable again. A click during a step still means Skip for that frame. |

Tests: update/add vitest for V1 (initial height per width, never below device height), V2 (height change does not
call fit; frame.create fits only when not visible), V4 (cursor path points: start, end, bulge bound), V6.
Acceptance (mock mode, CDP 9450, vite 5190, as in `D:/boxfox-bench/canvas-probe/c4-accept.mjs` and
`claude-record.mjs`): rerun c4-accept (update expectations that assumed 1 px start height), then save 8 screenshots
of the coffee run and 8 of the demo to `D:/boxfox-bench/canvas-probe/out-run3/`, in light and dark theme.
Finish with `pnpm.cmd -r typecheck` and the canvas vitest files. Report (short) to
`D:/boxfox-bench/canvas-r3-report.txt`: done / not done per row, test counts, anything not verified.
