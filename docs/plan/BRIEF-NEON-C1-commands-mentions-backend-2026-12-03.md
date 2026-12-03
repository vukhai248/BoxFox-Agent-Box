# Brief C1: `/` commands for every CLI + `@` mentions endpoint (backend) — Gemini 4 Neon high

Written 2026-12-03 by Claude. Plan: `docs/plan/PLAN-app-commands-storage-automations-2026-12-01.md` (Phase C, "Round 1
findings and decisions", "Round 2: Slash menu"; where they disagree, Round 1/2 win). Repo `D:\create\BoxFox-Agent-Box`,
branch `design/ui`. **Do not commit.**

## Hard rules
- Edit only: `backend/src/agentbox/cli_agents/commands.py`, new files in `backend/src/agentbox/cli_agents/command_tables/`,
  `backend/src/agentbox/cli_agents/runner.py` and `backend/src/agentbox/cli_agents/adapters.py` (only for Part 4),
  a new `backend/src/agentbox/api/routes_mentions.py`, one registration line in `backend/src/agentbox/api/server.py`
  (next to `routes_storage`), and tests under `backend/tests/unit/` (new files preferred).
- Never edit `backend/src/agentbox/agent_core/**`, the old `frontend/**`, `backend/requirements*.txt`.
- Never read `research_code/`, `.env`, `auth.json` or credential files. Never set BypassSandbox; never use
  `--dangerously-skip-permissions`; do not run `agy mcp list`.
- **No shell commands: never call run_command or any terminal tool** (Claude runs pytest). Read with `view_file` /
  `grep_search`, locate files with `grep_search` / `find_by_name` first (never guess a path: a denied read stops you).
  Edit with your edit tools. Files use LF. Standard library only.

## Today
`cli_agents/commands.py`: `commands_for_cli()` returns `[]` for anything but `claude`; `commands_for_session()` returns
only BoxFox rows for non-claude tasks. Only `command_tables/claude.json` exists. ACP CLIs (agy, opencode) report their
commands (`adapters.py` `available_commands`), and `runner.py` stores them in `config.cliAgentState.acpCommands[cli]`,
but nobody reads them for the menu. Routes: `GET /api/agent/commands?session=&cli=` (`api/routes_settings.py`, already
reads `session`) and `GET /api/agent/cli-agents/{cli}/commands?projectId=` (`api/routes_cli_agents.py`).

## Part 1: tables (same JSON shape as `claude.json`: `name`, `description`, optional `argumentHint`, `run`, optional
`mappedTo`, optional `hidden`)
- `codex.json`: no slash command runs in `codex exec`. Built-ins `run: "terminal"` except mapped ones: `new` → mappedTo
  `new-task`, `model` → `model`, `permissions` → `permissions`, `diff` → `diff`, `resume` → `resume` (`run: "mapped"`).
  Other built-ins (terminal): `init`, `compact`, `review`, `status`, `mention`, `approvals`, `mcp`, `logout`, `quit`.
- `agy.json`: headless (`prompt`): `compact`, `plan`, `goal`, `grill-me`, `boost`, `learn`, `teamwork`, `browser`,
  `schedule`, `fast`. TUI-only (`terminal`): `config`, `settings`, `permissions`, `clear`, `new`, `context`,
  `codesearch`, `exit`, `help`.
- `opencode.json`: headless (`prompt`): `compact` (description mentions `/summarize`), `init`, `review`. TUI-only
  (`terminal`): `new`, `clear`, `sessions`, `resume`, `models`, `undo`, `redo`, `share`, `export`, `help`, `exit`.
Short, plain English descriptions (one line). Set `"version"` to `null` if unknown.

## Part 2: disk scans and ACP list (frontmatter only, same safety as `_scan_root`)
- Codex: `$CODEX_HOME/prompts/*.md` or `~/.codex/prompts/*.md` → `source: "user"`, `run: "prompt"`, name = file stem,
  description/argumentHint from frontmatter (`description`, `argument-hint`). Mark `"expand": true` (see Part 4).
