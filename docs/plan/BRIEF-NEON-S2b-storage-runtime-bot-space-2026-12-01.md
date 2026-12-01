# Brief S2b: storage `runtime` category + Bot space (app) — Gemini 4 Neon high

Written 2026-12-01 by Claude. App repo `D:\create\BoxFox-App-canvas`, branch `feat/design-canvas`. Follows S2 (your
Storage section is in place; vitest and typecheck pass). **Do not commit. No shell commands: never call run_command.**
Read with `view_file` / `grep_search`, edit with your edit tools. Files use LF. No new npm dependencies. Edit only
`packages/protocol/src/**` and `packages/ui/src/**` (incl. tests).

## Part 1: `runtime` storage category
The backend adds a category id `runtime`, label "Runtime & plugins" (CLI runtimes, packages and plugins stored in the
CLI home; e.g. Codex `packages` 2 GB). Today `parseStorageReport` maps unknown ids to `other`, which would merge it.
- `packages/protocol/src/storage.ts`: add `"runtime"` to `STORAGE_CATEGORY_IDS` (after `config`, before `other`).
- If `Storage.tsx` has any per-category map, include `runtime`. Add one test case that a `runtime` row renders with
  its label.

## Part 2: replace the Automations space with a Bot space
The owner removes Automations for now; the rail slot becomes **Bot** (a bot will be built there later). v1 is a clean
placeholder page, no backend.
- `state/appStore.ts`: `Space` and `RAIL_SPACES` use `"bot"` instead of `"automations"`. If a persisted/restored space
  value is `"automations"`, treat it as `"bot"` (grep how the space is restored; if it is not persisted, skip this).
- Delete `components/spaces/AutomationsSpace.tsx`; add `components/spaces/BotSpace.tsx` using `SpaceFrame`
  (`title="Bot"`, `testId="bot-space"`) and `EmptyState` with lucide `Bot` icon, title "Bot is coming", detail
  "Build a bot that works for you from chat apps and schedules. This space is being designed." No buttons.
- Update every reference: `components/shell/Spaces.tsx`, `app/BoxFoxApp.tsx`, `components/shell/ActivityRail.tsx`
  (label "Bot", lucide `Bot` icon, digit 4), `components/titlebar/TitleBar.tsx`, `components/palette/commands.tsx`
  (`action:go-bot`, "Go to Bot"), `components/settings/sections/Shortcuts.tsx` ("Go to Tasks, Machines, Inbox or Bot"),
  `components/spaces/SpaceFrame.tsx` comment, and `test/shell.test.tsx` (expectations for the new label/testId).
- `grep_search` for `automations` / `Automations` across `packages/ui/src` afterwards; none should remain except
  unrelated text.
