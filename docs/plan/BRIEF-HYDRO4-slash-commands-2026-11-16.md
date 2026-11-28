# Hydro 4 brief — check the `/` command plan, then build its first two stages

Written 2026-11-16 by Claude for Hydro 4. The owner reviews and commits.

Do the three parts **in order**. Stop after each part and print the summary described under "Report format".
Do not start the next part until the owner says so.

- **Part 0 — Check.** Verify the plan against the code and the real CLI. No product code.
- **Part 1 — `/` menu with BoxFox commands** (plan stage S1).
- **Part 2 — Claude Code commands in the menu** (plan stage S2).

Out of scope for this brief: Codex, Antigravity and OpenCode commands (S3), the Settings › Commands screen and
custom commands (S4), typed parameters (S5). Do not build them. If Part 0 shows one of them is needed earlier, say so.

## Read first

1. `D:\create\BoxFox-Agent-Box\docs\plan\PLAN-1-slash-commands-2026-11-16.md` — the plan (Vietnamese). Sections 3
   (design), 4 (files) and 5 (stages S0–S2) are the ones this brief covers.
2. `D:\create\BoxFox-App\docs\CODEX-BRIEF-2026-11-10.md` — only for the working style and the hard rules.
3. `D:\create\BoxFox-App\docs\ARCHITECTURE.md` and `docs\PLUG-A-NEW-AGENT.md` — how the app talks to the backend.

Repos:
- App: `D:\create\BoxFox-App` (pnpm monorepo: `packages/protocol`, `packages/client`, `packages/ui`, `apps/desktop`). Branch `main`.
- Backend: `D:\create\BoxFox-Agent-Box\backend\src\agentbox` (Python, aiohttp, SQLite). Tests in `backend/tests/unit`. Branch `design/ui`.

## Hard rules

