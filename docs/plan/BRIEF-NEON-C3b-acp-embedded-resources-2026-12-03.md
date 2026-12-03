# Brief C3b: embed small text files for `@path` over ACP — Gemini 4 Neon high

Written 2026-12-03 by Claude. Follows C3 (`BRIEF-NEON-C3-acp-resource-links-2026-12-03.md`, your uncommitted work:
`cli_agents/at_mentions.py`, `acp_shim._prompt_blocks`). Same hard rules as C3 (edit only `cli_agents/acp_shim.py`,
`cli_agents/at_mentions.py`, `tests/unit/test_at_mentions.py`, `tests/unit/test_cli_agents_acp.py`; **no shell, no
subagents, never guess a path, LF, stdlib only, do not commit**).

## Why (live result)
A real Antigravity turn got the `resource_link` (it quoted the absolute path) but said it had no content: a
`resource_link` is only a pointer. Claude Code inlines `@path` content. Both ACP agents report
`promptCapabilities.embeddedContext: true` (checked live: agy `{'image': True, 'audio': False, 'embeddedContext': True}`,
opencode `{'embeddedContext': True, 'image': True}`), so we can send ACP embedded resources.

## Changes
1. `at_mentions.py`: new `prompt_resource_blocks(prompt, project_dir, *, embed=True, max_files=20,
   max_embed_bytes=256 * 1024, max_total_embed_bytes=1024 * 1024) -> list[dict]`. For each resolved file:
   - if `embed` and size ≤ `max_embed_bytes` and the running total stays ≤ `max_total_embed_bytes` and the bytes decode
     as UTF-8 (no NUL byte): `{"type": "resource", "resource": {"uri": path.as_uri(), "mimeType": <guess or
     "text/plain">, "text": <decoded text>}}`;
   - otherwise the existing `resource_link` dict.
   Keep `resource_links()` for compatibility.
2. `acp_shim.py`: `main()` already reads `init = agent.request('initialize', …)` and `capabilities =
   init.get('agentCapabilities')`. Pass `embed = bool((capabilities.get('promptCapabilities') or {}).get('embeddedContext'))`
   into `_prompt_blocks(prompt, cwd, embed=...)`, which now calls `prompt_resource_blocks`. Make sure the capabilities
   value used is the one from the final successful session attempt (the loop may restart the agent). Text block first,
   unchanged; slash prompts still get no blocks; any exception → text only.

## Tests
- Small `.md`/`.py` → `resource` with exact text and mimeType; file over the limit → `resource_link`; binary (contains
  NUL) → `resource_link`; total cap switches later files to links; `embed=False` → links only.
- ACP fake agent: with `embeddedContext: true` the prompt has a `resource` block; with it absent, a `resource_link`.
