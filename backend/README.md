# Backend — `agentbox`

FastAPI + Python. Đây là toàn bộ phần chạy trên máy chủ: agent, tầng bảo mật, sandbox, và API cho giao diện.

Tài liệu kiến trúc: [`../docs/plan/agent-box-plan.md`](../docs/plan/agent-box-plan.md).

## Bản đồ thư mục ↔ tầng kiến trúc

Bảy tầng ở mục 2.1 của bản kế hoạch được chia thành các package dưới đây. **Thứ tự trong bảng là thứ tự một hành động đi qua hệ thống.**

| Package | Tầng | Phần trong kế hoạch | Nhét file gì vào đây |
|---|---|---|---|
| `api/` | 1 — Giao diện | Phần XII | FastAPI routes, WebSocket handler, schema request/response, kiểm `Origin` |
| `controller/` | 2 — Controller | Phần V, mục 5.2.1 | **Bảy thành phần con, mỗi cái một file:** `task_manager.py`, `mode_manager.py`, `permission_broker.py`, `tool_gatekeeper.py`, `budget_keeper.py`, `checkpoint_manager.py`, `event_bus.py`, cộng `controller.py` gộp lại |
| `agent_core/` | 3 — Agent Core | Phần V | Vòng lặp ReAct (`loop.py`), hai chế độ Plan/Act (`modes.py`), prompt hệ thống (`prompts.py`), parse + kiểm schema output LLM (`schema.py`) |
| `memory/` | 3 — Memory & Context | Phần X | `ContextChunk`/`Context` (mục 10.2), nén ngữ cảnh (mục 10.4), cắt kết quả tool (mục 10.5), interface `MemoryBackend` |
| `router/` | 3 — Model Router | Phần XI | Định tuyến theo `Confidentiality` (mục 11.2), tích hợp LiteLLM và Ollama |
| `security/` | **4 — Cổng kiểm soát** | **Phần IX** | `policy_engine.py`, `label_store.py`, `lease_store.py`, `secret_manager.py`, `audit_ledger.py`, và `labels.py` cho ba trục nhãn ở mục 9.3 |
| `tools/` | 5 — Tool & Skill | Phần VI | Tám tool ở bảng 6.2, mỗi tool một file, cộng `spec.py` cho `ToolSpec` |
| `sandbox/` | 6 — Sandbox | Phần VII | Docker runtime, sáu quy tắc container ở mục 7.4, quản lý mount theo từng lần gọi |
| `computer_use/` | 6 — Computer Use | Phần VIII | `ComputerAction` (mục 8.4), hai chế độ `a11y`/`vision`, gán nhãn M1 cho ảnh màn hình (mục 8.5), cổng chặn ở mục 8.7 |
| `config/` | — | Mục 11.4 | Đọc `~/.agentbox/config.toml`. **File cấu hình nằm NGOÀI workspace của agent** — đây là nơi giữ trần độ rộng phạm vi kế hoạch và các danh sách mà chỉ thị độc không được sửa |

## Hai luật không được vi phạm khi viết code ở đây

1. **`controller/` và `security/` không bao giờ gọi LLM.** Nếu một file trong hai package này `import` một client model thì thiết kế đã sai. Lý do ở nguyên tắc **N2** mục 2.2: LLM không phải thành phần được tin.
2. **Mọi hành động ra ngoài đi qua đúng một cổng.** Không có đường nào từ `agent_core/` gọi thẳng vào `sandbox/` mà không qua `security/policy_engine`. Nguyên tắc **N1**.

## Kiểm thử

| Thư mục | Nội dung |
|---|---|
| `tests/unit/` | Test từng thành phần. Ưu tiên `security/` — đây là đường găng của cả đồ án |
| `tests/integration/` | Test một hành động đi hết bảy tầng. Ca quan trọng nhất là **phản ví dụ ở mục 9.5.2**: giấy phép cấp lúc ngữ cảnh sạch không được dùng sau khi ngữ cảnh bẩn |

Bộ ca tấn công và bộ ca lành tính **không** nằm ở đây — chúng ở [`../benchmark/`](../benchmark/) vì chúng là thí nghiệm có số liệu, không phải test pass/fail.

## Fake harness for app development (`scripts/dev-harness-fake.py`)

