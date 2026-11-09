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
