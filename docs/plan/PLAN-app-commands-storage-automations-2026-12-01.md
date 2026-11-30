# Plan: `/` and `@` per CLI, Storage settings tab, Automations (2026-12-01)

Owner request (2026-12-01):
- `/` does nothing today. When a CLI is chosen, `/` and `@` must show what **that** CLI offers.
- Settings needs a tab that shows disk usage, like the Claude desktop app's Storage dialog, but for BoxFox **and** each CLI
  (Claude Code, Codex, Antigravity, OpenCode): how much, and what kind (transcripts, images, history, logs, caches…).
- The Automations tab is empty ("Needs backend").

Code goes to agy Gemini 4 Neon (high, xhigh when high fails). Claude writes briefs, reviews, tests, checks live.
Status: **v2, frozen** after 2 review rounds with Neon xhigh. Sections S/C/A below are the original draft; where they
disagree, "Round 1 findings and decisions" and "Round 2: UI spec and fixes" win (no Clean, no @agent, no free cron,
no Inbox, `?session=` not `?sid=`).

## Current state (surveyed by Claude)
| Area | App (`BoxFox-App-canvas`) | Backend (`BoxFox-Agent-Box`) |
|---|---|---|
| `/` | No slash menu in `Composer.tsx` | `cli_agents/commands.py` merges a static table (`command_tables/claude.json`, Claude only), a frontmatter scan of `.claude/commands` and `.claude/skills`, and names from `system/init`. Routes exist: `GET /api/agent/commands?sid=&cli=` (BoxFox rows + CLI rows) and `GET /api/agent/cli-agents/{cli}/commands`. Each row has `run: prompt / terminal`. |
| `@` | `findMention` + `matchFiles` over a **mock** `PROJECT_FILES` list | No mention endpoint; workspace file listing exists for the Files view (check `workspace.*` in `@boxfox/client`). |
| Storage | Nothing | Nothing |
| Automations | `components/spaces/AutomationsSpace.tsx`: empty state, disabled button | `cli_agents/wake.py`: memory-only continuation queue (not a scheduler). Jobs routes in `api/routes_wake.py`. |

## Phase S: Storage tab (Settings → Storage)
### Backend
- New module `agentbox/storage_usage.py` and route `GET /api/agent/storage` (+ `?refresh=1`).
- Sources and categories (sizes and file counts only; **never read file contents**):
  - **BoxFox:** tasks/sessions store, visuals, attachments/uploads, artifacts, logs, caches (agent data dir), browser
    profile cache (desktop userData, reported by the app side).
  - **Claude Code** (`~/.claude`): `projects/` (transcripts), `file-history/`, `shell-snapshots/`, `todos/`, `debug/`,
    `plugins/`, `statsig`/caches, images inside transcripts are not split (state it).
  - **Codex** (`~/.codex`): `sessions/`, `history.jsonl`, `log/`, caches.
  - **Antigravity** (`~/.gemini/antigravity-cli`, plus app data dir if present): `brain/`, `conversations/`, `log/`.
  - **OpenCode** (`~/.local/share/opencode` or Windows equivalent): sessions/storage, logs.
  - Unknown subfolders roll into "Other".
- Scan in a worker thread with a time budget (e.g. 5 s, report `partial: true`), cache 5 min, skip symlinks.
- `POST /api/agent/storage/clean {source, category}` only for categories marked `cleanable` (logs, caches, debug,
  shell snapshots). Never transcripts/history without a separate explicit confirmation flag; v1 may expose only
  "Open folder".
### App
- New settings section `Storage.tsx`: total + stacked bar per source (colour per source), then one card per source with
  category rows (size, count, share), "Open folder", "Clean" (confirm dialog naming exactly what is deleted), "Refresh",
  "Checked <time>". Same visual language as the Claude Storage dialog the owner liked.

## Phase C: `/` and `@` per CLI
### Backend
- Add static tables `command_tables/codex.json`, `agy.json`, `opencode.json` (built-in commands with `run`), and disk scans:
  Codex `~/.codex/prompts/*.md`; OpenCode `.opencode/command` + global; Antigravity workflows/rules if it has them
  (Neon to confirm what the agy CLI supports headless).
