# Brief: Context panel and main-session compaction for CLI agents (Gemini 4 Neon xhigh)

Written 2026-11-24 by Claude, who reviews and checks live. No commits. Rules: `SUBAGENT-RULES-canvas-2026-11-22.md`
(all apply: no research_code, no real model calls in tests, Haiku only for real Claude runs, never read `.env`).
agy: never set BypassSandbox, do not run `agy mcp list`; if the sandbox blocks a command, say so in the report.
Two runs share this brief: **Backend run** (`D:\create\BoxFox-Agent-Box`: `cli_agents/**`, a new
`api/routes_context.py` + one registration line in `api/server.py`, backend tests) and **App run**
(`D:\create\BoxFox-App-canvas`: protocol, client, `packages/ui`, tests). Each codes against the contract, never edits
the other repo, never edits `agent_core/*` or backend-repo `frontend/**`.

## Why
The owner wants a Context view like Claude Code's (used / limit, usage by category, space left before auto-compaction,
a Compact button). Today BoxFox shows a context ring only for its own native agent; CLI turns show nothing. A measured
finding (tracker row P3-5): the main session is both the most accurate and the cheapest while its cache is warm; cost
spikes come from a long history with a cold cache. So the fix is to compact **the main session itself** (same session,
the agent keeps the owner's intent through its own summary), never to move work to another session.

## What each CLI gives (verified by Claude on 2026-11-24)
- **Claude Code 2.1.330**: the stream-json `result` event has `usage.iterations[]` (per model call: `input_tokens`,
  `cache_read_input_tokens`, `cache_creation_input_tokens`) and `modelUsage.<model>.contextWindow`. Context used after a
  turn = the last iteration's input + cache_read + cache_creation. `claude -p "/context" --resume <id> --output-format
  json` runs locally with **0 tokens** (`num_turns: 0`, `total_cost_usd: 0`) and returns a markdown table in `result`:
  `| Category | Tokens | Percentage |` rows (System prompt, System tools, MCP tools, MCP server instructions,
  MCP tools (deferred), System tools (deferred), Skills, Messages, Free space, Autocompact buffer) plus a
  `**Tokens:** 32.3k / 1m (3%)` line. On Windows, pass the argument without shell path conversion (it is a list arg
  from Python, so fine; tests must not depend on Git Bash).
- **Antigravity (agy) via ACP**: `session/update` notifications include `{"sessionUpdate": "usage_update", "used":
  16650, "size": 1048576}` (current context), and `available_commands_update` lists `compact` ("Compact the conversation
  now"). `/context` is not available in print mode. The shim already forwards every update as
  `{"type": "update", "update": ...}`.
- **OpenCode 2 via ACP**: same protocol; take `usage_update` if it comes and the compact command name from
  `available_commands_update` (`compact` or `summarize`); if neither comes, show no number rather than a guess.
- **Codex**: skip (no quota to test); show nothing for Codex unless its JSON already carries a context window.
- Threshold env vars (`CLAUDE_AUTOCOMPACT_PCT_OVERRIDE`, OpenCode config) are reported unreliable; do not depend on
  them. BoxFox decides when to compact (below).

## Contract
- Session event `context` (backend → app), emitted after every CLI turn that has a number and after a compaction:
  `{"used": int, "limit": int, "exact": bool, "source": "claude"|"acp", "cli": str,
    "breakdown"?: [{"category": str, "tokens": int, "estimated": bool}], "compacted"?: {"before": int, "after": int,
    "auto": bool}}`. The app maps it to the existing `context.usage` view state plus the new details.
- Per-task setting `autoCompact`: `"off"` (default) | integer percent 20–95. Stored on the root task config;
  `GET/POST /api/sessions/{sid}/context/settings` → `{"autoCompact": ...}` (400 on bad values).
- `GET /api/sessions/{sid}/context` → latest `{used, limit, exact, source, cli, breakdown, history}` where `history` is
  the last 50 points `{at, used, limit, compacted?}` (stored in `cliAgentState.contextHistory`).
  For Claude, `breakdown` comes from `/context` on the task's main Claude session, fetched on demand and cached 30 s;
  abort and return no breakdown if that run reports any model usage (it must stay free).
- `POST /api/sessions/{sid}/context/compact` → runs the CLI's compact command **in the task's main session** (resume
  id unchanged), returns the `context` payload with `compacted`; 409 `SESSION_BUSY` while a turn runs, 409
  `COMPACT_UNSUPPORTED` when the CLI has no compact command.

## Part A: backend
1. Collect: Claude adapter records `used`/`limit` from the result event; ACP adapter records the latest
   `usage_update`. After the turn, append to `contextHistory` and emit the `context` event. For ACP, estimate a
   breakdown: `Base (system + tools)` = the `used` value after the first model call of the session's first turn (store
   per cli+model in `cliAgentState.contextBase`), `Conversation` = used − base, and BoxFox's own add-ons for this turn
   from character counts / 4: `BoxFox tool hints` (the appended PROMPT_HINTs), `Notes and quotes` (`<design-note` /
   `<chat-quote` blocks), `Attachments` (inline text). All marked `estimated: true`.
2. Compaction: one function `compact_main_session(sid)` that runs the CLI with its compact command in the main session
   (Claude: prompt `/compact` with `--resume`; ACP: send `/compact` as the prompt in the loaded session, or the name
   OpenCode advertises), emits the turn in the chat as a small system line ("Context compacted: 412k → 38k"), updates
   history, and never changes the stored resume id. Auto: before a normal (non-slash, non-quick) turn, when the last
   known `used/limit*100 >= autoCompact`, compact first, then run the turn. If compaction fails, run the turn anyway and
   emit a notice; never loop (at most one compaction per turn).
3. Routes per the contract in `api/routes_context.py`, registered with one line in `api/server.py`.
4. Tests: Claude result parsing (used from last iteration, limit from modelUsage); `/context` table parser (k/m
   suffixes, percentages, free space); `/context` run aborted when it reports usage; ACP usage_update capture and base
   estimate; event emitted; history cap 50; settings round trip and 400; manual compact keeps the resume id, 409 busy,
   409 unsupported; auto compaction runs once before the turn at/above the threshold and not below; failure path still
   runs the turn. Use the fake coding CLI / runner test helpers; no real model calls.
   Command: `python -m pytest backend/tests/unit/test_cli_agents*.py backend/tests/unit/test_design_mock*.py
   --basetemp D:/boxfox-pytest-tmp/ctx -p no:cacheprovider -q`. Report `D:/boxfox-bench/context-backend-report.txt`.

## Part B: app
1. Protocol/client: map the `context` event into view state (`contextUsage` + `contextDetails`: exact, source, cli,
   breakdown, compacted, history); client methods for the three routes; fake harness support.
2. Composer ring shows for CLI tasks too. Clicking it (or the status-bar context item) opens a **Context popover**
   modelled on Claude Code's panel: header "Context" + percent used + `used / limit`; a stacked bar by category; the
   category list with tokens and percent, estimated rows labelled "estimate"; "Free space"; when auto-compact is on,
   "N k until auto-compact"; a **Compact session** button (disabled while a turn runs; shows "Compacting…", then the
   before → after numbers); an **Auto-compact** select (Off / 50% / 70% / Custom…); a small sparkline of the last 50
   turns with compaction points marked. For Claude, fetch the breakdown when the popover opens.
3. Hint: when used ≥ 70% of the limit, or the last turn's uncached input was > 50k tokens, show a small dismissible line
   under the ring's popover trigger: "Context is large — compact to save tokens" with the Compact action. Never compact
   on its own unless Auto-compact is set.
4. Chat: a compaction shows as one quiet system line in the conversation ("Context compacted · 412k → 38k").
5. Tests: event mapping; popover renders categories, estimate labels, free space, until-auto-compact; Compact button
   calls the route and shows the result, disabled while running; settings select round trip; hint thresholds and
   dismiss; sparkline points and compaction marks; system line rendering.
   Commands: `pnpm.cmd -r typecheck`; `pnpm.cmd exec vitest run packages/ui/src/test packages/client/src
   apps/desktop/src` (known load-flaky: conversation-motion, cards, shell, canvasFrameHeight, browser widgets — rerun
   alone). If pnpm.cmd is blocked use `node ./node_modules/...`. Report `D:/boxfox-bench/context-app-report.txt`.

## Done
Every item, tests green, report with a section per item and anything not done and why.
