# Bàn giao phiên cloud mới — Desktop Docker và build tái lập

> **Ưu tiên owner cập nhật 2026-10-06:** App/Desktop/native, QR và mobile tạm hoãn. Phiên cloud tiếp theo xử lý công việc harness còn dở trước, đọc `docs/plan/reform-execution/HANDOFF.md` §11–12, `enablement-log.md` phần v2 và `reform-status.md`, đối chiếu source/evidence. Nội dung Desktop dưới đây chỉ lưu để làm sau, không phải scope hiện đang được giao. Không tự mở các mục đã hoãn tài chính/kiến trúc/UI hoặc xóa legacy. Phải phân biệt lỗi tái lập cần sửa với tính năng mới cần duyệt.

**Ngày:** 2026-10-06. **Phạm vi:** chuẩn bị kế hoạch app hai mode, làm Desktop Docker D1–D4 trước rồi native M1–M7; chưa được giao code app trong lượt local này. File này là chỉ dẫn đọc, không thay roadmap hoặc bằng chứng runtime.

## 1. Đọc theo thứ tự

1. **Handoff harness hiện hành:** `docs/plan/reform-execution/HANDOFF.md`, nhất là §5–6, §6.5, §11–12. Đọc `docs/plan/reform-execution/enablement-log.md`, phần v2 và hậu kiểm, rồi `docs/plan/reform-status.md` để phân biệt code/evidence/deferred.
2. **Kế hoạch app chính:** `docs/plan/v1-machine-environments-roadmap.md`, §1, §4–9 (hai môi trường/binding/setup), §13–15, §17, §19 và **§20 mới bổ sung, nhất là §20.10**. §16/18 là giai đoạn sau; đọc sâu §1–12 trước quyết định native, không chỉ xem shell Electron.
3. **Ràng buộc tổng:** `docs/plan/BoxFox-reform-master.md`, §II.7–II.8 và backlog phù hợp. `docs/plan/Work-Graph-fix.md` là lịch sử W; không coi W cũ đang mở là lệnh mở lại toàn bộ cải tổ H.
4. **Code thật:** `scripts/start.ps1`, `scripts/run-harness.py`, `frontend/package.json` + lockfile + `vite.config.ts`, `router/package.json`, `router/src/main.mjs`, `router/src/store.mjs`, `backend/requirements.txt`, `backend/src/agentbox/api/server.py`, `backend/src/agentbox/sandbox/executor.py`, `deploy/docker/docker-compose.yml`, Dockerfile/entrypoints và callers/tests có liên quan.
5. **Archive script cloud:** `docs/h-reform-handoff-05_10/evidence/`. Có 10 driver `.py` đã copy nguyên bản; còn cloud paths/ports/connection IDs. Chúng là tài liệu phép đo H, không phải dependency app hoặc bằng chứng mọi live test đã chạy local. Raw logs/results và một số `/code/.plans/*.md` trong handoff chưa có đầy đủ trong clone; báo thiếu đúng tên nếu cần, không bịa dữ liệu.

Root `HANDOFF.md` và `CLOUD-AGENT-HANDOFF-03_10.md` là hồ sơ cũ. Đọc để hiểu lịch sử khi cần; không ưu tiên chúng hơn v2/source hiện hành.

## 2. Checkpoint Git và các cảnh báo đọc tài liệu

- Local xác nhận `main` tại `f8f33b3206fc010b1a4bdccf4b12d3a30efded6d` trước lượt sửa tài liệu này. Cloud phải fetch/xác minh HEAD mới nhất, không reset về hash này hoặc nhánh cloud cũ.
- Owner đã yêu cầu bỏ B. Chỉ dẫn “only B” trong tài liệu cũ đã lỗi thời. Agent làm trên nhánh công việc riêng từ main và không tự merge/push.
- Source harness v2 đã nằm trong main; HANDOFF còn nhắc PR #4 mở, main cũ và H10.2 hoãn ở các đoạn lịch sử. §11/source/merge state hiện hành mới là cơ sở đối chiếu.
- Có WIP người dùng ở local: `.gitignore`, `frontend/src/components/settings/HarnessFlowVisualizer.tsx`, các xóa file plan/log cũ và bundle W10 chưa track. Không stage/restore/reset những phần đó theo bàn giao này.
- Hai file của lượt tài liệu này là `docs/plan/v1-machine-environments-roadmap.md` và file handoff này. Phải có trong checkout cloud hoặc owner cung cấp nội dung; nếu chưa có trên Git, báo thiếu thay vì đọc bản cũ rồi tưởng §20 đã có.

## 3. Hiện trạng cần giữ

- Desktop còn ở tài liệu: D1–D4 chưa có implementation/evidence. Handoff H có test reported, không được đổi thành test Desktop.
- H v2 mặc định bật cả nhóm cải tổ; công tắc/legacy vẫn giữ. Bật nhóm không đồng nghĩa mọi session được pin adaptive. Giữ default/policy hiện hành khi đóng gói.
- H9/H10.1 paid calibration, legacy cleanup, Work Graph research bridge, một số UI/main budget còn mở theo §11.2. Không âm thầm làm những việc này trong Desktop scope.
- `driver_task.py` có ca v2 0/1 trong handoff. Kết quả pass ở lượt khác không đủ kết luận không có regression; báo và đối chiếu baseline nếu đụng đường này.
- Ba điểm review local từng nêu ở `usage_surface._free`, `runtime.resume_attempt` và `_guard_peer_read`: là phát hiện cần kiểm chứng/adjudicate riêng; không có patch hoặc repro mới trong lượt Desktop. Không dùng nhiệm vụ packaging để tự sửa quyền/usage/recovery.

