# Brief for Codex (gpt-6.1-sol, high): app UX batch, 2026-11-18

Repo: `D:\create\BoxFox-App` (branch `main`, clean apart from untracked docs and `.tmp/`).
Reviewer: Claude. Write code and tests; do not commit.

## Hard rules
- No commits, pushes, stashes, resets, branch changes, dependency installs.
- Never read `research_code/` anywhere. Never read `.env` or credential files.
- Do not use ports 3100–3102, 5180, 5193, 9339 or the profile `%LOCALAPPDATA%/BoxFox/harness`.
- Keep line endings of each file you touch. English UI copy. Use the existing tokens, icons
  (lucide-react), `IconButton`, `cx`, the `notify` pattern and the existing stores.
- Keep changes small and in the style of the surrounding code. Every feature gets Vitest tests.
- Finish with: `pnpm.cmd -s typecheck` and the UI/client Vitest suite (`--maxWorkers=2`). Report
  results honestly, with failures pasted.

A second Codex run changes the backend (`D:\create\BoxFox-Agent-Box\backend`) at the same time.
Do not edit that repo. Part 5 below only consumes the contract that run provides.

---

## 1. Run buttons on shell code blocks in chat

Today `packages/ui/src/components/conversation/CodeBlock.tsx` only has Copy.

- For blocks whose language is one of `bash, sh, shell, zsh, powershell, ps1, pwsh, cmd, bat`
  add a **Run** button (lucide `Play`, label "Run in terminal") next to Copy. Not for `console`,
  `text` or no language (those are usually output).
- Show Run only when the app can run it: desktop (`transport.terminal` exists) and the task has a
  local project path (same condition the Terminal view uses for the Shell sub-tab, see
  `components/workbench/views/Terminal.tsx` `shellNote`). Otherwise only Copy.
- Clicking Run:
  1. Opens the workbench Terminal tab for this task on the **Shell** sub-tab (open the pane if closed).
  2. Writes the block into that shell and runs it. Multi-line blocks run as one unit.
  3. Appends an end marker so the app knows when it finished and with what exit code. Pick the
     marker by the shell actually started (see `apps/desktop/src/terminalManager.ts`): PowerShell
     `; Write-Host "\`e]633;BF;<id>;$LASTEXITCODE\`a"`-style, bash `printf`, cmd `echo`. An OSC
     sequence is preferred because xterm does not print it; if you use plain text, strip it from the
     captured output. Explain your choice in a comment.
- Under the code block show a **run result** part styled like the existing tool parts in
  `conversation/parts.tsx`: status (Running with elapsed time and a spinner / Done · exit 0 /
  Failed · exit N / Stopped), the last ~30 lines of output (ANSI stripped, collapsible, monospace),
  and actions: **Stop** (writes Ctrl+C) while running, **Open terminal**, **Run again**.
- Each block runs on its own when clicked. If the shell is busy with another run, queue the new one
  and show "Queued" until the previous marker arrives.
- Runs live in a small in-memory store keyed by task + message id + block index
  (`state/codeRunStore.ts`). Not persisted.
- To let the chat ask the shell to run something, add a run request channel to the store that
  `ShellTerminal` (Shell sub-tab instance) subscribes to; do not reach into xterm from the chat.
- Tests: language filter; Run hidden without terminal/local project; a fake `TerminalApi` that
  echoes data and the marker drives Running → Done/Failed; Stop writes `\x03`; queueing.

## 2. Browser that fits a narrow pane (owner's image 2)

Problem: when the owner makes the side pane narrow, pages lay out at that narrow width (mobile
layouts, cut-off content) and the agent reads a squeezed page.

Design (decided; do not build the "collapse the task list" variant):
- **Fit mode**: the page lays out at a desktop width (1280 CSS px) and is scaled down uniformly to
  fit the pane. Height follows the pane's aspect ratio, so there are no empty bars and nothing is
  distorted.
- Implement in `apps/desktop/src/browserViews.ts` with CDP
  `Emulation.setDeviceMetricsOverride({ width: 1280, height: round(paneH * 1280 / paneW),
  deviceScaleFactor: 0, mobile: false, scale: paneW / 1280 })` on the view's page, re-applied on
  every bounds change. Coordinate with the existing hidden-page override (`emulatedSize`): one place
  decides the override. If `scale` does not render correctly in Electron, fall back to
  `webContents.setZoomFactor(paneW / 1280)` and say so in the report.
- Mouse input from the owner must still land on the right element when scaled (check it; CDP
  emulation scale handles this, zoom factor does too).
- Modes per view: `auto` (default: fit when pane width < 1100 px, otherwise real width),
  `desktop` (always fit to 1280), `pane` (never fit, real pane width), `mobile` (390 px wide, scaled
  if needed). Toolbar button in `components/browser/BrowserToolbar.tsx` (lucide `Monitor` /
  `Smartphone` / `PanelRight`) opens a small menu to pick; show a subtle "Fit 1280 · 62%" label
  when scaled.
- **Agent tool** `viewport` in `browser/agentEndpoint.ts` (`AGENT_BROWSER_TOOLS`): args
  `{ width: "desktop" | "pane" | "mobile" | "auto" }`, returns `{ mode, layoutWidth, layoutHeight,
  scale }`. The backend run adds the matching `browser_viewport` MCP schema.