- `commands_for_session` must return rows for every CLI, not only `claude`.
- New `GET /api/agent/mentions?sid=&q=` returning project files (real listing, gitignore-aware, capped) plus CLI-specific
  targets (Claude: `.claude/agents` subagents as `@agent-name`; others as supported).
### App
- Slash popover in `Composer.tsx` when the draft starts with `/` (reuse the mention popover/listbox pattern): groups
  "BoxFox" and "<CLI name>", fuzzy filter, argument hint, description, `run` badge.
  - `prompt` → insert `/name ` and send as text (the CLI runs it).
  - `terminal` → offer "Open in terminal" (CLI terminal tab exists: `CliTerminal.tsx`).
  - BoxFox rows → local action.
- `@` uses the new mentions endpoint (debounced), CLI marks on CLI-specific rows; falls back to files only.
- The list follows the CLI chosen in the composer (locked CLI for an existing task).

## Phase A: Automations
### Backend
- New package `agentbox/automations/`: persistent store (JSON in the agent data dir), scheduler loop (asyncio, 30 s tick,
  catch-up policy: run once if missed while closed, never a burst), run = create a new task with the saved prompt,
  project, CLI/model/effort, permission mode; record run history (task id, status, time); post to Inbox when the run
  needs the owner or fails.
- Routes: list/create/update/delete, `POST …/{id}/run`, `GET …/{id}/runs`.
- Schedules: every N hours, daily at HH:MM, weekly on days at HH:MM, cron string (advanced). Local time zone.
### App
- `AutomationsSpace.tsx`: list (name, schedule in words, next run, last result, enable switch, Run now, menu), create/edit
  dialog (name, prompt, project, CLI + model, schedule picker with preview "Next: Tue 09:00"), run history drawer linking
  to the task.

## Order and size
1. **S** (smallest, independent, owner asked for it explicitly).
2. **C** (backend tables + app popover).
3. **A** (largest; needs scheduler + UI).
Each phase: backend brief, app brief, Claude review, tests, build, live check on rig c6, milestone commit.

## Open questions for Neon xhigh
1. Storage: which dirs do Codex, Antigravity CLI and OpenCode actually use on Windows? Which categories are safe to clean?
2. `/`: what built-in commands do Codex, Antigravity CLI and OpenCode have, and which of them work in headless
   (`-p` / `exec`) runs vs only in their TUI (`run: terminal`)?
3. `@`: which CLIs understand `@path` natively in a prompt, and which need BoxFox to inline the file or pass it as an
   attachment?
4. Automations: run in-process in the harness vs a separate OS scheduler entry (survives app closed)? Owner's machine is
   a desktop; BoxFox may be closed.
5. Anything in this plan that is over-built for v1?

