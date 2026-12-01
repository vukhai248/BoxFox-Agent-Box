# Brief S2: Settings → Storage (app) — Gemini 4 Neon high

Written 2026-12-01 by Claude. Plan: `docs/plan/PLAN-app-commands-storage-automations-2026-12-01.md` (Round 2
"Settings → Storage" is the UI spec; follow it). App repo `D:\create\BoxFox-App-canvas`, branch `feat/design-canvas`.
**Do not commit.**

## Goal
A new Settings section "Storage" that shows disk usage of BoxFox and each CLI, like the Claude desktop Storage dialog:
total, stacked bar, one card per source with category rows, Open folder, Refresh. No Clean button in v1.

## Hard rules
- Edit only: `packages/ui/src/**` (settings section, index, view, client call, tests), `packages/client/src/**` (one
  fetch helper for the new route, if the client package is where other `/api/agent/*` calls live), `packages/protocol/
  src/**` (types + `PlatformInfo.openPath?`), and in `apps/desktop/src/`: `ipcChannels.ts`, `preload.ts`, `main.ts` for
  the `openPath` IPC only.
- Never read `research_code/`, `.env` or credential files. Never set BypassSandbox; never use
  `--dangerously-skip-permissions`; do not run `agy mcp list`.
- Read with `view_file` / `grep_search`; edit with your edit tools. **Do not run any shell command** (Claude runs
  vitest, tsc and the build). Files use LF. Do not commit. No new npm dependencies.

## Data
`GET /api/agent/storage` (and `?refresh=1`) on the harness. Contract (same as backend brief S1):
```ts
interface StorageCategory { id: "sessions"|"visuals"|"attachments"|"artifacts"|"logs"|"cache"|"config"|"other"; label: string; bytes: number; files: number; note?: string }
interface StorageSource { id: "boxfox"|"claude"|"codex"|"agy"|"opencode"; name: string; installed: boolean; roots: string[]; totalBytes: number; files: number; categories: StorageCategory[] }
interface StorageReport { checkedAt: string; partial: boolean; totalBytes: number; sources: StorageSource[] }
```
Find how other settings sections call harness routes (grep `"/api/agent/` in `packages/client` and `packages/ui`) and do
the same; the mock/web backend returns an error state ("Requires the BoxFox backend.").

## UI (follow Round 2 spec exactly)
- Register `storage` in `components/settings/settingsIndex.ts` (group "App", before "advanced", title "Storage",
  description "Disk space used by BoxFox and connected CLIs."), icon `HardDrive` in `SettingsView.tsx`, new
  `components/settings/sections/Storage.tsx` using `SettingsSection` / `SettingsCard` and existing `Button`, `Badge`,
  `Spinner`, `EmptyState`, `SettingsWarning`.
- Overview card: total (text-lg semibold tabular-nums), "across N sources · Checked Xm ago" (`relativeTime`, `useNow`),
  Refresh button (`RotateCw`); stacked bar like `ContextPopover` (h-2.5 rounded-full bg-surface-3), one colour per source;
  legend with dot, name, size, %.
- Source cards: BoxFox first, then by size; sources with `installed: false` collapse into one line "Not installed: Codex,
  OpenCode". Header: `CliMark` for CLIs (component `components/common/CliMark.tsx` exists; map `agy` id), BoxFox logo
  mark or a dot for BoxFox, name, total, "Open folder" (`FolderOpen`, opens `roots[0]`; on web: "Copy path" + toast),
  path in `bf-mono text-xs text-fg-3`. Rows `divide-y divide-line`: label, note (if any, text-fg-3), files count, size,
  % of source (tabular-nums). Small inline bar per row is welcome.
- States: loading ("Scanning storage…", `role=status`), refreshing (data at opacity-70, "Refreshing…"), partial
  (`SettingsWarning` "Scan timed out — partial totals." + `Badge` warning "Partial"), error (`role=alert` "Could not read
  storage usage." + Retry), empty (`EmptyState` `HardDrive` "No storage data found").
- Bytes: add or extend a `formatBytes` that handles B/KB/MB/GB/TB with one decimal ≥ 10 → no decimal (reuse
  `components/files/workspaceHooks.ts` or `media/mediaUrls.ts`; keep one shared helper and its existing callers working).

## `openPath` IPC (desktop only)
- `ipcChannels.ts`: `openPath: "boxfox:open-path"`. `preload.ts`: `openPath(path: string): Promise<{ ok: boolean; error?:
  string }>`. `main.ts`: `ipcMain.handle`, `isTrustedSender` check like neighbours; allow only an **absolute path to an
  existing directory** that is inside `os.homedir()`, `%LOCALAPPDATA%`, `%APPDATA%`, `BOXFOX_AGENT_DATA_DIR` or
  `BOXFOX_USER_DATA_DIR`; otherwise return `{ ok: false, error }`. Then `shell.openPath(dir)`.
- `PlatformInfo` gets optional `openPath`; the UI uses it when present.

## Tests (vitest, under `packages/ui/src/test/`)
- Renders total, sources in order, collapsed "Not installed" line, category rows with formatted sizes.
- Partial badge and warning; error state with Retry calling the loader again; loading state.
- "Open folder" calls `platform.openPath(roots[0])`; without it shows "Copy path".
- `formatBytes` cases: 0 → "0 B", 1536 → "1.5 KB", 10 * 1024**3 → "10 GB".
