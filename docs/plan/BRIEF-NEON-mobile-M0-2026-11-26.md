# Brief: Mobile M0 — native phone app skeleton over Wi-Fi (Gemini 4 Neon xhigh)

Written 2026-11-26 by Claude, who reviews and checks live. No commits. Plan:
`PLAN-remote-mode-phone-2026-11-24.md` **bản 3** — read §0b, §1, §4.6, §5 (incl. threat table 5.4), §8.2, §9 first.
Rules: `SUBAGENT-RULES-canvas-2026-11-22.md` (all apply). agy: never set BypassSandbox, never
`--dangerously-skip-permissions`, do not run `agy mcp list`; if the sandbox blocks a command, say so in the report and
use `node ./node_modules/...` for tsc/vitest.

Repo: write only in `D:\create\BoxFox-App-canvas`: new `apps/mobile/**`, plus the small gateway change below in
`apps/desktop/src/remote/`, plus root files only where named. Do not touch `packages/ui`, `apps/web` (except nothing),
the backend, or other desktop files. You may add npm packages with `pnpm.cmd` (that is allowed); do not install any
other software (no Android SDK, no Xcode, no global CLIs, no `eas`), do not run `expo login`, do not start emulators,
do not open firewall ports or change OS settings. No real model calls.

## Background (what exists)
- R0 gateway in `apps/desktop/src/remote/` (read `gateway.ts`, `auth.ts`, `policy.ts`, `proxy.ts`): listens on
  `127.0.0.1:3150` and, in Wi-Fi mode, on one private LAN IP. Auth = `Authorization: Bearer <secret>` only (`?token=` →
  400). `/api/agent/*`, `/api/sessions/*`, `/api/design-mock/*` are proxied to the harness after the scope check.
  `POST /api/agent/permissions/decide` with `decision: "allow_always"` → 403 (phone may only allow once / deny).
- The pairing link the PC shows: `http://<lan-ip>:3150/#t=<secret>` (also as QR).
- `@boxfox/client` (`packages/client`) is plain TS: `HarnessTransport` / `HarnessApi` take `{ baseUrl, token, fetch }`
  and read SSE (`GET /api/agent/stream?after=<seq>`) with `fetch` + `body.getReader()` + `TextDecoder`.
  `apps/web/src/RemoteApp.tsx` + `remoteBootstrap.ts` show how the R0 web fallback wires it — read them for the
  calls to make (task list, session events, send, stop, permissions pending/decide); do not import from `apps/web`.

## Goal of M0
A real native app in `apps/mobile` (Expo, React Native, TypeScript) that the owner runs in **Expo Go** on their phone
on the same Wi-Fi as the PC, and can: connect by scanning the PC's QR in the app (or pasting the link), see the task
list, open a task, see new messages arrive live, send a message, Stop a running turn, and answer a permission request
(Allow once / Deny). It is the base R1–R6 add to, so build the files of plan §8.2 in their final places.

## Stack (pin exact versions; record them in the report)
- Expo: use the **latest stable SDK that the current Expo Go supports** (check with `pnpm.cmd view expo version` and the
  matching `expo-*` versions via `npx expo install --check` style resolution; do not guess). Expo Router for navigation.
- `expo/fetch` for all network calls (streaming body needed for SSE). Verify `TextDecoder` exists in the Expo runtime;
  if not, add a small pinned polyfill and say so.
