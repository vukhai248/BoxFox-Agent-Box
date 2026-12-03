# Brief C2: slash menu and real `@` in the composer (app) — Gemini 4 Neon high

Written 2026-12-03 by Claude. Plan: `docs/plan/PLAN-app-commands-storage-automations-2026-12-01.md` ("Round 2: Slash
menu" is the UI spec; follow it). Backend contract: `docs/plan/BRIEF-NEON-C1-commands-mentions-backend-2026-12-03.md`
(being built in parallel; code against the contract below). App repo `D:\create\BoxFox-App-canvas`, branch
`feat/design-canvas`. **Do not commit.**

## Hard rules
- Edit only `packages/protocol/src/**`, `packages/client/src/**`, `packages/ui/src/**` (incl. tests).
- Never read `research_code/`, `.env` or credential files. Never set BypassSandbox; never use
  `--dangerously-skip-permissions`; do not run `agy mcp list`.
- **No shell commands: never call run_command or any terminal tool** (Claude runs vitest, typecheck, build). Locate files
  with `grep_search` / `find_by_name` first, never guess a path (a denied read stops you). Files use LF. No new npm deps.
- Follow how the Storage section (commit "feat(settings): Storage section…") added a transport method end to end:
  `packages/protocol/src/storage.ts` + `AgentTransport` + `TRANSPORT_METHODS`, `packages/client/src/harness/storage.ts`,
  `HarnessTransport`, `rpc.ts`, `mockEngine.ts`.

## Contract
```ts
// GET /api/agent/commands?session=<sid>[&cli=<id>]  → { commands: CommandEntry[], custom: unknown[] }
// GET /api/agent/commands                           → BoxFox rows only (no session)
// GET /api/agent/cli-agents/{cli}/commands?projectId=<pid> → { commands: CommandEntry[] }  (draft task, no session)
interface CommandEntry {
  id: string; name: string; description: string;
  source: "cli" | "user" | "project" | "skill" | "mcp" | string;
  cli?: "claude" | "codex" | "agy" | "opencode";
  run?: "prompt" | "terminal" | "mapped"; mappedTo?: string; argumentHint?: string;
  available?: boolean; hidden?: boolean; expand?: boolean;
}
// BoxFox rows (no session form) look like { slug, description, kind: "builtin"|"skill"|"custom", enabled } —
// normalise them to CommandEntry with source "boxfox", name = slug, run "boxfox"; drop enabled === false.
// GET /api/agent/mentions?session=<sid>|projectId=<pid>&q=<text>&limit=50
interface MentionsResult { root: string | null; truncated: boolean; items: { path: string; kind: "file" | "dir" }[] }
```
Add `listCommands({ sessionId?, projectId?, cli? })` and `listMentions({ sessionId?, projectId?, q, limit? })` to
`AgentTransport` (optional methods), parse defensively in protocol (like `parseStorageReport`). Mock engine: a few
static rows per CLI and mentions from the existing mock file tree (so web/mock still works).

## UI (follow Round 2 "Slash menu" exactly)
- Slash popover in `components/conversation/Composer.tsx` (split into a new `SlashMenu.tsx` + a `useSlashCommands`
  hook if Composer grows): opens when the draft's first token starts with `/` and the caret is inside it. Portal via
  `useComposerPopover(cardRef, hero ? "below" : "above", 440, 320)` + `useNativeOverlayGuard`; focus stays in the
  textarea (`role=listbox`, `aria-activedescendant`, like the mention popover; do not use `ComposerMenu`). Filter with
  `palette/fuzzy.ts`.
- Groups with sticky labels: "<CLI name>" (prompt + mapped rows), "BoxFox" (BoxFox and custom rows), "Terminal only"
  (last, `opacity-60`). Row: icon (`CliMark` for CLI rows, size 14), name in `bf-mono`, argument hint (`text-fg-3`),
  one-line description (truncate), badge "Prompt" / "BoxFox" / "Terminal".
- Keys: ↑/↓ move, Tab fills `/name ` (with trailing space), Enter fills (for a 0-arg BoxFox row or a `mapped` row it
  runs the action if a handler exists; otherwise fills), Esc closes (stopPropagation); ignore keys during IME
  composition. Footer hint: "↑↓ move · Tab fill · Enter run · Esc close".
- Terminal rows: "Open in terminal" only for claude/codex with a session on desktop when not busy (grep `CliTerminal`
  for how the CLI terminal tab is opened); otherwise the row is disabled with a tooltip "Runs only in the <CLI> terminal".
- Data: the CLI shown is the CLI chosen in the composer (locked CLI for an existing task). Existing task →
  `listCommands({ sessionId, cli })`. Draft task → BoxFox rows + `listCommands({ projectId, cli })`. Cache per
  (session|project, cli) for 60 s; show "Loading…" row, error row "Could not load commands" with retry.
- `@`: replace the mock `PROJECT_FILES` / `matchFiles` path with `listMentions` (debounce 120 ms, abort stale calls by
  ignoring older responses). Rows show a file/folder icon and the path; choosing a dir inserts `@dir/` and keeps the
  popover open; a file inserts `@path ` . Paths with spaces or brackets insert as `@"My Docs/a b.md" `. Fall back to the
  mock list only when the transport has no `listMentions`.
- `findMention`: support quoted paths (`@"My Docs/a b`) — the query is the text after the opening quote.
- Prefix bugs: `withPlanMode()`, `withWebElements()`, `withContextQueue()` must not put text before a draft that starts
  with `/`; when the draft is a slash command, append their text after the command line (or skip plan prefix entirely).

## Tests (vitest under `packages/ui/src/test/`, plus protocol parse tests if there is a protocol test folder)
- Slash menu opens on `/`, filters by fuzzy query, groups in order (CLI, BoxFox, Terminal only), Tab fills `/name `,
  Esc closes, terminal row disabled without a session.
- Draft task calls `listCommands` with `projectId`; existing task with `sessionId`.
- `@` calls `listMentions` with the query (fake timers for the debounce), dir keeps the popover open, quoted insert for
  a path with spaces, `findMention` with quotes.
- Prefix functions leave `/compact` at the start of the text.
- Update existing tests that used `matchFiles`/mock files only where needed.