- **Agent screenshots** while scaled must be readable: capture with CDP `Page.captureScreenshot`
  at layout size (scale 1) instead of the scaled on-screen pixels. Keep the current path when not
  scaled.
- Tests: mode resolution (`auto` thresholds), metrics computed from pane size, tool arg
  validation, screenshot path choice. Pure functions where possible.

## 3. Screenshot button in the browser toolbar (owner's image 3)

- In the BoxFox browser toolbar (the Browser tab the owner browses in), add a **camera** button
  (lucide `Camera`, label "Screenshot to chat").
- Click: capture the visible page (reuse `capture` in `browserViews.ts`; when in fit mode capture at
  layout size like part 2), then add it to this task's composer as an image attachment chip, the
  same way a picked element's crop goes (`state/webElementStore.ts` + `Composer.tsx`
  `webElementImages`). Use a new kind of chip: "Screenshot · <page title> · <host>" with a
  thumbnail; clicking the thumbnail opens it large; × removes it.
- The sent message carries the PNG as an image attachment plus one line of text context
  (`Screenshot of <url> (<title>), <w>×<h>`). The backend run makes CLI agents accept images.
- Shift+click: capture the full page (CDP `Page.captureScreenshot` with
  `captureBeyondViewport: true`, cap height at 8000 px).
- Tests: chip added with title/url, removed, sent with the message, restored when sending fails.

## 4. "+" opens a New tab page instead of a popup (owner's images 4 → 5)

Today the pane's "+" (`components/workbench/Workbench.tsx`) opens `ViewMenu`, a long popover.

- "+" now shows a **New tab page inside the pane** (like a browser's new tab). While it is shown,
  the "+" button looks selected (`aria-pressed=true`, `bg-active text-fg`, same look as an active
  tab) and no tab is highlighted.
- The page (`components/workbench/NewTabPage.tsx`):
  - A search field at the top, focused: "Search views or enter a URL". Enter on something that
    looks like a URL or domain opens the Browser tab and navigates there (reuse `browser/url.ts`).
    Otherwise it filters the list; Enter opens the first match; arrows move through results.
  - The views list grouped by section with icon, label and shortcut (reuse `useGroupedCatalog`,
    `useShortcutLabel`, `ViewIcon`). Views already open show "Open" and switch to their tab.
  - A **Recently closed** section (last 5 tabs closed in this task, from `workbenchStore`).
  - A **Running now** section when anything runs: background tasks / helpers / command runs
    (reuse what `views/BackgroundTasks.tsx` reads), each row opening Background tasks.
- Picking anything closes the page. Escape returns to the previous tab. Pressing "+" again also
  returns. The pane with no tabs shows this page too (replace the current empty list).
- Keep `ViewMenu` for the title bar "…" button; only the "+" changes.
- Store: `newTab: boolean` (or `active: "new-tab"`) per task in `workbenchStore`, remembered like
  other pane state; `recentlyClosed` list.
- Tests: "+" toggles the page and pressed state; URL input opens browser; filter + Enter opens a
  view; Escape restores the previous tab; recently closed list; empty pane shows the page.

## 5. Wake-ups in the UI (contract from the backend run)

The backend run lets CLI agents start harness-owned background jobs and ask to be woken. Events
arrive on the session stream (`packages/client/src/harness/translate.ts`):

- `job_started {jobId, name, command, cwd, startedAt}`
- `job_exited {jobId, exitCode, durationMs, stopped}`
- `wake_scheduled {id, kind: "timer"|"job", reason, dueAt?, jobId?}`
- `wake_cancelled {id, by: "owner"|"agent"|"stop"|"limit"}`
- `wake_fired {id}`
- `wake_missing {turnId, text}`: the turn ended with the agent saying it would check back, but it
  set no wake-up.
- The wake turn's `user` event has `wake: {id, kind, reason}`.

HTTP (all under the existing session routes, same auth as others):
`GET /sessions/{sid}/jobs`, `GET /sessions/{sid}/jobs/{jobId}/log?tail=200` →
`{lines: string[]}`, `POST /sessions/{sid}/jobs/{jobId}/stop`, `GET /sessions/{sid}/wakes`,
`POST /sessions/{sid}/wakes/{id}/cancel`, `POST /sessions/{sid}/wakes` with
`{afterSeconds, reason}` (used by the "Wake in 2 min" button).

UI:
- A wake turn's user message renders as a small centered row, not a bubble:
  `⏰ Woke up · <reason>` (lucide `AlarmClock`), with the job exit line when kind is job.
- While a wake is pending, a slim row under the last assistant message: "Will check back in 3m ·
  <reason>" or "Waiting for `npm run build` · 1m 12s" with **Cancel**.
- `wake_missing` shows a notice under the reply: "The agent said it would check back but set no
  wake-up." with **Wake in 2 min** and **Dismiss**.
- Background tasks view lists jobs (running with timer and Stop, completed with exit code), click a
  job to see its log tail; pending wakes with Cancel.
- WorkApi/transport methods for the routes above, with the mock transport refusing politely.
- Tests: translate of each event, rendering of wake row / pending row / missing notice, Cancel and
  Stop call the transport.

## Report
List changed files, what you could not do or verify, and the exact test/typecheck output summary.