- Never read `D:\create\BoxFox-Agent-Box\research_code\`. Never copy code from `router/`.
- Do not edit, stage, stash or revert the owner's uncommitted work in the backend repo:
  `backend/src/agentbox/agent_core/*`, `frontend/**`, `backend/tests/unit/test_design_canvas_seed.py`.
  Run `git status --short` first and treat every file it lists as off limits. New backend code goes in new
  modules or in `cli_agents/`, `skills/`, `api/`.
- No commits, no pushes, no branch switches.
- **Real model calls:** none in automated tests (fake CLIs and recorded JSON only). Part 0 may run the real
  Claude Code CLI, **Haiku only** (`claude-haiku-5-5`), and as few turns as possible. Never Opus, Sonnet or Fable.
  Do not run real Codex, Antigravity or OpenCode turns in this brief; reading their `--help` is fine.
- Do not start the backend on `%LOCALAPPDATA%/BoxFox/harness`. Do not use ports 3100–3102 or 5180.
- Never read `.env` or credential files. No keys or tokens in output, logs, fixtures or errors. Scrub session
  ids, paths under the user's home and account details from any recorded CLI event before saving it as a fixture.
- pytest: `--basetemp D:/boxfox-pytest-tmp/<name>` (C: is nearly full).
- UI text is English, short and plain. Code and comments in English. Follow the existing style (Tailwind
  tokens, `ComposerMenu`, `IconButton`, `EmptyState`).
- Before changing anything, record the test baseline (backend `pytest backend/tests/unit -q`, app `pnpm test`,
  `pnpm typecheck`) and list the failures that already exist. Do not fix unrelated failures.

## What is already known (verify, do not trust)

Read by Claude on 2026-11-16. Line numbers may have moved.

| Fact | Where |
|---|---|
| BoxFox's own command registry: built-ins, skill aliases, a `custom_commands` table with `revision`. `list()` returns rows `{slug, description, kind, enabled, skillId?, reason?}`. | `skills/commands.py` |
| Routes: `GET/POST /api/agent/commands`, `POST /api/agent/commands/resolve`, `PUT/DELETE /api/agent/commands/{slug}`. | `api/server.py:732-736`, `api/routes_settings.py:244-257` |
| A turn with a CLI route goes straight to the CLI runner. It does **not** pass through `CommandRegistry.resolve`. So in a CLI task, `/plan` or `/btw` typed today reaches the CLI as plain text. | `api/routes_sessions.py:140`, `skills/runtime_commands.py:63` |
| The runner appends BoxFox hint text **after** the user's prompt (delegate/todo hint, browser hint, desktop hint, PR notice). The `/` stays first, but the hints become part of the command's arguments. | `cli_agents/runner.py:237-250` |
| Claude Code runs as `claude -p --output-format stream-json --verbose --include-partial-messages`. The adapter reads `system/init` but keeps only `session_id` and `model`. | `cli_agents/adapters.py:273`, `:305-308` |
| A task's CLI session can be opened in the app's terminal. It needs an existing CLI session (one message sent) and no running turn. | `cli_agents/runner.py::open_terminal`, route `POST /api/agent/sessions/{sid}/cli-terminal` |
| CLI turns accept text only (no attachments). | `cli_agents/runner.py:175` |
| The app's composer has a `+` menu built on `ComposerMenu`; there is no `/` trigger. Key handling is in `onKeyDown`. | `packages/ui/src/components/conversation/Composer.tsx:400`, `:443`, `ComposerMenu.tsx` |
| Ctrl+K palette with its own command list and a fuzzy matcher. | `packages/ui/src/components/palette/commands.tsx`, `fuzzy.ts` |
| Local CLI versions: Claude Code 2.1.310, codex-cli 0.160.0. | `claude --version`, `codex --version` |

From the official Claude Agent SDK docs (<https://code.claude.com/docs/en/agent-sdk/slash-commands.md>):
`system/init` has `slash_commands` (names only, no descriptions) and `skills`; commands that need an interactive
terminal are not in that list; a command is sent as `/name args` at the start of the prompt; an unknown name is
sent to the model as an ordinary message; a built-in that is unavailable returns
`/<name> isn't available in this environment.` without a model turn.

---

## Part 0 — Check (no product code)

Goal: replace every assumption in the plan with something you measured, and tell the owner where the plan is
wrong before any code is written.

### 0.1 Check the facts above
Confirm or correct each row of the table. Give `file:line` for each.

### 0.2 Probe the real Claude Code CLI (Haiku only)
Answer each question with the command you ran and what came back:

1. With the exact flags BoxFox uses, does `system/init` carry `slash_commands` and `skills`? Save one scrubbed
   `init` event as a fixture.
2. Can the list be obtained **without spending a model turn** (for a task that has no turn yet)? Try a built-in
   that needs no model call and read the usage in the result. Report tokens spent.
3. Which built-in Claude Code commands are **missing** from `slash_commands` (interactive only)? Compare with
   the official command list (<https://code.claude.com/docs/en/commands.md>).
4. Send a command through the same path the runner uses, **with** the appended BoxFox hints
   (`runner.py:237-250`). Does the command still run correctly, or do the hints leak into its arguments?
   Test at least one command that takes arguments and one that does not.
5. What does the stream look like for a command that returns without a model turn (for example the
   "isn't available in this environment" case)? Save a scrubbed fixture.
6. Do project commands (`.claude/commands/*.md`), project skills (`.claude/skills/*/SKILL.md`) and MCP prompts
   show up in `slash_commands`? Use a throwaway folder outside both repos.

### 0.3 Decide which BoxFox commands exist per engine
For every built-in in `skills/commands.py` (`BUILTINS`), state whether it can work in (a) a native-agent task and
(b) a CLI task, and how. Expect that most of them only work in (a) today, because CLI turns skip the registry.
List the app-level actions (new task, stop, open terminal, open a workbench view, open Settings) that could be
`/` commands in a CLI task without any backend change.

### 0.4 Review the plan
Read sections 3–5 of the plan and list, most important first:
- anything that the code or the probe contradicts;
- anything missing that Parts 1–2 need;
- the smallest change to the plan that fixes each point.

The plan's open questions Q1–Q5 (section 7) are **not** confirmed by the owner. Use the plan's recommended
answer as the default, and flag any question whose answer changes what you would build in Parts 1–2.

### 0.5 Output
- `D:\create\BoxFox-Agent-Box\docs\plan\S0-slash-probe-evidence.md`: a table per sub-section above
  (question, command or `file:line`, result, consequence for the design).
- Fixtures under `backend/tests/unit/fixtures/cli_commands/` (scrubbed).
- A proposed static table of Claude Code built-ins for 2.1.310: `name`, one-line description, argument hint,
  and run kind (`prompt`, `terminal`, `mapped` + the app action it maps to). Mark every row you did not test.

**Stop here.**

---

## Part 1 — `/` menu with BoxFox commands (S1)

Build only what Part 0 confirmed. If Part 0 changed the design, follow the corrected design and say so.

1. **Protocol** (`packages/protocol/src/commands.ts`, new): `CommandEntry` as in plan §3.1, and `CommandsApi`
   with `listCommands(sessionId?)`. Optional method, so an older backend still works.
2. **Client** (`packages/client/src/harness/commands.ts`, new): call `GET /api/agent/commands`, map the rows to
   `CommandEntry`. Add fake data to `fakeHarness.ts` and the mock engine.
3. **Command registry in the app** (`packages/ui/src/state/commandStore.ts`, new): one registry that holds
   (a) backend commands and (b) app-level contributions declared as data (plan §3.6:
   `name`, `description`, `argumentHint?`, `when?`, `handler`). The Ctrl+K palette and the `/` menu must read the
   same registry; do not keep two lists.
4. **`SlashMenu`** (`packages/ui/src/components/conversation/SlashMenu.tsx`, new) on top of `ComposerMenu`,
   `useComposerPopover` and `fuzzy.ts`:
   - opens when `/` is the first character of the message, and from a `/` button in the composer toolbar;
   - groups: Recent, BoxFox, Skills; ranked by match score once there is a query;
   - each row: name, one-line description, source label, argument hint;
   - keys: arrows move, Tab completes the name, Enter runs, Esc closes; IME composition must not trigger it;
   - unavailable commands are shown dimmed with the reason (use the per-engine result from 0.3).
5. **Running a command**: `run: "boxfox"` only in this part. App-level commands call their handler. Backend
   commands in a native-agent task go through the existing submit path unchanged. In a CLI task, a BoxFox
   command that cannot work is not sent to the CLI: the menu shows why.
6. **Tests** (vitest): filtering and ranking, key handling, Tab completion, the IME case, dimmed rows, the
   palette reading the shared registry, and that a plain message starting with `/` followed by an unknown name
   is still sent as typed.

**Done for Part 1:** typing `/` in the composer lists BoxFox commands for the current task's engine; selecting an
app-level command runs it; nothing changes for a message that does not start with `/`.

**Stop here.**

---

## Part 2 — Claude Code commands (S2)

1. **Backend discovery** (`cli_agents/commands.py`, new, plus `cli_agents/command_tables/claude.json`, new):
   merge three layers into `CommandEntry` rows for a task whose CLI is Claude Code:
   the static table from Part 0, a frontmatter-only scan of project and user command and skill folders, and the
   live names from `init`. Cache by (CLI version, project, mtimes of the scanned folders). Names that only the
   live layer knows get an empty description.
2. **Adapter** (`cli_agents/adapters.py`, Claude only): keep `slash_commands` and `skills` from `init` and hand
   them to the discovery module. Do not change how other events are parsed.
3. **Route**: `GET /api/agent/commands?session=<sid>` returns the merged catalog for that task (BoxFox rows plus
   the task's CLI rows). Without `session` it behaves as today.
4. **Runner** (`cli_agents/runner.py`): when the prompt is a command with run kind `prompt`, send it so the
   command works. Use what Part 0 question 4 found; if appended hints break commands, do not append them on
   command turns. A result that came back without a model turn is emitted as a system note event, not as an
   assistant message.
5. **Four run kinds in the app** (plan §3.3): `boxfox`, `prompt`, `terminal` (open the task's terminal with the
   command pre-typed, not auto-run; if the task has no CLI session yet or a turn is running, say so instead),
   `mapped` (open the matching BoxFox control, for example the model picker).
6. **Name clashes** (plan §3.4): show both rows with their source label; a command picked from the menu is kept
   as a structured token carrying its `id`; for hand-typed text use the reserved-name rule with the plan's
   default list unless the owner changed it.
7. **Safety** (plan §3.9, the part that applies here): rows that come from the project carry `trust: "project"`
   and a visible label.
8. **Tests**: backend unit tests from the Part 0 fixtures (init parsing, three-layer merge, cache key, the
   no-model-turn result, the hint rule); a route test with and without `session`; vitest for the CLI group in
   the menu, each run kind, the clash rows, and the "no CLI session yet" terminal case.

**Done for Part 2:** in a Claude Code task the menu lists every command in the Part 0 table; one `prompt`
command, one `terminal` command and one `mapped` command each do the right thing; switching to a native-agent
task removes the Claude Code group.

**Stop here.**

---

## Report format (after each part)

1. What you did, in a few lines.
2. Files created and changed, by repo.
3. Tests: the commands you ran, pass and fail counts, and the baseline failures that were already there.
4. What you could not verify, and why.
5. Where you departed from the plan or this brief, and why.
6. Questions for the owner, most important first.

State plainly when something is untested. A claim such as "works" needs the command and output behind it.