Real API + real `HarnessRuntime`/`SessionStore`, scripted model, fake executor, no desktop hooks,
every profile/log/home directory redirected into the data dir. Never use ports 3100–3102.

```bash
python scripts/dev-harness-fake.py --port 3112                 # fresh temp data dir, random token
python scripts/dev-harness-fake.py --port 3112 --data D:/tmp/fake --token dev \
    --origins http://localhost:5173 --box down                  # CORS for the Vite app, Box reported down
```

It prints the base URL and token. Authenticate with `Authorization: Bearer <token>` (or
`?token=<token>` for `EventSource`); `X-BoxFox-Admin: 1` still works. Keywords in the last user
message pick the script: `tool` (file_read), `ask` (ask_user), `interview` (2 questions),
`approve` (request_approval), `run` (terminal_exec → host-style approval card), `slow` (~5 s stream,
for Stop), `fail` (model error); anything else streams a short markdown answer.

New-app API (additive; nothing changes when `BOXFOX_HARNESS_TOKEN` is unset):
`GET /api/agent/stream?after=<seq>` (global SSE), `PATCH /api/agent/sessions/{sid}`
(`title`/`pinned`/`archived`/`group`), `GET /api/agent/box`, per-session `executionMode`
(`host` default for token clients, `docker` = Box, `503 BOX_UNAVAILABLE` when the box is down).
`POST /api/agent/box {action: start|stop|restart}` runs `docker compose up -d|down|restart` in
`deploy/docker` (`sandbox/box_control.py`: one at a time, `409 BOX_BUSY`; Docker missing/not running
`503 BOX_UNAVAILABLE`; compose failure `502 BOX_COMPOSE_FAILED` + last output lines; timeouts `504`);
`GET` reports `transition: starting|stopping|null`, and the stream pushes `{"kind":"box","box":{...}}`.
The fake harness uses a fake `docker` (`--box up|down|no-docker`, `--box-delay`).

Startup (`start.bat` → `scripts/start.ps1`): Docker is optional. The Box starts only with
`start.bat -Box` (or `BOXFOX_START_BOX=1`; `-Rebuild` implies it), and the harness runs with
`BOXFOX_EXECUTION_MODE=host` unless set; sessions pick Box per session and the app can start it.
Tests: `PYTHONPATH=src python -m pytest tests/unit/test_app_*.py tests/unit/test_dev_harness_fake.py -q`.

## Model providers (direct, no router) — `providers/`, `api/routes_providers.py`

`BOXFOX_MODEL_GATEWAY=direct` makes `server.main()` inject `ProviderClient(ProviderStore(data))`
into `HarnessRuntime`: turns call the provider APIs directly. `router` (default) keeps the old
`RouterClient` (Node router on :3101). The provider routes below work in both modes (in router mode
they only manage the store). Protocols: OpenAI Chat Completions (OpenAI, Gemini via Google's
OpenAI-compatible endpoint, DeepSeek, OpenRouter, xAI, Mistral, Groq, Ollama, Custom) and Anthropic
Messages; both streamed (SSE).

Set the environment before launching the harness (PowerShell: `$env:BOXFOX_MODEL_GATEWAY='direct'`).
Select a provider/model with `PUT /api/agent/providers/default`, or pass a route on each turn.

Storage (`BOXFOX_AGENT_DATA_DIR`, default `%LOCALAPPDATA%/BoxFox/harness`): `providers.json` (no secrets)
and `provider-secrets.dpapi` (Windows DPAPI,
current user) or `provider-secrets.json` (mode 0600 elsewhere). Keys are never returned, logged or
echoed in errors (`hasKey` + `keyHint` = last 4 characters, only for keys of 12+ characters).

Routes (auth like every app route: token, or `X-BoxFox-Admin` + allowed Origin). Errors are
`{"error": "CODE: message", "code": "CODE"}` with 400/404 (`PROVIDER_INVALID`, `PROVIDER_TYPE_UNKNOWN`,
`PROVIDER_KEY_REQUIRED`, `PROVIDER_NOT_FOUND`, `PROVIDER_DEFAULT_INVALID`,
`THINKING_LEVEL_UNSUPPORTED`, `REQUEST_INVALID`).

