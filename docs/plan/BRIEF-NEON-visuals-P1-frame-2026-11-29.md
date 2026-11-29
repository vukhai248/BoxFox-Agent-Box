# Brief P1: smooth visual frame (Gemini 4 Neon high)

Written 2026-11-29 by Claude (reviewer). Plan: `docs/plan/PLAN-visuals-motion-quality-2026-11-29.md`, section 5 "P1", and
section 3.4 for the motion numbers. Anchor commit: app `f60e3dc`. **Do not commit.**

## Hard rules
- Work only in `D:\create\BoxFox-App-canvas\packages\ui\src`. Edit **only** these files:
  - `components/conversation/VisualBlock.tsx`
  - `components/conversation/VisualBlock.test.tsx`
  - `lib/visual/bridge.ts`
  - `lib/visual/visual.test.ts`
- **Do not edit `lib/visual/doc.ts`, `lib/visual/libs.ts` or `lib/visual/chartDefaults.ts`.** Another Neon run (P4) is
  editing those files at the same time.
- **Do not touch `apps/desktop/**`.** Another session is fixing a window bug there.
- Never edit `D:\create\BoxFox-Agent-Box\backend\src\agentbox\agent_core\**` or the old `frontend/**`.
- Never read `research_code/`, `.env` or credential files.
- Never set BypassSandbox; never use `--dangerously-skip-permissions`; do not run `agy mcp list`.
- Keep line endings as they are.
- Keep the existing sandbox: no new iframe permissions, no network.

## Motion tokens (use these numbers)
| Token | Value |
|---|---|
| Duration fast | 120 ms |
| Duration base | 180 ms |
| Duration slow | 240 ms |
| Easing standard | `cubic-bezier(0.2, 0, 0, 1)` |
| Easing enter | `cubic-bezier(0.05, 0.7, 0.1, 1)` |

The app already defines these as CSS variables in `styles/index.css`: `--motion-fast`, `--motion-base`, `--motion-slow`,
`--ease-standard`, `--ease-enter`. In the parent page, use the variables, not hard-coded numbers.

**Effective reduced motion.** The app setting is `useSettings((s) => s.reduceMotion)`, with the values `"system" | "on" | "off"`.
- `"on"` means reduced.
- `"off"` means full, even if the OS asks for reduced.
- `"system"` follows `matchMedia("(prefers-reduced-motion: reduce)")`. Listen for changes to it.

Put this logic in a small hook `useReducedMotion()` inside `VisualBlock.tsx`.

## Tasks

### P1-a. The frame height changes smoothly
Today the inline frame sets `style={{ height }}` and jumps from the agent's placeholder height to the measured height, and
on every resize. For example, switching tabs moved a card from 719 to 545 px in one frame.
- In inline mode (not expanded), animate height changes:
  `transition: height var(--motion-slow) var(--ease-standard)`. That covers the first `ready` measurement and every
  later `resize`.
- No transition when reduced motion is on.
- No transition in the expanded dialog. Leave the expanded sizing exactly as it is.
- **Check the chat's stick-to-bottom behaviour.** Find the auto-scroll or "Jump to latest" logic (search
  `components/conversation` for it). Confirm that a frame which grows over 240 ms while the user is at the bottom keeps
  the chat pinned to the bottom. If it does not, fix it in the smallest way and say how in the report.

### P1-b. The frame fades in when ready, and stills cross-fade
- Until the frame posts `ready`, show the existing pending look (the `VisualPendingCard` lines, or the app's `.bf-shimmer`
  class) over the frame area. Keep the iframe at `opacity: 0` meanwhile.
- On `ready`, fade the iframe in: `opacity 0 → 1` and `translateY(6px) → 0` over `var(--motion-slow)` with
  `var(--ease-enter)`. Fade the shimmer overlay out over `var(--motion-base)`.
- When a card switches between the cached still image and the live frame (the 4-live-visual limit), cross-fade the two
  over `var(--motion-base)` instead of swapping them instantly.
- Reduced motion: no translate; fades take 120 ms.
- **Safety:** if `ready` never arrives (the existing hung/timeout path), the frame must still become visible. Never leave
  a blank card.

