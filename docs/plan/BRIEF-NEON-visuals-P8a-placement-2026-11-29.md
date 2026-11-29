# Brief P8-a: let the agent decide when and where to draw (Gemini 4 Neon high)

Written 2026-11-29 by Claude (reviewer). Plan: `docs/plan/PLAN-visuals-motion-quality-2026-11-29.md`, section 5 "P8".
Evidence: `docs/plan/visual-baseline-2026-11-29.md`, section "Vị trí hình trong câu trả lời". **Do not commit.**

## Why
Three CLIs answered three questions that each have 2–3 parts (LLM training stages; TCP then TLS; RAG ingest then
answer). In 9 of 9 answers there was exactly **one** visual, and it sat at the **top**, before any explanation.
The current wording causes this:
- the hint says "show_visual for **one** inline visual";
- it says "Reply in **2-4 takeaway sentences**" after the visual, which pushes the agent to draw first and then write a
  short tail.

The owner wants the agent to judge on its own, the way a good teacher at a whiteboard does:
- draw **only** when words alone get hard to follow (a flow, an architecture, a comparison, a timeline, many numbers),
  or when the user asks; most answers need no visual;
- put each visual **right after the paragraph it explains**: explain part A, draw A, explain part B, draw B if B
  needs one; never open the answer with a visual;
- the reply length follows the question: clear and complete, not padded. No fixed sentence count.

## Hard rules
- Part 1 works only in `D:\create\BoxFox-Agent-Box\backend\src\agentbox\visuals\tools.py` and
  `D:\create\BoxFox-Agent-Box\backend\tests\unit\test_visuals.py`.
- Part 2 works only in `D:\create\BoxFox-App-canvas\packages\ui\src\lib\visual\kit\count.ts` and
  `...\kit\entry.test.ts`. Do **not** try to regenerate `visualKit.generated.ts`; Claude does that.
- Never edit `backend/src/agentbox/agent_core/**`, the old `frontend/**`, `backend/requirements*.txt`, or `apps/desktop/**`.
- Never read `research_code/`, `.env` or credential files.
- Never set BypassSandbox; never use `--dangerously-skip-permissions`; do not run `agy mcp list`.
- Keep line endings as they are. Do not commit.

## Part 1: `PROMPT_HINT` and `_SHOW_VISUAL_DESCRIPTION` in `tools.py`
Rewrite both strings. Keep the limits: hint **≤ 450** characters, description **≤ 900**. Keep these words so the existing
test passes: "flow", "architecture", "comparison", "6" (for "6 or more numbers"). Keep "Never publish externally" in the
hint, and in the description keep "Read visual_guide first; pass id for v2+; fix lint errors and retry at most twice"
(you may shorten the wording but keep all three points).

Content both strings must carry (the description in more detail, the hint compressed):
1. **When to draw:** only when prose alone would be hard to follow: a flow/pipeline/loop, an architecture or
   deployment, a comparison of 2–4 options, a timeline, or 6 or more numbers; or when the user asks. Skip short answers,
   definitions, code-only answers, small lists or tables. Keep the "even without 'vẽ'" idea (draw unasked when it
   helps).
2. **Where:** write the explanation in order; call show_visual **at the point where that part is explained**, right
   after its paragraph, then continue writing. An answer with several hard parts may have one small visual per part;
   parts that read fine as text get none. **Never start the answer with a visual.**
3. **Text vs visual:** the visual shows structure; the text explains why and how. Do not repeat the visual's labels or
   steps as a list. Do not point at its position ("above", "below", "khung bên dưới").
4. **Follow-ups:** to change an earlier visual, pass its id (new version) instead of drawing a new one.
5. Inside the visual: the diagram/chart plus at most one short detail panel; long tables and prose go in chat.

Remove: "one inline visual", "Reply in 2-4 takeaway sentences", "Afterward, reply in 2-4 sentences". The first words
of the description may say "Render an interactive visual" (not "one").

Suggested hint (check the length yourself; adjust wording if needed):
> Draw inline with show_visual (read visual_guide once first) only when prose alone gets hard: a flow/pipeline/loop,
> architecture, comparison of 2-4 options, timeline, 6+ numbers, or the user asks. Skip short answers, definitions,
> code, small lists. Place each visual right after the paragraph it explains, then keep writing; one per hard part,
> never open with one. Don't repeat its labels or say "above"/"below"; pass id to update. Never publish externally.

### Tests (add to `test_visuals.py`, next to `test_auto_mode_description_and_prompt_hint`)
- Neither string contains "2-4 sentences", "2-4 takeaway" or "one inline visual".
- Both strings contain wording about placement: `"after the paragraph"` (or `"right after"`) and `"never open"`
  (case-insensitive). Pick exact phrases and assert them.
- Both still say "above" only inside the "don't say above/below" instruction (i.e. the word "above" is present).
- The description contains "id" and "visual_guide".

## Part 2: count-up number format in `kit/count.ts`
Bug seen live: a KPI written as `<b data-bf-count="2191">2.191</b> tr` showed "2,191 tr", and "120,8%" became "120.8%".
The cause: the locale comes from `document.documentElement.lang`, and the frame is always `lang="en"`.

Fix:
- Locale priority: `data-bf-locale` attribute on the element > locale inferred from the element's **original text**
  (the agent's fallback text, read once before the first rewrite and remembered per element) > `"vi-VN"`.
  Stop using `document.documentElement.lang`.
- Inference from the original text (find the first number-looking run like `[\d.,]+`):
  - If it has a fraction (the target has decimals): the separator just before the last digit group is the decimal mark;
    `,` → `"vi-VN"`, `.` → `"en-US"`.
  - Else, if it has a grouping separator between 3-digit groups: `.` → `"vi-VN"`, `,` → `"en-US"`.
  - Else: no inference (fall through to `"vi-VN"`).
- Keep the existing signature/WeakMap logic so a re-render with the same values does not restart; the remembered original
  text must not be replaced by the kit's own formatted text.

### Tests (in `entry.test.ts`, jsdom, with the frame's `lang="en"` set on `<html>`)
- `2.191` with target 2191 ends as `2.191`.
- `120,8` with target 120.8 ends as `120,8`.
- `1,250` with target 1250 ends as `1,250` (en-US inferred).
- `data-bf-locale="en-US"` wins over the text.
- Plain `42` ends as `42`.
- Update any existing test that relied on `documentElement.lang`.

## Run and report
From `D:\create\BoxFox-Agent-Box\backend`:
- `python -m pytest tests/unit/test_visuals.py --basetemp D:/boxfox-pytest-tmp/p8a -p no:cacheprovider -q`

From `D:\create\BoxFox-App-canvas`:
- `node ./node_modules/vitest/vitest.mjs run --configLoader native packages/ui/src/lib/visual/kit/entry.test.ts`
- `node ./node_modules/typescript/bin/tsc --noEmit -p packages/ui/tsconfig.json`

Write `D:\boxfox-bench\visuals-p8a-report.txt` with: the changed files; the final hint and description text with their
lengths; the test summary lines; anything you could not verify.
