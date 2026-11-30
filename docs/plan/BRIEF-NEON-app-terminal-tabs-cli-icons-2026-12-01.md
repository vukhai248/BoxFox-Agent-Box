# Brief: terminal sub-tabs and CLI icons (Gemini 4 Neon high)

Written 2026-12-01 by Claude (reviewer). App repo `D:\create\BoxFox-App-canvas`, branch `feat/design-canvas`.
**Do not commit.**

## Why
1. **Terminal.** The Terminal side tab has two fixed sub-tabs, "Shell" and "Agent runs". There is one shell per task; "New"
   only restarts that same shell, so the owner cannot open a second terminal. Also, the workbench renders only the active
   side tab (only Browser is kept alive), so switching to another side tab kills the shell. The owner wants the Claude
   desktop pattern: inside the Terminal tab, a row of terminal sub-tabs ("Terminal 1", "Terminal 2", `+` new terminal,
   `×` close each, a `…` menu), and they manage terminals there.
2. **CLI icons.** CLI agents show a grey square with the first letter ("C" for Claude Code). The owner wants real marks
   for Claude Code, Antigravity, Codex and OpenCode, wherever the app shows a CLI.

## Hard rules
- Work only in `D:\create\BoxFox-App-canvas\packages\ui\src\` (components, state, lib) and its tests. Do not edit
  `apps/desktop/**`, `packages/client/**`, `packages/protocol/**`, or any file in `D:\create\BoxFox-Agent-Box`.
- Never read `research_code/`, `.env` or credential files.
- Never set BypassSandbox; never use `--dangerously-skip-permissions`; do not run `agy mcp list`.
- Read with `view_file` / `grep_search`; edit with your edit tools. **Do not run any shell command** (Claude runs tests,
  typecheck and build). All files here use **LF** line endings. Do not commit.
- No new npm dependencies. Icons are inline SVG written by you.

## Part 1: terminal sub-tabs
Files: `components/workbench/views/Terminal.tsx`, `components/workbench/views/ShellTerminal.tsx`,
`components/workbench/Workbench.tsx`, a new small store if needed (e.g. `state/terminalStore.ts`), tests.

### Behaviour
- The sub-tab row of the Terminal view shows: one tab per shell (`Terminal 1`, `Terminal 2`, …), then `+`, then on the
  right `Agent runs (N)` (keep the existing read-only runs view as the last fixed tab), then a `…` menu.
- `+` (and **Ctrl+Shift+`** while focus is in the Terminal view) opens a new shell in the project folder and selects it.
  Cap at 8 shells per task; at the cap `+` is disabled with a title saying so.
- Each shell tab: label, a small status dot (running / exited), and `×` on hover and on the active tab. `×` kills that
  shell and closes the tab; the neighbour becomes active. Closing the last shell leaves the empty state with a
  "New terminal" button (do not auto-respawn).
- Double-click a tab label to rename it inline (Enter saves, Escape cancels, max 24 chars). Middle-click closes.
- `…` menu: Clear (active shell), Kill (active shell, keeps the tab with "exited" status and a Restart action),
  Restart, Close all terminals.
- The first time the Terminal view opens for a task with a shell-capable project, open `Terminal 1` automatically
  (today's behaviour).
- Remove the old "New" / "Kill" buttons from `ShellTerminal`'s own bar when it is driven by the tab row (keep `Clear`
  only if the menu does not cover it; avoid duplicate actions). The cwd line may stay.
- Keyboard: the tab row is a `role="tablist"`; arrows/Home/End move between tabs as today.

### Keep shells alive
- A shell must survive switching to another side tab and back, and switching sub-tabs. Mount every shell of the
  **current task** and hide inactive ones (`hidden`), like `ShellTerminal` sub-tabs do now.
- In `Workbench.tsx`, keep the Terminal view mounted while another side tab is active, the same way the Browser view is
  kept alive (render it hidden instead of unmounting). Only for the current task: switching task may unmount it (shells
  of the old task end, as today).
- The list of shells (ids, labels, active id) lives in a store keyed by task (`taskKey`), so the tab row is restored
  after a remount; a restored tab whose PTY is gone shows "exited" with Restart.

### Visual style
Match the existing side-pane tab look (`h-9` row, `text-xs`, `bg-active` for selected, `text-fg-3` otherwise,
`border-line`). Status dot 6 px: `bg-ok`-like green when running, `text-fg-3` grey when exited (use the app's existing
token classes; grep for how other dots are styled). Use lucide icons already in the project (`Plus`, `X`,
`MoreHorizontal`, `SquareTerminal`).

### Tests (vitest, follow existing test files under `components/workbench`)
- `+` adds `Terminal 2` and selects it; `×` removes it and selects the neighbour.
- Rename by double-click + Enter.
- Close all leaves the empty state with "New terminal".
- The cap of 8 disables `+`.
Mock `TerminalApi` (`create` returns ids `t1`, `t2`…, `kill`, `write`, `resize`, `onData`, `onExit`) like existing
tests do; xterm can be mocked.

## Part 2: CLI marks
- New file `components/common/CliMark.tsx` exporting `CliMark({ cli, size?, className? })` where `cli` is the CLI id or
  display name (`claude` / "Claude Code", `agy` / "Antigravity", `codex` / "Codex", `opencode` / "OpenCode"; match
  case-insensitively on id or name). Unknown CLIs fall back to today's letter square.
- Draw each mark as a small inline SVG (viewBox 0 0 24 24) with `aria-hidden`, simplified and recognisable by colour and
  shape, readable at 16 px in light and dark themes:
  - Claude Code: a terracotta (#D97757) radial starburst (rounded rays).
  - Antigravity: a rounded arc/upward chevron with a blue→green gradient.
  - Codex: a black/white rounded square (follows theme: dark square in light mode, light square in dark mode) with a
    white/black `>_` prompt.
  - OpenCode: a rounded square outline with `{ }` brackets in the app's text colour.
- Replace the letter squares with `CliMark` for CLI agents in:
  - `components/conversation/AnswerModel.tsx` (`ModelMark`: when the name is a known CLI, render `CliMark`; keep the
    letter for API providers),
  - `components/conversation/ComposerControls.tsx` (model menu rows, line ~286, and the chip, line ~320),
  - `components/settings/sections/CliAgents.tsx` (agent rows, line ~123, size 32 → use `size={20}` inside the 32 px box).
- Tests: `CliMark` renders an `<svg>` for each known CLI (by id and by name), and the letter fallback for unknown.

## Done when
- New tests written; existing tests untouched except where a letter-square assertion must become a mark assertion.
- `git diff` shows changes only under `packages/ui/src/`.