- `expo-secure-store` for the secret; `expo-camera` for QR scanning; `@react-native-async-storage/async-storage` (or
  Expo's equivalent) for the non-secret machine list; `zustand` for state; a pinned, maintained markdown renderer for RN
  (pick one, MIT/Apache, justify in the report).
- pnpm monorepo: follow Expo's official monorepo guide for pnpm. Try the isolated (default) linker first. If Metro
  cannot resolve, you may add the minimum `.npmrc` / `metro.config.js` settings needed, but **after any root-level
  change, `pnpm.cmd -r typecheck` and the existing desktop/web/ui test commands below must still pass** — report exactly
  what you changed at the root and why. Workspace deps: `@boxfox/protocol`, `@boxfox/client` (`workspace:*`).
- New third-party packages go in `THIRD_PARTY_NOTICES.md` (name, version, licence), like the existing entries.

## Gateway change (small)
- `GET /remote/health` adds `apiVersion: 1` (keep `service`, `version`). Export the constant from the remote module so
  tests and the app agree. Update `gateway.test.ts`.
- Native apps send no `Origin`; make sure the gateway does not reject that (it should already not care). No CORS
  headers — the app is not a browser.

## App files (plan §8.2) — each file starts with a 3–5 line header: what it does, what later phases add
| File | M0 scope |
|---|---|
| `app/_layout.tsx` | Root stack; if no saved machine → `connect`; dark/light from system; safe areas |
| `app/(tabs)/_layout.tsx` + `tasks.tsx`, `approvals.tsx`, `activity.tsx`, `settings.tsx` | Bottom tabs. Tasks: list grouped by state (running / needs you / done), pull to refresh, live updates. Approvals: pending permission requests across tasks. Activity: placeholder "Coming in R2". Settings: connected PC (name, address, status), "Disconnect" (clears secret), app + API version |
| `app/task/[id].tsx` | Conversation (FlatList, newest at bottom, keeps position when new events arrive), markdown text, tool calls collapsed to one line, live updates, Composer pinned above the keyboard (`KeyboardAvoidingView`/safe area), Send, Stop while running, inline ApprovalCard when that task waits for permission |
| `app/connect.tsx` | "Connect to your PC": Scan QR (camera permission prompt with a one-line reason) or paste link. On success: health check (`apiVersion` must be 1 else show "Update the app" / "Update BoxFox on your PC"), then `whoami`, save, go to Tasks. 401 → "This link no longer works — make a new one on your PC" |
| `src/connection/link.ts` | Parse `http(s)://host:port/#t=<secret>`. Accept `http` **only** for private IPv4 (10/8, 172.16/12, 192.168/16) and loopback; anything else must be `https`. Reject secrets that are not `[A-Za-z0-9_-]{8,256}`, URLs with userinfo, query `token=` |
| `src/connection/credentials.ts` | Secret in `expo-secure-store` keyed per machine id; get/set/clear; never logged, never in AsyncStorage, never in error messages. Interface ready for R1 device keys |
| `src/connection/machines.ts` | Non-secret record `{id, label, baseUrl, addedAt, lastSeenAt}`; one machine in M0 but stored as a list |
| `src/connection/client.ts` | Builds the `@boxfox/client` transport/api with `expo/fetch`, `baseUrl`, Bearer secret; one place that knows the wiring |
| `src/connection/supervisor.ts` | Single retry owner per machine: states `idle / connecting / live / offline / unauthorized / incompatible`; SSE resume with the last `seq`; capped jittered backoff that resets only after the stream stays up 30 s; on `AppState` → active and on network change, probe first (health) and reconnect only if the probe fails; 401 → `unauthorized` (stop retrying, clear secret, send user to connect); never replays sends |
| `src/state/*` | zustand stores: tasks, per-task events (apply in `seq` order, ignore duplicates), pending approvals, connection state. Commit state and cursor together |
| `src/ui/*` | `TaskRow`, `MessageView`, `ToolLine`, `Composer`, `ApprovalCard` (big buttons; shows the command/path; only **Allow once** and **Deny** — never "always"), `ConnectionBanner` (Live / Reconnecting… / Offline since hh:mm / Link expired) |
| `src/platform/haptics.ts` | Thin wrapper (light tap on send/approve); fake in tests |

Text: English UI strings in one `src/strings.ts` (Vietnamese later). Inputs ≥ 16 px. Vietnamese text must render
(system font).

## Security rules for the app (plan §5)
- The secret never leaves secure store except as the `Authorization` header to the saved `baseUrl`. Never put it in a
  URL, log, crash text, analytics, or AsyncStorage. No analytics/telemetry packages at all.
- Do not follow redirects to another host with the header (if `expo/fetch` follows redirects, check the final URL or
  set redirect handling so credentials are not sent cross-origin; test it).
- Markdown: no raw HTML rendering, no auto-loading remote images in M0 (show a tap-to-load placeholder), links open in
  the system browser only after the user taps and sees the URL.
- `allow_always` is never sent.
- Expo Go dev only in M0; note in the report what a release build must add (ATS / Android network security config
  allowing cleartext only to private ranges).

## Tests (vitest, repo root runner; test files must not import `react-native` or `expo-*` — keep logic pure and inject
platform pieces)
- link: private http ok; public http rejected; https ok; bad secret, userinfo, `?token=` rejected; fragment variations.
- credentials (with a fake secure store): set/get/clear; nothing written to the non-secret store.
- supervisor (fake clock + fake fetch): resume with last seq; backoff capped and reset rule; probe-on-foreground does not
  reconnect a healthy stream; 401 → unauthorized and secret cleared; incompatible `apiVersion` → incompatible; no send
  replay after reconnect.
- state: out-of-order and duplicate events; cursor and state committed together.
- client wiring: requests carry Bearer to the saved baseUrl only; a redirect to another host does not carry it.
- approvals: decide sends `decision: "allow"` (Allow once) or `"deny"` — the values `routes_permissions.py` accepts are `allow`, `allow_session`, `allow_always`, `deny`; M0 sends only `allow` and `deny`, never `allow_always`.
- gateway: `apiVersion` in health.
- Optional live test `apps/mobile/src/connection/live.test.ts`, **skipped unless** `BOXFOX_REMOTE_URL` and
  `BOXFOX_REMOTE_SECRET` env vars are set: health → whoami → list tasks → open SSE and receive one event within 20 s.
  Claude runs it against the lab gateway.

## Commands to run and report
- `pnpm.cmd -r typecheck` (include `apps/mobile` — add a `typecheck` script).
- `pnpm.cmd exec vitest run apps/mobile apps/desktop/src/remote` and the wider suite
  `pnpm.cmd exec vitest run apps/desktop/src packages/ui/src/test packages/client/src apps/web` (known load-flaky:
  conversation-motion, cards, shell, canvasFrameHeight, browser widgets, connector backoff — rerun alone).
- `pnpm.cmd --filter @boxfox/mobile exec expo export --platform android --output-dir D:/boxfox-bench/mobile-export`
  and the same for `ios` (bundles only; proves Metro resolves the workspace). Do **not** run `expo start` (Claude does).
- Add scripts in `apps/mobile/package.json`: `start` (`expo start`), `typecheck`, `export:check`.

Report `D:/boxfox-bench/mobile-M0-report.txt`: versions pinned, root changes, one section per file above, test results,
what a release build needs, anything not done or uncertain (be explicit — e.g. "TextDecoder polyfill not verified on a
device").

## Done when
Tests and typecheck pass, both exports bundle, remote off still changes nothing on desktop/web, and Claude can start
`expo start` so the owner scans it in Expo Go, connects to the lab gateway over Wi-Fi and does the M0 flow.
