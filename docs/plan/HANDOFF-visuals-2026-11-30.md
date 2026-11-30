# Handoff: Visual trong chat (2026-11-30)

Tài liệu bàn giao cho phiên Claude tiếp theo. Gồm hai phần: những gì đã làm, và những gì đang làm hoặc còn chờ.

## Bối cảnh
BoxFox cho phép agent CLI (Claude Code, Codex, Antigravity) vẽ hình tương tác ngay trong chat.
- **Backend:** `D:\create\BoxFox-Agent-Box`, nhánh `design/ui`.
  - Tool MCP `show_visual` và `visual_guide`.
  - Code nằm ở `backend/src/agentbox/visuals/`:
    - `tools.py`: gợi ý `PROMPT_HINT` (≤ 450 ký tự) và mô tả tool (≤ 900 ký tự);
    - `guide.py`: guide theo topic;
    - `lint.py`.
- **App Electron:** `D:\create\BoxFox-App-canvas`, nhánh `feat/design-canvas`.
  - Hình chạy trong iframe sandbox `bf-frame://`.
  - Code ở `packages/ui/src/lib/visual/`:
    - `bridge.ts`, `doc.ts`, `chartDefaults.ts`;
    - kit runtime `kit/*`, build ra `visualKit.generated.ts`.
  - Component hiển thị: `components/**/VisualBlock.tsx`.

**Tài liệu chính** (trong `docs/plan/`):
- `PLAN-visuals-motion-quality-2026-11-29.md`: plan tổng, các pha P0–P8.
- `visual-baseline-2026-11-29.md`: số liệu test mọi vòng, kể cả vị trí hình và kết quả sau P5.
- Các brief `BRIEF-NEON-visuals-*.md`: P1, P2, P4, P5, P8a và round4.
- Hai trang prototype: `visual-motion-reference.html` và `visual-kit-prototype.html`.

## Quy tắc làm việc (owner đặt)
- **Code chỉ giao agy Gemini 4 Neon high** (lên xhigh nếu high thất bại). Không dùng Codex để code. Claude viết brief, soát
  diff, chạy test, test live trên app, rồi commit mốc.
- **Commit:** chỉ commit khi owner cho phép. Owner cho commit mốc sau mỗi pha xong. Không push.
- **Không động vào:**
  - `backend/src/agentbox/agent_core/**`, `frontend/**`, `backend/requirements*.txt`, và việc xoá `start.bat` (đây là
    thay đổi riêng của owner, đang để uncommitted);
  - `research_code/`, `.env`, các file credential (không đọc).
- **Không dùng** port 3100–3102, 5180, 5193, 9339 và profile `%LOCALAPPDATA%/BoxFox/harness`.
- **pytest:** luôn kèm `--basetemp D:/boxfox-pytest-tmp/<tên>`.
- **agy:**
  - không bật BypassSandbox;
  - không dùng `--dangerously-skip-permissions`;
  - không chạy `agy mcp list`.
- **Test Claude thật:** qua Claude Code CLI và chỉ dùng Haiku.
- **Gemini:** không nhận enum số nguyên; chỉ dùng enum chuỗi.
- **Chụp màn hình rig:** chỉ chụp một lần tại một thời điểm. Chụp chồng nhau qua CDP từng gây lỗi cửa sổ 722 px.

## Cách chạy Neon (lưu ý mới)
- **Tài khoản không còn `--mode auto`.** Dùng `--mode accept-edits`.
- **Chạy từ `D:\boxfox-bench`, không chạy từ repo backend.** Repo có các thư mục `.tmp-pytest*` lỗi làm agy thoát sau
  khoảng 2 giây.
- **Chế độ headless tự từ chối mọi lệnh shell chưa được allow.** Gặp lệnh bị từ chối, agy dừng luôn mà không báo gì.
  Vì vậy:
  - cấp sẵn quyền: `command(node)`, `command(python)`, `command(git diff)`, `command(git status)`,
    `command(Select-String)`, `command(Get-Content)`, `command(Get-ChildItem)`;
  - trong prompt dặn Neon dùng tool `view_file` / `grep_search` để đọc file, và không chạy pytest.
- **Python bị chặn trong sandbox.** Claude tự chạy pytest bên ngoài.
- **Sandbox không ghi được `visualKit.generated.ts`.** Claude tự sinh lại bằng
  `node apps/desktop/scripts/build-visual-kit.mjs`.
- **agy tách tiến trình**, nên thông báo "xong" của lệnh nền có thể đến sớm. Hãy chờ đến khi không còn tiến trình `agy`
  nào: chạy vòng lặp PowerShell gọi `Get-Process agy` ở foreground, có timeout.

