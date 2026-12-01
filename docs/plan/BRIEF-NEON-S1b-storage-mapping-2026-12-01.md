# Brief S1b: storage mapping follow-up (backend) — Gemini 4 Neon high

Written 2026-12-01 by Claude. Follows `BRIEF-NEON-S1-storage-backend-2026-12-01.md` (same hard rules: edit only
`backend/src/agentbox/storage_usage.py`, `backend/src/agentbox/api/routes_storage.py`,
`backend/tests/unit/test_storage_usage.py`; **no shell commands, never call run_command**; LF; do not commit).

## Why
A real scan on the owner's machine took 5.02 s (partial) and put 3.8 GB of Codex into "Other": the CLIs keep their
own runtimes and plugins in their home folders. Measured top-level folders:
Codex `packages` 2.0 GB, `plugins` 514 MB, `.sandbox-bin` 448 MB, `sessions` 359 MB, `archives` 289 MB, `cache` 132 MB,
`.tmp` 98 MB, `.sandbox` 16 MB. Antigravity `bin` 13 MB, `builtin`. Claude `plugins` 176 MB, `backups`, `jobs`.

## Changes
1. New category id `runtime`, label `"Runtime & plugins"`, placed after `config` and before `other` in
   `CATEGORY_LABELS`.
2. Mapping:
   - Codex: `packages`, `plugins`, `.sandbox-bin`, `.sandbox` → runtime; `archives` → sessions; `cache`, `.tmp` → cache
     (keep `tmp`, `shell_snapshots`, `models_cache.json` → cache).
   - Claude: `plugins` → runtime (no longer cache); `backups` → config; `jobs` → logs.
   - Antigravity CLI: `bin`, `builtin` → runtime; `cache` → cache.
3. Time budget: default 20 s (both `scan_storage` and `DEFAULT_BUDGET_S` in `routes_storage.py`). The result is cached
   5 min already.
4. Tests: add assertions for the new mapping (one codex `packages/x.bin`, `archives/y.jsonl`, `.tmp/z`; claude
   `plugins/p.js`; agy `bin/a.exe`) and that `runtime` has label "Runtime & plugins". Keep existing tests passing.
