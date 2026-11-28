# C0 Canvas Frame Protocol Probe Evidence

Date: 2026-11-17
Runtime tested: Electron `41.0.3` (`D:\create\BoxFox-App\apps\desktop\node_modules\electron\dist\electron.exe`)
Throwaway scripts: `D:\boxfox-bench\canvas-probe\{main.cjs,probe-q4-q5.cjs,probe-wheel.cjs,app.html,app-nocsp-framesrc.html}` (raw results in `probe-result.json`, `probe-q4-q5.json`, `probe-wheel.json`).

## Summary Answers

1. **Custom `bf-frame:` scheme + `sandbox="allow-scripts"` + response CSP:** **Yes (with a required parent CSP fix).**
   - With `protocol.registerSchemesAsPrivileged([{ scheme: "bf-frame", privileges: { standard: true, secure: true } }])` and `protocol.handle("bf-frame", ...)` returning `Content-Security-Policy`, an `<iframe sandbox="allow-scripts">` loads the document and enforces the response CSP: inline `<script>` executes (`21 + 21 === 42`), `window.origin === "null"` (opaque origin, parent DOM inaccessible), `fetch("https://example.com")` is blocked (`securitypolicyviolation` `effectiveDirective: "connect-src"`, `fetchResult: "blocked:Failed to fetch"`), and external `<img>` is blocked by `img-src data: blob:`.
   - **Plan change forced:** `apps/desktop/vite.config.ts` currently sets `default-src 'self'` with **no** `frame-src` directive. Without `frame-src bf-frame:` on the parent app CSP, Chromium blocks `<iframe src="bf-frame://...">` immediately (`ERR_BLOCKED_BY_CSP`: `Framing 'bf-frame://doc/' violates ... "default-src 'self'"`). Production (and dev) CSP in `apps/desktop/vite.config.ts` **must add `frame-src bf-frame:`**.

2. **Separate renderer process from the app:** **Yes.**
   - Checked via `win.webContents.mainFrame.framesInSubtree` and `app.getAppMetrics()`:
     - Parent (`file:///.../app.html`): `processId: 6`, `osProcessId: 3004` (`Tab`).
     - `bf-frame://doc/q1`: `processId: 7`, `osProcessId: 32272` (`Tab`, `sameProcessAsApp: false`).
     - `bf-frame://doc/q2`: `processId: 7`, `osProcessId: 32272` (`Tab`, `sameProcessAsApp: false`).
     - `bf-frame://f2/q2b`: `processId: 8`, `osProcessId: 14124` (`Tab`, `sameProcessAsApp: false`).
   - **Isolation nuance:** Chromium isolates processes by `scheme://host`. Sharing one host (`bf-frame://doc/...`) puts all frames in one shared frame renderer process (`32272`), separate from the app (`3004`). Giving each frame document a distinct host (e.g. `bf-frame://f-<id>/...`) puts each live frame in its own renderer process (`14124`).

3. **`while(true){}` inside the frame does not freeze the app UI:** **Yes.**
   - While `bf-frame://loop/hang` executed `while(true){}` in renderer PID `20400`, the parent window (`3004`) continued ticking `requestAnimationFrame` continuously (**338 frames in 2,500 ms**, ~135 fps) and immediately continued after detaching the iframe (45 frames in 300 ms).
   - **Process-cleanup nuance:** Removing the `<iframe id="loop">` element from the DOM did **not** terminate hung renderer PID `20400` on its own (`stillInMetricsAfterRemove: true`), because its main JS loop never yielded to handle unload; `process.kill(20400)` terminated it (`stillInMetricsAfterKill: false`). Using per-frame hosts (`bf-frame://<docHost>/...`) ensures one infinite-loop mock cannot freeze sibling healthy frames either.

4. **Forwarding `wheel` events to parent via `postMessage`:** **Yes.**
   - Using real Chromium OOPIF input routing (`Input.dispatchMouseEvent` `type: "mouseWheel"` at 16 ms intervals over the frame): **30 / 30** wheel events were captured inside the `bf-frame:` frame (`{ passive: false }`, `e.preventDefault()`) and received by the parent via `window.addEventListener("message", ...)` (`dx: -10, dy: -24`, inter-arrival 18.6–36.1 ms, zero drops).
   - **Testing nuance:** Electron's `webContents.sendInputEvent({ type: "mouseWheel" })` does not route into OOPIFs (0/10 reached the iframe, 10/10 hit the parent); CDP `Input.dispatchMouseEvent` (and real user pointer/wheel input) routes into the OOPIF as expected.

5. **`will-frame-navigate` catches frame navigation:** **Yes (layered with parent `frame-src bf-frame:`).**
   - When `frame-src` does not block the target (tested both `bf-frame://nav/bf` -> `bf-frame://nav/target`, and an unrestricted parent with `bf-frame://nav/assign` -> `http://127.0.0.1:<port>/x`), `webContents.on("will-frame-navigate", details)` fires with `details.isMainFrame === false`, `details.url`, `details.frame.url`, and `details.initiator.url`, and `details.preventDefault()` keeps the frame on its original `bf-frame:` URL.
   - When parent CSP has `frame-src bf-frame:`, Chromium blocks external `<a href>` / `location.href` at the CSP layer first (`did-fail-load`, `ERR_BLOCKED_BY_CSP`, code `-30`), which replaces the iframe document with an error page unless `frameRuntime` prevents link/form navigation or `will-frame-navigate` blocks self-navigation.
   - **Plan detail:** In Electron main, `will-frame-navigate` should block any non-main-frame navigation where `!details.url.startsWith("bf-frame:")` OR where the frame/initiator is already a `bf-frame:` document (`details.frame?.url.startsWith("bf-frame:") || details.initiator?.url.startsWith("bf-frame:")`) so a frame cannot even redirect itself to another `bf-frame:` doc (while parent reloads/updates initiated from the app origin still work).
   - Also note `webRequest.onBeforeRequest`: in `bf-frame:`, `details.initiator` may be `"null"` (opaque sandboxed origin) or `bf-frame://...`, and `details.frame?.url` identifies the `bf-frame:` initiator frame; canceling any non-`bf-frame:`/`data:`/`blob:` request whose `details.frame?.url` starts with `bf-frame:` or `details.initiator?.startsWith("bf-frame:")` enforces the network block in main.

## Plan Adjustments for C2

1. **Add `frame-src bf-frame:`** to `apps/desktop/vite.config.ts` CSP (production and dev) while removing the obsolete `frameRuntimeHash` from `script-src`.
2. **Use per-frame host URLs (`bf-frame://f-<id>/doc`)** in `canvas:frame-put` so each live frame gets its own renderer process (a `while(true)` frame cannot stall other frames) and `canvas:frame-drop` can cleanly drop the backing entry.
3. **In `will-frame-navigate`**, block all navigations from `bf-frame:` frames (both external schemes and self-navigation to other `bf-frame:` URLs); only initial loads/reloads initiated by the app page are permitted.
4. **In C2 CDP acceptance tests**, drive wheel events via CDP `Input.dispatchMouseEvent({ type: "mouseWheel" })` (which reaches OOPIFs), not `webContents.sendInputEvent`.
