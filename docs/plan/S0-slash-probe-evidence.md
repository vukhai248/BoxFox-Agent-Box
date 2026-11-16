# S0 Slash Command Probe & Plan Verification Evidence

Date: 2026-11-16
Implementer: Hydro 4
CLI Versions Verified: Claude Code `2.1.310`, `codex-cli 0.160.0`, Antigravity `1.5.9`, OpenCode `v2.0.32`
Baseline Checks Recorded:
- Backend: `python -m pytest backend/tests/unit/test_cli_lock_terminal.py -q --basetemp D:/boxfox-pytest-tmp/slash-p0` → **7 passed in 3.79s**
- App (`D:\create\BoxFox-App`): `pnpm typecheck` → **passed across all 5 workspace projects** (`@boxfox/protocol`, `@boxfox/client`, `@boxfox/ui`, web, desktop)

---

## 0.1 Codebase Fact Verification

| Question / Known Fact | `file:line` or Command | Result | Consequence for Design |
|---|---|---|---|
| BoxFox `CommandRegistry`: built-ins, skill aliases, `custom_commands` table with `revision`, `list()` shape `{slug, description, kind, enabled, skillId?, reason?}` | `D:\create\BoxFox-Agent-Box\backend\src\agentbox\skills\commands.py:24-26, 86, 113-129` | **Confirmed (with minor detail):** `builtin` rows omit `skillId`/`reason`; `skill` rows include `skillId` and `reason` (`'adapter_unavailable'` or `''`); `custom` rows merge `template, skills, role, executor, enabled, revision` with `kind='custom'`. | In Part 1, `packages/client/src/harness/commands.ts` must normalize heterogeneous `list()` rows (`slug` -> `id`/`name`, optional `skillId`/`reason`) into `CommandEntry` without assuming `reason` or `skillId` on all rows. |
| Command HTTP routes (`GET/POST /api/agent/commands`, `POST /api/agent/commands/resolve`, `PUT/DELETE /api/agent/commands/{slug}`) | `D:\create\BoxFox-Agent-Box\backend\src\agentbox\api\server.py:732-736`, `api\routes_settings.py:244-257` | **Confirmed:** `GET /api/agent/commands` returns `{"commands": runtime.commands.list(), "custom": runtime.commands.custom()}`. `DELETE` expects JSON body `{"revision": ...}`. | Part 1 needs no backend route changes. Part 2 adds optional `?session=<sid>` query support while preserving the legacy response shape when `session` is omitted. |
| CLI turns bypass `CommandRegistry.resolve` | `D:\create\BoxFox-Agent-Box\backend\src\agentbox\api\routes_sessions.py:140-142`, `skills\runtime_commands.py:63` | **Confirmed:** `if cli_route(body, current['config']) is not None:` routes straight to `runner_for(runtime).submit(sid, body)`. `CliRunner.submit` never calls `CommandRegistry.resolve`. | Any `/plan`, `/btw`, `/help`, etc. typed in a CLI task reaches the CLI verbatim as plain text unless intercepted/blocked in the UI or `CliRunner`. |
| `CliRunner` appends BoxFox hints after user prompt | `D:\create\BoxFox-Agent-Box\backend\src\agentbox\cli_agents\runner.py:237-250` | **Confirmed:** `turn_prompt = prompt`, then appends `\n\nTo hand work to another agent, use the BoxFox delegate_task tool. ` + `todos.PROMPT_HINT`, optional `browser_bridge.PROMPT_HINT`, optional `desktop_bridge.PROMPT_HINT`, and `\n\n` + `pull_requests.descriptions.NOTICE` in PR mode. **Extra catch in App:** `Composer.tsx:210-212, 388` also prepends `PLAN_MODE_PREFIX` (`withPlanMode`) in front of `value` when UI Plan mode is toggled on. | Both `runner.py` (do not append hints on `prompt`-kind slash command turns) AND `Composer.tsx` (do not prepend `withPlanMode` / `withWebElements` prose before a slash command) must avoid mutating `/` command turns. |
| Claude Code invocation flags and `system/init` parsing | `D:\create\BoxFox-Agent-Box\backend\src\agentbox\cli_agents\adapters.py:273-285, 305-308` | **Confirmed + Expanded:** Runs `claude -p --output-format stream-json --verbose --include-partial-messages --permission-mode <level> ...`. `ClaudeAdapter.feed` keeps only `session_id` and `model` from `system/init`. **Also verified:** `adapters.py:329-393` parses synthetic local-command `assistant` events (`model: "<synthetic>"`, `local_command_run` / `local_command_outcome`) as ordinary assistant messages! | Part 2 must capture `slash_commands`, `skills`, and `terminal_slash_commands` from `init`, and emit `system_note` (not `assistant_delta`) when `local_command_run` / `local_command_outcome` is present (and not `is_api_error_message`). |
| CLI interactive terminal open requirements | `D:\create\BoxFox-Agent-Box\backend\src\agentbox\cli_agents\runner.py:558-573, 623`, `api\routes_sessions.py:160-177`, `packages\ui\src\components\conversation\CliTerminal.tsx:15, 35`, `ShellTerminal.tsx:105-128` | **Confirmed + Gaps found:** Requires existing CLI session (`cliAgentState.sessions[locked]`, else `409 CLI_TERMINAL_NO_SESSION`) and no active turn (`409 SESSION_BUSY`). Supported only for `claude` and `codex` (desktop only: `!transport.terminal` hides it on web). Currently `open_terminal` and `ShellTerminal` have **no** pre-typing (`initialInput`) support. | Part 2 needs `initialInput` support in `CliTerminalPane` / `ShellTerminal` (writing after PTY starts without `\r`), plus clear UI handling when no CLI session exists yet, when a turn is running, or when running in web mode (`!transport.terminal`). |
| CLI turns accept text only (no attachments) | `D:\create\BoxFox-Agent-Box\backend\src\agentbox\cli_agents\runner.py:175-176` | **Confirmed:** Rejects non-empty `image`, `images`, or `attachments` with `CLI_AGENT_ATTACHMENTS_UNSUPPORTED`. | No change needed; app-level `/attach` should be marked unavailable on CLI tasks. |
| Composer `+` menu (`ComposerMenu`) and key handling (`onKeyDown`), no `/` trigger | `D:\create\BoxFox-App\packages\ui\src\components\conversation\Composer.tsx:94-101, 291-301, 400-433, 559-607`, `ComposerMenu.tsx:67-178` | **Confirmed + Caveat:** No `/` trigger exists. `@` mentions use a custom `<ul role="listbox">` so focus stays in `<textarea>`. `ComposerMenu` auto-focuses its own `<input>` (`filter=true`) or `<div>` (`filter=false`), uses plain `.includes` filtering, and closes on `Tab`. | `SlashMenu` cannot naively mount default `ComposerMenu` because typing `/com...` requires keeping focus in the `<textarea>`, ranking by `fuzzyMatch`, and using `Tab` to complete the command name. Reuse `useComposerPopover`, `useNativeOverlayGuard`, `fuzzy.ts`, and `ComposerMenu` row styling tokens (or add a non-stealing controlled mode to `ComposerMenu`). |
| Ctrl+K palette uses its own command list + `fuzzy.ts` | `D:\create\BoxFox-App\packages\ui\src\components\palette\commands.tsx:69-276`, `CommandPalette.tsx:37-78`, `fuzzy.ts:86-104` | **Confirmed:** `usePaletteCommands()` builds hardcoded action, task, project, workbench view, and settings lists; `fuzzyMatch` is already modular in `fuzzy.ts`. | Extract shared app-level `CommandContribution` definitions into `packages/ui/src/state/commandStore.ts` so both `usePaletteCommands()` and `SlashMenu` read one registry. |
| Local CLI versions (`claude`, `codex`, plus `agy`, `opencode`) | `claude --version`, `codex --version`, `agy --version`, `opencode --version` | **Confirmed:** `2.1.310 (Claude Code)`, `codex-cli 0.160.0`, `agy 1.5.9`, `opencode v2.0.32`. | Matches target static table version `2.1.310`. |

