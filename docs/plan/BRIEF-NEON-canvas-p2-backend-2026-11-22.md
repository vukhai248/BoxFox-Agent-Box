# Brief: canvas P2, backend (Gemini 4 Neon xhigh)

Written 2026-11-22 by Claude, who reviews and checks live. No commits.
Read first: `SUBAGENT-RULES-canvas-2026-11-22.md` (all rules apply to you too), then `REVIEW-design-canvas-2026-11-22.md`
(§3 C, D, E and the roadmap P2 rows), then the existing code in `backend/src/agentbox/design_mock/` (store, ops, tools,
handoff, fidelity, context, guide, lint, history, comments). Extra rules for agy: never set BypassSandbox, do not run
`agy mcp list`. The Windows sandbox may block the host Python: if `python -m pytest` cannot run, say so; Claude runs it.

Backend repo only. You may edit `backend/src/agentbox/design_mock/**`, `api/routes_design_mock.py`,
`delegation/mcp_server.py` (register tool names in the canvas-gated list), and tests. **No new Python packages**
(the desktop ships only `backend/requirements.runtime.txt`; Pillow is not in it).

## Part 1 (P2-12): component mapping memory
When `mock_mark` succeeds, record which project files implemented which mock sections: for each top-level section of
the frame (`extract_sections`), a signature (tag + sorted class names + section kind) → the files passed to `mock_mark`
that contain that section's text or class names (cheap static match; skip when unsure). Store per **project** (not per
task) in the BoxFox profile: `<profile_dir>/design/_projects/<sha1 of normalised workspace path>/components.json`, max
200 entries, newest wins. `mock_handoff` summary gets `knownComponents` (≤ 8): for sections of this frame whose signature
(or ≥ 60% class overlap) matches, `{section id, file, seenCount}`, with one line in the instructions: reuse these files
before creating new ones. Tests: record on mark, match on a second frame with similar classes, cap, per-project isolation.

## Part 2 (P2-11): compare the built page with the mock
New tool `mock_compare` (args `frame`, `url` (http://localhost or 127.0.0.1 only), optional `width`): uses the in-app
browser bridge (`agentbox.browser_bridge`, only when `endpoint()` is not None; otherwise return a clear error saying the
Browser must be open) to (a) open the given URL and read its text/landmarks with the existing read-only browser
operations, and (b) compare with the mock: section order and kinds (`extract_sections`) against the page's headings,
landmarks and visible text order; texts of the mock missing on the page; texts on the page not in the mock (top 10).
Return a compact JSON (≤ 3 KB) with a score per aspect and the lists, plus `note` saying it is structural, not pixels.
If the bridge offers a screenshot of the page, include it only when `screenshot: true` is passed (images cost tokens).
Look at how `browser_bridge.call` is used by `delegation/mcp_bridge.py` and reuse that path with the same permission
mode checks; do not open a second browser. Tests with a fake bridge (no real browser). Add one line to the `build` topic
of `mock_guide` (keep the guide ≤ 2,000 characters; shorten elsewhere if needed).

## Part 3 (P2-13, storage): keep version history small
Today every batch writes a full `frames/<fid>/vNNNN.html`. Keep the newest 10 versions as plain files; gzip older ones
to `vNNNN.html.gz` (do it after a write, cheaply, at most a few files per call). Every reader (history list, read
version, restore, handoff `previousBuild`, fidelity) must read both forms. Report disk use before/after on a copy of
`D:\boxfox-bench\c6\agent-data\design\784a7c70582d4b0eab114085eac466fb` (copy it into your temp dir; do not modify the
lab data). Tests for both forms.

## Part 4 (P2-14, backend): canvas token meter
`GET /api/design-mock/{sid}/usage` → `{"turns": n, "input": int, "cached": int, "output": int, "frames": k,
"perFrame": {"input": …, "output": …}}` summed from the task's (and its helpers') `usage` events (see how `runner.py`
emits `{'usage': {...}, 'target': {'cli': ...}}`; field names differ per CLI: handle `prompt_tokens` /
`completion_tokens` / `prompt_tokens_details.cached_tokens` and `input_tokens` / `output_tokens` /
`cache_read_input_tokens`). Only turns that touched the canvas (a `design_mock` event during the turn) count. Tests with
recorded event rows.

## Done means
- `python -m pytest backend/tests/unit/test_design_mock*.py backend/tests/unit/test_canvas_gate.py
  backend/tests/unit/test_delegation*.py backend/tests/unit/test_cli_agents*.py --basetemp D:/boxfox-pytest-tmp/p2b
  -p no:cacheprovider -q` passes (it was 357 passed, 3 skipped before you).
- Tool list size with canvas on, before/after; hint and guide sizes.
- Report `D:/boxfox-bench/canvas-p2-backend-report.txt`, a section per part written as you finish it.