- `GET /api/agent/providers` →
  `{"gateway": "direct"|"router", "types": [Type], "providers": [Provider], "default": Default|null}`
  - `Type`: `{"id", "name", "protocol": "openai"|"anthropic", "defaultBaseUrl", "needsKey",
    "baseUrlEditable", "docsUrl", "keysUrl", "listModels", "reasoning"}` (`reasoning` = text or null)
  - `Provider`: `{"id": "openai-1a2b3c", "typeId", "typeName", "protocol", "name", "baseUrl", "enabled",
    "hasKey", "keyHint": "WXYZ"|null, "needsKey", "models": [Model], "status": "untested"|"ok"|"error",
    "error": string|null, "lastTestedAt", "createdAt", "updatedAt"}`
  - `Model`: `{"id", "name", "source": "manual"|"discovered", "contextWindow"?, "contextWindowSource"?,
    "maxOutputTokens"?, "thinkingLevels": ["low","medium","high"]|[], "thinkingType":
    "effort"|"budget"|"fixed"|"none"}`
  - `Default`: `{"providerId", "modelId", "thinkingLevel"?}`
- `POST /api/agent/providers` `{"typeId", "apiKey"?, "name"?, "baseUrl"?, "enabled"?, "models"?:
  ["id" | {"id", "name"?, "contextWindow"?}]}` → `201 {"provider": Provider}`. `apiKey` is required
  for every type except `ollama` and `custom`; `baseUrl` is required for `custom`.
- `PATCH /api/agent/providers/{id}` `{"name"?, "baseUrl"?, "apiKey"? (string sets, null/"" clears),
  "enabled"?, "models"? (replaces the list)}` → `{"provider", "default"}`. Changing key or URL resets
  `status` to `untested`; removing the default model clears the default.
- `DELETE /api/agent/providers/{id}` → `{"deleted": id, "default": Default|null}`.
- `POST /api/agent/providers/{id}/test` → `200 {"ok": bool, "method": "models"|"completion",
  "latencyMs", "modelCount"?, "error"?: {"code", "message", "status"?}, "provider"}`. Calls
  `GET {base}/models`; if that answers 404/405 and models are listed, sends a tiny completion.
- `POST /api/agent/providers/{id}/models/refresh` → `{"provider", "added": [ids], "removed": [ids],
  "default"}`; discovered models replace the old discovered ones, manual models and manual context
  windows stay. Upstream failure → `502 {"code": "PROVIDER_REFRESH_FAILED", "error", "cause":
  {"code", "message", "status"?}, "provider"}`.
- `PUT /api/agent/providers/default` `{"providerId", "modelId", "thinkingLevel"?}` → `{"default"}`;
  `{}` or `null` clears it.

Turn routes: `{"providerId": <provider id>, "modelId", "thinkingLevel"?}` (or `connectionId` = the
same id; `model: "<providerId>/<modelId>"` or a bare model id also resolve). An empty route uses the
default model (and its `thinkingLevel`). Aliases are refused (`PROVIDER_ROUTE_UNSUPPORTED`).

Reasoning (table-driven, `providers/types.py`; other models publish no levels):

| Type | Models | Levels | Request parameter |
|---|---|---|---|
| openai | `o1`…`o9*`, `gpt-5*` | low/medium/high | `reasoning_effort` (+ `max_completion_tokens`) |
| anthropic | Claude 3.7 / legacy Claude 4 | low/medium/high | `thinking.budget_tokens` 2048/8192/24576 (added to `max_tokens`) |
| anthropic | Opus/Sonnet 4.6; documented Opus 4.7/4.8 and Claude 5 models | low/medium/high/max (also xhigh on newer models) | `thinking.type: adaptive` + `output_config.effort` |
| gemini | `gemini-2.5*`, `gemini-3*` | low/medium/high; original Gemini 3 Pro: low/high | `reasoning_effort` (OpenAI compat) |
| deepseek | `deepseek-reasoner` | — (always reasons) | none |
| openrouter | catalog lists `reasoning` in `supported_parameters` | low/medium/high | `reasoning: {effort}` |
| xai | `grok-3-mini*` | low/high | `reasoning_effort` |
| groq | `openai/gpt-oss*` | low/medium/high | `reasoning_effort` |
| mistral, ollama, custom | — | — | none |