Mẫu lệnh (chạy trong bash):
```
cd /d/boxfox-bench && agy -p "Read and carry out the brief at D:\\create\\BoxFox-Agent-Box\\docs\\plan\\<BRIEF>.md exactly. Follow its hard rules. Do not commit. Use view_file/grep_search for reading. Do not run shell commands except node." --model gemini-4-neon-high --mode accept-edits --add-dir D:/create/BoxFox-Agent-Box/backend --add-dir D:/create/BoxFox-Agent-Box/docs/plan --add-dir D:/create/BoxFox-App-canvas/packages/ui --settings '{"permissions":{"allow":["command(node)","command(python)","command(git diff)","command(git status)","command(Select-String)","command(Get-Content)","command(Get-ChildItem)"]}}' --output-format stream-json < /dev/null > D:/boxfox-bench/agy-x.jsonl 2>&1
```

## Lệnh test và build
- **Backend:**
  `cd backend && python -m pytest tests/unit/test_visuals.py --basetemp D:/boxfox-pytest-tmp/x -p no:cacheprovider -q`
- **App** (chạy từ `D:\create\BoxFox-App-canvas`):
  - test: `node ./node_modules/vitest/vitest.mjs run --configLoader native packages/ui/src/lib/visual`
  - typecheck: `node ./node_modules/typescript/bin/tsc --noEmit -p packages/ui/tsconfig.json`
  - build: `pnpm.cmd --filter @boxfox/desktop build`
- **Rig c6** (`D:\boxfox-bench\c6`, CDP 9451):
  - `bash restart.sh`: khởi động lại app và backend, có nạp code backend mới;
  - `node winprobe.mjs`: kiểm tra kích thước cửa sổ.
- **Bộ test visual:** `D:\boxfox-bench\c6\vsuite`.
  - Lệnh: `node suite.mjs <haiku|codex|agy|agyh> [id,id,…]`.
  - `prompts.json` có 16 câu: `transformer`, `transformer-layer`, `transformer-mha`, `transformer-simple`, `kvcache`,
    `causalmask`, `chatsys`, `chatsys-followup`, `faq-rag`, `oauth`, `api-styles`, `gpu-cost`, `py-sort`, `parts-llm`,
    `parts-handshake`, `parts-rag`.
  - Kết quả và ảnh nằm ở `out/<cli>/`. Chuỗi `placement` ghi thứ tự chữ và hình, ví dụ `T347 V T2206`.

## Đã làm (đã commit)
**Backend** (`design/ui`):

| Commit | Nội dung |
|---|---|
| `6396195c` | Round 4: thứ tự vẽ của recipe, padding mép chart |
| `173b3d73` | Plan, số liệu nền 12 câu × 4 CLI, prototype motion và kit |
| `ade1fce0`, `679ab636` | Brief P1, P4, P2 |
| `e0c08a9e` | **P8-a:** bỏ quy tắc "một hình" và "2–4 câu"; hình đặt ngay sau đoạn nó giải thích, không mở đầu bằng hình |
| `71145298` | **P5:** bỏ hẳn khuôn viên thuốc, trần 7 khối, khung 720 và ví dụ MCP 9 KB (chi tiết bên dưới) |

Chi tiết `71145298` (P5):
- Guide dạy chọn bố cục theo nội dung: chồng tầng, sequence, ma trận, flow, topology, so sánh cột, timeline.
- Mức chi tiết theo câu hỏi.
- Ba ví dụ ngắn khác kiểu nhau: stack, sequence, matrix. Topic `diagram` giảm từ khoảng 13,9 KB xuống dưới 7 KB.
- Sửa lỗi tụt mà P8-a gây ra: gợi ý quay lại dạng kích hoạt ("Explaining a flow…? Draw it with show_visual") và cấm sơ
  đồ ASCII / mermaid trong chat.

**App** (`feat/design-canvas`):

| Commit | Nội dung |
|---|---|
| `f60e3dc` | Chip "Wider than the chat · Expand" khi hình rộng hơn cột chat |
| `558c0ad` | **P1** (xem chi tiết bên dưới) và **P4** (chart mặc định đẹp: `chartDefaults.ts`) |
| `e97957a` | **P2:** kit runtime trong frame (xem chi tiết bên dưới); sửa MessageList tự cuộn |
| `210e756` | Count-up giữ cách viết số của agent (`2.191`, `120,8`); lấy locale từ `data-bf-locale`, nếu không có thì đoán từ chữ gốc, mặc định `vi-VN` |

Chi tiết `558c0ad` (P1):
- Chiều cao frame chuyển mượt và hiện dần khi sẵn sàng.
- Tạm dừng animation khi hình ra khỏi màn hình.
- Chuyển tùy chọn Reduce motion vào trong frame.

Chi tiết `e97957a` (P2):
- Tab khai báo bằng `data-bf-tabs`, `data-bf-views`, `data-bf-view`.
- `data-bf-count`, `data-status`, `.bf-tile`, `.bf-kpis`, `.bf-badge`.
- Hiệu ứng xuất hiện; token màu theo loại `--bf-k-*`; token chuyển động `--bf-dur*`, `--bf-ease*`.

