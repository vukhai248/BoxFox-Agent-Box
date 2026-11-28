# Rules for sub-agents working on the canvas (2026-11-22)

- Repos: backend `D:\create\BoxFox-Agent-Box` (branch `design/ui`), app `D:\create\BoxFox-App-canvas` (branch
  `feat/design-canvas`). Both have a lot of uncommitted work: keep it. No commits, pushes, branch switches,
  stashes, resets, `git checkout -- <file>`.
- Never read `D:\create\BoxFox-Agent-Box\research_code\`; never copy code from `backend/src/agentbox/router/`.
  Never read `.env` or credential files.
- Backend: do not edit `backend/src/agentbox/agent_core/*`, `frontend/**`, `backend/tests/unit/test_design_canvas_seed.py`.
- Only edit the files your task names (plus new files and their tests). Other agents edit other files at the same
  time; if you must touch a file outside your list, keep the change minimal and say so in your report.
- No real model calls in tests. pytest needs `--basetemp D:/boxfox-pytest-tmp/<your-name>` and
  `-p no:cacheprovider`. On Windows call `pnpm.cmd`.
- Do not use ports 3100–3102, 3140, 5180, 5193, 9339, 9451; do not start or stop the lab app in `D:\boxfox-bench\c6`
  (Claude does live checks). Do not run the desktop app build unless told to.
- The agent animation is the baseline: do not change `packages/ui/src/lib/canvas/player.ts` pacing or existing
  animation test expectations unless your task is about animation.
- Token use matters: every text an agent receives on every turn (hints, tool descriptions) must stay short;
  measure sizes before/after and report them.
- Background: `docs/plan/REVIEW-design-canvas-2026-11-22.md` (roadmap §5) and
  `docs/plan/BRIEF-NEON-canvas-p0-contract-2026-11-22.md` (APIs that exist now).
- Report at the end: files changed, tests run with counts, sizes measured, what you did not verify.
