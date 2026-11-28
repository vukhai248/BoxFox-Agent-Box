# Brief: Remote mode R0 — gateway skeleton + Wi-Fi test path (Gemini 4 Neon xhigh)

Written 2026-11-25 by Claude, who reviews and checks live. Replaces the earlier R0 brief of the same name (stopped).
No commits. Plan: `PLAN-remote-mode-phone-2026-11-24.md` **bản 2** (owner approved; read §1, §4, §5 incl. the threat
table 5.4, §8 module map, §9 first). Rules: `SUBAGENT-RULES-canvas-2026-11-22.md` (all apply). agy: never set
BypassSandbox, never `--dangerously-skip-permissions`, do not run `agy mcp list`; if the sandbox blocks a command, say
so in the report and use `node ./node_modules/...` for tsc/vitest.

Repos: write only in the app repo `D:\create\BoxFox-App-canvas` (`apps/desktop`, `apps/web`, `packages/*` where named).
You may **read** the backend route files in `D:\create\BoxFox-Agent-Box\backend\src\agentbox\api\` to build the policy
table; do not edit the backend. Do not install software, do not download `cloudflared`, do not run `tailscale`, do not
open firewall ports, do not change OS settings. Tests use fakes and loopback test servers only.

## Goal of R0
1. Build the remote gateway **in its final places and shapes** (plan §8) so R1–R6 only add to it.
2. Owner chose to test over **Wi-Fi first** (no Cloudflare account yet). So R0 ships the LAN path (dev-only, off by
   default) to let a phone on the same Wi-Fi open BoxFox. The Cloudflare connector is written now but only exercised with
   a fake binary; it runs for real once the owner has an account (plan §4.4).
3. Authentication in R0 is one temporary secret behind the final `RemoteAuth` interface; R1 replaces it with paired
   device keys. Important consequence: plain HTTP on a LAN is **not a secure context** — `crypto.subtle`,
   `crypto.randomUUID`, service workers and push do not exist there. R0 phone code must not use them; note in the report
   that R1 device keys need HTTPS (tunnel), so LAN stays a dev/test path.

## Module map — R0 builds these files in `apps/desktop/src/remote/`
Each file starts with a 3–6 line header: what it does, which plan phase adds what later.

| File | R0 scope |
|---|---|
| `index.ts` `RemoteService` | start/stop, status `{enabled, mode, listening: [addr], connector: state, openStreams}`, IPC `remote:get`, `remote:set`, `remote:status`, `remote:newLink`; wired into `main.ts` next to the backend supervisor (gets harness URL + token from it; restarts its upstream when the harness restarts) |
| `gateway.ts` | Node `http` server. **Fixed pipeline for every request:** rateLimit → auth → policy → route → audit. Routes: `GET /remote/health` (no auth: `{service:"boxfox-remote", version}` only), `GET /remote/whoami` (auth), `/api/agent/*`, `/api/sessions/*`, `/api/design-mock/*` (auth+policy → proxy), `/api/router/*` (proxy only if a router runs, else 404 JSON), everything else → static |
| `auth.ts` | `interface RemoteAuth { authenticate(req): RemoteIdentity \| null }`; `RemoteIdentity { id, label, kind: "secret" \| "device", scopes: Scope[] }`. R0 impl `SingleSecretAuth`: `Authorization: Bearer <secret>` only; query `?token=` → 400; constant-time compare; never log the header |
| `policy.ts` | Scopes from plan §5.2: `tasks:read`, `tasks:operate`, `approvals:decide`, `tasks:create`, `review:read`, `terminal:read`. Build the table from **every** route the harness registers (read the backend `api/*.py`; ~132 routes): each `(method, path pattern)` → one scope, or **blocked**. Must be blocked (plan §5.2 "luôn chặn"): permission mode/rules writes (`PUT /api/agent/permissions`, `/permissions/rules` writes), owner/skill settings writes, providers (all writes), desktop control (`/api/agent/desktop/*`), CLI terminal (`/sessions/{sid}/cli-terminal`), session delete, git branch switch, commands delete, usage allocation, any route not in the table. Export the table so tests can check coverage against the backend list (a fixture copied from the backend route list). R0 identity gets `tasks:read`, `tasks:operate`, `approvals:decide` |
| `proxy.ts` | Forward to the harness: drop client `Authorization`, `Cookie`, `Origin`, `Referer`, `Sec-Fetch-*`; set harness `Authorization: Bearer <harness token>` and `Host 127.0.0.1:<harness port>`. `/api/agent/stream` (SSE): pipe chunk by chunk, no buffering, no compression, no timeout, close upstream when the client goes away. Other requests 60 s; `/context/compact` 10 min. Never forward response headers that could leak the harness token |
| `streams.ts` | Registry of open SSE streams per identity: count (for status bar), `closeAll(identityId)` |
| `static.ts` | Serve `apps/web/dist-remote` (packaged path resolved like other desktop resources), SPA fallback to `index.html`, headers: CSP `default-src 'self'; img-src 'self' data: blob: https:; connect-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'` (relax `style-src` only if the build needs it), `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `index.html` `Cache-Control: no-store`, hashed assets immutable; path traversal impossible (resolve and check prefix) |
| `lan.ts` | R0 test path: list private IPv4 addresses (10/8, 172.16/12, 192.168/16) of the PC; when mode is `lan`, the gateway also listens on the one the owner picked. Never `0.0.0.0`, never a public address |
| `connector.ts` | Cloudflare connector skeleton for R3: find `cloudflared` (configured path or app data dir), verify SHA-256 against a pinned value table (`{version, platform, sha256}` — leave the table with a TODO entry for the owner to fill from the official release; refuse to run on mismatch), run `cloudflared tunnel --no-autoupdate run --token <token>` with the token passed via env (`TUNNEL_TOKEN`), never on the command line or in logs; parse readiness from its metrics/log; capped restart with backoff; status `not-installed / starting / ready / error`. **Never build a quick tunnel command** (`--url`), never Funnel-like public exposure of anything but the gateway port. Tests with a fake executable |
| `store.ts` | `remote.json` in userData: `{enabled:false, mode:"lan", lanAddress?, port:3150, secretHash, secretCreatedAt, connectorPath?}`; atomic write; secret stored only as salted hash (scrypt); `newLink()` makes a new secret, returns it once, invalidates the old one and closes its streams |
| `audit.ts` | JSONL `remote-audit.jsonl` in userData: time, identity id, method, path (no query), status, ms; never headers or bodies; size-capped rotation |
| `rateLimit.ts` | Token bucket per client IP and per identity; failed-auth bucket 5/min per IP, then 429 for 10 min |

Defaults: remote **off**; port 3150 (configurable; never 3100–3102, 5180, 5193, 9339); loopback listener always, LAN
listener only in `lan` mode. Treat loopback clients like Internet clients (threat #9): auth always required.

## Phone web build (`apps/web`)
- Script `build:remote` → `apps/web/dist-remote`, `VITE_BOXFOX_REMOTE=1`, base `/`. The normal dev web app stays as is.
- Remote entry: read `#t=<secret>` from the fragment, keep it in IndexedDB, remove it with `history.replaceState`.
  No secret → "Connect to your PC" screen (paste the link). 401 → clear it, show "This link no longer works — make a new
  one on your PC". Pass it as `HarnessTransport` `token`, `baseUrl` same origin. No `crypto.subtle`/`randomUUID`/service
  worker (insecure context on LAN).
- `<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">`. No layout work (R2).

## Desktop UI (minimal, R0)
Settings: a "Remote (preview)" section: Enable switch (off by default); Connection: "Wi-Fi (test only)" with the LAN
address picker and a red note "Anyone on this Wi-Fi who gets the link can use BoxFox. Test only."; "BoxFox Connect —
needs setup (coming)" disabled; status line; "New link" → shows the link `http://<lan-ip>:3150/#t=<secret>` and a QR
**once** (pinned small QR library, MIT, added to `THIRD_PARTY_NOTICES.md`), invalidating the previous link. Note under
it: "Windows may ask to allow BoxFox on private networks — allow it to test from your phone." Status bar: phone icon with
the open-stream count when > 0.

## Tests (vitest)
- pipeline order: a request failing rate limit never reaches auth; failing auth never reaches policy; audit written for
  allowed and denied requests (no secrets in the audit line).
- auth: missing/invalid → 401 empty body; `?token=` → 400; valid → identity.
- policy: every backend route in the fixture is either mapped to a scope or blocked (coverage test fails on a new
  unmapped route); the must-block list returns 403 even with all scopes; unknown route → 403; method matters.
- proxy: harness gets its own Bearer + loopback Host and never the client secret/Origin/Cookie; harness token never in
  responses; SSE chunks arrive before the upstream closes (fake slow SSE server); client abort closes upstream.
- streams: count and `closeAll`; `newLink` closes streams of the old secret.
- static: CSP and other headers, SPA fallback, traversal attempts (`/../`, encoded) → 404.
- lan: only private IPv4s offered; public/0.0.0.0 rejected.
- connector: pinned-hash mismatch refuses to run; token never appears in argv or logs (fake binary echoes its argv);
  no `--url` ever built; restart backoff capped.
- store: secret only hashed on disk; atomic write.
- web remote bootstrap: fragment → IndexedDB → stripped from URL → Bearer used; 401 clears it.
- desktop settings section + status bar render; remote off by default leaves desktop and web behaviour unchanged.
Commands: `pnpm.cmd -r typecheck`; `pnpm.cmd exec vitest run apps/desktop/src packages/ui/src/test packages/client/src
apps/web` (known load-flaky: conversation-motion, cards, shell, canvasFrameHeight, browser widgets — rerun alone);
`pnpm.cmd --filter @boxfox/web build:remote`. Report `D:/boxfox-bench/remote-R0-report.txt` with one section per file
of the module map, the policy table summary (counts per scope, blocked list), and anything not done.

## Done when
Tests pass; with remote off nothing changes; Claude can enable Wi-Fi mode, open `http://<lan-ip>:3150/#t=<secret>` in a
phone-sized browser and see tasks, open one, receive live events and send a message — only through the gateway.
