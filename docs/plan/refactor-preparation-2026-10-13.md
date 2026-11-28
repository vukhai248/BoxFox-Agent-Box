# Chuẩn bị refactor BoxFox — 2026-10-13

## Baseline và phạm vi đọc

- Branch quan sát: `fix/web-display-journal-subagent-2026-10-10`.
- HEAD: `6d6826e6` — warm ink-paper design system, Geist self-host, motion system.
- Đã đọc hướng dẫn gốc, README, HANDOFF §0, PLAN, metadata các package, các đoạn source ở điểm vào và luồng session/event, cùng tài liệu sửa sub-agent và review/simplify trước đó. Đây là khảo sát kiến trúc, chưa phải audit toàn bộ source.
- Có sẵn file untracked: `docs/plan/DESKTOP-CLOUD-HANDOFF-06_10.md`, `docs/w10-handoff-03_10.zip`, `docs/w10-handoff-03_10/`, `router/package-lock.json`. Giữ nguyên khi triển khai.
- Chưa chạy test, model sống, browser hay installer. Các kết quả test trong handoff là bằng chứng lịch sử, không phải baseline của HEAD hiện tại.

## Bản đồ code hiện hành

| Thành phần | Điểm đọc / trách nhiệm |
|---|---|
| Web React/TS/Zustand | `frontend/src/App.tsx`, `store/harnessChatStore.ts`, `components/chat/HarnessStepView.tsx`, `components/panels/SubagentInspectorPanel.tsx` |
| Đọc event | `frontend/src/lib/agentApi.ts`, `harnessSessionPages.ts`, `streamText.ts`, `lib/chat/peerPipeline.ts` |
| Harness API | `backend/src/agentbox/api/server.py`: API loopback hiện dùng `aiohttp.web`; mô tả FastAPI trong README chưa phản ánh điểm vào này |
| Điều phối | `agent_core/runtime.py`: HarnessRuntime, vòng chạy, tool dispatch, delegate/resume; đã có helper `child_lifecycle`, `execution_kernel`, `plan_workflow`, các surface và mode runtime |
| Lưu bền | `memory/session_store.py`, journal/decision/longtask stores và event receipts |
| Thực thi | `sandbox/host_executor.py`, `sandbox/worker.py`, nền tảng Windows; cần giữ riêng Host và Docker |
| Model router | `router/src/main.mjs` nối store, provider service, engine, OAuth, model sync và HTTP server |
| Desktop | `desktop/src/main.ts`, `supervisor.ts`, `gateway.ts`, profile/lifecycle: Electron sở hữu các service và cổng theo profile |

Luồng cần bảo toàn: user turn → API → runtime/model/tool → durable events → session API phân trang → store/cache/poll → transcript và child inspector. Desktop gateway là một đường truy cập khác vào service; web standalone và web dùng backend desktop phải được phân biệt khi kiểm chứng.

`readHarnessSessionPages` hiện đọc hết tail, kiểm cursor tiến, loại receipt trùng theo seq/type và hỗ trợ abort. Không được biến lỗi trang sau thành lịch sử thành công nhưng thiếu dữ liệu. Helper này đang import type event từ store: có thể chuyển contract event sang module type độc lập khi bắt đầu tách reader.

## Thứ tự refactor đề xuất

1. **Chốt baseline của phạm vi được chọn.** Ghi HEAD, test hiện tại và expected behavior. Với sub-agent: lấy bằng chứng phân biệt execution không tiến triển với UI không tải được events. Không dùng refactor để che lỗi hiện có.
2. **Tách reader/state của sub-agent khỏi panel.** Chuyển event/child types sang module độc lập; tách projection receipt/turn và quản lý polling/cache/abort thành helper hoặc hook. Panel chỉ giữ selection, expansion và render. Giữ nguyên behavior và public contract; làm từng phần nhỏ.
3. **Tách render chat.** Chia HarnessStepView theo nhóm nội dung thực tế sau khi đọc đầy đủ component. Giữ stable keys, model-step boundaries, reasoning expansion và reconciliation. Không dedupe chỉ vì hai step có cùng text.
4. **Tách API theo nhóm route.** Giữ server làm composition root; chuyển nhóm session/events, decisions, runtime info hoặc mode routes theo từng đợt. Giữ URL, payload, status code, auth/Origin checks và lifetime của runtime.
5. **Giảm runtime theo trách nhiệm.** Đọc đầy đủ caller/state ownership trước khi chọn cụm để tách. Ưu tiên bổ sung module đã có thay vì tạo runtime song song. Delegate/resume, cancellation, budgets, writer lock và durable ordering là vùng rủi ro cao, triển khai sau khi có baseline tương ứng.
6. **Đồng bộ tài liệu.** Chỉnh điểm vào/backend framework và yêu cầu runtime theo code; router khai báo Node >=24, không mặc định dùng yêu cầu Node 20+ từ README gốc cho mọi package.

Kích thước file chỉ là tín hiệu chọn nơi đọc, chưa chứng minh thiết kế sai hoặc bottleneck. Các đề xuất xóa code chết trong `review-simplify-03_10.md` phải kiểm caller lại tại HEAD hiện hành trước khi áp dụng.

## Các contract cần giữ

- Quyền, project trust, network và CUA là các tầng riêng; không bỏ guard để chữa journal hay UI.
- Giữ event seq/cursor, turn/step identity, trạng thái completion, cùng child khi resume và hành vi stale-response protection.
- Không thay cơ chế điều phối, approval, DAG hoặc long-task workflow trong một đợt tách module thuần túy.
- Không đọc `.env`/credential để đưa vào report; không khởi tạo SessionStore lên DB sống để chẩn đoán. Nếu cần DB, SQLite read-only.
- Tôn trọng giao diện/theme tại HEAD; ngôn ngữ sản phẩm theo phạm vi owner hiện hành trong HANDOFF.

## Kiểm chứng khi triển khai

- Frontend: `npm.cmd run typecheck`, `npm.cmd run lint`; Vitest cho phạm vi thay đổi. Điểm bắt đầu: pagination/continuity/journal của harnessChatStore, `harnessSessionPages`, `streamText`, `SubagentInspectorPanel.stream` và peer pipeline.
- Backend: pytest theo module thay đổi, mở rộng sang caller liên quan khi sửa API/runtime. Các nhóm hiện có gồm stream delta, child management/truncation/await_children và journal routes/tools/checkpoint.
- Router hoặc desktop chỉ chạy checks của package khi phạm vi đụng tới: router `check`/`test`; desktop `typecheck`/`test`.
- Nếu sửa reader/sub-agent: cần slow fetch, request abort, API failure, lịch sử >500 events, đổi child, completion và lượt 2/resume cùng child. Nếu khẳng định lỗi live đã hết, phải có main + fan-out thật và thông tin source/backend/profile đang chạy.
- Không cần build installer cho đợt refactor web. Không tự khởi động backend trên profile/DB đang sử dụng chỉ để tạo baseline.

## Điểm còn mở

HANDOFF ghi L04 journal/trust, L06 thiếu history và L07 sub-agent đứng chưa nghiệm thu tại checkpoint 2026-10-10. HEAD hiện mới hơn; cần kiểm diff và chạy tái lập trước khi xác nhận chúng vẫn tồn tại hoặc đã được sửa. Yêu cầu hiện tại là đọc và chuẩn bị; chưa chốt module ưu tiên triển khai hay đổi hành vi sản phẩm.