- Antigravity: skills in `<project>/.agents/skills/*/SKILL.md` and `~/.gemini/config/skills/*/SKILL.md` →
  `source: "skill"`, `run: "prompt"`; plus `cliAgentState.acpCommands["agy"]` names (live list wins for "available";
  names not in the table become `run: "prompt"` rows with empty description).
- OpenCode: `<project>/.opencode/commands/*.md`, `<project>/.opencode/command/*.md` (old), `~/.config/opencode/commands/*.md`
  (honour `XDG_CONFIG_HOME`) → `run: "prompt"`; plus `acpCommands["opencode"]`.
- Row `id` stays `"<source>.<cli>:<name>"`, `cli` the CLI id. De-dup by name (project > user > static for descriptions,
  same rule as Claude). Keep the existing mtime cache pattern.
- `commands_for_cli(runtime, cli, ...)` supports `claude`, `codex`, `agy`, `opencode` (unknown → `[]`), and accepts an
  optional `acp_commands` list. `commands_for_session()` returns BoxFox rows + rows for the task's CLI for all four,
  passing `acpCommands[cli]` from the session config.
- Sort CLI rows: runnable first (`prompt`, `mapped`), then `terminal`; alphabetical inside each group.

## Part 3: `GET /api/agent/mentions`
Query: `session` (optional), `projectId` (optional; used when there is no session), `q` (may be empty), `limit`
(default 50, max 200). Resolve the project folder like `commands_for_session` does (session binding workspace in host
mode, else `machine_registry.project(projectId)['path']`). Unknown session → 404 `SESSION_NOT_FOUND` (use
`ctx.known_session` pattern if available, see `routes_settings.commands`); no folder → `{"items": [], "truncated": false,
"root": null}`.
- Files come from `api/project_workspace.candidate_files(root)` (gitignore-aware). Also yield each parent folder once
  as `kind: "dir"`. Stop after 20 000 candidates or 1.5 s (`truncated: true`).
- Match: case-insensitive; rank exact basename > basename prefix > basename substring > path substring > subsequence;
  shorter paths first on ties. Empty `q` → top-level entries first, then shallow files, capped.
- Response: `{"root": "<abs folder>", "truncated": bool, "items": [{"path": "src/app.ts", "kind": "file"|"dir"}]}`
  (POSIX relative paths). Run the walk with `asyncio.to_thread`.
- Register in `server.py` with one line after `routes_storage`.

## Part 4: make `@path` and Codex prompts work in headless runs (small, only where the code path is clear)
- Codex `exec` does not expand `@path`: before sending a Codex prompt, if it contains `@<relpath>` or `@"<rel path>"`
  tokens that resolve to existing files inside the project, append a short block "Referenced files:\n- <abs path>" (one
  per file, deduped, max 20) the way `cli_agents/attachments.py` lists attachments. Leave the `@` text as is.
- Codex custom prompts: if a Codex prompt starts with `/<name>` matching a `~/.codex/prompts/<name>.md`, replace it with
  the file body (frontmatter stripped), substituting `$ARGUMENTS` with the rest of the line and `$1..$9` positionally.
- Antigravity/OpenCode (ACP): if the prompt has resolvable `@path` tokens, add ACP `resource_link` blocks
  (`{"type":"resource_link","uri":"file:///...","name":"<basename>"}`, URI-encode spaces) next to the text block where
  the adapter builds the prompt content. If that code path is not clear, skip this bullet and say so in your summary.
- Claude `-p` already expands `@path`: no change.

## Tests (pytest, `tmp_path`, no real CLI binaries)
- Each table loads; `commands_for_cli` for codex/agy/opencode returns rows with the right `run`; terminal rows sort last.
- Codex prompts scan from a fake `CODEX_HOME`; OpenCode project commands (both folder names); agy skills; acpCommands
  names merge without duplicates.
- `commands_for_session` for a codex and an agy session (fake runtime/store, follow existing tests in
  `tests/unit/` that cover `commands_for_session`; grep for it).
- Mentions: ranking, dirs, empty query, limit, 404 for unknown session, route contract (aiohttp test client pattern
  from `test_storage_usage.py`).
- Part 4 helpers as pure functions: Codex `@` block, Codex prompt expansion with `$ARGUMENTS`/`$1`.
