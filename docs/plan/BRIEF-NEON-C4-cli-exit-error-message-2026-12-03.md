# Brief C4: show the CLI's own error when it exits non-zero — Gemini 4 Neon high

Written 2026-12-03 by Claude. Repo `D:\create\BoxFox-Agent-Box`, branch `design/ui`. **Do not commit.**

## Hard rules
- Edit only `backend/src/agentbox/cli_agents/runner.py` (function `_classify_cli_failure`) and one test file under
  `backend/tests/unit/` (add to the file that already tests `_classify_cli_failure`; if none, new
  `test_cli_failure_message.py`).
- **No shell commands, no subagents, never guess a path.** LF. Do not commit. Never read `.env`, `auth.json`,
  `research_code/` or credential files.

## Bug (root cause, verified)
An OpenCode turn on the owner's machine failed with only "CLI_AGENT_EXIT: CLI exited with code 1." The real reason
was known: `acp_shim.py` emitted `{"type": "error", "message": "session/prompt failed: Authentication required:
provider authentication required"}` on stdout and exited 1. `runner.py` collects that into `event_error_lines` (via
`_event_error_lines`), but `_classify_cli_failure()` builds the exit message from `stderr_lines` only, so the reason
is dropped. (The machine's OpenCode API key had expired; that part is not a BoxFox bug.)

## Change
In `_classify_cli_failure`, when `returncode` is non-zero and there is no safe stderr line, use the last safe line of
`event_error_lines` (filtered with `_is_secret_line`, cut to `DIAG_LINE_MAX`):
`CLI exited with code {returncode}: {line}`. Keep the quota branch first and stderr preferred when present.

## Tests
- returncode 1, no stderr, event lines `["session/prompt failed: Authentication required: provider authentication
  required"]` → message contains "Authentication required".
- returncode 1, stderr present and event lines present → stderr line wins (unchanged behaviour).
- returncode 1, only a secret-looking event line (use a line `_is_secret_line` flags; read that function) → plain
  "CLI exited with code 1." (no leak).
- Quota line in event lines still → `CLI_AGENT_QUOTA`.
