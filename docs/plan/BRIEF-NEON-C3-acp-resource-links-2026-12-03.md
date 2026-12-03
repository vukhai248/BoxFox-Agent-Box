# Brief C3: `@path` as ACP resource links for Antigravity and OpenCode — Gemini 4 Neon high

Written 2026-12-03 by Claude. Follows C1 (`BRIEF-NEON-C1-commands-mentions-backend-2026-12-03.md`, committed as
5e43d06b). Repo `D:\create\BoxFox-Agent-Box`, branch `design/ui`. **Do not commit.**

## Hard rules
- Edit only: `backend/src/agentbox/cli_agents/acp_shim.py`, `backend/src/agentbox/cli_agents/runner.py`, a new
  `backend/src/agentbox/cli_agents/at_mentions.py`, and tests under `backend/tests/unit/` (new file
  `test_at_mentions.py`; you may add cases to `test_cli_agents_acp.py`).
- Never edit `agent_core/**`, the old `frontend/**`, `requirements*.txt`. Never read `research_code/`, `.env`,
  `auth.json` or credential files. Never set BypassSandbox; never use `--dangerously-skip-permissions`; do not run
  `agy mcp list`.
- **No shell commands: never call run_command or any terminal tool.** No subagents. Never guess a path; known files are
  listed above plus `backend/src/agentbox/api/project_workspace.py` (`lexically_inside`, read only). Files use LF.
  Standard library only.

## Why
C1 added `resolve_at_mentions()` in `runner.py` and uses it only for Codex (a "Referenced files" block). Antigravity
and OpenCode run over ACP through `acp_shim.py`, which sends `session/prompt` with only
`[{'type': 'text', 'text': prompt}]` (line ~435). So `@src/app.ts` reaches them as plain text. ACP requires every
agent to accept `resource_link` content blocks, so we can attach the files.

## Changes
1. New `cli_agents/at_mentions.py` (stdlib only, no imports from other agentbox modules, because `acp_shim.py` runs as
   a standalone script): move `_AT_MENTION_RE`, `_resolve_project_file`, `resolve_at_mentions`, `AT_MENTION_MAX_FILES`
   there, with a local copy of `lexically_inside` (same logic as `api/project_workspace.py`). Add
   `resource_links(prompt, project_dir, max_files=20) -> list[dict]` returning
   `{"type": "resource_link", "uri": path.as_uri(), "name": path.name}` per resolved file (add `"mimeType"` from
   `mimetypes.guess_type` when known, and `"size"` from `stat().st_size`).
2. `runner.py`: import those names from `.at_mentions` (keep `format_codex_at_mentions` / `append_codex_at_mentions`
   working; existing tests import `resolve_at_mentions` etc. from `runner`, so keep them importable there).
3. `acp_shim.py`: import with a fallback that works both as a package module and as a script:
   `try: from .at_mentions import resource_links` / `except ImportError: from at_mentions import resource_links`
   (when run as a script its folder is `sys.path[0]`; check this is true for how `adapters.py` launches it:
   `[sys.executable, str(Path(__file__).with_name('acp_shim.py')), '--', ...]`). Build the prompt blocks as the text
   block followed by `resource_links(prompt, cwd)`. The text stays unchanged. If resolving raises, send text only.
4. Slash turns: if the prompt starts with `/`, do not add links (commands parse their own arguments).

## Tests
- `test_at_mentions.py`: plain and quoted `@` tokens, trailing punctuation, paths outside the project (`@../x`,
  absolute, UNC) ignored, missing files ignored, dedupe, max_files, `as_uri()` encodes spaces, mimeType for `.py`/`.md`.
- ACP: with a fake agent (follow `test_cli_agents_acp.py` fakes), a prompt `see @a.py and @"My Docs/b c.md"` sends
  `prompt` = text block + two `resource_link` blocks; `/compact @a.py` sends only the text block.
- Existing C1 tests for Codex helpers still pass unchanged.