### P1-c. Pause when off screen
Today `VisualSurface` only ever sets `inView` to true, so up to 4 live frames keep animating after they scroll away.
- Add a second `IntersectionObserver` (threshold 0, no root margin) that tracks visibility **both ways** and passes
  `visible: boolean` to `VisualIframeEngine`. Keep the existing lazy-mount observer unchanged.
- Add an outbound message `{ ch, nonce, type: "visibility", visible }` (extend `VisualOutboundMessage`). Post it after
  `ready` and whenever `visible` changes.
- In the in-frame bridge script, handle `visibility`:
  - Toggle the class `bf-paused` on `document.documentElement`.
  - Call `pauseAnimations()` or `unpauseAnimations()` on every `svg` that has those methods.
  - Call the listeners registered with a new `bf.onVisibility(fn)`, which returns an unsubscribe function, like `bf.onTheme`.
- The bridge script injects its **own** `<style data-bf-bridge-style>` element at boot (do not edit `doc.ts` for this). It
  holds:
  `html.bf-paused *, html.bf-paused *::before, html.bf-paused *::after { animation-play-state: paused !important; }`
- Add `onVisibility` to the `window.bf` surface. Update the doc comment that lists the surface (lines 6 and 244) and any
  test that asserts the exact key list.

### P1-d. Reduced motion reaches the frame
- Add an outbound message `{ ch, nonce, type: "motion", motion: "full" | "reduced" }`. Post it right after `ready`
  (before or together with the first `visibility`) and whenever the effective setting changes. **No reload:** the
  document must not rebuild when motion changes, the same way theme switches use `postMessage` today.
- In the bridge script, handle `motion`:
  - Set `document.documentElement.dataset.motion` to `"full"` or `"reduced"`.
  - Expose a read-only `bf.motion` getter (default from `matchMedia("(prefers-reduced-motion: reduce)")` until the first
    message arrives).
  - Call the listeners registered with a new `bf.onMotion(fn)`.
- In the standalone export shim (the `standalone: true` branch of `buildVisualBridgeScript`), `bf.motion` comes from
  `matchMedia`, and `onMotion` and `onVisibility` are no-ops that return an unsubscribe function.

### P1-e. Lighter card header
- If a visual has **one** version, do not show any version chip or label (the screenshots show a "v1" chip on every card).
  Keep the version selector when there are 2 or more versions.
- Header icon buttons: resting colour `text-fg-3`, rising to `text-fg` on hover or focus-visible, with
  `transition: color var(--motion-fast) var(--ease-standard)`. Keep every button's label, title and test id.

## Tests (vitest)
`visual.test.ts`:
- The message parser and builders handle `visibility` and `motion`.
- The bridge script: `visibility:false` adds `bf-paused` and calls `pauseAnimations` on a stub SVG; `visibility:true`
  reverses it; `onVisibility` listeners fire.
- `motion` sets `data-motion` and fires `onMotion`.
- The surface lists `motion`, `onMotion` and `onVisibility`.
- The standalone shim has no-op versions.

`VisualBlock.test.tsx`:
- Inline frame: style has a height transition with full motion, and none with reduced motion (mock the settings hook or
  `matchMedia`).
- Before `ready` the overlay is shown and the iframe has opacity 0; after `ready` the iframe is visible.
- A mocked `IntersectionObserver` reporting not-visible makes the engine post `visibility:false` to the frame window.
- One version shows no version chip; two versions show the selector.

## Run and report
Run from `D:\create\BoxFox-App-canvas`:
- `node ./node_modules/typescript/bin/tsc --noEmit -p packages/ui/tsconfig.json`
- `node ./node_modules/vitest/vitest.mjs run --configLoader native packages/ui/src/lib/visual packages/ui/src/components/conversation/VisualBlock.test.tsx`

If a command is blocked in the sandbox, say so. Write `D:\boxfox-bench\visuals-p1-report.txt` with:
- the changed files;
- the tsc and vitest summary lines;
- what you found about stick-to-bottom (P1-a);
- anything you could not do.