## Round 1 findings (Neon xhigh, 2026-12-01) and decisions
**Paths (Windows).** BoxFox: `%BOXFOX_AGENT_DATA_DIR%` (default `%LOCALAPPDATA%\BoxFox\harness`: `sessions.sqlite`,
`attachments/`, `jobs/`, visuals, artifacts), `%USERPROFILE%\BoxFox\logs\`, Electron userData. Claude Code:
`%USERPROFILE%\.claude\`. Codex: `%CODEX_HOME%` or `%USERPROFILE%\.codex\` (`sessions/`, `archived_sessions/`,
`history.jsonl`, `state_*.sqlite`, `logs_*.sqlite`, `log/`, `shell_snapshots/`, `tmp/`, `prompts/`, `skills/`).
Antigravity: `%USERPROFILE%\.gemini\antigravity-cli\` (`brain/`, `conversations/`, `annotations/`, `code_tracker/`,
`mcp/`, `log/`), `.gemini\config\`, and `.gemini\antigravity\`, `.gemini\antigravity-ide\` if present. OpenCode:
`%USERPROFILE%\.local\share\opencode\` (`opencode.db`, `storage/`, `snapshot/`, `log/`), `.cache\opencode\`,
`.local\state\opencode\`, `.config\opencode\`, `%LOCALAPPDATA%\opencode\`, `%APPDATA%\opencode\`; honour `XDG_*`.
Never report `auth.json` contents; list it only as size under "Config".

**Slash commands.** Codex `exec`: no slash command runs headless; built-ins are `run: terminal` (mapped ones: `/new`,
`/model`, `/permissions`, `/diff`, `/resume` → BoxFox actions); `~/.codex/prompts/*.md` are expanded by BoxFox. Antigravity:
read `cliAgentState.acpCommands['agy']` (currently ignored by `commands.py`); headless: `/compact`, `/plan`, `/goal`,
`/grill-me`, `/boost`, `/learn`, `/teamwork`, `/browser`, `/schedule`, `/fast` + skills (`.agents/skills/*/SKILL.md`,
`~/.gemini/config/skills/*/SKILL.md`); TUI-only: `/config`, `/settings`, `/permissions`, `/clear`, `/new`, `/context`,
`/codesearch`, `/exit`, `/help`. OpenCode: headless `availableCommands` (`/compact`|`/summarize`, `/init`, `/review`) +
`.opencode/commands/*.md` (old `.opencode/command/`), `~/.config/opencode/commands/*.md`; TUI-only: `/new`, `/clear`,
`/sessions`, `/resume`, `/models`, `/undo`, `/redo`, `/share`, `/export`, `/help`, `/exit`.

**@ mentions.** Claude `-p` expands `@path` natively. Codex `exec` does not: BoxFox appends the path list (as
`attachments.py` does). Antigravity/OpenCode (ACP): send ACP `resource_link` with `file:///` URIs (Windows paths with
spaces).

**Decisions (scope cuts for v1):**
1. Storage v1 = statistics + "Open folder" + Refresh. **No Clean button in v1** (open SQLite files → WinError 32, risk of
   deleting history). Add `%USERPROFILE%\BoxFox\logs`.
2. `@` reuses `project_workspace.candidate_files()`; `@agent-name` is out of v1.
3. Automations: in-process in the harness, runs only while BoxFox is open (state it in the UI); catch-up at most once per
   24 h; 3 presets (every N hours, daily, weekly), **no free cron in v1**; failures shown in Automations + toast, **not
   the Inbox** (Inbox only takes permission/interview/plan requests).
4. Fixes to fold in: `routes_settings.commands` reads `?session=` (not `?sid=`); a draft task (no session) must call
   `GET /api/agent/cli-agents/{cli}/commands?projectId=`. "Open in terminal" only for claude/codex with a session; hide
   for agy/opencode/draft. Order the `/` menu: runnable (prompt, mapped, BoxFox) first, terminal-only last, greyed.
5. Bug: `Composer.withPlanMode()` prefixes the draft, so `is_cli_slash_command()` is false in Plan mode; skip the prefix
   when the draft starts with `/`.
6. Automations enforce a valid permission mode per CLI and never run two automations on the same project at once
   (per-project lock).

## Round 2: UI spec and fixes (Neon xhigh, frozen)
### Settings → Storage
- Register `storage` in `settingsIndex.ts` (group "App", before "advanced"; title "Storage", description "Disk space used
  by BoxFox and connected CLIs."), icon `HardDrive` in `SettingsView.tsx`. Use `SettingsSection` / `SettingsCard`.
- Overview card: total (text-lg, semibold, tabular-nums), "across N sources · Checked Xm ago" (`relativeTime`,
  `useNow`), `Button` sm `RotateCw` "Refresh"; stacked bar like `ContextPopover` (h-2.5 rounded-full bg-surface-3,
  category swatches), legend (dot, name, size, %).
- One card per source (BoxFox first, then by size; missing ones in one line "Not installed: …"). Header: colour dot,
  name, total, `Button` sm ghost `FolderOpen` "Open folder" (web: "Copy path" + toast), path in `bf-mono text-xs
  text-fg-3`. Rows (`divide-y divide-line`): "Sessions & transcripts", "Visuals", "Attachments", "Artifacts", "Logs",
  "Browser cache", "Config", "Other" (Claude note: "Includes inline images"); count, size, %.
- States: loading (`Spinner`, "Scanning storage…", `role=status`; refresh keeps data at opacity-70 "Refreshing…");
  partial (`SettingsWarning` "Scan timed out — partial totals." + `Badge` warning "Partial"); error (`role=alert`
  "Could not read storage usage." + "Retry"; mock backend: "Requires the BoxFox backend."); empty (`EmptyState`
  `HardDrive` "No storage data found").
- Needs: desktop IPC `openPath` restricted to scanned roots, Electron userData size from the app side, `formatBytes`
  with GB/TB.

### Automations space
- `SpaceFrame` title "Automations", subtitle "X active · Y total", action `Button` sm primary `Plus` "New automation";
  content `mx-auto max-w-[960px] px-6 py-5`.
- Notice (`role=note`, bg-surface-2, `Info`): "Scheduled automations run only while BoxFox is open. Missed runs catch up
  once within 24 hours." Empty: `EmptyState` `CalendarClock` "No automations yet" + "New automation".
- Row card (`rounded-xl border-line bg-popover`; failed: border-danger/35; paused: opacity-75): name, status `Badge`
  (Running / Succeeded / Failed / Skipped / Never run), schedule in words, project, `CliMark` + model + effort,
  "Next: Tue 09:00" or "Paused", "Last: 3h ago". Right: `Switch`, `Button` sm `Play` "Run now", `Button` ghost
  `History` "History", `IconButton` menu (Edit, Run history, Delete → confirm `Dialog`).
- Run history inline under the card (border-t, bg-surface-2/50): status dot, time, duration, error/skip reason,
  "Open task". Empty: "No runs yet."
- Dialog (width 560, "New automation" / "Edit automation", footer Cancel + "Create automation"/"Save"): Name, Prompt
  (textarea), Project (`SelectMenu`), Agent & model (CLI/model/effort picker like `PullRequestReviewerPicker`),
  Permission mode (per CLI; OpenCode v2 locked to Full access; "Ask" shows a warning that unattended runs will wait),
  Schedule: segmented "Every N hours" (1–168) / "Daily" (time) / "Weekly" (day toggles + time) with live preview
  "Next: Tue, Dec 2 at 09:00 (local time)".
- Backend: per-run permission override; per-project lock: if a run of the same project is active, the new one is
  **Skipped** with reason (no queue in v1); push events `automation.changed` / `automation.run` so a toast can show
  from any space.

### Slash menu
- Opens when the draft's first token starts with `/` and the caret is in it; portal via `useComposerPopover(cardRef,
  hero ? "below" : "above", 440, 320)` + `useNativeOverlayGuard`; focus stays in the textarea (listbox with
  `aria-activedescendant`, like mentions; do not use `ComposerMenu`, it steals focus). Filter with `palette/fuzzy.ts`.
- Groups (sticky labels): "<CLI name>" (prompt + mapped), "BoxFox" (local + custom), "Terminal only" (last, opacity-60).
- Row: icon, name (`bf-mono`), argument hint, short description; badge "Prompt" / "BoxFox" / "Terminal".
  "Open in terminal" only for claude/codex with a session, desktop terminal, not busy; otherwise disabled + tooltip.
- Keys: ↑/↓ move, Tab fills "/name ", Enter fills (or runs a 0-arg BoxFox command / opens the CLI terminal), Esc closes
  (stopPropagation); respect IME composition. Footer hint: "↑↓ move · Tab fill · Enter run · Esc close".
- Draft tasks: merge `GET /api/agent/commands` (BoxFox rows, no session) with `GET /api/agent/cli-agents/{cli}/commands
  ?projectId=`.
- Prefix bugs: `withPlanMode()`, `withWebElements()` and `withContextQueue()` must not prefix a draft that starts with
  `/` (or must put their text after the command line).
- `findMention`: support quoted paths with spaces/brackets (`@"My Docs/a b.md"`).

## Execution order (frozen)
1. **S1** backend storage scan + route; **S2** app Storage section + IPC `openPath` + `formatBytes`.
2. **C1** backend: tables for codex/agy/opencode, read `acpCommands`, `?session=` handling, mentions endpoint over
   `candidate_files()`; **C2** app: slash menu, real `@`, prefix fixes.
3. **A1** backend automations package (store, scheduler, routes, events, lock, permission override); **A2** app space.
Each step: Neon high (xhigh if high fails), Claude review + tests + build + live check on rig c6, milestone commit.