**Kết quả test mới nhất** (chi tiết trong `visual-baseline-2026-11-29.md`):
- Cả 3 CLI không còn hình viên thuốc và không còn ASCII.
- Bố cục đổi theo chủ đề:
  - Transformer đầy đủ: hai cột encoder và decoder xếp dọc như bài báo, có shape tensor;
  - OAuth: sequence;
  - KV cache: hai pha prefill và decode.
- Vị trí hình:
  - lượt test vị trí (3 câu nhiều phần): 0/9 câu mở đầu bằng hình;
  - lượt sau P5 (5 câu kiến trúc): Haiku và Hydrogen mỗi bên 3/5 câu có nhiều hình xen giữa đoạn; Haiku vẫn mở đầu
    bằng hình ở 3/5 câu.

## Đang làm và còn chờ
1. **Bản sửa lỗi cửa sổ 722 px (chưa commit, chờ owner gật).**
   - Nằm trong `apps/desktop` của app, do phiên điều tra riêng làm.
   - Gồm:
     - `browser/electronCdp.ts`: xếp hàng các lần `Page.captureScreenshot`;
     - file mới `viewportGuard.ts`: tự chỉnh lại khung sau 3 giây nếu trang nhỏ hơn cửa sổ;
     - IPC `boxfox:viewport` trong `main.ts`, `preload.ts`, `ipcChannels.ts`;
     - hai file test.
   - Test đạt 10/10. Rig c6 đang chạy bản này.
   - **Không commit** `apps/desktop/debug.log` và `apps/web/dist-remote/`.
2. **Theo dõi khuôn mới:** khối có **viền trái màu** (giống ví dụ stack) xuất hiện ở cả 3 CLI. Nếu lặp lại nhiều, đổi ví dụ
   `EXAMPLE_STACK` trong `guide.py` sang kiểu khác.
3. **Haiku còn mở đầu bằng hình** ở một số câu. Có thể cần P8-b: marker `[[visual:vis-N]]` để đặt hình đúng chỗ trong chữ
   (ghi trong plan, mục P8).
4. **Các pha chưa làm trong plan:**
   - **P3:** kit vẽ sơ đồ: component, đường nối `smartRoute`, `bf-seq`, `bf-matrix`, `bf-tensor`. Lưu ý mới: kit chỉ là
     công cụ tùy chọn, **không được ép style**; owner muốn BoxFox chỉ lo khung, còn hình do agent tự quyết.
   - **P5 phần còn lại:** guide chia lớp, "đọc guide một lần mỗi task", lint gợi ý (P5-c).
   - **P6:** đánh giá lại toàn bộ 16 câu × 3–4 CLI theo rubric trong plan, mục 6.
5. **Chưa commit (cố ý):** `.claude/launch.json` của backend (config `plan-static`, cổng 8765). Không commit file này.

## Cập nhật 2026-12-01 (phiên sau)
Xem `visual-e2e-2026-12-01.md`. Tóm tắt:
- Hint đổi sang **tối giản** (255 ký tự, owner chọn): chỉ báo có tool, dùng khi khó theo dõi bằng lời, user vướng hoặc
  yêu cầu; bảng/list để markdown. Luật vị trí chuyển sang mô tả tool. Token vào −75%, thời gian −35% trên 10 câu gốc.
- **P8-b xong** (Neon high, chưa commit): marker `[[visual:vis-N]]`; 6/6 câu mở đầu bằng chữ, 9/9 hình đúng chỗ.
- Lỗi 722 px tái hiện được: thu nhỏ cửa sổ rồi mở lại; `viewportGuard` tự chỉnh. Bản sửa 722 vẫn chưa commit.
- agy headless: phải `--add-dir` mọi thư mục Neon cần đọc (kể cả `packages/client`, `packages/protocol`); lệnh
  `node -e …` bị từ chối dù allow `command(node)`, nên dặn Neon không chạy shell và ghi sẵn kiểu xuống dòng vào prompt.

## Các ý owner đã chốt (giữ nguyên)
- **Chỉ vẽ khi cần:** khi lời khó theo dõi hoặc khi user yêu cầu. Câu ngắn, định nghĩa, code không cần hình.
- **Vị trí và độ dài:**
  - hình đặt ngay sau đoạn nó minh hoạ; câu nhiều phần có thể có nhiều hình nhỏ;
  - câu trả lời dễ hiểu, đầy đủ, không quá dài; không cố định số câu.
- **Style:**
  - không theo một khuôn; viên thuốc đã bị loại hoàn toàn;
  - agent tự chọn hình, ngang hay dọc, mức chi tiết;
  - BoxFox chỉ cung cấp khung, token và helper tùy chọn.
- **Chi phí:** tối ưu thời gian và token khi vẽ. Antigravity đắt nhất vì tự viết nhiều code cho mỗi hình.
- **Câu dẫn tiến trình** ("để mình vẽ…"): do CLI quyết định, BoxFox không can thiệp.
