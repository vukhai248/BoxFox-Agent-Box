# Brief P5: free-form diagrams; no house shape (Gemini 4 Neon high)

Written 2026-11-29 by Claude (reviewer). Plan: `docs/plan/PLAN-visuals-motion-quality-2026-11-29.md`, section 5 "P5".
Anchor commit: backend `e0c08a9e`. **Do not commit.**

## Why
The owner keeps seeing the same diagram for every architecture or flow question: a row of rounded **pill** boxes,
dotted arrows, a dashed group box with a mono italic label, small pill edge labels, one orange "focus" node. Example:
"how does a sentence go through a Transformer" gives five pills in a row and two pills under a dashed box.

The cause is the `diagram` topic in `backend/src/agentbox/visuals/guide.py`:
- `_DIAGRAM_RECIPE` states that look as rules: "Nodes: pill `rx = height/2`, 170–210 × 64–84", "Max 7 nodes/view",
  dotted `2 4` edges, edge-label pills, a flow dot on every edge, a fixed `viewBox 720`.
- The only diagram example, `EXAMPLE_ARCH_TABS` (about 9 KB), uses exactly that look, so agents copy it.

When the owner asked for a "full Transformer", the agent broke out of the recipe (more than 7 blocks) and drew a much
better figure: rectangular blocks stacked bottom to top as in the paper, colours by block kind, a legend, residual
paths. Drawings that never touched the recipe (attention arcs between words; a grid comparing autoregressive vs
diffusion decoding) were also good.

**Owner decision:** BoxFox provides only the frame (the card the visual renders in, tokens, the runtime helpers).
What is drawn and how (shape, layout, sizes, colours, direction) is the agent's choice. Remove the pill look
completely, remove the node cap, and teach "pick the layout that fits the content" instead of one template.

## Hard rules
- Work only in `D:\create\BoxFox-Agent-Box\backend\src\agentbox\visuals\guide.py`,
  `...\visuals\__init__.py` (only if an export name changes) and `D:\create\BoxFox-Agent-Box\backend\tests\unit\test_visuals.py`.
- Never edit `backend/src/agentbox/agent_core/**`, the old `frontend/**`, `backend/requirements*.txt`, or anything in
  `D:\create\BoxFox-App-canvas`.
- Never read `research_code/`, `.env` or credential files.
- Never set BypassSandbox; never use `--dangerously-skip-permissions`; do not run `agy mcp list`.
- Keep line endings as they are. Do not commit.
- Do not change `PROMPT_HINT` or `_SHOW_VISUAL_DESCRIPTION` in `tools.py` (just updated in P8-a).

## What to change in `guide.py`

### 1. Replace `_DIAGRAM_RECIPE` (target ≤ 2,200 characters)
Rename is optional; keep a module constant the topic uses. New content, in this order:

1. **No house style.** One sentence: "You choose shapes, layout, direction, sizes and colours; there is no BoxFox house
   shape. Do not default to rounded pills in a row."
2. **Pick the layout from the content** (a short list, one line each; mixing is fine):
   - stacked layers, bottom to top or top to bottom: neural network blocks (Transformer layer, CNN), network/OSI
     stacks, tech stacks;
   - sequence with lifelines and horizontal messages: protocols, auth flows, handshakes, request/response;
   - grid or matrix: attention weights, causal masks, KV cache growth, state tables;
   - flow (left to right or top to bottom, with branches and loops): pipelines, algorithms, agent loops;
   - topology with nested groups: deployments, networks, who can reach what;
   - side-by-side columns: comparisons of 2–4 options;
   - timeline: events over time.
3. **Detail follows the question.** A general question gets the few blocks that carry the idea. A detailed request
   ("chi tiết", "từng layer", "đầy đủ", shapes/dimensions) shows every real component the user asked about (e.g.
   Add & Norm, softmax, residual paths, tensor shapes). No cap on block count; when one view gets crowded, split into
   tabs, a zoom-in step, or several smaller visuals placed next to the paragraphs they explain.
4. **Build it the easy way:** HTML (flex/grid) for boxes and text so text always fits; SVG for connectors, curves,
   arcs and plots; or one SVG when geometry matters. Size boxes from their content; never fixed widths that cut text.
5. **Legibility (keep these from the old recipe):** text ≥ 11 px; `var(--bf-font-sans)` / `var(--bf-font-mono)`
   (Vietnamese-safe); only `var(--bf-*)` colours; no dead space (for SVG, viewBox height = content bottom + 20);
   edges never cross text; an edge label sits on its edge with a background that masks the line; paint order:
   groups → edges → labels → nodes; if the SVG is wider than ~640 units, wrap it in `overflow-x:auto` and keep text
   ≥ 11 px.
6. **Colour by meaning, with a legend when colour carries meaning.** Kind tokens available in the frame:
   `--bf-k-io`, `--bf-k-compute`, `--bf-k-transform`, `--bf-k-service`, `--bf-k-store`, `--bf-k-security`; accent
   `--bf-accent` for the one thing the paragraph is about.