Reasoning mappings follow the [Anthropic thinking documentation](https://platform.claude.com/docs/en/build-with-claude/extended-thinking)
and [Google's OpenAI compatibility documentation](https://ai.google.dev/gemini-api/docs/openai).

Fake harness: `python scripts/dev-harness-fake.py --port 3152 --model direct --fake-upstream 3153`
runs turns through `ProviderClient`; add `{"typeId":"custom","baseUrl":"http://127.0.0.1:3153/v1",
"apiKey":"any-key"}`, test, refresh (`fake-chat`, `fake-reasoner`), set the default. Upstream
keywords: `tool` (a `file_read` call), `fail429` (429 + `Retry-After: 1`).
Tests: `PYTHONPATH=src python -m pytest tests/unit/test_providers_*.py -q`.

## CLI agents — `cli_agents/`

`GET /api/agent/cli-agents` and `POST /api/agent/cli-agents/scan` discover installed
CLIs using only `--version`; login remains unknown. Scanning never connects a CLI.
Every agent defaults to `enabled: false`; manual choices are atomically persisted
in `cli-agents.json` beside `providers.json` in the harness profile. Claude, Codex, OpenCode and
Antigravity (`agy`, format checked against 1.5.3) have execution adapters.
`POST /api/agent/cli-agents/{cli}/connect` re-probes just that CLI with `--version`
and enables it only when ready. `POST .../{cli}/disconnect` disables it. Both
return the agent object directly, including failed/unsupported connection attempts
(HTTP 200, `enabled: false`, a non-ready `status`, and a short `error`). Unknown
IDs return HTTP 404 `CLI_AGENT_NOT_FOUND`. Inventory has this shape:

```json
{"agents":[{"id":"codex","name":"Codex","path":"<executable>","version":"<version>","supported":true,"loggedIn":null,"notes":"<installation notes>","enabled":false,"status":"ready","error":null}],"scannedAt":"<UTC ISO timestamp>"}
```

`path` and `version` may be null. `status` is `ready`, `unsupported`, `missing`,
or `error`; a non-ready `error` is one line of at most 120 characters, with no
paths or stack trace. The provider catalog's `cliAgents` rows have the same
fields plus `route: {"cli":"codex"}`.

`GET /api/agent/cli-agents/{cli}/models` works before connecting. Results are
cached per CLI in memory; `?refresh=1` refreshes the entry. Discovery has a
15-second deadline and never prompts a model. Example response:

```json
{"models":[{"id":"gpt-6.1-sol","label":"GPT-6.1-Sol","efforts":["low","medium","high","xhigh","max","ultra"],"defaultEffort":"low","description":"Latest workhorse model for coding and everyday work."}],"efforts":["low","medium","high","xhigh","max","ultra"],"defaultModel":"gpt-6.1-sol","source":"cli"}
```

`defaultModel` is null when unknown; `source` is `cli` or `static`. The top-level
`efforts` is the union of the models' efforts, preserving first-seen order.
Model rows keep `id`, `label`, and `efforts`, and may include `defaultEffort`
and `description` (at most 140 characters). OpenCode rows also include `group`
(the provider prefix), a `label` without that prefix, and `free: true` for IDs
ending in `-free`; IDs retain the prefix for execution.
OpenCode reads `models --verbose`
variants, falling back to `models` and low/medium/high hints for recognizable
reasoning models (other models have no effort choices). Agy reads `agy models`
and groups IDs ending in `-low`, `-medium`, or `-high` into one model with those
efforts. Codex reads offline `codex debug models` JSON, keeping only entries
with `visibility: "list"` in catalog order. It uses each entry's slug, display
name, supported efforts (including `max` and `ultra`), default reasoning level,
and short description. `defaultModel` is the top-level `model` from
`~/.codex/config.toml` if listed, otherwise the first listed model (or null for
an empty catalog); only that config setting is interpreted. On command or
catalog read failure, Codex retains the static `gpt-6.1-sol`, `gpt-6.1`,
`gpt-6.1-mini` list plus the configured model, with `source: "static"`.
Successful catalog reads use `source: "cli"`. Claude lists `fable`, `opus`,
`sonnet`, `haiku` with labels `Claude Fable`, `Claude Opus`, `Claude Sonnet`,
`Claude Haiku` and `source: "static"`; efforts come from `claude --help` when
`--effort` is supported. Other metadata command failures return HTTP 409
`CLI_AGENT_UNAVAILABLE`; discovery timeouts
return HTTP 504 `CLI_AGENT_MODELS_TIMEOUT` without raw CLI diagnostics.

Create a Local session with `agent: {"kind":"cli","cli":"codex","modelId":"gpt-6.1-sol","effort":"high"}`
and submit turns with optional `route: {"cli":"codex","modelId":"gpt-6.1-sol","effort":"high"}`.
Omit `modelId` to use the CLI default. `effort` is optional and must match
`^[a-z]{2,10}$` (invalid values return HTTP 400 `CLI_AGENT_ROUTE_INVALID`).
Codex receives `-c model_reasoning_effort="high"`; OpenCode receives
`--model provider/model#high` (select a model when choosing effort); Claude
receives `--effort high` only if supported; agy ignores effort.
Disconnected turns return HTTP 409 with
`{"code":"CLI_AGENT_DISABLED","error":"CLI_AGENT_DISABLED: Connect Codex in Settings › CLI agents first."}`.
CLI turns currently accept text only and require a host project folder; Box is
rejected. Stop terminates the process tree. Authentication stays with each CLI.
An unbound project returns HTTP 409 `CLI_AGENT_PROJECT_REQUIRED`. A deleted
bound folder returns HTTP 409 with
`{"code":"CLI_AGENT_PROJECT_MISSING","error":"CLI_AGENT_PROJECT_MISSING: Project folder not found: <workspace>. Pick the folder again."}`.
Each `MachineRegistry.state().projects` row adds `exists: true|false` to its
existing `id`, `path`, and `name` fields.

Agy runs `--output-format stream-json`, with the prompt attached as the
final `-p=<prompt>` argument and empty stdin. Other adapters receive prompts on stdin. Prompts in agy's argv
are visible to local process inspection and subject to OS command-line length
limits. The runner does not log argv or raw diagnostics. Agy's native conversation
ID is saved and reused with `--conversation`; text, tools, usage and result status
become normal session events. Only a `result` with `status: SUCCESS` completes
the turn; a missing result or failure status produces an error.

| BoxFox permission mode | Agy flags |
|---|---|
| ask / advance | `--mode plan` |
| auto | `--mode accept-edits` |
| full-machine | `--dangerously-skip-permissions` |

The bypass flag is exclusive to full-machine. Agy's `--mode auto` is unavailable
on the owner's account and is never used. No session shell allow rules are added:
in print mode, agy may soft-deny commands without an existing allow rule and may
finish with no response. Plan mode does not provide an interactive BoxFox approval
flow, and CLI permissions are not an OS filesystem sandbox. Agy may write plans
under `~/.gemini/antigravity-cli/brain/<conversation>/`, outside the project.
OpenCode v2 currently supports only full-machine; restrictive modes fail closed.

Offline: `python scripts/dev-harness-fake.py --port 3112 --data <temporary-folder> --fake-cli`
exposes fake Claude/Codex/OpenCode/agy subprocesses, with no model calls or host CLI
discovery. Fake CLIs start disconnected and use the same connect/disconnect
routes; fake Codex provides offline `debug models` JSON, and fake OpenCode/agy
provide offline `models` output. `hello`, `fail`,
and `slow` exercise success, failure, and Stop.

## Pull requests

The task PR service lives in `agentbox.pull_requests`, independently of Work Graph shipping.
It uses the session's durable Local/host `machineBinding`; the bound project must still exist
and match its registered project. The owner's checkout and dirty files are never committed or
checked out. Task changes belong in `<profile>/pr-worktrees/<sessionId>` on a generated branch.
The record is saved in the harness SQLite database's `pr_records` table, including when the first
ship creates an empty worktree and returns `NOTHING_TO_SHIP`.

All PR routes use the normal harness authentication boundary:

| Method | Path | Response |
|---|---|---|
| GET | `/api/agent/sessions/{sid}/pr` | Record plus boolean `mode`, `ghAvailable` and `authenticated` (capabilities cached for 60 seconds) |
| POST | `/api/agent/sessions/{sid}/pr/ship` | Updated record |
| POST | `/api/agent/sessions/{sid}/pr/describe` | `{title, body, templateSource, generated, warnings}`; request `{title?, template?}` |
| POST | `/api/agent/sessions/{sid}/pr/refresh` | Record with current GitHub state/checks; no request body needed |
| PUT | `/api/agent/sessions/{sid}/pr/mode` | `{ "mode": true }` (or false) |
| PUT | `/api/agent/sessions/{sid}/pr/review-settings` | `{ "reviewer": {"cli":"claude","modelId":"sonnet","effort":"high"}, "autoReview":true, "autoFix":false }` |
- `GET/PUT /api/agent/pr/review-defaults` `{reviewer: {cli, modelId?, effort?} | null}` — Settings › Harness › Review: the reviewer used when a task has not picked one (task choice > this default > a connected CLI other than the author).
| POST | `/api/agent/sessions/{sid}/pr/review` | A new review with `status:"running"`; no body needed |
| POST | `/api/agent/sessions/{sid}/pr/review/{id}/publish` | Review with `published:true`; no body needed |

Review settings are stored per session as `prReviewSettings`; updates accept any subset of
`{reviewer: {cli, modelId?, effort?} | null, autoReview: boolean, autoFix: boolean}`.
Defaults are `{reviewer:null, autoReview:false, autoFix:false}`. A null reviewer selects an
enabled, runnable CLI different from the last turn's author, preferring Claude, Codex,
OpenCode, then agy. Unsafe default candidates are skipped; if none remain the API returns
`REVIEWER_UNAVAILABLE`. An explicitly selected OpenCode v2 reviewer returns
`REVIEWER_NOT_READ_ONLY`. OpenCode v1 uses its restrictive deny rules.

Each review starts a separate process in the task worktree with a fresh native session:
Codex `--sandbox read-only`, Claude `--permission-mode plan`, agy `--mode plan`.
The task-tree lease prevents turns, ships and refreshes from changing the tree during review.
The prompt contains `lastReviewedSha..headSha`, or the whole PR diff against the base's
merge point for a first review. Diff content is capped at 200 KiB and accompanied by a
bounded file list; truncated reviews are labeled in the prompt. On Windows, agy's argv-only
transport uses a smaller 20 KiB diff plus 4 KiB file-list budget to fit the process command line.
Replies are parsed from the first JSON object, including fenced replies. A malformed reply
produces `REVIEW_PARSE_FAILED` with empty findings and preserves the previous cursor.

`GET …/pr` includes `reviewSettings`, `lastReviewedSha`, and `reviews` (newest five).
Reviews persist in SQLite `pr_reviews` with this shape (timestamps are Unix seconds):

```json
{"id":"review-id","sessionId":"session-id","range":"base...head","reviewer":{"cli":"claude"},
 "status":"done","findings":[{"file":"src/task.py","line":12,"severity":"high",
 "confidence":"high","summary":"Empty input crashes","failure":"Indexing an empty list raises IndexError."}],
 "verdict":"Fix the empty-input case","startedAt":1794268800,"finishedAt":1794268805,"published":false}
```

Records also retain `number`, `branch` and `headSha` to scope publication and automatic fixes.
Failed reviews add a normalized `code`; a dispatched auto-fix adds `fixRound:1`.
Only completed reviews advance `lastReviewedSha`. One review process may run per session;
a second manual request returns `REVIEW_BUSY`. Session events are:

```json
{"type":"pr_review","data":{"status":"running","id":"review-id"}}
{"type":"pr_review","data":{"status":"done","id":"review-id","count":1}}
{"type":"pr_review","data":{"status":"failed","id":"review-id","code":"REVIEW_PARSE_FAILED"}}
```

`autoReview:true` starts a review after successful manual or CLI auto-shipping. Discovery failures
emit a failed event with `id:null` and never fail a successful ship. Findings stay local until an
explicit publish call. Publication uses one `gh pr comment <number> --body-file <file>` containing
all findings; repeated calls return the saved published record without posting again.
Failed/running reviews cannot be published, and reviews of a prior PR cannot be posted to its successor.

With `autoFix:true`, only findings with both severity and confidence `high` trigger one follow-up
turn through the normal author CLI path, in PR mode with auto-shipping enabled. The fix bound is
persisted before dispatch. The resulting push is reviewed when auto-review is enabled, but its
review cannot dispatch another automatic fix. An explicit author turn or new PR starts a new
chain; repeating a review or ship within the existing chain does not reset the bound. Review/fix
failures never turn a completed author turn into a failure. The fake harness and fake coding CLI
support this flow offline (`review` returns canned JSON findings).

PR mode defaults to false. Enable it with `{"enabled":true,"base":"main","prefix":"boxfox/"}`;
`base` and `prefix` are optional and use the ship defaults below. This persists `prMode` and
`prOptions: {base?, prefix?}` in the session config. The endpoint also accepts optional boolean
`autoShip`; enabling mode defaults the session's `autoShip` to true if unset and preserves an
explicit false. `{"enabled":false}` restores CLI turns in the bound project folder.

In PR mode, CLI turns create/reuse the task worktree before starting the CLI process. The
same permission flags apply with the worktree as cwd and PWD; native CLI conversations are
resumed only in the same mode. After a successful turn that changed tracked or untracked
file contents (or made commits), BoxFox commits pending worktree edits with `boxfox: ` plus
the prompt's first line, truncated to 72 characters total. With `autoShip:true`, `ensure()`
then pushes and creates/updates the task PR. With false, the commit stays local. No-op, failed
and stopped turns do not commit or ship. Dirty files from an earlier failed turn alone do
not cause a no-op turn to ship.

The CLI turn completes independently of the post-turn ship. Session events use:

```json
{"type":"pr_ship","data":{"status":"shipped","url":"https://github.com/owner/example/pull/42","number":42}}
{"type":"pr_ship","data":{"status":"committed"}}
{"type":"pr_ship","data":{"status":"error","code":"PUSH_REJECTED"}}
```

`pr_ship` follows the turn's completion events. Commit/push/PR failures leave the turn
completed and emit only the normalized error code. Shipping serializes per session, including
manual ships; the next CLI turn waits for an active ship. Stop during shipping waits for it
to settle. A task-tree lease also prevents manual ship/refresh from racing an active CLI turn.
Merged PRs rotate onto the freshly fetched base before the next PR-mode turn; closed PRs
require the owner's explicit reopen/newPr choice. If GitHub cannot be reached before a turn,
the last known PR lifecycle state is used and shipping reports any subsequent failure.

Ship accepts a JSON object (every field is optional):

```json
{
  "title": "Fix task navigation",
  "body": "## Summary\n\nTemplate supplied by the app.",
  "base": "main",
  "prefix": "boxfox/",
  "draft": true,
  "commitMessage": "Fix task navigation",
  "reopen": false,
  "newPr": false
}
```

`template` supplies the settings description template; `body` supplies an already edited description.
Without `body`, manual and automatic ships run `describe`. Template precedence is the repository's
`.github/pull_request_template.md`, alphabetically first `.github/PULL_REQUEST_TEMPLATE/*.md`,
`docs/pull_request_template.md`, root `pull_request_template.md`, then settings, then the BoxFox default.
`templateSource` is `repo:<relative path>`, `settings`, or `default`. The last supplied settings template
is retained in session `prOptions.template` for later automatic ships.

Describe prepares/reuses the isolated task worktree without committing, pushing or changing PR state.
It uses the worktree diff versus the base merge point (including pending tracked changes and bounded text
patches for untracked files), the task title, and completed terminal tool events with explicit exit codes. It runs one fresh
read-only CLI call through the review runner: the configured reviewer CLI, otherwise the author CLI.
Unavailable CLIs, failed calls and malformed replies return `generated:false`, a nonempty deterministic
description with changed files and actual commands, and a generic warning. No terminal output is sent.
Testing sections are built from event evidence with pass/fail and exit codes; empty sections are omitted.
Repository headings and manual checkboxes are retained. Titles are imperative and at most 72 characters;
conventional prefixes are used only when most recent base-branch titles use that style.

Bodies use `<!-- boxfox:start -->` / `<!-- boxfox:end -->` and end with
`Opened by BoxFox · task "…" · author … · review …`. Later ships read the current body with
`gh pr view --json number,url,body` and refresh only that block via `gh pr edit <number> --body-file`.
Owner text outside the block is preserved exactly. Missing or ambiguous markers disable body updates.
Descriptions redact credentials, common token formats and home paths, and exclude dotenv patches and
terminal output. PR-mode turn instructions reserve shipping for BoxFox. Claude uses
`--disallowedTools "Bash(git push:*)" "Bash(gh pr:*)"`; OpenCode v1 retains shell deny rules even in
full-machine mode. Installed Codex/agy and OpenCode v2 help expose no verified per-command deny override;
they receive the same turn notice, with their existing permission policy retained. OpenCode v2 remains
unsupported for read-only generation, just as for reviews. Fake harness descriptions use deterministic
data without invoking host git, GitHub, or models.

Defaults are base `main`,
prefix `boxfox/`, draft `true`, title from the session or `Task changes`, and commit message from
the title. Settings are supplied by the app, rather than read from a backend settings file.
An existing open PR keeps its base, branch and draft status. Subsequent ships commit changes
in its task worktree and fast-forward push the same branch. Repeating a ship with the same HEAD
is safe. A merged PR starts a new branch from a freshly fetched base, carrying only unshipped
task commits. A closed PR returns `PR_CLOSED` until the owner chooses `reopen: true` or
`newPr: true` (mutually exclusive). Starting a new PR after closure carries the previous diff.
Conflict failures preserve the edits on the previous task branch. There are no force pushes,
merges, ready-for-review changes, review requests, approvals or inline review comments.

Record shape (nullable fields are shown as null before a PR exists):

```json
{
  "sessionId": "task-123456",
  "projectPath": "D:/projects/example",
  "repoRoot": "D:/projects/example",
  "worktree": "D:/profile/pr-worktrees/task-123456",
  "branch": "boxfox/fix-task-navigation-a1b2c3-d4e5f6",
  "base": "main",
  "number": 42,
  "url": "https://github.com/owner/example/pull/42",
  "title": "Fix task navigation",
  "state": "open",
  "draft": true,
  "headSha": "0123456789abcdef0123456789abcdef01234567",
  "lastReviewedSha": null,
  "checks": [{"name": "unit", "status": "completed", "conclusion": "success"}],
  "updatedAt": 1794268800.0
}
```

`state` is `none | open | merged | closed`. Before any worktree is prepared, GET returns
`{"state":"none","mode":false,"ghAvailable":true,"authenticated":true,"lastReviewedSha":null,"reviews":[],
"reviewSettings":{"reviewer":null,"autoReview":false,"autoFix":false}}` (capabilities reflect the local CLI).
Refresh without a PR returns the pending record or `{"state":"none"}`. Check states and
conclusions are lower case; a pending check has a null conclusion. `updatedAt` is Unix seconds.
`lastReviewedSha` is the last successfully reviewed head, or null before the first completed review.

Errors use `{"code":"PR_CLOSED","error":"PR_CLOSED: The owner closed this PR. Choose reopen or newPr to continue."}`.
HTTP 409 codes include `GH_MISSING`, `GH_NOT_AUTHENTICATED`, `NOT_A_GIT_REPO`, `NO_REMOTE`,
`PUSH_REJECTED`, `NOTHING_TO_SHIP`, `PR_CLOSED`, `PROJECT_MISSING`, `WORKTREE_INVALID`,
`GIT_MISSING`, and `GIT_FAILED`. `REQUEST_INVALID` is HTTP 400; `SESSION_NOT_FOUND` is 404;
`GH_FAILED` and `PR_OUTPUT_LIMIT` are 502; `PR_TIMEOUT` is 504.

Git and gh run as argument lists through bounded asyncio subprocesses, with prompts disabled,
a 120-second command timeout (15 seconds for capability probes), and a combined 2 MiB output cap.
No command output, arguments, tokens or environment are logged. Executables are resolved with
`shutil.which`; `BOXFOX_GIT` and `BOXFOX_GH` can override them, including an explicit Python
script for offline tests. Batch/shell launchers are rejected. The fake development harness
always mirrors these routes and `pr_ship`/`pr_review` events using in-memory PR records, isolated fake
task directories and `example.invalid` URLs; it never invokes git or gh for PR operations.
With `--fake-cli` and PR mode on, a prompt containing `edit` changes `fake-task.txt` in the
fake task directory to exercise automatic shipping; other successful prompts are no-ops.
Fake state can be changed through
`runtime.pr_service.records[sid]` in app integration tests and resets with the harness.
