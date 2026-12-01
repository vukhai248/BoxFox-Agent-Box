# Brief S1: storage usage scan (backend) — Gemini 4 Neon high

Written 2026-12-01 by Claude. Plan: `docs/plan/PLAN-app-commands-storage-automations-2026-12-01.md` (Phase S, Round 1
findings, Round 2 "Settings → Storage"). Repo `D:\create\BoxFox-Agent-Box`, branch `design/ui`. **Do not commit.**

## Goal
`GET /api/agent/storage` reports how much disk BoxFox and each CLI use, split by category. **Sizes and file counts only;
never open or read file contents.** No delete/clean endpoint in v1.

## Hard rules
- New files only: `backend/src/agentbox/storage_usage.py`, `backend/src/agentbox/api/routes_storage.py`,
  `backend/tests/unit/test_storage_usage.py`. One edit allowed in `backend/src/agentbox/api/server.py`: register the
  route next to the other `/api/agent/*` routes (follow the `routes_cli_agents` pattern).
- Never edit `backend/src/agentbox/agent_core/**`, the old `frontend/**`, `backend/requirements*.txt`.
- Never read `research_code/`, `.env` or credential files. Do not open `auth.json` or any file's contents.
- Never set BypassSandbox; never use `--dangerously-skip-permissions`; do not run `agy mcp list`.
- Read with `view_file` / `grep_search`; edit with your edit tools. **Do not run any shell command** (Claude runs
  pytest). Files use LF. Do not commit. Standard library only.

## JSON contract (the app brief S2 uses the same shape)
```json
{
  "checkedAt": "2026-12-01T03:10:00Z",
  "partial": false,
  "totalBytes": 12345,
  "sources": [
    {
      "id": "boxfox",            // boxfox | claude | codex | agy | opencode
      "name": "BoxFox",          // BoxFox | Claude Code | Codex | Antigravity | OpenCode
      "installed": true,         // false when none of its roots exist (then bytes 0, categories [])
      "roots": ["C:\\Users\\me\\AppData\\Local\\BoxFox\\harness"],
      "totalBytes": 1234,
      "files": 56,
      "categories": [
        { "id": "sessions", "label": "Sessions & transcripts", "bytes": 1000, "files": 40 },
        { "id": "logs", "label": "Logs", "bytes": 234, "files": 16, "note": "optional short note" }
      ]
    }
  ]
}
```
Category ids and labels (fixed): `sessions` "Sessions & transcripts", `visuals` "Visuals", `attachments` "Attachments",
`artifacts` "Artifacts", `logs` "Logs", `cache` "Browser & app cache", `config` "Config", `other` "Other".
Omit categories with 0 files. Sort sources: `boxfox` first, then by `totalBytes` desc; categories by bytes desc.

## Roots and mapping (Windows first; use `Path.home()` and env vars so it also runs on Linux/macOS in tests)
- **boxfox**: `BOXFOX_AGENT_DATA_DIR` or `%LOCALAPPDATA%/BoxFox/harness` (same rule as `api/server.py` line ~868);
  `~/BoxFox/logs`; `BOXFOX_USER_DATA_DIR` if set (Electron profile → `cache`, except `Local Storage`/`IndexedDB` →
  `config`). In the harness dir: `*.sqlite*` and `sessions*` → sessions, `visuals*` → visuals, `attachments` →
  attachments, `artifacts*` → artifacts, `jobs`/`logs`/`*.log` → logs, rest → other.
- **claude**: `~/.claude`: `projects` → sessions (note "Includes inline images"), `file-history`, `todos` → sessions,
  `debug`, `shell-snapshots`, `statsig` → logs, `cache`, `plugins` → cache, `settings*.json`, `CLAUDE.md`, `agents`,
  `commands`, `skills` → config, rest → other. Never list `.credentials.json` contents (size into config is fine).
- **codex**: `CODEX_HOME` or `~/.codex`: `sessions`, `archived_sessions`, `history.jsonl`, `state_*.sqlite*` → sessions,
  `log`, `logs_*.sqlite*` → logs, `shell_snapshots`, `tmp`, `models_cache.json` → cache, `prompts`, `skills`,
  `config.toml`, `auth.json` → config, rest → other.
- **agy**: `~/.gemini/antigravity-cli`: `brain`, `conversations`, `annotations`, `code_tracker` → sessions, `log` →
  logs, `mcp` → config; plus `~/.gemini/config` → config; `~/.gemini/antigravity`, `~/.gemini/antigravity-ide` if
  present → other.
- **opencode**: honour `XDG_DATA_HOME`/`XDG_CACHE_HOME`/`XDG_STATE_HOME`/`XDG_CONFIG_HOME`, else
  `~/.local/share/opencode` (`opencode.db*`, `storage` → sessions, `snapshot` → other, `log` → logs),
  `~/.cache/opencode` → cache, `~/.local/state/opencode` → other, `~/.config/opencode` → config, and on Windows
  `%LOCALAPPDATA%/opencode`, `%APPDATA%/opencode` → other.
- Never count a file twice: if one root is inside another, skip the nested root.

## Scan rules
- `os.scandir` walk, iterative (no recursion limit issues); do not follow symlinks/junctions (`is_symlink()` and, on
  Windows, skip reparse points via `st_file_attributes & FILE_ATTRIBUTE_REPARSE_POINT`).
- Ignore `PermissionError`/`FileNotFoundError`/`OSError` per entry and keep going.
- Time budget 5 s total (parameter for tests); when exceeded stop, set `partial: true`.
- Run the scan off the event loop (`asyncio.to_thread`). Cache the result in memory for 5 minutes; `?refresh=1`
  bypasses the cache. Only one scan at a time (an `asyncio.Lock`); a second request waits for the running one.
- Public functions: `scan_storage(*, now=None, budget_s=5.0, env=None, home=None) -> dict` (pure, testable with
  `tmp_path` as home and a fake env), and the route handler in `routes_storage.py`.

## Tests (`test_storage_usage.py`, pytest, use `tmp_path`)
- Build a fake home with `.claude/projects/a.jsonl` (100 bytes), `.claude/debug/x.log`, `.codex/sessions/…`,
  `.gemini/antigravity-cli/brain/…`, harness dir via env; assert totals, category mapping, sorting, `installed` false for
  a missing CLI, nested-root de-dup, and that symlinks are not followed (skip that assertion on Windows if symlink
  creation is not permitted).
- A budget of 0 returns `partial: true`.
- The route returns the contract shape (use the aiohttp test client pattern already used in other `tests/unit/test_*`
  route tests; grep for `aiohttp_client` or `TestClient`).