7. **Motion only when it explains** something (direction of flow, order of steps, growth); never decorate every edge.
   Respect `prefers-reduced-motion`. SVG `<animateMotion>` is allowed for a flow dot when direction matters.
8. **Frame helpers you may use (optional):** `data-bf-tabs` / `data-bf-views` / `data-bf-view` for tabs (state,
   keyboard and no height jump handled for you); `.bf-tile`, `.bf-kpis`, `.bf-badge`; `data-status="ok|warn|down|off"`;
   `data-bf-count` for numbers that count up. Interactive steps: clicking a block may highlight its edges and show a
   ≤ 3-line detail with one `bf.ask("Giải thích sâu hơn: …")` button.

### 2. Remove the pill example completely
- Delete `EXAMPLE_ARCH_TABS` and its `GUIDE_EXAMPLES["arch_tabs"]` entry. Nothing else in `src/` uses it (checked:
  only `guide.py`, `__init__.py` exports `GUIDE_EXAMPLES`, and tests).

### 3. Add three short examples with deliberately different looks
Each ≤ 1,500 bytes UTF-8, valid for `lint_visual` with **zero errors and zero warnings**, Vietnamese labels, only
`var(--bf-*)` colours, **no pill nodes** (no `rx` equal to half the height, no `border-radius:999px` on nodes):
- `EXAMPLE_STACK`: an HTML vertical stack read bottom to top (use `flex-direction:column-reverse` or order the markup),
  e.g. the TCP/IP stack (Ứng dụng / Giao vận / Mạng / Liên kết) with a one-line note per layer, square-ish boxes
  (radius ≤ 8), a coloured left border by kind, and a thin side arrow showing the data direction. Not a Transformer
  (agents must not copy one fixed Transformer drawing).
- `EXAMPLE_SEQUENCE`: an SVG sequence diagram with 3 lifelines (e.g. Trình duyệt, DNS resolver, Máy chủ) and 4
  numbered horizontal messages with labels above the arrows, dashed lifelines, return messages dashed.
- `EXAMPLE_MATRIX`: an HTML CSS-grid 5×5 matrix with row and column labels (e.g. a causal attention mask: allowed
  cells tinted with `--bf-accent` mix, blocked cells showing `−∞` in `--bf-text-3`), plus a one-line legend.

Register them in `GUIDE_EXAMPLES` as `"stack"`, `"sequence"`, `"matrix"`.

### 4. The `diagram` topic
`TOPICS["diagram"]` = the new recipe + a line "Examples show three different layouts. Do not copy their look; pick what
fits your content." + the three examples, each in its own fenced block with a one-line caption.
Target for the whole `diagram` topic: ≤ 7,000 characters (it was about 13,900).

### 5. Leave the other topics alone
`chart`, `data`, `interactive`, `math` and `_CORE_RULES` stay as they are, except: if `_CORE_RULES` mentions pills or the
removed example, remove that mention.

## Tests (`test_visuals.py`)
Update the tests that pinned the old recipe:
- `test_guide_diagram_recipe_and_examples` and `test_guide_round4_paint_order_and_chart_edges`: drop assertions on
  `EXAMPLE_ARCH_TABS`, `8.2`, `28`, `720`, `animateMotion` in the example, and the 9 KB size. Keep the chart assertions.
- Replace them with:
  - the recipe contains "Paint order", "+ 20", "11 px" (or "≥ 11"), "legend", "reduced-motion", "data-bf-tabs";
  - the recipe contains no "pill" (case-insensitive) and no "Max 7";
  - it names at least 5 layouts: assert each of "stack", "sequence", "matrix", "topology", "timeline" (case-insensitive)
    appears;
  - `len(TOPICS["diagram"]) <= 7000`;
  - each of `EXAMPLE_STACK`, `EXAMPLE_SEQUENCE`, `EXAMPLE_MATRIX` is ≤ 1,500 bytes, lints with zero errors and zero
    warnings, and contains no `999px`;
  - `"arch_tabs" not in GUIDE_EXAMPLES` and `{"stack", "sequence", "matrix"} <= set(GUIDE_EXAMPLES)`.
- The existing test at about line 254 that requires `arch_tabs` in `GUIDE_EXAMPLES`: change the required set to
  `{"gaussian", "bar_data", "crcl_ladder", "stack", "sequence", "matrix"}`.

## Run and report
From `D:\create\BoxFox-Agent-Box\backend` (if python is blocked in your sandbox, say so; Claude runs it):
- `python -m pytest tests/unit/test_visuals.py --basetemp D:/boxfox-pytest-tmp/p5 -p no:cacheprovider -q`

Write `D:\boxfox-bench\visuals-p5-report.txt` with: the changed files; the new recipe text and its length; the length
of `TOPICS["diagram"]`; the byte size of each example; test summary lines; anything you could not verify.