---

## 0.2 Real Claude Code CLI Probes (`claude-haiku-5-5` only)

Throwaway folders used: `D:\boxfox-bench\slash\probe\clean` and `D:\boxfox-bench\slash\probe\proj`.

| # | Question | Command Run | Observed Result | Consequence for Design |
|---|---|---|---|---|
| 1 | With BoxFox's exact flags, does `system/init` carry `slash_commands` and `skills`? | `"/context" \| claude -p --output-format stream-json --verbose --include-partial-messages --permission-mode plan --model claude-haiku-5-5 --disallowedTools WebFetch,WebSearch` (and clean-env run in `proj`) | **Yes.** `system/init` carries `slash_commands` (string[]), `skills` (string[]), **and `terminal_slash_commands`** (`["doctor","color","focus","reload-plugins"]`), plus `plugins`, `mcp_servers`, `agents`, `claude_code_version` (`"2.1.310"`). Note `hook_started`/`hook_response` (`SessionStart`) may appear before `system/init`. Scrubbed fixtures saved in `claude_init_clean.json` and `claude_init_project_mcp.json`. | `ClaudeAdapter` only needs `type == "system" and subtype == "init"`; it should ignore preceding `hook_*` events and capture `slash_commands`, `skills`, and `terminal_slash_commands`. Note `init` includes internal entries (`__remote-workflow`, `workflow-launch-exec`) and `anthropic-skills:*` synced skills. |
| 2 | Can the list be obtained without spending a model turn? Report tokens spent. | `"/context" \| claude -p --output-format stream-json --verbose --include-partial-messages --permission-mode plan --model claude-haiku-5-5 --disallowedTools WebFetch,WebSearch` | **Yes, 0 model tokens spent** (`num_turns: 0`, `duration_api_ms: 0`, `total_cost_usd: 0`, `input_tokens: 0`, `output_tokens: 0`, `cache_creation_input_tokens: 0`, `cache_read_input_tokens: 0`, `modelUsage: {}`). Same for `/model` (`0` tokens) and `/theme` (`0` tokens). **However**, full process startup + MCP/hook init took **1.8 s – 9.8 s** (`duration_ms` after init was ~270–780 ms, startup phases `input_ready_ms` 1.0–9.5 s). | Never block opening the `/` menu on a cold `claude -p /context` spawn. Serve static table + disk scan immediately before turn 1, then merge live `init` after the first turn (or optional async background/Settings refresh). |
| 3 | Which built-in Claude Code commands are missing from `slash_commands` (interactive only)? | Compared `claude_init_clean.json` (`slash_commands`, `skills`, `terminal_slash_commands`) against `code.claude.com/docs/en/commands.md` + tested `/theme`, `/model`, `/doctor` | **43 built-ins missing from `init.slash_commands`:** `add-dir`, `branch`/`fork`, `btw`, `bug`/`feedback`, `copy`, `cost`, `desktop`/`app`, `diff`, `exit`/`quit`, `export`, `help`, `hooks`, `ide`, `install-github-app`, `keybindings`, `login`, `logout`, `memory`, `mobile`, `passes`, `permissions`, `plan`, `plugin`, `pr-comments`, `privacy-settings`, `release-notes`, `remote-control`/`rc`, `resume`/`continue`, `review`, `rewind`, `sandbox`, `stats`, `status`, `statusline`, `stickers`, `tasks`, `terminal-setup`, `theme`, `todos`, `upgrade`, `vim`, `voice`, `worktree`. Meanwhile `clear`, `compact`, `config`, `context`, `model`, `agents`, `mcp`, `effort`, `fast`, `usage`, `extra-usage`, `usage-credits`, and `terminal_slash_commands` (`doctor`, `color`, `focus`, `reload-plugins`) **are** in `slash_commands`. Note `/doctor` (in `terminal_slash_commands` + `init.skills`) tried a model turn (`status: requesting`) rather than returning `unavailable_headless`. | Static table (`claude.json`) is the **only** source for the ~43 interactive/mapped built-ins and must also override `run` kind for `clear`, `model`, `config`, `mcp`, `usage`, `doctor`, `color`, `focus`, `reload-plugins` even though they appear in `init.slash_commands`. |
| 4 | Send a command with BoxFox appended hints (`runner.py:237-250`): do hints leak into args? | (a) No-arg built-in: `"/context\n\nTo hand work to another agent..."` (`clean`); (b) Arg built-in: `"/rename my-probe-name\n\nTo hand work to another agent..."` (`clean`); (c) Arg project cmd: `"/probe-echo hello world\n\nTo hand work..."` (`proj`) | **(a) & (b) Proved leakage (`0` tokens):** In `/context` + hints, `local_command_run.args` received the entire BoxFox hint block (ignored by `/context`). In `/rename my-probe-name` + hints, `local_command_run.args` received `"my-probe-name\n\nTo hand work..."` and `session_title_changed.title` became `"my-probe-name To hand work to another agent, use the BoxFox delegate_task tool."`. **(c) Unfinished (429):** `/probe-echo` expanded and attempted an API turn (`status: requesting`), hitting the owner's 5-hour account limit (`429 usage_limit_reached`) before model reply. | **Confirmed bug:** `CliRunner.submit` (`runner.py:237-250`) **must not** append BoxFox hints or PR notice when the prompt is a CLI `prompt`-kind slash command. Saved fixture `claude_local_rename_with_hints_stream.jsonl`. |
| 5 | What does the stream look like for a command returning without a model turn? | `"/theme" \| claude -p --output-format stream-json --verbose ...` (plus `/context`, `/model`, `/rename`) | Emits: (1) `system/init`, (2) `assistant` with `message.model: "<synthetic>"`, `local_command_source: "<local-command-stdout>..."`, and either `local_command_outcome: {"kind": "unavailable_headless"}` (`/theme`) or `local_command_run: {"command": "...", "args": "..."}` (`/context`, `/model`, `/rename`), and (3) `result` with `subtype: "success", is_error: false, num_turns: 0, duration_api_ms: 0, total_cost_usd: 0, usage: {all 0}`. Note API errors (`429`) also use `model: "<synthetic>"` but set `is_api_error_message: true` and `is_error: true`. | `ClaudeAdapter.feed` must detect `local_command_run` or `local_command_outcome` or `local_command_source` (when `not is_api_error_message`) and emit `system_note` instead of `assistant_delta`/`assistant`. Saved fixtures `claude_unavailable_headless_stream.jsonl`, `claude_local_context_stream.jsonl`, `claude_local_model_stream.jsonl`. |
| 6 | Do `.claude/commands/*.md`, `.claude/skills/*/SKILL.md`, and MCP prompts show up in `slash_commands`? | In `D:\boxfox-bench\slash\probe\proj` (`.claude/commands/probe-echo.md`, `.claude/skills/probe-skill/SKILL.md`, `.claude/skills/probe-hidden/SKILL.md` with `user-invocable: false`) + `--mcp-config mcp.json` (`probe-mcp` with `probe-prompt`), ran `/context` | **Yes:** `slash_commands` contained `"probe-skill"`, `"probe-echo"`, and `"mcp__probe-mcp__probe-prompt"` (plus user plugins `superpowers:*`, `ui-ux-pro-max:*`, synced `anthropic-skills:*`). `skills` contained `"probe-skill"` (not `probe-echo`, not MCP prompts). `"probe-hidden"` (`user-invocable: false`) was excluded from both `slash_commands` and `skills`. *(Note: inside sandbox, `scandir` on `proj\.claude\commands` failed with `EPERM`; outside sandbox it worked immediately without needing `--setting-sources`.)* | Disk scanner in Part 2 must read frontmatter of `.claude/commands/**/*.md` and `.claude/skills/*/SKILL.md` (both project and user) and skip `user-invocable: false`. MCP prompts use `mcp__<server>__<prompt>` in `slash_commands` and come from live `init` (and note: `--mcp-config` dynamic servers like BoxFox's own server or user MCP servers appear here). |

---

## 0.3 BoxFox Commands & App-Level Actions per Engine

### 3a. Existing `BUILTINS` (`skills/commands.py:14-26`) + Aliases + Custom Commands

| Command | `file:line` | Native-Agent Task | CLI Task (Today & Part 1/2 Plan) | Consequence |
|---|---|---|---|---|
| `help` | `commands.py:24`, `runtime_commands.py:187-188` | Works (`control` -> lists enabled BoxFox commands, emits `assistant` with `control: True`). | **Does not work** (`routes_sessions.py:140` sends `/help` to CLI; missing in Claude `init.slash_commands` so Claude `-p` treats it as plain text). | Show dimmed in CLI tasks in Part 1 (`Available in native tasks only`) unless implemented via BoxFox UI/handler later. |
| `skills` | `commands.py:24`, `runtime_commands.py:189-190` | Works (`control` -> lists Hermes `SkillCatalog` readiness). | **Does not work** (Hermes skills are native-only; CLI does not load them). | Show dimmed in CLI tasks (`Available in native tasks only`). |
| `agents` | `commands.py:24`, `runtime_commands.py:191-192` | Works (`control` -> queries `sessions WHERE parent_id=?`). | **Does not work** via `CliRunner` (goes to CLI; **clashes** with Claude `/agents` in `init.slash_commands`). | In CLI tasks, show BoxFox `/agents` dimmed (`Available in native tasks only`) and in Part 2 show Claude's `/agents` separately with `cli` source label. |
| `status` | `commands.py:24`, `runtime_commands.py:193-197` | Works (`control` -> returns JSON status + token estimate). | **Does not work** via `CliRunner` (goes to CLI; Claude `/status` is interactive-only). | Show BoxFox `/status` dimmed in CLI tasks; in Part 2 show Claude `/status` (`terminal`). |
| `context` | `commands.py:24`, `runtime_commands.py:193-197` | Works (`control` -> returns JSON context estimate). | **Does not work for BoxFox** (goes to CLI; **clashes** with Claude `/context`). | Show BoxFox `/context` dimmed in CLI tasks; in Part 2 show Claude `/context` (`prompt`). |
| `compact` | `commands.py:25`, `runtime_commands.py:120-186` | Works (`control` -> runs `ContextCompressor.compact`). | **Does not work for BoxFox** (CLI owns its own context; **clashes** with Claude `/compact`). | Show BoxFox `/compact` dimmed in CLI tasks; in Part 2 show Claude `/compact` (`prompt`). |
| `stop` | `commands.py:25`, `runtime_commands.py:82, 117-119` | Works (`control` -> `self.stop(sid)`, allowed while busy). | **Prompt path fails** (`SESSION_BUSY`), **BUT app-level action works** via `POST /api/agent/sessions/{sid}/stop` (`routes_sessions.py:179-185` -> `runner.stop(sid)`). | Wire `/stop` as an app-level `CommandContribution` (`app.stop()`, enabled when `busy`) so `/stop` works in **both** native and CLI tasks in Part 1. |
| `btw` | `commands.py:26, 200-212`, `runtime_commands.py:79-108, 268-269` | Works (`message`, `reason='btw_command'`; steers if busy, runs brief side-question if idle). | **Does not work** (CLI skips `CommandRegistry`, `CliRunner` has no steer queue, and Claude `/btw` is absent from `init.slash_commands`). | Show dimmed in CLI tasks (`Available in native tasks only`) and block/warn if reserved by Q2 rather than sending literal `/btw` to CLI. |
| `plan` | `commands.py:26, 213-217`, `runtime_commands.py:204-223` | Works (`mode` -> Work Graph intent or `plan_workflow`). | **Does not work** (`CliRunner` ignores `plan_workflow` and Work Graph; Claude `/plan` is absent from `init.slash_commands`). | Show dimmed in CLI tasks (`Available in native tasks only`). *(Note: UI Plan mode chip is separate in `Composer`, and `withPlanMode` shouldn't break CLI commands.)* |
| `research`, `design` | `commands.py:26, 218-238`, `runtime_commands.py:458-551` | Works (`mode` when available / Work Graph, else `task` role `research`/`design`). | **Does not work** (`CliRunner` has no mode state or `agent_core` roles; note Claude also has a built-in skill `design`). | Show BoxFox `/research` & `/design` dimmed in CLI tasks; in Part 2 show Claude's `/design` skill separately by `id`. |
| `explore`, `plan-review`, `build`, `debug`, `review`, `simplify`, `research-review`, `test` (`ROLE_COMMANDS`) | `commands.py:14-23, 239-241`, `runtime_commands.py:614-693` | Works (`task` -> spawns native subagent child with role + `MISSING_TASK` check). | **Does not work** (CLI tasks don't spawn BoxFox native role turns via `/role`). | Show dimmed in CLI tasks (`Available in native tasks only`). |
| `skill`, plus all `aliases()` | `commands.py:113-119, 249-257` | Works (`task` -> Hermes skill child; `codex`/`opencode` disabled with `adapter_unavailable`). | **Does not work** (Hermes skill catalog is native-only). | Show dimmed in CLI tasks (`Available in native tasks only`). |
| `claude-code` | `commands.py:25, 242-248`, `runtime_commands.py:628-638` | Works **only in Docker mode** (`UNSUPPORTED_IN_HOST_MODE` in host mode). | **Does not work** (CLI task already runs in host mode directly). | Show dimmed in CLI tasks (and in host-mode native tasks if detectable). |
| `claude-design` | `commands.py:25, 242-248`, `runtime_commands.py:624` | Works (`task`, orchestrator -> sequential `design`/`build`/`testing` native children). | **Does not work** (native-only workflow). | Show dimmed in CLI tasks. |
| `custom` (`custom_commands` table) | `commands.py:110-111, 148-176, 264-266` | Works (`task`, expands `$ARGUMENTS`). | **Does not work today** (skips `CommandRegistry` in `routes_sessions.py:140`; S4 adds BoxFox-side expansion). | Show dimmed in CLI tasks in Part 1 (`Custom commands on CLI tasks arrive in S4`). |

### 3b. App-Level Actions Usable as `/` Commands in a CLI Task (Zero Backend Changes)

| Slash Name | Mapped App Action | `file:line` | When Available | Notes / Conflict Check |
|---|---|---|---|---|
| `/new` | `app.getState().newTask()` | `appStore.ts:350`, `palette/commands.tsx:95` | Always | Starts a new task. In Part 2, Claude `/clear` also maps here (`Q4`). |
| `/stop` | `app.getState().stop()` | `appStore.ts:409`, `palette/commands.tsx:209` | Selected task `busy` (`running` or `waiting`) | Calls `POST /api/agent/sessions/{sid}/stop` -> `runner.stop(sid)`. |
| `/terminal` | `transport.openCliTerminal(sessionId, picked)` + `cliTerminalStore.open` | `CliTerminal.tsx:29-58` | Desktop (`transport.terminal`), `lockedCli` in `{claude, codex}`, idle, CLI session exists | Opens interactive CLI terminal on same session. |
| `/model` | Focus/open `ModelPicker` | `ComposerControls.tsx:212-352` | Always (when composer enabled) | Part 2 maps Claude `/model` here (`mapped`). |
| `/permissions` | Focus/open `PermissionChip` | `ComposerControls.tsx:138-188` | Always (when composer enabled) | Part 2 maps Claude `/permissions` here (`mapped`). |
| `/settings [section]` | `app.getState().openSettings(section)` | `appStore.ts:507`, `settingsIndex.ts:7-22` | Always | Opens Settings modal (e.g. `models`, `machines`, `plugins`). |
| `/history` | `openHistorySearch(app)` | `palette/commands.tsx:136-143` | `Boolean(transport.work)` | Searches past tasks; Part 2 can also map `/resume` here or to task switcher. |
| `/open-folder` | `app.getState().openFolder()` | `appStore.ts:480`, `palette/commands.tsx:106` | Always | Opens folder picker for new project. |
| `/sidebar`, `/workbench` | `layout.toggleSidebar()`, `workbench.toggle(...)` | `palette/commands.tsx:110-132` | Always (Tasks space) | Toggles side panels. |
| Workbench views (`/approvals`, `/tasks`, `/plan`, `/outputs`, `/work-graph`, `/research`, `/subagents`, `/decisions`, `/changes`, `/diff`, `/files`, `/pull-requests`, `/browser`, `/canvas`, `/leases`, `/audit`, `/shell`) | `workbench.getState().openView(taskKey(selectedId), viewId)` | `workbenchStore.ts:56-79`, `palette/commands.tsx:245-259` | Tasks space (`system-log` dev only) | `/changes` (alias `/diff`), `/tasks` (`/todos`), `/subagents` (`/tasks`), `/files`, `/browser`, `/pull-requests`, etc. all work in CLI tasks with no backend changes. |

---

## 0.4 Plan Review (Sections 3–5 & Open Questions Q1–Q5)

### 4a. Contradictions, Missing Pieces, and Minimal Fixes (Most Important First)

| Priority | Plan Section | What Code or Probe Contradicts / Misses | Smallest Change to the Plan |
|---|---|---|---|
| **1 (Critical)** | §3.3, §5 S2 (`Composer.tsx:388`) | **Frontend prefix leak:** `Composer.tsx:388` wraps every send with `withPlanMode(withWebElements(value, picked), planMode)`, prepending `"Plan mode: ...\n\n"` *before* `/command`. Even if `runner.py` strips trailing hints, `/` is no longer at index 0! | In `Composer.tsx` (Part 2, or Part 1 when sending a structured command token), do not prepend `PLAN_MODE_PREFIX` or `withWebElements` prose when submitting a CLI `prompt` slash command. |
| **2 (Critical)** | §3.3, §5 S2 (`adapters.py:329-393`, `translate.ts:455`, `protocol/src/index.ts`) | **No-model-turn stream & missing `system_note` event:** Claude Code 2.1.310 emits 0-token local results (`/context`, `/model`, `/rename`, `/theme`) as `assistant` (`model: "<synthetic>"`, `local_command_source`, and `local_command_run` or `local_command_outcome`) + `result` (`num_turns: 0, duration_api_ms: 0`). Today `ClaudeAdapter.feed` emits `assistant_delta`, AND `protocol`/`translate.ts`/`projection.ts` have **no** `system.note` event type (`notice` only handles `UPSTREAM_RETRY`). Also API error `429` uses `model: "<synthetic>"` with `is_api_error_message: true`. | In `ClaudeAdapter.feed`, detect `local_command_run` / `local_command_outcome` / `local_command_source` (when `not is_api_error_message`) and emit `('system_note', {'text': ..., 'command': ...})`. Add `system_note` -> `system.note` in `protocol`, `translate.ts`, `projection.ts`, and `Messages.tsx`. |
| **3 (High)** | §3.3, §5 S2 (`runner.py:237-250`) | **Hint leakage confirmed:** Probes `/context` and `/rename my-probe-name` proved appended BoxFox hints land verbatim inside `local_command_run.args` (and `/rename` saved the delegate hint as part of the session title!). | In `runner.py:239-250`, skip appending delegate/todo/browser/desktop hints and PR notice when the turn is a CLI `prompt` slash command (pass structured `command` metadata or match leading `/` prompt commands). |
| **4 (High)** | §2.1, §3.2, §5 S0/S2 (`claude_init_*.json`) | **`init` latency & extra fields:** Cold `claude -p /context` costs 0 tokens but takes **1.8–9.8 s** (hooks + MCP dial) and returns `terminal_slash_commands`, `anthropic-skills:*` synced skills, and internal `__*` commands (`__remote-workflow`, `workflow-launch-exec`) alongside user/project/plugin entries. | Never run `claude -p /context` synchronously when opening `/`. Serve static table + disk scan immediately before turn 1; cache/merge `init` after the first real turn (plus optional manual Refresh). Suppress internal `__*` names in `cli_agents/commands.py`, and use `terminal_slash_commands` to flag terminal-only commands. |
| **5 (High)** | §3.3, §5 S2 (`ShellTerminal.tsx:105`, `CliTerminal.tsx:35`, `runner.py:569`) | **`terminal` run kind gaps:** (a) `CliTerminalPane`/`ShellTerminal` has no `initialInput` to pre-type `/cmd`; (b) `!transport.terminal` on Web hides terminal completely; (c) before turn 1, `open_terminal` returns `409 CLI_TERMINAL_NO_SESSION` and `CliTerminalToggle` doesn't even know `lockedCli`. | Add `initialInput?: string` to `CliTerminalPane`/`ShellTerminal` (write to PTY after first output / small ready delay, without `\r`). In `SlashMenu`, mark `terminal` commands disabled/annotated when `!transport.terminal`, or show the Brief's inline explanation when no CLI session exists yet or a turn is running. |
| **6 (Medium)** | §3.7 (`ComposerMenu.tsx:67-178`, `Composer.tsx:571`) | **`ComposerMenu` focus/filtering mismatch:** `ComposerMenu` steals focus into its filter `<input>` or list `<div>`, filters with `.includes` (unranked), and closes on `Tab`. `SlashMenu` needs focus to stay in `<textarea>`, fuzzy rank with `fuzzy.ts`, and `Tab`-complete the command name. | Do not mount `ComposerMenu` as an autofocusing modal; build `SlashMenu` on `useComposerPopover`, `useNativeOverlayGuard`, `fuzzy.ts`, and `ComposerMenu`'s visual classes/markup (or add a passive/controlled listbox mode to `ComposerMenu`). |
| **7 (Medium)** | §3.4, §5 S1/S2 (`routes_sessions.py:140`) | **Reserved hand-typed names in CLI tasks:** Plan §3.4 says hand-typed `btw`, `stop`, `plan`, `research`, `design` are handled by BoxFox. In a CLI task today, only `/stop` works; `/btw`, `/plan`, `/research`, `/design` cannot run on CLI sessions and are also missing from Claude `init.slash_commands` (except skill `design`). | For Part 1 & Part 2, keep `btw`, `plan`, `research`, `design` blocked/explained in CLI tasks if hand-typed (never forward them to Claude `-p` as raw prose), while `/stop` runs `app.stop()`. Picking Claude's `/design` skill from the menu uses its structured `id`. |
| **8 (Medium)** | §3.1, §3.6, §4 (`routes_settings.py:246`, `palette/commands.tsx`) | **Contract & shared registry shape:** Existing `GET /api/agent/commands` returns `{commands: [...], custom: [...]}` using `slug`/`kind`/`enabled`, while `usePaletteCommands()` mixes static app actions with dynamic `sessions`/`projects`/`views`/`settings` items. | In Part 1, keep `GET /api/agent/commands` unchanged and map its rows in `packages/client/src/harness/commands.ts` (`id = "boxfox:" + slug`, etc.). In `commandStore.ts`, keep app `CommandContribution` entries as data read by both `SlashMenu` and `usePaletteCommands()` (which merges them with dynamic task/project rows). |
| **9 (Low)** | §2.1, §3.2 (`probe-hidden/SKILL.md`) | **Frontmatter `user-invocable: false`:** Confirmed in probe 0.2 #6 (`probe-hidden` excluded from `init.slash_commands` and `init.skills`). Also `/clear`, `/model`, `/config` *are* in `init.slash_commands` even though Plan §2.1 treats interactive/mapped commands uniformly. | Disk scanner in Part 2 must parse YAML frontmatter and skip `user-invocable: false`. Static table (`claude.json`) overrides `run` kind for `clear`/`model`/`config`/`mcp`/`usage`/`doctor`/`color`/`focus`/`reload-plugins`. |

### 4b. Open Questions Q1–Q5 (Plan §7) Impact on Parts 1–2

| # | Question | Plan Recommended Default | Changes Parts 1–2? | Exact Effect on Build |
|---|---|---|---|---|
| **Q1** | Show interactive-only CLI commands via `terminal`/`mapped`, or hide them? | **Show all**, with `run: "terminal"` or `run: "mapped"`. | **Yes (Part 2)** | Determines whether ~43 interactive-only entries + `terminal_slash_commands` appear in `claude.json` and whether `ShellTerminal` needs `initialInput` pre-typing. |
| **Q2** | Which names does BoxFox reserve when hand-typed? | `btw`, `stop`, `plan`, `research`, `design` (+ future top-level commands); all others go to CLI. | **Yes (Part 2)** | Determines the reserved-name check on hand-typed `/name` in CLI tasks (note `design` collides with Claude's built-in `design` skill, and `/btw`/`/plan`/`/research`/`/design` cannot execute in CLI tasks yet). |
| **Q3** | Where are custom commands stored? | BoxFox SQLite DB (`custom_commands` table, global or project scope). | **No** (S4 out of scope) | Part 1/2 only reads existing `GET /api/agent/commands` rows. |
| **Q4** | Does `/clear` create a new BoxFox task (`mapped`), or wipe the CLI's context (`prompt`)? | **`mapped` (create a new BoxFox task)**, keeping BoxFox session store as source of truth. | **Yes (Part 2)** | Determines `clear` row in `claude.json` (`run: "mapped", mappedTo: "new-task"` vs `run: "prompt"`). |
| **Q5** | Trigger `/` menu anywhere mid-message, or only at start of message? | **Start of message only** (character 0). | **Yes (Part 1)** | Matches Brief Part 1 #4 (`/` as first character of message). |

---

## 0.5 Proposed Static Table of Claude Code Built-ins (`2.1.310`)

Legend:
- `Source`: **Init** = present in `system/init.slash_commands`; **Init+Skill** = present in both `slash_commands` and `skills`; **Init+Term** = present in `slash_commands` and `terminal_slash_commands`; **Missing** = absent from `system/init.slash_commands` (from official docs `commands.md`).
- `Tested?`: **Tested** = executed against real Claude Code `2.1.310` in Part 0; **Untested** = not invoked against real CLI in Part 0 (descriptions/run kinds inferred from docs and `init`).

| `name` | `description` | `argumentHint` | `run` (`mappedTo`) | Source in `2.1.310` | Tested? |
|---|---|---|---|---|---|
| `add-dir` | Add an additional working directory to the session | `<path>` | `terminal` | Missing | Untested |
| `advisor` | Configure or ask the advisor model for guidance | `[question]` | `prompt` | Init | Untested |
| `agents` | Manage custom subagent definitions | `—` | `terminal` | Init | Untested |
| `auto-mode-setup` | Configure auto-mode permission classifier | `—` | `terminal` | Init | Untested |
| `autocompact` | Configure automatic context compaction | `[on\|off]` | `prompt` | Init | Untested |
| `batch` | Run a change in parallel across many files | `<instruction>` | `prompt` | Init+Skill | Untested |
| `branch` | Branch or fork the current conversation | `[name]` | `terminal` | Missing | Untested |
| `btw` | Ask a side question without adding to main history | `<question>` | `terminal` | Missing | Untested |
| `bug` | Report a bug or send feedback to Anthropic | `[message]` | `terminal` | Missing | Untested |
| `claude-api` | Build with the Claude API or Anthropic SDK | `[question]` | `prompt` | Init+Skill | Untested |
| `clear` | Clear conversation and start a fresh task | `—` | `mapped` (`new-task`) | Init | Untested |
| `code-review` | Review current code changes or a pull request | `[target]` | `prompt` | Init+Skill | Untested |
| `color` | Change the terminal prompt bar color | `[color]` | `terminal` | Init+Term | Untested |
| `compact` | Summarize conversation history to free context space | `[instructions]` | `prompt` | Init | Untested |
| `config` | Open Claude Code configuration settings | `—` | `terminal` | Init | Untested |
| `context` | Show current context window token breakdown | `—` | `prompt` | Init | **Tested** (`0` tokens, `local_command_run`) |
| `copy` | Copy the last reply or code block to clipboard | `—` | `terminal` | Missing | Untested |
| `cost` | Show token usage and cost for this session | `—` | `terminal` | Missing | Untested |
| `dataviz` | Create data visualizations and charts | `<request>` | `prompt` | Init+Skill | Untested |
| `debug` | Diagnose and fix bugs in the project | `[issue]` | `prompt` | Init+Skill | Untested |
| `design` | Run Claude's built-in design skill | `[request]` | `prompt` | Init+Skill | Untested |
| `design-sync` | Synchronize design specs or tokens | `[request]` | `prompt` | Init+Skill | Untested |
| `desktop` | Continue the session in the Claude Desktop app | `—` | `terminal` | Missing | Untested |
| `diff` | View uncommitted code changes | `—` | `mapped` (`workbench:changes`) | Missing | Untested |
| `doctor` | Check Claude Code installation and config health | `—` | `terminal` | Init+Skill+Term | **Tested** (`-p` hit model turn -> `429`) |
| `effort` | Set model reasoning effort level | `[level]` | `mapped` (`composer:model`) | Init | Untested |
| `exit` | Exit the interactive Claude CLI session | `—` | `terminal` | Missing | Untested |
| `export` | Export conversation transcript to file or clipboard | `[filename]` | `terminal` | Missing | Untested |
| `extra-usage` | Check or manage extra usage settings | `—` | `terminal` | Init | Untested |
| `fast` | Toggle fast inference mode | `[on\|off]` | `terminal` | Init | Untested |
| `feedback` | Send feedback about Claude Code | `[message]` | `terminal` | Missing | Untested |
| `fewer-permission-prompts` | Suggest allow rules to cut permission prompts | `—` | `prompt` | Init+Skill | Untested |
| `focus` | Toggle focus layout in the terminal UI | `—` | `terminal` | Init+Term | Untested |
| `fork` | Fork the current conversation into a new branch | `[name]` | `terminal` | Missing | Untested |
| `heapdump` | Save a memory heap snapshot for diagnostics | `—` | `prompt` | Init | Untested |
| `help` | Show Claude Code built-in commands help | `—` | `terminal` | Missing | Untested |
| `hooks` | View or configure lifecycle hooks | `—` | `terminal` | Missing | Untested |
| `ide` | Connect or inspect IDE integrations | `—` | `terminal` | Missing | Untested |
| `import` | Import configuration from another coding CLI | `[source]` | `terminal` | Init | Untested |
| `init` | Generate a starter CLAUDE.md for this repository | `—` | `prompt` | Init | Untested |
| `insights` | Generate an activity report across recent sessions | `—` | `prompt` | Init | Untested |
| `install-github-app` | Set up Claude GitHub Actions integration | `—` | `terminal` | Missing | Untested |
| `keybindings` | View or customize terminal keybindings | `—` | `terminal` | Missing | Untested |
| `login` | Sign in to your Claude account | `—` | `terminal` | Missing | Untested |
| `logout` | Sign out of your Claude account | `—` | `terminal` | Missing | Untested |
| `loop` | Run a prompt repeatedly on a time interval | `[interval] <prompt>` | `prompt` | Init+Skill | Untested |
| `mcp` | View and manage configured MCP servers | `—` | `terminal` | Init | Untested |
| `memory` | View or edit CLAUDE.md memory files | `—` | `terminal` | Missing | Untested |
| `mobile` | Show QR code to continue on mobile | `—` | `terminal` | Missing | Untested |
| `model` | Switch the active Claude model | `[model]` | `mapped` (`composer:model`) | Init | **Tested** (`0` tokens, `local_command_run`) |
| `output-style` | Switch response output formatting style | `[style]` | `terminal` | Init | Untested |
| `passes` | Manage Claude Code guest passes | `—` | `terminal` | Missing | Untested |
| `permissions` | Change tool approval and permission mode | `—` | `mapped` (`composer:permissions`) | Missing | Untested |
| `plan` | Enter plan mode before modifying files | `[task]` | `terminal` | Missing | Untested |
| `plugin` | Browse, install, or manage plugins | `—` | `terminal` | Missing | Untested |
| `plugin-authoring` | Create or update a Claude Code plugin | `[request]` | `prompt` | Init+Skill | Untested |
| `pr-comments` | View and address pull request comments | `[pr]` | `terminal` | Missing | Untested |
| `privacy-settings` | View or update privacy preferences | `—` | `terminal` | Missing | Untested |
| `recap` | Summarize recent session work | `—` | `prompt` | Init | Untested |
| `release-notes` | Show Claude Code release notes | `—` | `terminal` | Missing | Untested |
| `reload-plugins` | Reload installed plugins from disk | `—` | `terminal` | Init+Term | Untested |
| `reload-skills` | Reload skills and commands from disk | `—` | `prompt` | Init | Untested |
| `remote-control` | Enable remote control from web or mobile | `[name]` | `terminal` | Missing | Untested |
| `rename` | Rename the current session | `<name>` | `prompt` | Init | **Tested** (`0` tokens, `local_command_run`) |
| `resume` | Resume a previous session | `[session]` | `mapped` (`palette:history`) | Missing | Untested |
| `review` | Review pull request or branch changes | `[pr]` | `terminal` | Missing | Untested |
| `rewind` | Rewind conversation and edits to an earlier step | `—` | `terminal` | Missing | Untested |
| `run` | Execute a defined workflow | `[name]` | `prompt` | Init+Skill | Untested |
| `run-skill-generator` | Generate a new skill package | `[request]` | `prompt` | Init+Skill | Untested |
| `sandbox` | Configure bash sandbox rules | `—` | `terminal` | Missing | Untested |
| `schedule` | Manage scheduled remote tasks | `[request]` | `prompt` | Init+Skill | Untested |
| `security-review` | Run a security review of pending changes | `[scope]` | `prompt` | Init | Untested |
| `simplify` | Simplify and clean up changed code | `[focus]` | `prompt` | Init+Skill | Untested |
| `skill-doctor` | Diagnose skill loading and formatting issues | `—` | `prompt` | Init | Untested |
| `stats` | Show session and token usage statistics | `—` | `terminal` | Missing | Untested |
| `status` | Show Claude Code version, account, and connection status | `—` | `terminal` | Missing | Untested |
| `statusline` | Customize the terminal status line | `—` | `terminal` | Missing | Untested |
| `stickers` | Open Claude Code stickers page | `—` | `terminal` | Missing | Untested |
| `tasks` | View background tasks running in this session | `—` | `mapped` (`workbench:subagents`) | Missing | Untested |
| `terminal-setup` | Install terminal keybindings such as Shift+Enter | `—` | `terminal` | Missing | Untested |
| `theme` | Change the terminal UI color theme | `—` | `terminal` | Missing | **Tested** (`0` tokens, `unavailable_headless`) |
| `todos` | View the session's to-do checklist | `—` | `mapped` (`workbench:tasks`) | Missing | Untested |
| `ultrareview` | Run multi-agent cloud review on branch or PR | `[target]` | `prompt` | Init | Untested |
| `update-config` | Update Claude Code settings files | `<change>` | `prompt` | Init+Skill | Untested |
| `upgrade` | Open Claude subscription upgrade options | `—` | `terminal` | Missing | Untested |
| `usage` | Show current usage and rate limits | `—` | `terminal` | Init | Untested |
| `usage-credits` | Check extra usage credit balance | `—` | `terminal` | Init | Untested |
| `verify` | Verify changes against tests and checks | `[target]` | `prompt` | Init+Skill | Untested |
| `vim` | Toggle Vim keybindings in the terminal prompt | `—` | `terminal` | Missing | Untested |
| `voice` | Toggle push-to-talk voice input | `—` | `terminal` | Missing | Untested |
| `worktree` | Create or manage a git worktree session | `[name]` | `terminal` | Missing | Untested |

*Internal / SDK-only names seen in `2.1.310` `init.slash_commands` (keep `hidden: true` in `claude.json` so they do not clutter the `/` menu):*
`__remote-workflow`, `workflow-launch-exec`, `design-consent`, `design-revoke`, `goal`, `list-agents`, `team-onboarding` (all Untested).
