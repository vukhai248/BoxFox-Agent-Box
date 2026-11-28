# Codex brief: live canvas run 5 (empty 4th screen, and inserts that pop in as one block)

Written 2026-11-17 by Claude for Codex (gpt-6.1-sol, xhigh). Same repos and the same hard rules as
`BRIEF-CODEX-canvas-live-run4-2026-11-17.md` (read its "Hard rules" section first; they all apply).
Run 4 is in the working trees, uncommitted. Keep it.

Evidence (read only), real run with Gemini 3.8 Flash after run 4:
- Video `D:\boxfox-bench\c6\out\live9.mp4` (398 s), state log `D:\boxfox-bench\c6\out\live9.log`.
- Ops: `D:\boxfox-bench\c6\agent-data\design\7d7b700d4f7b4712bcfe0ac42d342908\ops.jsonl`.
- Sessions: `D:\boxfox-bench\c6\agent-data\sessions.sqlite`, root `7d7b700d…`, helpers `b75bea…` (f2, worked),
  `150aa9…` (f3, worked), `159a1a…` (f4, failed).

## Part 1 (backend): the third parallel Antigravity helper had no BoxFox tools, and nobody noticed

The main agent created f1–f4, built f1, and started three helpers within 10 s (`delegate_task`, `wait: false`,
agent `{cli: "agy"}`). Helpers 1 and 2 built their screens. Helper 3 ended after 34 s with:
"blocked: the BoxFox Canvas tools (mock_edit, mock_frames, …, todo_write) are not available in this session
(only supabase_mcp is connected)". Frame f4 stayed empty and the main turn ended "completed".

1. Find why one of several agy sessions started close together does not get the `boxfox` MCP server.
   Start at `delegation/mcp_bridge.py` (`BOXFOX_ACP_MCP`) and `cli_agents/acp_shim.py`. Suspects: a shared
   file or setting written per turn, a race in the shim, the server passed in `session/new` but dropped or timed
   out when several stdio servers start at once, the helper asking before the server finished starting.
   Reproduce with a fake ACP agent (no model): three sessions started within one second must each receive the
   server list. If the cause is inside agy itself and cannot be fixed here, add the safe workaround: before the
   first prompt of a turn, the shim (or runner) confirms the server was accepted, and retries the session start
   once if not; if it still fails, the turn fails with a clear error instead of running without tools.
2. A helper that could not do its job must not look like success. When a delegated helper ends:
   - if its final text starts with or clearly reports being blocked, or (for a canvas job) it was given a frame
     and made no `mock_edit` on any frame, mark the child result `status: "blocked"` (or the closest existing
     failure status) with the reason, and emit it to the parent as today.
   - If the parent's turn is still running, it sees that through `child_status` / the existing completion
     notice. If the parent's turn has already ended, do nothing more in this run; write it down as a limit.
3. `PROMPT_HINT` in `design_mock/tools.py`: add one short sentence: before finishing, check each helper with
   `child_status`; build a screen yourself if its helper failed or left it empty.

Tests: pytest with fakes for all three points. No real CLI.

## Part 2 (app): a large insert must be seen being built, not appear as one block

Owner's words after watching the live run: the cursor stands still for a while, then moves to the new place and
a whole group of components is added at once.

What happens: real batches are one `node.insert` of 0.5–2.5 KB of HTML (a whole section: header, grid of four
cards, option groups), about every 10–20 s per agent. The player spends about 2 s on it: one focus box, one slot,
and the content fades in almost together. Between batches the model is generating, so there is plenty of time.

Change the insert playback (`packages/ui/src/lib/canvas/player.ts`, `frameRuntimeEntry.ts`) so a large insert is
built in steps, in document order:
1. The slot for the whole block opens as today (empty outlined box, blocks below move down).
2. Then each meaningful child is built one after another, depth-first but at most two levels deep, at most
   about 12 steps (merge small siblings into one step when there are more): the agent cursor **moves to that
   child**, the child gets the focus outline, its box/background appears first, then its text and icons, then
   buttons and badges. Short headings and button labels are typed as today.
3. The cursor must visibly travel between steps (use the tracking rects the runtime already posts), so the
   owner sees it working down the block, not parked in one spot.
4. Time budget per insert scales with size: about 0.9 s for a small block up to about 6 s for a large one
   (tune so the recorded log above feels continuous: most of the gap between two batches is filled, and the
   existing catch-up rule still compresses when the queue for a frame exceeds its limit; raise that limit if
   needed so normal live pacing is never compressed).
5. Rules that stay: only applied ops are played; the final DOM equals the stored version (parity tests);
   reduced motion and Skip apply at once; a click on the frame skips; no layout jump at the end.

While the agent is thinking (no op yet), keep today's honest state (cursor parked with pulsing dots), but park
it at the bottom edge of the last built block, where the next block will most likely go, not in the middle of it.

Tests: unit tests for the step planner (small block = one step, large block = several, cap, order), player trace
tests showing a `cursor_move` per step, parity test unchanged. In `c4-accept.mjs` add a case that replays the
recorded ops of frame `f2` from the log above with real timings compressed 4x and asserts: during each insert
the cursor's position changes at least three times and the inserted block's visible child count rises in at
least three increments.

## Done means
Same checks as run 4 (typecheck, canvas vitest files, desktop build, pytest design_mock + delegation + any shim
tests, `c4-accept.mjs`). Report to `D:/boxfox-bench/canvas-r5-report.txt`: per part, cause, files, tests, limits.