## 4. Hướng triển khai và quyết định setup cần cụ thể hóa

Giữ thứ tự **Desktop tương tự web/vẫn Docker → native đầy đủ → Update → Android**. Giữ Electron/TypeScript, Windows x64 NSIS, React production, Node/Python bundle theo roadmap; exact patches/dependency compatibility phải khóa và kiểm tại D1.

Owner nhắc lại mục tiêu **một app có hai mode: máy user trực tiếp như IDE/agent desktop và môi trường cô lập**. D4 là milestone trung gian; chưa được gọi app hai mode hoàn tất khi native chưa qua M1–M7. Mode native cuối phải chạy không Docker; setup host và project runtimes là một phần plan, không bỏ quên.

Yêu cầu owner mới: build có thể tái lập giữa cloud/local, user máy mới dùng installer mà không cần source/Node/Python/Conda. Tách người **build** cần prerequisite được công bố với người **dùng app** dùng runtime đã bundle.

Owner nói cloud đã tự setup Docker/BoxFox được. Hãy đọc scripts/evidence để chuyển thao tác cần thiết thành workflow/script có thể tái lập trên target; phân biệt cloud Linux với user Windows. Mức installer tự cài Docker/WSL, quyền elevation/license/reboot còn cần chốt nếu thay phương án alpha cũ. Không hỏi lại hai-mode đã xác nhận, không bắt Docker làm prerequisite cho native, không tự sửa PATH/Conda/JDK toàn máy. Chỉ hỏi quyết định thực sự chưa có trong roadmap.

Giữ UI/UX sản phẩm hiện tại. First-run status/error/tray cần để app hoạt động theo roadmap; không redesign chat/panel hoặc mở native/Update/QR. Thay đổi kiến trúc/quyền/workflow phải trình riêng trước code.

## 5. Output phải có ở phiên mới

**Lượt đầu:** báo HEAD/branch/tree, trạng thái H/Desktop/native, file thiếu, quyết định setup còn cần owner, scope và danh sách file dự kiến. Đọc sâu file trước khi quyết định, không chỉ dựa bản tóm tắt này.

**Kế hoạch:** cập nhật chính roadmap §20 và bảng §19; không dựng plan cạnh tranh. Chốt what-runs-where cho hai mode, source inventory, stack/runtime locks, gateway/HTTP/WS/stream/auth, data/ownership, startup/recovery, host/project-runtime setup, Docker prerequisite, installer và reproducible build. Bám M1–M7 hiện có, không mở chương trình native khác đá roadmap.

**Bàn giao cloud/local:** một build entrypoint trong Git; same script cho Windows CI/local; lock/hash/URL/license của inputs; Docker digest/provenance; resource inventory; build/verify reports và hướng dẫn clean machine. Mọi command cloud làm phải nằm trong script/config được version control hoặc nhật ký evidence có thể chạy lại; không copy ad hoc venv/node_modules từ Linux sang Windows.

**Nghiệm thu:** theo các ca B01–U01 ở §20.7 và CUA §17.3. Windows installer/runtime evidence không được thay bằng pass Linux. CUA chỉ khi cần; live model chỉ OpenCode `opencode/space-bunny-free`, không chi tiền, không chạy benchmark dài không liên quan app.

**Tracking:** làm D1.0 → D1.1 → D1.2 → D1.3/D2 → D3 → D4 → M1–M7/native gate. Giữ trạng thái code/test/owner acceptance riêng. Ghi actual commands/results/hash/failures/blockers/next action; không tự mở goal dài, publish, push hoặc merge. Phiên mới bắt đầu bằng lập/chốt plan; thi công khi owner giao nhiệm vụ triển khai.

## 6. Tình trạng của chính bàn giao này

- [x] Đọc roadmap, handoff H v2 và các source đóng gói chính; xác nhận nhánh/main và WIP.
- [x] Bổ sung plan tái lập cloud/local vào §20, điều chỉnh chỉ dẫn nhánh tiếp tục và bỏ nhãn builder version cũ khỏi lựa chọn bắt buộc.
- [x] Tạo handoff điều hướng này.
- [x] Owner xác nhận lại mục tiêu hai mode; đã thêm §20.10 và giới hạn D4 là mốc trung gian.
- [ ] Cụ thể hóa quyền và workflow setup Docker/host trong bộ cài; chỉ hỏi owner phần chưa được roadmap chốt.
- [ ] Chốt inventory/version/contract với source tại HEAD cloud thực dùng.
- [ ] Implement/build/test/CUA Desktop — chưa làm.
- [ ] Commit/push tài liệu lượt này — chưa làm; cloud không tự coi tài liệu đã có trên remote.
