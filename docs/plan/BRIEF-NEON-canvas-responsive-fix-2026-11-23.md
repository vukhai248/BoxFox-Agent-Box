# Brief: responsive preview fixes (Gemini 4 Neon high)

Written 2026-11-23 by Claude after a live check. Rules: `SUBAGENT-RULES-canvas-2026-11-22.md`. agy: never set
BypassSandbox, do not run `agy mcp list`; if the sandbox blocks commands, say so. App repo only
(`D:\create\BoxFox-App-canvas`): the responsive preview code added in the sizes work (`canvas-responsive-preview*`),
`packages/ui/src/components/canvas/*`, `lib/canvas/frames.ts`, tests. Do not touch `player.ts`.

Live evidence (Landing page 1440 wide, 3225 tall, at x=0; an Instagram artboard 1080×1080 at x=1504):
- Previews were placed at left 1472 (390 px) and 1894 (768 px), on top of the Instagram frame. Labels overlap too.
- Previews kept the device height (844 / 1024) although the page is 3225 tall at 1440, so only the top of the page shows.

Fix:
1. Placement: previews never overlap any frame or each other. Put them in one row **below** the source frame
   (y = source bottom + GAP, x starting at the source's x, GAP between previews); if that row would overlap any frame,
   move the row down below the lowest overlapping frame (repeat until free). Their title/label strips must not overlap.
   Opening previews must not move real frames. Fit/zoom-to-content includes the previews while they are open.
2. Height: a preview is a screen at its width: it grows with its content (same size reporting the frame runtime does for
   real frames, clamped by MAX_HEIGHT), and its still image (P2-13 cap) uses that measured height. Artboards never get
   the Responsive toggle.
3. Tests (vitest): placement with a frame to the right and a frame below (no overlap, real frames unchanged); height grows
   from a reported size; still uses measured height; toggle absent on artboards.

Done: `pnpm.cmd -r typecheck`; `pnpm.cmd exec vitest run packages/ui/src/test packages/client/src` (known load-flaky:
conversation-motion, cards, shell — rerun alone). Report `D:/boxfox-bench/canvas-responsive-fix-report.txt`.
