# Brief: canvas P0, backend (Gemini 4 Neon xhigh)

Written 2026-11-22 by Claude, who reviews. No commits.
Read first, in this order:
1. `BRIEF-NEON-canvas-p0-contract-2026-11-22.md` (same folder): the API you must implement exactly.
2. `REVIEW-design-canvas-2026-11-22.md` sections C, D, G: why.
3. "Hard rules" in `BRIEF-CODEX-canvas-live-run4-2026-11-17.md`. All apply. Extra: never set BypassSandbox,
   do not run `agy mcp list`, pytest `--basetemp D:/boxfox-pytest-tmp/p0b`.

Repo: `D:\create\BoxFox-Agent-Box`, branch `design/ui`, much uncommitted work: keep it.
You may edit: `backend/src/agentbox/design_mock/**`, `delegation/mcp_bridge.py`, `delegation/mcp_server.py`,
`cli_agents/runner.py` (only the hint/tool-gating part of a turn), `api/routes_design_mock.py`, and tests under
`backend/tests/unit/` for these. Do not edit `canvas_gate_prompts.json` labels.
The app side is done by another agent at the same time in another repo; do not touch it.

Goal: spend tokens on the canvas only when it helps, understand how the owner wants a design used, and let
the owner edit a mock without an agent. Performance and token use matter more than features: keep every
always-sent text short.

## Part 1: the canvas gate (new `design_mock/gate.py`)

`classify_prompt(text) -> "explicit" | "probable" | "none"` and
`canvas_level(store, sid, prompt) -> "full" | "offer" | "off"` following contract §3.

- Replace `wants_design_hint` and `design_prompt_hint` (keep the old names as thin wrappers if tests or
  callers use them). No model calls; plain rules. Vietnamese and English. Normalise case and Vietnamese
  diacritics carefully (keep both "màn hình" and "man hinh").
- Signals, at least:
  explicit: `/design`; canvas / mock / mockup / wireframe / phác (thảo) / vẽ mock / phương án / variants;
  "frame f<N>" or "mock_handoff" in text (canvas button texts); "thiết kế"/"design" followed by a UI object
  (app, màn hình, screen, trang, page, giao diện, UI, dashboard, layout...) within a few words.
  probable: UI objects plus make/change words (tạo, thêm, làm lại, sắp xếp, đẹp, restyle, build ... UI/page/
  screen/trang/màn hình/nút/bố cục/landing/onboarding...).
  none-overrides (win over probable, and over the generic "design" word): bug/lỗi/crash/fix/test/CI/log/
  schema/database/API/backend/queue/deploy/commit/README/refactor/cache, an explicit file path or extension
  (`Button.css`, `src/...`), "design pattern", "giao diện dòng lệnh"/CLI.
- Remember the level of the last turn per task (session meta or a small file in the task's design folder) for
  the "previous turn" rule.
- Test `test_canvas_gate.py`: on the fixture, ≥ 90% of labels match and **no `none` prompt is `explicit`**;
  print the mismatches in the assertion message. Plus table tests for every row of contract §3, including
  settings `auto` and `off`, the previous-turn rule and the frame-id rule.

## Part 2: list canvas tools only when the level is not `off`

- `mcp_server.py` lists the `mock_*` tools only when env `BOXFOX_CANVAS_TOOLS=1` (same pattern as
  `BOXFOX_DESKTOP_TOOLS`); calls to a `mock_*` tool without it return a clear error.
- `cli_config(...)` gets `canvas: bool`; pass it through every CLI branch exactly like `desktop` (Claude
  `--allowedTools`, Codex `approval_mode` + `env_vars`, ACP server env and `allowTools`, OpenCode inherits env).
  When false, the `mock_*` names must not be in any allow list either.
- `runner.py`: compute the level once per turn (before building args), use it for both the hint and
  `cli_config`. Terminal sessions (`runner.py` ~line 683) keep canvas tools on.
- Delegated helpers: a helper whose goal names a frame id gets `full`. Check `delegation/service.py` only to see
  how a child turn starts; do not change its behaviour beyond passing the level.
- Hints (in `tools.py`, keep them short; measure and put the sizes in the report):
  - `full`: rewrite `PROMPT_HINT` so it also says: build each screen in 4–6 `mock_edit` calls of about 1.5–3 KB
    each (not one call per tiny section); put the shared look in one `style.set` first; delegate to helpers only
    for 5 or more screens or when the owner asks, and then give each helper its frame id and a 2–4 line spec of
    its screen (the shared style is already on the frame); use `node.move` to reorder and `input.fill` to show
    sample input instead of re-inserting. Target ≤ 1,200 characters.
  - `offer`: one sentence, ≤ 300 characters (contract §3).
  - Update `_EDIT_DESCRIPTION` to match (batch size, `style.set`). Keep the `mock_edit` schema small: measure the
    tool-list size before and after and put both in the report; it must not grow by more than 300 characters.
- Tests: tool list with and without the env; each CLI branch with canvas on/off; runner picks hint + tools from
  one level (fake CLI); helper with frame id gets tools.

## Part 3: shared style (`style.set`)

Contract §4. In `ops.py`/`store.py`: store `sharedHead` in the task meta, compose heads in `_public_frame`,
version files and `build_standalone_html`; `handoff` `css` part and token extraction include the shared style
once. Tests: create 4 frames without head after `style.set` → each composed head contains the style; changing it
bumps every version and emits `head` events; handoff tokens count shared colours once; size caps apply.

## Part 4: scope × mode for building in code

Contract §2. In `fidelity.py`: instruction text per scope (screen/part reuse today's guide/exact texts; write
`layout`, `style`, `component` texts, ≤ 900 characters each, same numbered style, all ending with `mock_check`
→ `mock_mark` → tell the owner what differs). `check_fidelity` judges per the contract table (layout: section
count and order from `extract_sections` compared with headings/landmarks found in the code is fine as a static
heuristic; say its limits in `note`). `mock_handoff`, `mock_check`, `mock_mark` take `scope` (string enum only)
and store it. Status route accepts `scope` and `node`. Tests for each scope: instructions picked, defaults from
the frame, check judging rules, part/component without node → error.

## Part 5: owner edits route

Contract §1, in `routes_design_mock.py` + a function in `store.py` (`apply_owner_ops`). Reuse `apply_ops`
internals; do not duplicate sanitising. Tests: allowed and refused ops, version conflict, lock held by an agent,
status reset after edit, event agent is owner, `ops.jsonl` entry has `by: "owner"`.

## Part 6: settings route

Contract §3 settings routes. Tests: default `ask`, set/get, invalid value 400, unknown session 404.

## Done means
- `python -m pytest backend/tests/unit/test_design_mock*.py backend/tests/unit/test_canvas_gate.py
  backend/tests/unit/test_delegation*.py backend/tests/unit/test_cli_agents*.py --basetemp D:/boxfox-pytest-tmp/p0b
  -p no:cacheprovider -q` all pass (report counts; say which failures, if any, existed before you started).
- Report `D:/boxfox-bench/canvas-p0-backend-report.txt`: per part, files, tests, the gate accuracy with the
  mismatch list, tool-list sizes (all tools; canvas off vs on), hint sizes, and what you did not verify.
- Write the report section of each part as you finish it, so a stop in the middle leaves usable work.
