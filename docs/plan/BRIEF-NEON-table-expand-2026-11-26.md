# Brief: Chat tables — readable inline + Expand table dialog (Gemini 4 Neon high)

Written 2026-11-26 by Claude, who reviews and checks live. No commits. Plan:
`PLAN-interactive-visuals-and-tables-2026-11-26.md` **Phần B** (B1–B3) — read it first; this brief follows it exactly.
Rules: `SUBAGENT-RULES-canvas-2026-11-22.md` (all apply). agy: never set BypassSandbox, never
`--dangerously-skip-permissions`, do not run `agy mcp list`; if the sandbox blocks a command, say so and use
`node ./node_modules/...` for tsc/vitest.

Repo `D:\create\BoxFox-App-canvas`. Write **only** in `packages/ui/src` (files below + their tests + `styles/index.css`).
**Another agent is building `apps/mobile` and touching root config at the same time**: do not touch `apps/mobile`,
`apps/desktop`, `apps/web`, root `package.json`, `vitest.config.ts`, `pnpm-lock.yaml`, `THIRD_PARTY_NOTICES.md`; do
not add packages; do not run `pnpm install`. If a test or typecheck outside `packages/ui` fails, note it and move on.

## Build
1. `lib/tableData.ts`: from the hast `table` node (react-markdown passes `node`) extract
   `{ header: Cell[]; rows: Cell[][]; align: ("left"|"center"|"right"|null)[] }` where a cell keeps its plain text
   (for copy/sort). `toTsv()` (tabs/newlines inside a cell → single spaces), `toMarkdown()` (escape `|`), and
   `compareCells(a, b)`: numbers first-class — accept `1.052`, `1,052`, `45.000đ`, `68,27%`, `-0.5`, `3.5k`; Vietnamese
   style (`.` thousands, `,` decimals) vs English decided per value (a single `,` followed by 1–2 digits = decimal;
   groups of 3 = thousands); non-numbers compare with `localeCompare(…, "vi", {numeric: true, sensitivity: "base"})`;
   empty cells last in both directions.
2. `components/conversation/TableBlock.tsx`: replaces the `table()` renderer in `Markdown.tsx`. Keeps
   `div.bf-table-wrap` (focusable region). Measures overflow with `ResizeObserver` (`scrollWidth > clientWidth + 1`).
   Shows the expand button (top-right, icon ⤢ from the icon set already used in `packages/ui`, `aria-label`
   "Expand table", tooltip "Expand table") **always** when it overflows or has ≥ 4 columns, otherwise on hover /
   focus-within. Hidden while the message is still streaming (find how `Markdown.tsx` knows a block is incomplete —
   the streaming flag / `streaming.ts`; if no clean signal exists, show it only when the table node has its closing row
   and the message is not streaming, and explain in the report). Edge fades left/right when scrolled content is hidden
   (CSS mask or pseudo-elements driven by data attributes; no layout shift). `Enter` on the focused wrap opens it.
3. `components/conversation/TableExpandDialog.tsx`: uses `components/common/Dialog.tsx` (extend it only if needed,
   keep its existing behaviour). Near full window (≈ 94 vw × 90 vh), dimmed backdrop, title = text of the nearest
   preceding heading (`h1`–`h4`) in the same message, else "Table". Table fills the width, text wraps naturally,
   sticky header row while scrolling vertically, sticky first column when it still scrolls horizontally. Close: X, Esc,
   backdrop click; focus trapped, returns to the expand button. Toolbar: "Copy for Excel" (TSV) and "Copy Markdown"
   (with a 1.5 s "Copied" state), sortable headers (click cycles asc → desc → original; `aria-sort`; sorting only inside
   the dialog). Cells keep their inline markdown rendering (bold, code, links) — render the same React children, sort
   by `tableData` text. Text selection inside the dialog must still feed the chat-quote queue (`lib/chatSelection.ts`)
   — check how selection is scoped to the message and make the dialog count as part of that message.
4. `styles/index.css`: inline tables get a minimum column width (`min-width` on cells ≈ 14ch, numeric-looking columns
   ≈ 8ch — decide numeric from `tableData`, set a class) so narrow chats scroll horizontally instead of squeezing words
   one per line; scrollbar right under the table; light and dark tokens only (no hard-coded colours).

## Tests (vitest, jsdom)
- tableData: TSV with tab/newline in a cell; Markdown with `|`; sort `1.052` > `999` (vi), `1,052` > `999` (en),
  `68,27%` vs `9,5%`, `45.000đ` vs `120.000đ`, `-0.5` < `0`, text with Vietnamese accents, empty cells last.
- TableBlock: button shown with ≥ 4 columns; shown when overflow (mock `ResizeObserver`/sizes); hidden while streaming;
  Enter opens dialog.
- Dialog: title from the preceding heading / "Table"; Esc closes and focus returns; sort cycles and `aria-sort`; copy
  writes TSV/Markdown to a mocked clipboard; original message table order unchanged after sorting.
- Existing Markdown / conversation tests still pass.

Commands: `pnpm.cmd --filter @boxfox/ui typecheck`; `pnpm.cmd exec vitest run packages/ui/src` (known load-flaky:
conversation-motion, cards, shell, canvasFrameHeight, browser widgets — rerun alone).
Report `D:/boxfox-bench/table-expand-report.txt`: files, how streaming is detected, how selection/quotes work in the
dialog, test results, anything not done.

## Done when
Tests pass; in the lab app a 3-column table shows no permanent button, a 6-column table in a narrow chat no longer
squeezes words one per line, shows ⤢, opens the dialog with the right title, sorts, copies into Excel cleanly.
