# Brief for Codex (gpt-6.1-sol, high): agent wake-ups and background jobs, backend, 2026-11-18

Repo: `D:\create\BoxFox-Agent-Box`, code in `backend/src/agentbox`. Reviewer: Claude. Do not commit.

## The problem
CLI agents (Claude Code, Codex, Antigravity, OpenCode) run one process per turn
(`cli_agents/runner.py`). An agent often ends a turn with "I'm running the build, I'll check back"
and then nothing happens: its process exits at turn end, so anything it started in the background
dies or is orphaned, and nobody starts another turn. There is no way for a CLI agent to continue
later.

## Hard rules
- No commits, pushes, stashes, resets, branch changes, installs.
- Do not edit `backend/src/agentbox/agent_core/**` or `frontend/**` (the owner's uncommitted work).
  Reading them is fine. Other files with uncommitted changes (`cli_agents/runner.py`,
  `delegation/mcp_bridge.py`, `design_mock/**` …) are Claude's earlier work: extend them, keep those
  changes intact.
- Never read `research_code/`, `.env` or credential files.
- Do not use ports 3100–3102, 5180, 5193, 9339 or the profile `%LOCALAPPDATA%/BoxFox/harness`.
- pytest only with `--basetemp D:/boxfox-pytest-tmp/<name>`.
- Gemini rejects integer enums in tool schemas: only string enums
  (see `tests/unit/test_design_mock.py::test_tool_schemas_only_use_string_enums`; add the same
  guard for the new tools).
- Keep line endings. Tests for everything (`backend/tests/unit/`).

## 1. Harness-owned background jobs (new `cli_agents/jobs.py`)
MCP tools served through `delegation/mcp_bridge.py` to every MCP-capable CLI (same path as the
`design_mock` tools; add names to the allow lists in `cli_config`):

- `run_background {command: string, name?: string, cwd?: string, wake?: "on_exit"|"never"}`
  Starts the command with the platform shell (PowerShell on Windows, `bash -lc` elsewhere, same
  choice as the CLI's own shell tool would make) in the task's workspace (`cwd` must resolve
  inside it). Output goes to `agent-data/jobs/<sid>/<jobId>.log` (cap 5 MB, keep the tail).
  Returns `{jobId, name, logPath}`. Default `wake: "on_exit"`. Use it for builds, installs, test
  runs, deploys; `wake: "never"` for dev servers.
- `job_status {jobId}` → `{state: "running"|"exited", exitCode?, durationMs, tail: string[]}`.
- `job_stop {jobId}` → kills the process tree.
- `wake_me {after_seconds: integer (30–3600, clamp), reason: string}` → `{id, dueAt}`.
- `cancel_wake {id}`.
Respect the permission mode the same way terminal commands are respected for this CLI (look at
how the bridge treats `mode`; in "ask" mode `run_background` asks the owner like other commands
do, if such a path exists; otherwise refuse in read-only/plan modes and allow otherwise. Say which
in the report).
Max 4 running jobs per task, 20 per harness. Jobs and their processes end when the harness stops.

## 2. Wake service (new `cli_agents/wake.py`)
- Pending wakes per session: `timer` (from `wake_me`) and `job` (job exited with `wake: on_exit`).
- When a wake is due: if the session has a turn running or waits on the owner, hold it until the
  turn ends, then deliver. Deliver by calling `CliAgentRunner.submit(sid, {...})` with the last
  route (`config['route']`) and a prompt such as:
  `[BoxFox wake-up] <reason>. Background job "<name>" (<command>) exited with code 0 after 2m 14s.
  Last output:\n<last 40 lines>\nContinue the task from here and tell the owner the result.`
  Several due wakes for one session become one turn.
- Store the turn's user message as normal (the CLI needs it) but emit the `user` event with
  `wake: {id, kind, reason}` so the app can draw it differently.
- Guards: at most 3 wake turns in a row without an owner message (then cancel with
  `by: "limit"` and emit a notice); the owner pressing Stop cancels pending wakes of that session
  (`by: "stop"`; running jobs keep running, their exit no longer wakes); an owner message cancels
  pending **timer** wakes (`by: "owner"`), not job wakes; deleting a session cancels all.
- Persistence: in memory for v1. On harness start, jobs from a previous run are reported as lost
  (no wake). Say so in the report.
- Wire start/stop into the existing runner lifecycle (`stop`, `close`) and server startup
  (find where `CliAgentRunner` is built; do not edit `agent_core/`).

## 3. Events and routes
Session events (`store.emit`):
`job_started {jobId, name, command, cwd, startedAt}`, `job_exited {jobId, exitCode, durationMs,
stopped}`, `wake_scheduled {id, kind, reason, dueAt?, jobId?}`, `wake_cancelled {id, by}`,
`wake_fired {id}`, `wake_missing {turnId, text}`.

Routes (new `api/routes_wake.py`, registered like `routes_design_mock.py`, same auth):
`GET /sessions/{sid}/jobs`, `GET /sessions/{sid}/jobs/{jobId}/log?tail=200` → `{lines}`,
`POST /sessions/{sid}/jobs/{jobId}/stop`, `GET /sessions/{sid}/wakes`,
`POST /sessions/{sid}/wakes` `{afterSeconds, reason}` (owner-made timer wake),
`POST /sessions/{sid}/wakes/{id}/cancel`.

## 4. Telling agents, and catching a missed wake-up
- Add a short `PROMPT_HINT` (in `cli_agents/jobs.py`) appended in `runner.submit` next to the
  other hints when `supports_mcp`: your process ends when your turn ends, so anything you start
  in the background yourself stops too; for builds, installs, tests or deploys longer than about a
  minute use `run_background` (you are woken when it exits); to look again later use `wake_me`;
  never end a turn saying you will check back without one of these. Keep it under 500 characters.
- At turn end in the runner: if the last assistant text says it is waiting / will check back
  (EN + VI phrases: "I'll check back", "running in the background", "once the build finishes",
  "đang chạy", "chờ build", "sẽ kiểm tra lại" …; keep the list small and tested) and the turn
  scheduled no wake and started no job, emit `wake_missing`.

## 5. CLI turns accept images
`runner.submit` refuses `images` today (`CLI_AGENT_ATTACHMENTS_UNSUPPORTED`). The app now sends
browser screenshots. Accept `images` (data URLs) for CLI turns: validate type (png/jpeg/webp/gif)
and size with the same caps the normal turn path uses (`agent_core/attachments.py`, read only),
save each under `agent-data/attachments/<sid>/<turn>-<n>.<ext>`, and append to the turn prompt:
`Attached images (open each with your image/file reading tool):\n- <absolute path>`. Check how
`api/routes_sessions.py` hands `images` to the runner for CLI sessions and make that path work.
Keep refusing other attachment kinds.

## 6. Browser viewport tool schema
In `browser_bridge.py` add `browser_viewport` with
`{width: string enum ["auto","desktop","pane","mobile"]}`: "Lay the page out at a desktop width
(scaled to fit the pane), the pane's own width, or a phone width. Use desktop when a page looks
squeezed or cut off." The desktop app implements the `viewport` tool (another Codex run). Update
`PROMPT_HINT` there only if it lists tools.

## Tests to add
jobs start/exit/log tail/stop/cwd outside workspace refused/limits; wake timer due, held while a
turn runs, merged, limit of 3, cancelled by Stop/owner message; job exit wake prompt text; routes
auth and shapes; `wake_missing` phrases; image save + prompt line + bad type refused; string-enum
guard for new tools; the MCP tool list in `test_delegation_mcp.py`.

Run: `backend/tests/unit/test_cli_agents*.py`, `test_delegation*.py`, `test_design_mock*.py`, and
your new files, with `--basetemp D:/boxfox-pytest-tmp/wake`.

## Report
Changed files, decisions you made where this brief left a choice, what is not done or not
verified, and the pytest summary lines.
