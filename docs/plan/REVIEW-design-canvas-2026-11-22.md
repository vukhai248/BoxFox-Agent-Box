# Đánh giá toàn diện Design Canvas (2026-11-22)

Claude viết ngày 2026-11-22 cho owner. Phần animation được giữ làm mốc (baseline); bản này chấm điểm
từng phần và nêu cách cải thiện. Chưa sửa code nào.

## 1. Kết luận ngắn

Phần dễ thấy nhất là animation, và đây cũng là phần làm tốt nhất. Phần "bộ não" còn yếu:

- agent không biết **khi nào** nên dùng canvas;
- agent không biết **dùng bản thiết kế theo cách nào** (bê nguyên, chỉ lấy bố cục, hay theo hệ thống sẵn có);
- **chưa có hướng dẫn thiết kế** nào cho agent;
- **tốn token** ở những chỗ không cần.

Người dùng mới xem và ra lệnh được, chưa tự sửa được gì trên canvas.

| # | Tiêu chí | Điểm (1–5) | Một dòng |
|---|---|---|---|
| A | Animation con trỏ (baseline) | **4** | Trung thực, dựng từng phần, nhiều con trỏ. Nhưng 70–80% thời gian chỉ "đang nghĩ"; kéo thả và gõ chữ chưa từng xuất hiện ở lần chạy thật. |
| B | Người ↔ canvas | **2.5** | Xem, pan/zoom, chọn phần tử, xuất file được. Không sửa trực tiếp được, không có lịch sử, không ghim ghi chú. |
| C | Canvas ↔ agent (hiểu ý định) | **2.5** | Có id frame/node, hai chế độ build (guide/exact), có cập nhật sau khi sửa. Thiếu "chỉ lấy bố cục", "chỉ lấy style", "tách component"; mock không dựa trên hệ thống thiết kế của dự án. |
| D | Quota và token | **2** | 39 công cụ (~4.9k token) gửi ở mọi lượt chat. Sửa 2 thuộc tính tốn 64k token đầu vào. Chạy song song tốn gấp 1.8–2.2 lần mà không nhanh hơn. |
| E | Hiệu năng hệ thống | **3.5** | Mỗi frame cách ly trong tiến trình riêng, frame ngoài màn hình không mount. Chưa đo với nhiều frame. Mỗi lô ghi lại nguyên một bản HTML. |
| F | Skill thiết kế cho agent | **1.5** | Chỉ có hướng dẫn dùng công cụ (~270 token). Không có hướng dẫn về chất lượng, tương phản, trạng thái, khoảng cách hay hệ token. |
| G | Khi nào nên dùng canvas | **1.5** | Quyết định bằng regex. Thử 9 câu: 5/6 câu không phải UI bị bắt nhầm, 3/3 câu UI thật bị bỏ sót. Task đã có frame thì mọi lượt sau đều nhận hint. |
| H | Độ tin cậy nhiều agent | **2.5** | Đã có khóa frame, readiness check, trạng thái blocked. Nguyên nhân mất MCP ở helper thứ ba vẫn chưa tìm ra. |
| I | Phiên bản, hoàn tác, biến thể | **1.5** | Phiên bản đã lưu trên đĩa nhưng không có giao diện xem lại hay khôi phục. Chưa có biến thể. |
| J | Bảo mật mock | **4** | Sandbox, CSP chặn mạng, bỏ script ngoài, chặn điều hướng (đã kiểm ở C0). |
| K | Quan sát và kiểm thử | **2.5** | Test đơn vị nhiều. Chưa có đồng hồ token theo task; `c4-accept` thiếu ca dựng từng phần và ca handoff; chỉ agy được chạy thật. |

Điểm trung bình khoảng **2.6/5**. Làm theo P0 ở mục 5 có thể đưa C, D và G lên 3.5–4 mà không đụng đến animation.

## Theo dõi tiến độ

Cập nhật mỗi khi một việc xong và đã kiểm. "Kiểm" ghi cách kiểm: test, chạy thật trên app (CDP chuột thật; computer
use bị từ chối cho Electron), hay video. Người làm: sub-agent Sonnet/Opus 5.5 medium (agy đang nghỉ), Claude review.

| # | Việc | Trạng thái | Kiểm |
|---|---|---|---|
| P0-1 | Cổng canvas 3 mức, công cụ canvas theo cờ, công tắc Agent canvas | Xong 2026-11-22 | 44/44 + holdout 30/30; lượt không phải UI chạy thật không có canvas |
| P0-2 | Owner tự sửa: chữ, style, lên/xuống/xóa, chọn phần tử cha | Xong 2026-11-22 | Chạy thật: node.text / node.attrs / node.move / node.remove bởi owner |
| P0-3 | Ý định build: phạm vi × độ trung thành, menu Build | Xong 2026-11-22 | Chạy thật: "Use as layout only" → approved, scope layout |
| P0-4 | Style chung `style.set`, lô 1.5–3 KB | Xong 2026-11-22 | Chạy thật 4 màn hình: input −77%, cache −79% (video `canvas-p0-design-run-2026-11-22.mp4`) |
| P0-5 | Ủy quyền chỉ khi ≥ 5 màn hình | Xong 2026-11-22 | Chạy thật 4 màn hình: 1 agent |
| P0-y | `lxml` thiếu trong `requirements.runtime.txt` (bản desktop đóng gói sẽ hỏng canvas) | Xong 2026-11-22 (Claude) | Thêm vào runtime + dev requirements; chưa build lại bộ runtime |
| P0-x | Sửa shim ACP đòi `mock_edit` khi canvas tắt (lỗi chặn mọi lượt agy) | Xong 2026-11-22 | Test + lượt agy thật |
| B-1 | Canvas không mở lại khi đổi task; tab mở vào "Agent sketches" lỗi | Xong 2026-11-22 (Sonnet) | 7 test mới; chạy thật: đổi task → canvas tự mở lại, task không có frame thì ẩn, không còn lỗi "Could not load" |
| P1-6 | `design_context` → `DESIGN.md`, frame lấy token dự án | Xong 2026-11-23 (Opus) | Chạy thật trên dự án React mẫu: agent gọi mock_guide → mock_context, style chung dùng đúng `--color-*` và font của `theme.css` |
| P1-7 | Skill `mock_guide` + `mock_lint` | Xong 2026-11-23 (Opus + Neon) | `PROMPT_HINT` 1,005 → 571 ký tự; guide 1,783 ký tự chỉ nạp khi gọi; lint tĩnh ~9 ms/lượt; danh sách công cụ khi bật canvas +1,190 ký tự |
| P1-8 | Dòng thời gian phiên bản, khôi phục, biến thể | Xong 2026-11-23 (Opus ×2) | Chạy thật: History liệt kê v1–v4, xem trước, "Restored version 2 as version 5"; Duplicate tạo "… · B" | |
| P1-9 | Ghi chú ghim vào node | Xong 2026-11-23 (Opus ×2 + Neon) | Chạy thật: ghim 1 ghi chú → gửi agent → agent sửa n21 tại chỗ (1 node.attrs) và tự đánh dấu c1 done; lượt đó vẫn tốn 85k input | |
| P1-10 | Lấp thời gian "đang nghĩ": nhãn bước, khung xương, nhịp thích ứng | Xong (Opus); khung xương bỏ | 8 test mới, test animation cũ giữ nguyên; nhãn bước chưa quan sát riêng trong video |
| P2-11 | So ảnh trang đã build với mock | Xong 2026-11-23 (Neon xhigh + Claude sửa lần mở trang đầu) | Chạy thật trên dự án React (vite 5300): overall 95, structure 86, order 100, text 100. Lần đầu trả "failed" vì lần tải đầu khi tab Browser vừa tạo bị hủy: thêm thử lại 1 lần + thông báo rõ; test mới |
| P2-12 | Bộ nhớ ánh xạ component | Xong 2026-11-23 (Neon xhigh) | Chạy thật: build "Danh sách đơn hàng" → 6 mục (vd `nav\|tab-bar` → `src/components/TabBar.jsx`). Cần chỉnh: bỏ chữ ký không có class (`div\|\|grid`) |
| F-1 | Canvas phóng to che ô chat khi Ask agent / Build / gửi ghi chú | Xong 2026-11-23 (Neon high) | Chạy thật: phóng to → Ask agent → pane thu về, ô chat hiện, có focus và câu lệnh |
| F-2 | Lint: font dự phòng hiển thị dấu tiếng Việt kém (Fraunces → Georgia) | Xong 2026-11-23 (Neon high) | Lint trên frame thật: `font-fallback: 1` |
| F-3 | Agent đọc 12 file dự án sau `mock_context` | Xong 2026-11-23 (Neon high): guide nói đọc tối đa 2 file | Guide 1,951 ký tự; chưa đo lại bằng lượt thật |
| P2-13 | Giới hạn frame chạy thật, PNG khi zoom nhỏ, lưu thay đổi | Xong 2026-11-23 (Neon) | Chạy thật: zoom 26% → 1 frame sống + 2 ảnh tĩnh; 100% → 3 sống. Lỗi CRLF đọc bản gzip trên Windows: Claude sửa | |
| P2-14 | Đồng hồ token theo task; ca `c4-accept`; chạy thật Claude Haiku và Codex | Xong trừ Codex | Đồng hồ chạy thật ("100k tok · ≈ 50k/screen"). Claude Haiku chạy thật: mock_guide → mock_context → 2 mock_edit → mock_lint, 82 s (video `canvas-haiku-run-2026-11-23.mp4`). Codex: hết quota đến 24/11 09:41; BoxFox chỉ báo "CLI exited with code 1" (chưa nói rõ là hết quota). `c4-accept` thay bằng script kiểm thật `c6/p0check.mjs`, `c6/w2check.mjs` |
| P2-15 | Mở rộng khổ: rộng 320–2560, artboard có chiều cao cố định, preset (web 1440, email, social, banner, A4, slide), xem responsive | Xong 2026-11-23 (Neon xhigh + Neon high sửa bản xem; Claude sửa 1 lỗi typecheck) | Chạy thật: "landing page web + ảnh Instagram" → màn 1440 (Desktop) + artboard 1080×1080, agent đọc 3 file (trước 12); Responsive: bản xem 390/768 nằm dưới trang gốc, cao theo nội dung, trang xếp 1 cột ở 390. Video `canvas-web-and-social-run-2026-11-23.mp4`. Còn: nhãn bản xem chạm nhau ở zoom 5% |
| P3-1 | Slide: tab Slides riêng, deck/thứ tự/ghi chú, trình chiếu + màn người nói, xuất PDF/PPTX/HTML, hướng dẫn agent, gate nhận "slide/thuyết trình" | Xong 2026-11-23 (Neon high backend + Neon xhigh app; Claude sửa: gate nhầm "script xuất pptx", PDF 66 MB → JPEG 1,5 MB, quyền fullscreen Electron, tải lại frame khi backend chưa sẵn sàng lúc mở app) | Chạy thật (Argon Low): "bài thuyết trình 6 slide cho nhà đầu tư, có ghi chú" → 6 slide 1280×720 + ghi chú, tab Slides tự mở; trình chiếu fullscreen, ←/→, nhảy số, P = màn người nói; Alt+↓ đổi thứ tự và ghi chú owner lưu qua reload; PDF 1,5 MB, PPTX 1,9 MB, HTML 53 KB. Video `canvas-slides-run-2026-11-23.mp4`. Còn: PPTX là ảnh (chữ chưa sửa được); thumbnail lặp số ("1 01.") khi agent đặt số trong tiêu đề |
| P3-2 | Chỉnh slide trong tab Slides như canvas: View/Edit (phím E), chọn phần tử, sửa chữ tại chỗ, Style, Move, Delete, Comment; chọn cụm (Shift+click) gửi cho agent, cả trên canvas; "Ask agent" cho cả slide, "Add slide after" | Xong 2026-11-23 (Neon xhigh, 2 lần đứt mạng, nối lại bằng --conversation; tách bộ chỉnh sửa dùng chung `canvas/ownerEdit/`, CanvasWorkspace 2.145 → 1.661 dòng; Claude dời số thứ tự lên trên viền chọn) | Chạy thật: sửa tiêu đề slide tại chỗ → lưu; chọn 2 phần tử → Ask agent điền "deck boxfox-pitch slide 2/6, frame f3" + n29/n30 → agent (Argon Low) đổi đúng 2 phần tử sang #c2410c; canvas: chọn 1 phần tử có Style, Shift+click 3 phần tử → "3 selected". Test: app 974/975 (1 Chromium test qua khi chạy riêng). Còn: thanh công cụ có thể che số 1–2 khi phần tử sát nhau |
| P3-3 | Ghi chú theo phần tử + trích chat, gửi một lô: Add to chat chỉ thêm thẻ phần tử; Quote → ô ghi chú (Enter = vào hàng chờ + ghim, Ctrl+Enter = gửi tất cả, Esc); chọn nhiều bằng kéo khung / Ctrl+click; bôi đen chữ trong phần tử chữ; trích đoạn trong câu trả lời chat (markdown/LaTeX) | Xong 2026-11-24 (Neon xhigh; Claude sửa: Ctrl+click đầu tiên sau kéo khung bị nuốt — runtime giữ thao tác cũ) + sửa nhãn số slide lặp, toolbar che số, zoom Ctrl+lăn lệch, nhãn responsive ở 5% | Chạy thật: ghi chú $45B (thẻ + ghim, ô chat trống), kéo khung → 4 phần tử, Ctrl+click bỏ/thêm, ghi chú cụm; đổi slide và reload vẫn còn thẻ/ghim, rail có số; trích chat → thẻ Quote + tô sáng; Ctrl+Enter gửi 4 mục trong 1 tin → agent (Argon Low) trả lời câu hỏi, $45B to + xanh, 2 thẻ nền trắng; hàng chờ/ghim xoá sau gửi. Zoom Ctrl+lăn lệch < 0,1%. Test app 990 (1 test Chromium qua khi chạy riêng) |
| P3-4 | Lượt sửa canvas nhanh (phiên CLI mới, ngữ cảnh ngắn, tóm tắt chuyển về phiên chính), báo hết quota rõ ràng, bỏ chữ ký component không class, PPTX chữ sửa được, số thứ tự không chồng nhau | Xong 2026-11-24 (Neon xhigh ×2; Claude sửa: ký tự không ASCII trong phần đầu prompt, lệch 1 ký tự khi cắt tóm tắt, thứ tự lề pptxgenjs, PowerPoint lặp chữ khi thiếu font web → chọn font Office có trong danh sách font, dòng đơn không xuống dòng). Mục runtime `lxml` đóng: app dùng Python của máy, `lxml` 5.3 đã có | Đo thật (agy Argon Low, cùng loại ghi chú "in nghiêng"): lượt thường 88k vào + 241k cache, 44 s; lượt nhanh 35k vào + 56k cache, 32 s (tổng −72%); cả hai sửa đúng; lượt thường sau đó biết lượt nhanh đã đổi n6/n7. PPTX: 12–15 ô chữ thật/slide trên nền đã ẩn chữ, PowerPoint kết xuất đúng. Codex bỏ qua (hết quota). Test: backend 405 passed; app 1006, các test chập chờn qua khi chạy riêng |
| P3-5 | Đo bám task vs token cho lượt ghi chú (owner lo lượt nhanh mất ý chủ task) | Xong 2026-11-24 (Claude). Quick edits mặc định chuyển **Off**; lượt nhanh có thêm "bản ghi nhớ" = nguyên văn tin nhắn trước của chủ task + luật "ghi chú mâu thuẫn thì giữ quy định" | Kịch bản: 3 slide + 4 quy định (2 màu, không in hoa, giữ nguyên câu, tiêu đề ≤5 từ) + lượt dặn giá "45.000đ"/không emoji, rồi 3 ghi chú gài bẫy. Lượt 3 (agy Argon Low): A phiên chính 11k vào + 176k cache, đạt 4/4; C phiên chính (env tự nén 40K, chưa tới ngưỡng) 9,7k + 129k, 4/4; D lượt nhanh + bản ghi nhớ 39k + 65k, 4/4; B lượt nhanh không bản ghi nhớ 73k + 72k, **phá 2 quy định** (viết lại câu cấm sửa, giá "45 nghìn"). Task dài cũ: lượt thường khi cache nguội 88k + 241k; khi cache nóng 3k + 81k; sau `/compact` 42k + 98k. Kết luận: phiên chính vừa bám task vừa rẻ khi cache nóng; chi phí lớn đến từ cache nguội + lịch sử dài → hướng đúng là phiên chính tự nén |
| B-2 | Slide của task mới hiện ảnh nhỏ của task cũ ("giật" về đúng khi bấm) | Xong 2026-11-24 (Claude) | Gốc: bộ nhớ ảnh slide và ảnh tĩnh canvas dùng chung mọi task, khóa chỉ `id@version:kích thước`; task nào cũng bắt đầu `f1@v1` → trùng. Sửa: khóa có mã băm nội dung (tính 1 lần/frame), tab Slides và Canvas dựng lại theo task (`key={taskKey}`) để chọn/nháp ghi chú/follow không mang sang task khác. Kiểm thật: chuyển pitch ↔ Mộc, ảnh nhỏ đúng ngay từ lúc mở. Thêm: luật `font-fallback` giờ bắt cả font Georgia đứng đầu (dấu "ố" bị tách trên slide thật). Test: UI 679 + client, backend 151 |
| C-1 | Bảng Context cho mọi CLI + nén ngay trong phiên chính (nút Compact session, Auto-compact theo task) | Xong 2026-11-24 (Neon xhigh ×2; Claude sửa 6 lỗi khi kiểm thật: phần nền đo sai trên phiên đã có lịch sử; agy báo kích thước cũ trong lượt nén → ước tính nền + tóm tắt, hoặc "cập nhật ở lượt sau"; chặn nén lặp trên số cũ; app bỏ cuộc sau 30 s khi nén; bộ chặn "0 token" của `/context` Claude đọc nhầm tổng chi phí cả phiên; ngưỡng tối thiểu 20% → 5%) | Chạy thật: agy task mới nền 26k, sau tin lớn hội thoại 18k, nén 44k → 27k, lượt sau hội thoại 3k, vẫn nhớ yêu cầu đầu. Claude Haiku: bảng giống Claude Code (System prompt 3,6k, System tools 17k, MCP, Skills 9k, Messages 16k, Autocompact buffer 33k), nén tay 70k → 47k, tự nén 5% chạy trước lượt 57k → 45k "auto", vẫn nhớ. Test: backend 382 + context 18; app 902 (các test chập chờn qua khi chạy riêng). Còn: thanh trạng thái có thể lệch vài k so với bảng (số của lượt trước vs số `/context` mới); OpenCode chưa kiểm thật |
| R0 | Remote mode: cổng remote + đường Wi-Fi thử (plan `PLAN-remote-mode-phone-2026-11-24.md`) | Code xong 2026-11-25 (Neon xhigh; Claude thêm chặn `allow_always` từ điện thoại, thay bộ tạo QR tự viết bằng thư viện `qrcode`) | Kiểm thật qua `192.168.51.103:3150`: không token 401, có token đọc được task, đổi chế độ quyền 403, trang web tải được. Test: gateway 18, web remote 32, app 1.052. Còn: tunnel Cloudflare chờ tài khoản; test backoff của connector phụ thuộc thời gian |
| M0 | App điện thoại native (Expo) — plan bản 3, owner chốt 2026-11-26 vì sẽ tích hợp nhiều thứ; Android trước | Code xong 2026-11-26 (Neon xhigh; Claude cài gói ngoài sandbox, sửa phiên bản react/expo-constants theo `expo install --check`, hai bản `@types/react` → một, sửa 7 lỗi kiểu mà Neon không thấy vì kiểm bằng kiểu giả offline). **Tạm dừng theo owner** | Expo SDK 58, RN 0.88.1. Typecheck sạch; test mobile + remote 53 qua; `expo export` Android đóng gói được (3,5 MB). Chưa chạy trên máy thật (Expo Go) và chưa chạy test trực tiếp với gateway |
| T-1 | Bảng trong chat: cột không bị ép, nút ⤢ mở bảng to, sắp xếp, sao chép cho Excel/Markdown (plan `PLAN-interactive-visuals-and-tables-2026-11-26.md` phần B) | Xong 2026-11-26 (Neon high; Claude sửa: cột ngắn như mã, số đơn, tỉ lệ không xuống dòng trong hộp thoại; hộp thoại cao theo nội dung, tối đa 90% màn hình) | Kiểm thật với bảng 6 cột Haiku trả: bảng 3 cột không có nút cố định, bảng 6 cột có ⤢; khung chat hẹp cột rộng ≥ 124 px, có bóng mép; tiêu đề hộp thoại lấy đúng heading; sắp xếp "Số đơn" giảm dần 3.407 → 1.052, `aria-sort` đúng; sao chép TSV đúng; Esc đóng, focus trở lại nút; bảng gốc không đổi thứ tự. Test 16 mới + markdown/conversation 40 qua. Nút ⤢ đè lên góc ô tiêu đề cuối khi bảng cuộn ngang (giống Claude desktop) |
| V-1 | Hình tương tác do agent tạo trong chat (phần A, V0–V1) | Đang làm 2026-11-26 (Neon xhigh, brief `BRIEF-NEON-visuals-V0-V1-2026-11-26.md`; Claude cài sẵn chart.js 4.6.1, d3 7.9.2) | — |

## 2. Đánh giá dựa trên gì

- **Code hiện tại.** Backend `design_mock/` (`tools.py`, `store.py`, `ops.py`, `handoff.py`, `fidelity.py`),
  `cli_agents/runner.py`, `delegation/mcp_server.py`. App `CanvasWorkspace.tsx`, `FrameNode.tsx`,
  `lib/canvas/player.ts`, `frames.ts`.
- **10 lần chạy thật** trong `D:\boxfox-bench\c6\agent-data`: `design/*/ops.jsonl` và bảng `events` của
  `sessions.sqlite`. Chủ yếu là đề "app cà phê 4 màn hình", chạy bằng Gemini 3.8 Flash, Gemini 4 Argon Low và
  OpenCode deepseek.
- **Đo trực tiếp.** Kích thước schema công cụ, độ dài hint, và bộ kích hoạt `wants_design_hint` trên 9 câu mẫu.
- **So sánh** với Google Stitch, Figma MCP và Onlook (nguồn ở mục 7).

Chưa làm: chưa mở app để bấm thử lại toàn bộ, chưa đo CPU hay RAM khi chạy animation. Các điểm về giao diện
dựa trên code và các video đã quay.

## 3. Đánh giá theo từng tiêu chí

### A. Animation con trỏ (baseline): 4/5

**Đang tốt**
- Chỉ diễn những thao tác đã thật sự áp dụng. Sau khi diễn, DOM cuối giống hệt bản lưu (có test parity).
- Khối lớn được dựng lần lượt từng con: `planInsertSteps` tối đa 12 bước, mỗi khối 0.9–6 s. Con trỏ đi theo
  từng phần tử con.
- Nhiều con trỏ, mỗi agent một màu. Có trạng thái "đang nghĩ" trung thực, chip "Done", nút Skip, và tôn trọng
  chế độ giảm chuyển động.
- Chỉ task đang xem mới được diễn; task khác áp dụng ngay, nên không có con trỏ nào bị kẹt.

**Vấn đề (có số liệu)**
1. **Phần lớn thời gian canvas đứng yên.** Khoảng cách giữa hai lô của cùng một agent có trung vị 5–7 s với
   Flash (lô nhỏ) và 21–32 s với Argon (lô 2–8 KB). Một khối diễn tối đa 6 s, nên với Argon có khoảng 70–80%
   thời gian chỉ hiện con trỏ đứng và dấu chấm nhấp nháy.
2. **Kéo thả và gõ chữ chưa từng xuất hiện khi chạy thật.** 137 trên 140 thao tác ở 10 lần chạy là
   `node.insert`. Agent không bao giờ dùng `node.move`, `node.copy` hay `input.fill`, nên các animation đó chỉ
   thấy được trong demo.
3. **Chưa kiểm khi chạy thật** việc pan/zoom trong lúc diễn mà con trỏ vẫn bám đúng phần tử (tiêu chí 8). Mới
   kiểm ở chế độ mock.
4. Trong lúc đang diễn, `page.screenshot` mất vài giây và làm mất con trỏ, vì frame nằm ở tiến trình khác. Lỗi
   này chỉ ảnh hưởng việc quay video, không ảnh hưởng người dùng.

**Cải thiện (giữ nguyên baseline, chỉ thêm vào)**
- **Lấp thời gian "đang nghĩ" bằng thông tin thật.**
  - Cạnh con trỏ hiện bước agent đang làm, lấy từ `todo_write` hoặc thought, ví dụ "Đang dựng: danh sách món".
  - Hiện một khung xương mờ ở chỗ khối kế tiếp sẽ vào. Khung này chỉ là gợi ý: nếu sai chỗ thì mờ dần đi, không
    được vẽ nội dung giả.
- **Nhịp diễn thích ứng.** Đo khoảng cách trung bình giữa các lô của từng agent, rồi kéo dài thời gian diễn tới
  khoảng 60% khoảng đó, tối đa 10 s. Quy tắc dồn hàng chờ giữ nguyên.
- **Cho agent lý do dùng `node.move` và `input.fill`.** Trong hướng dẫn thiết kế (mục F), thêm bước "rà lại":
  đổi thứ tự khối thì dùng `node.move`, điền dữ liệu mẫu vào form thì dùng `input.fill`. Như vậy animation kéo
  thả và gõ chữ có dịp xuất hiện thật.
- **Truyền tham số theo dòng** (sau này). Claude Code gửi tham số công cụ từng phần. Nếu adapter nối được, con
  trỏ có thể bắt đầu đi trước khi lời gọi kết thúc. ACP của agy hiện chỉ gửi cả khối một lần.

### B. Người ↔ canvas: 2.5/5

**Đang có:** pan, zoom, Fit; chế độ Play/Select (phím P và V); kéo frame bằng thanh tiêu đề; chọn một phần tử
rồi bấm "Ask agent" hoặc "Build this part"; nút "Edit" cho cả màn hình; xuất HTML hoặc PNG; xóa màn hình; đặt
file HTML lên canvas; chọn chiều rộng 390/768/1280.

**Vấn đề**
1. **Không sửa trực tiếp được.** Muốn đổi một chữ hay một màu cũng phải nhờ agent. Lần chạy thật "đổi chữ nút,
   nền xanh lá" tốn **63.9k token đầu vào cộng 114k token cache** cho đúng 2 thao tác (mục D).
2. **"Ask agent" chỉ điền sẵn chữ vào ô chat**, người dùng vẫn phải chuyển sang ô chat. Cũng chưa có cách đính
   kèm ảnh vùng đã chọn.
3. **Không ghim được ghi chú lên canvas.** Kiểu "chỗ này to hơn", "bỏ ô này" là cách người ta góp ý thiết kế tự
   nhiên nhất.
4. **Không xem lại hay khôi phục được phiên bản** (`v0001.html…` đã có trên đĩa). Không có hoàn tác, không có
   biến thể A/B, không có mũi tên luồng giữa các màn hình.
5. **Chỉ chọn được một phần tử.** Không chọn được nhiều phần tử để nói "căn đều mấy cái này".
6. **Lỗi đã biết còn mở:**
   - sau khi khởi động lại app, tab hiện "Could not load design runs";
   - một lần thấy bong bóng chat bị lặp chữ;
   - nút Build bị khóa trong suốt lúc agent làm việc trên canvas, kể cả khi agent đang ở frame khác.

**Cải thiện**
- **Sửa trực tiếp, không tốn token.**
  - Nhấp đúp vào chữ để sửa tại chỗ.
  - Bảng thuộc tính nhỏ cho phần tử đã chọn: màu nền, màu chữ, cỡ chữ, bo góc, khoảng cách, ẩn/hiện. Ưu tiên
    chọn từ token có sẵn.
  - Kéo để đổi thứ tự trong cùng một khối cha.
  - Mỗi thay đổi gửi `node.text`, `node.attrs` hoặc `node.move` qua route có sẵn với agent là "owner". Lịch sử
    và trạng thái Mock/Approved tự cập nhật như khi agent sửa.
- **Ghi chú ghim vào node.** Owner đặt ghi chú lên phần tử; `mock_outline` trả kèm ghi chú theo id; nút
  "Gửi các ghi chú cho agent" gom tất cả vào một tin nhắn. Mỗi ghi chú có trạng thái mở hoặc đã xong.
- **Dòng thời gian của từng frame.** Xem lại các phiên bản, so trước/sau, khôi phục. Nút "Tạo biến thể" sao frame
  thành "Phương án B" để agent sửa trên bản sao.
- **"Ask agent" gửi luôn** khi người dùng gõ ngay trên thanh chọn (một ô nhập nhỏ). Ô chat vẫn giữ làm cách thứ hai.
- **Chỉ khóa nút Build với frame đang bị agent giữ**, không khóa cả canvas.

### C. Canvas ↔ agent: hiểu đúng ý định dùng bản thiết kế: 2.5/5

Đây là tiêu chí owner nhấn mạnh: khi người dùng nói "lấy cái này làm layout", agent phải hiểu đó là bố cục cho
hệ thống sẵn có của họ, không phải bê nguyên.

**Đang có**
- Tin nhắn điền sẵn nêu rõ frame id và node id, nên agent sửa đúng chỗ thay vì vẽ lại.
- Hai chế độ build:
  - `guide`: theo component và token của dự án; giữ chữ, thứ tự, trạng thái.
  - `exact`: bê nguyên cấu trúc, class và giá trị CSS.
- Có `previousBuild`: sửa mock sau khi đã build thì agent chỉ cập nhật đúng các file cũ.
- `mock_check` so chữ, màu và class một cách tĩnh.

**Vấn đề**
1. **Bộ ý định quá hẹp.** Chỉ có "theo dự án" và "bê nguyên". Còn thiếu các cách dùng thường gặp:

   | Người dùng nói | Ý thật | Hiện tại agent nhận |
   |---|---|---|
   | "lấy cái này làm layout" | Chỉ lấy bố cục (lưới, vùng, thứ tự khối); nội dung và style lấy từ dự án | `guide`, kèm yêu cầu "giữ chữ, thứ tự, trạng thái của mock", nên **sai ý** |
   | "lấy style này" | Chỉ lấy màu, chữ, bo góc, đổ bóng; áp vào theme của dự án | Không có chế độ nào |
   | "tách cái card này thành component" | Một phần tử thành component dùng lại được trong design system | "Build this part" chỉ build phần đó vào một màn hình |
   | "làm y hệt" | `exact` | Đúng, nhưng phải chọn trong một select khó thấy |

2. **Mock không dựa trên hệ thống thiết kế của dự án.** Mỗi lần chạy, agent tự đặt token mới (`--bg`,
   `--primary`…), rồi đến lúc build mới phải ánh xạ ngược. Lần build lại theo guide: chữ 100%, class 95%, nhưng
   **màu chỉ 50%**.
3. **Không có bảng ánh xạ component** kiểu Code Connect của Figma: không có chỗ nào ghi "khối nút trong mock là
   `src/components/Button.jsx`". Agent phải tự đoán lại mỗi lần.
4. **Quy ước của dự án không đi theo gói bàn giao.** README ghi màn hình đặt ở `src/screens/`, agent vẫn đặt vào
   `src/components/`.
5. **Kiểm tra chỉ là tĩnh.** Chưa ai so ảnh trang đã build với mock (đây là bước 3 trong kế hoạch).
6. **Chiều ngược lại chưa có.** Code thay đổi thì mock không biết mình đã cũ.

**Cải thiện**
- **Tách hai trục: phạm vi × độ trung thành.**
  - Phạm vi: `screen` | `part` | `layout` | `style` | `component`.
  - Độ trung thành: `exact` | `adapt`.
  - Mỗi tổ hợp có một đoạn hướng dẫn riêng trong `fidelity.py`, và `mock_check` chấm theo tổ hợp đó. Ví dụ
    `layout`: chấm thứ tự và số vùng, không chấm chữ hay màu. `style`: chấm token, không chấm chữ.
- **Nút chọn ý định trên giao diện thay cho select.** Thanh chọn phần tử và nút Build hiện các nút "Bê nguyên",
  "Theo hệ thống của tôi", "Chỉ lấy bố cục", "Chỉ lấy style", "Tách thành component". Người dùng chọn, agent
  không phải đoán.
  - Câu tự do trong chat ("lấy làm layout") thì app đề xuất nút tương ứng trước khi gửi.
  - Câu còn mơ hồ thì agent hỏi đúng một câu.
- **Lấy ngữ cảnh thiết kế của dự án trước khi vẽ** (gộp với bước 2 "chụp app thật").
  - Công cụ `design_context` quét dự án: token và theme, danh sách component kèm props, quy ước thư mục, router.
    Kết quả ghi ra một file `DESIGN.md` trong dự án, giống cách Stitch dùng DESIGN.md và Figma dùng
    `create_design_system_rules`.
  - Frame mới lấy token từ file này, nên mock dùng luôn `--color-primary` của dự án và màu khớp ngay từ đầu.
- **Bộ nhớ ánh xạ component.** `mock_mark` ghi lại "khối X trong mock → file component Y". Lần sau, gói handoff
  có sẵn bảng này.
- **So ảnh thật** (bước 3): chụp trang đã build, so với PNG của frame (app đã có `framePng`), trả cả hai ảnh và
  phần khác nhau cho agent.

### D. Quota và token: 2/5

**Số đo**

| Chỗ | Con số | Ghi chú |
|---|---|---|
| Schema công cụ BoxFox gửi ở **mọi** lượt | 39 công cụ, 19.6k ký tự, **~4.9k token** | Trong đó 7 công cụ mock ~1.6k token (riêng `mock_edit` 2.8k ký tự), 20 công cụ trình duyệt. Gửi cả với task không liên quan đến UI. |
| Hint canvas | 1,071 ký tự, ~270 token | Có điều kiện, nhưng điều kiện kém (mục G). |
| Chi phí tối thiểu của một lượt agy | ~17k token đầu vào | Helper hỏng (`159a1a00`) không làm gì vẫn tốn 17k. |
| 4 màn hình, 1 agent (Flash, `af2a2aee`) | 99k đầu vào, 1.0M cache, 17k đầu ra, ~211 s | 18 lô. Mỗi lời gọi gửi lại toàn bộ hội thoại, nên phần cache rất lớn. |
| 4 màn hình, 3 agent (Flash, `7d7b700d`) | 179k đầu vào, 0.9M cache, **38k đầu ra**, ~376 s, màn 4 trống | So với 1 agent: **1.8 lần đầu vào, 2.2 lần đầu ra, chậm hơn**. |
| 4 màn hình, 4 agent (Argon Low, `953216d0`) | ~260k đầu vào, ~1.26M cache, 32k đầu ra, ~431 s | Mỗi helper ~45–51k đầu vào, một phần để đọc lại style và outline. |
| Helper thiếu công cụ MCP (`e44bd9c9`) | 41–63k đầu vào mỗi helper, 0 thao tác | Helper đi lục ổ đĩa tìm file cấu hình MCP. Run 5 đã thêm readiness check để báo lỗi sớm; chưa thử lại khi chạy thật. |
| Sửa 2 thuộc tính (đổi chữ và màu nút) | **63.9k đầu vào + 114k cache**, 466 token đầu ra | Toàn bộ lịch sử task bị gửi lại chỉ để sửa hai thuộc tính. |
| Style dùng chung | Gửi kèm từng `frame.create` (3 KB, có lần 28.9 KB) | Không có style chung cho cả task, nên 4 frame mang 4 bản style giống nhau. |
| OpenCode deepseek free | 2/2 lần quá thời gian, 166–181k ký tự thought | Không hợp với canvas. |

**Cải thiện (xếp theo mức tiết kiệm)**
1. **Owner tự sửa trực tiếp** (mục B). Các sửa nhỏ không còn tốn token. Đây là chỗ tiết kiệm lớn nhất, vì sửa
   nhỏ là việc lặp lại nhiều nhất.
2. **Chỉ gửi công cụ khi cần.** `mcp_server.py` đã có cơ chế bật theo biến môi trường (`BOXFOX_DESKTOP_TOOLS`).
   Làm tương tự cho mock (`BOXFOX_CANVAS_TOOLS`) và cho trình duyệt. Mỗi lượt không phải UI tiết kiệm ~1.6k token,
   ~4.5k nếu chặn cả công cụ trình duyệt. Cần kiểm xem CLI có chấp nhận danh sách công cụ đổi giữa các lượt khi
   resume hay không.
3. **Style chung cho cả task.** Thêm thao tác `style.set` ở cấp task (hoặc `frame.create` với `sharedStyle: true`).
   Style chỉ viết một lần; helper không phải đọc lại; các màn hình nhất quán.
4. **Lô cỡ vừa.** Đổi hướng dẫn từ "mỗi section một lời gọi" (lô trung vị 0.7 KB, khoảng 20 lời gọi) thành
   "khoảng 1.5–3 KB mỗi lời gọi, 4–6 lời gọi mỗi màn hình". Mỗi lời gọi gửi lại cả ngữ cảnh, nên giảm từ 20 xuống
   khoảng 10 lời gọi có thể cắt gần một nửa phần cache (ước tính, chưa đo). Animation không mất gì vì khối lớn đã được dựng từng phần.
5. **Ủy quyền có điều kiện.** Chỉ chia helper khi có từ 5 màn hình trở lên, hoặc khi owner yêu cầu. Goal giao cho
   helper phải kèm style chung và mô tả màn hình, để helper không phải gọi `mock_read`. Số đo hiện tại chưa cho
   thấy chạy song song nhanh hơn.
6. **Sửa nhỏ do agent làm thì dùng lượt ngắn.** Câu lệnh sửa từ canvas có thể chạy bằng một lượt mới, không resume
   cả lịch sử dài: chỉ gửi outline của node đó và yêu cầu. Cần owner đồng ý vì lượt này không có trí nhớ của task.
7. **Đồng hồ token theo task.** Hiện có `usage` ở 21/30 lượt; OpenCode không báo usage. Hiện "token mỗi màn hình"
   trong canvas để còn tinh chỉnh tiếp.

### E. Hiệu năng hệ thống: 3.5/5

**Đang tốt**
- Mỗi frame chạy trong `bf-frame:` riêng: tiến trình riêng, không mạng, không điều hướng ra ngoài.
- Frame ngoài màn hình không mount iframe.
- Đã sửa lỗi chiều cao frame tăng không ngừng (`frameViewport.ts`).
- Có `domDiff` để không phải nạp lại cả trang.

**Vấn đề**
1. **Chưa đo với 15–30 frame.** Mỗi frame là một tiến trình renderer, có thể vài chục MB mỗi frame. Chưa có số
   CPU hay RAM nào trong lúc diễn.
2. **Mỗi lô ghi lại nguyên HTML của frame** (`vNNNN.html`): 91 KB đến 1 MB cho mỗi lần chạy 4 màn hình. Hiện
   chưa thành vấn đề, nhưng sẽ tăng theo lịch sử, và các sự kiện `design_mock` trong `sessions.sqlite` cũng mang
   HTML đầy đủ.
3. **Khóa frame giữ 600 s.** Agent chết giữa chừng thì frame bị khóa tới 10 phút, trừ khi `_finish` kịp nhả khóa.

**Cải thiện**
- **Giới hạn số frame chạy thật**, khoảng 6. Khi zoom nhỏ hơn 35%, hoặc frame không được chọn và không đang diễn,
  thì hiện ảnh PNG đã chụp; rê chuột vào thì mới nạp lại bản chạy thật.
- **Lưu thay đổi thay cho cả trang.** Lưu thao tác kèm một bản chụp đầy đủ sau mỗi 10 phiên bản; nén các bản cũ.
- **Đo một lần** bằng script trong lab: 4, 12 và 24 frame; RAM theo tiến trình; FPS khi pan trong lúc 3 con trỏ
  đang diễn. Ghi kết quả vào file handoff.
- **Khóa được làm mới theo nhịp tim của lượt chạy** (khoảng 60 s), thay cho TTL cố định 600 s.

### F. Skill thiết kế cung cấp cho agent: 1.5/5

**Hiện có:** `PROMPT_HINT` (~270 token) và mô tả của `mock_edit`. Cả hai chỉ nói cách dùng công cụ: tạo frame,
dựng từng section, ủy quyền, sửa tại chỗ.

**Thiếu**
- Không có hướng dẫn về chất lượng: thang khoảng cách, thang chữ, tương phản màu, kích thước vùng bấm (tối thiểu
  44 px), các trạng thái rỗng / đang tải / lỗi, nội dung mẫu thật, sự nhất quán giữa các màn hình, quy ước của
  từng nền tảng.
- Chất lượng hoàn toàn phụ thuộc model. Mỗi lần chạy, agent tự nghĩ ra một hệ token mới.
- Agent không có cách tự xem mình vẽ ra sao: không có ảnh của frame, cũng không có công cụ kiểm tra lỗi trình bày.

**Cải thiện**
- **Skill canvas chỉ nạp khi cần.** Thêm công cụ `mock_guide` (hoặc một resource MCP) trả về khoảng 1.5–2k token
  hướng dẫn. Nội dung:
  - Quy trình: hiểu đề → hỏi tối đa 1–2 câu khi thiếu thông tin quan trọng → lấy token của dự án (hoặc tạo
    DESIGN.md) → dựng khung tất cả màn hình → lấp nội dung → tự kiểm → báo owner.
  - Danh sách kiểm tra chất lượng (các mục ở phần "Thiếu" ở trên).
  - Cách chọn chế độ build.
  - Khi nào dùng `node.move` và `input.fill`.

  Hint luôn-bật chỉ giữ một câu: "gọi `mock_guide` trước khi thiết kế".
- **`mock_lint` kiểm tự động, không tốn token model.** Frame runtime đo bằng computed style rồi báo về backend:
  - tương phản dưới 4.5:1;
  - chữ nhỏ hơn 12 px;
  - vùng bấm nhỏ hơn 44 px;
  - tràn ngang ở 390 px;
  - ảnh thiếu `alt`;
  - màu không thuộc token.

  `mock_edit` trả kèm tối đa 5 lỗi mới phát sinh, để agent sửa ngay trong lô sau.
- **Tự xem ảnh** (tùy chọn). Công cụ `mock_snapshot` trả PNG của frame, để model đa phương thức tự rà lại. Mỗi ảnh
  tốn khoảng 1–1.5k token, nên chỉ dùng một lần ở cuối mỗi màn hình.

### G. Khi nào agent nên dùng canvas: 1.5/5

**Hiện tại:** regex `wants_design_hint`, lệnh `/design`, và `has_frames` (task đã có frame thì lượt nào cũng nhận
hint). Hint chỉ nói "khi thiết kế mock thì dùng canvas", không nói khi nào **không** nên dùng.

**Thử bộ kích hoạt với 9 câu**

| Câu | Bộ kích hoạt | Đúng ra |
|---|---|---|
| sửa lỗi màn hình trắng khi đăng nhập | bật | tắt (sửa lỗi) |
| redesign the database schema | bật | tắt |
| which design pattern fits here? | bật | tắt |
| thiết kế API cho module thanh toán | bật | tắt |
| tối ưu giao diện dòng lệnh CLI | bật | tắt |
| add a settings page like the mockup in figma | bật | có thể (nên hỏi) |
| làm cho nút này đẹp hơn | **tắt** | có thể (nên hỏi) |
| tạo trang landing page cho sản phẩm | **tắt** | bật |
| build the onboarding flow UI | **tắt** | bật |

**Cải thiện: cổng ba mức thay cho regex**
1. **Rõ ràng.** Người dùng gõ `/design`, bấm nút trên canvas, hoặc nhắc tới "canvas", "mock", "phác thảo",
   "phương án". → Gửi công cụ, hint đầy đủ và `mock_guide`.
2. **Có thể.** Câu có chữ về giao diện (trang, màn hình, landing, onboarding, nút, bố cục…) và không có chữ về
   sửa lỗi hay backend (lỗi, crash, API, schema, database, test…). → Gửi công cụ và **một câu**: "Có thể phác
   trên canvas cho owner duyệt trước; hãy hỏi một câu trước khi dùng, trừ khi việc là màn hình mới và owner đã
   nói làm luôn."
3. **Không.** → Không gửi công cụ canvas, không gửi hint.
- `has_frames` chỉ tính khi canvas đang mở trong app (app báo `canvasOpen`) hoặc khi câu lệnh nhắc tới frame.
  Không áp dụng mãi mãi cho mọi lượt sau.
- **Công tắc theo task** trong app: Canvas Tự động / Hỏi trước / Tắt. Mặc định: Hỏi trước.
- **Quy tắc ghi trong skill.**
  - Nên dùng canvas cho: màn hình hoặc luồng mới; thiết kế lại có nhiều phương án; owner muốn xem trước khi code.
  - Không dùng cho: sửa CSS nhỏ trên code đang chạy, sửa lỗi, việc "design" không phải UI, dự án không có giao
    diện.
- **Thước đo:** một bộ khoảng 40 câu (Việt và Anh) đúng trên 90%; tỉ lệ lượt "tự mở canvas khi không được nhờ"
  dưới 5%.

### H. Các tiêu chí thêm

**H1. Độ tin cậy khi nhiều agent cùng làm: 2.5/5**
- Có khóa frame theo cây cha–con, readiness check ACP, trạng thái `blocked` và gợi ý `child_status`.
- Nguyên nhân helper thứ ba mất MCP vẫn chưa tìm ra.
- Ba helper OpenCode thoát với mã 1 sau 5 s.
- Song song chưa chứng minh được là nhanh hơn (mục D).
- Hướng làm:
  - Chỉ ủy quyền có điều kiện.
  - Nếu helper hỏng, agent chính tự làm tiếp. Hiện điều này chỉ là lời dặn trong hint, chưa được ép.
  - Thêm ca test 3 helper agy chạy thật vào lab.

**H2. Phiên bản và hoàn tác: 1.5/5.** Xem mục B. Có thêm rủi ro: owner và agent cùng sửa một frame. Hiện khóa
frame chỉ dành cho agent; khi owner được sửa trực tiếp thì cần quy tắc "owner thắng, agent nhận thông báo".

**H3. Bảo mật mock: 4/5.** Đã tốt. Khi thêm `design_context` (đọc dự án) và chụp app thật, cần giữ nguyên tắc:
không đưa `.env` hay khóa bí mật vào gói thiết kế; ảnh chụp app thật có thể chứa dữ liệu người dùng, nên chỉ lưu
trong dữ liệu của task.

**H4. Quan sát và kiểm thử: 2.5/5**
- Test đơn vị nhiều (83 backend, 112 app).
- `c4-accept.mjs` thiếu ca dựng từng phần và ca handoff.
- Chỉ agy được chạy thật. Claude Code (Haiku) và Codex chưa chạy thật với canvas.
- Lỗi enum của Gemini cho thấy rủi ro schema khác nhau giữa các CLI. Nên có một test kiểm schema cho từng CLI.

**H5. Chất lượng thiết kế đầu ra.** Owner đánh giá "khá ổn" với Argon Low. Nhưng chưa có thước đo nào: không lint,
không ảnh để so, và mỗi lần chạy ra một hệ màu khác. Mục F giải quyết phần này.

**H6. Đa kích thước.** Hiện chỉ có 3 chiều rộng cố định cho mỗi frame. Chưa xem được cùng một màn hình ở 390 và
1280 cạnh nhau. Nên thêm "Xem ở kích thước khác" (cùng HTML, chỉ đổi khung), không tốn token.

## 4. Học gì từ các công cụ khác

| Công cụ | Điểm đáng học | Áp vào BoxFox |
|---|---|---|
| Google Stitch | Canvas vô hạn có agent thiết kế; nhận đầu vào là ảnh, chữ hoặc code; có DESIGN.md (token ở front matter, lý do thiết kế ở phần thân) để giữ nhất quán và để agent code đọc được; xuất sang agent code. | `design_context` → `DESIGN.md` trong dự án; frame lấy token từ đó; nhận ảnh chụp app thật làm đầu vào. |
| Figma MCP | Code Connect ánh xạ component thiết kế sang component thật trong code, nên agent dùng lại thay vì đoán; `create_design_system_rules` quét codebase ra file quy tắc. Figma tự đo được thời gian làm việc giảm 19.6% (số nội bộ của Figma). | Bộ nhớ ánh xạ component sau mỗi lần build; file quy tắc dự án đi kèm gói handoff. |
| Onlook | Sửa trực tiếp trên app React đang chạy, thay đổi ghi ngược về code; code là nguồn gốc. | Bước 2 "chụp app thật"; về lâu dài, sửa trực tiếp trên màn hình đã build cũng ghi ngược về code. |

Khác biệt nên giữ của BoxFox: thấy được **nhiều agent thật** đang làm (con trỏ, khóa frame); dùng được nhiều CLI;
mock là HTML chạy được, không phải ảnh.

## 5. Lộ trình cải thiện

Giữ nguyên animation. Mỗi mục có tiêu chí "xong".

### P0: rẻ, tác dụng lớn (1–2 lượt coder)

| # | Việc | Xong khi |
|---|---|---|
| 1 | Cổng ba mức thay regex; `has_frames` không áp mãi; công tắc Canvas theo task; gửi công cụ canvas theo cờ | Bộ 40 câu đúng ≥ 90%; lượt không phải UI không có công cụ `mock_*` (test `tools/list`) |
| 2 | Owner sửa trực tiếp: chữ tại chỗ, bảng thuộc tính, kéo đổi thứ tự | Đổi chữ và màu một nút không gọi agent; phiên bản tăng; trạng thái về Mock |
| 3 | Ý định build: phạm vi × độ trung thành, các nút chọn trên giao diện, hướng dẫn và `mock_check` theo từng tổ hợp | Chạy thật "lấy làm layout": agent giữ bố cục, dùng nội dung và component của dự án; `mock_check` chấm theo bố cục |
| 4 | Style chung cho task; hướng dẫn lô 1.5–3 KB; goal của helper kèm style và mô tả | 4 màn hình: ≤ 12 lời gọi `mock_edit`; cache giảm ≥ 30% so với `af2a2aee` |
| 5 | Chỉ ủy quyền khi ≥ 5 màn hình hoặc owner yêu cầu | Đề 4 màn hình chạy 1 agent; đề 6 màn hình chia helper |

### P1: chất lượng và hiểu dự án

| # | Việc | Xong khi |
|---|---|---|
| 6 | `design_context` → `DESIGN.md` (token, component, quy ước thư mục); frame lấy token từ đó (gộp bước 2 "chụp app thật") | Trên dự án mẫu cà phê: mock dùng `--color-primary` của dự án; build theo guide được màu ≥ 90% |
| 7 | Skill `mock_guide` (nạp khi cần) và `mock_lint` trong frame runtime | `mock_edit` trả lỗi lint mới; agent sửa trong lô sau (thấy ở lần chạy thật) |
| 8 | Dòng thời gian phiên bản, khôi phục, so trước/sau; biến thể A/B | Khôi phục v3 xong thì frame đúng như v3, có ghi vào lịch sử |
| 9 | Ghi chú ghim vào node, gửi một lượt | 3 ghi chú → 1 tin nhắn → agent sửa đủ 3 chỗ và đánh dấu xong |
| 10 | Lấp thời gian "đang nghĩ": nhãn bước đang làm, khung xương, nhịp diễn thích ứng | Lần chạy thật với Argon: phần thời gian canvas "đứng yên không thông tin" dưới 30% |

### P2: kiểm chứng và quy mô

| # | Việc | Xong khi |
|---|---|---|
| 11 | So ảnh trang đã build với mock (bước 3) | Lệch bố cục được báo theo từng vùng; agent sửa và chạy lại |
| 12 | Bộ nhớ ánh xạ component | Lần build thứ hai dùng đúng component đã ánh xạ mà không phải đoán |
| 13 | Giới hạn frame chạy thật, ảnh PNG khi zoom nhỏ, lưu thay đổi thay cả trang | 24 frame: RAM và FPS được đo, nằm trong ngưỡng owner chấp nhận |
| 14 | Đồng hồ token theo task; thêm ca vào `c4-accept`; chạy thật với Claude Code Haiku và Codex | Token mỗi màn hình hiện trong app; ba CLI qua cùng một ca |

## 6. Cần owner quyết

1. **Mặc định của cổng canvas:** "Hỏi trước" (đề xuất), "Tự động" hay "Tắt"?
2. **Owner sửa trực tiếp trên mock** có được không? Đề xuất: có, và owner thắng khi sửa cùng lúc với agent.
3. **Tên các nút ý định:** "Bê nguyên / Theo hệ thống của tôi / Chỉ lấy bố cục / Chỉ lấy style / Tách component"
   có ổn không?
4. **Ảnh cho agent tự xem** (khoảng 1–1.5k token mỗi ảnh) có chấp nhận không, hay chỉ dùng lint?
5. **Thứ tự:** đề xuất làm P0 trước bước 2 cũ (chụp app thật). Bước 2 gộp vào P1 #6.

## 7. Nguồn

- Google, "Introducing vibe design with Stitch": https://blog.google/innovation-and-ai/models-and-research/google-labs/stitch-ai-ui-design/
- Google, "Stitch DESIGN.md": https://blog.google/innovation-and-ai/models-and-research/google-labs/stitch-design-md/
- Zapier, đánh giá Stitch (code xuất ra chỉ là khung khởi đầu): https://zapier.com/blog/google-stitch/
- Figma, Code Connect trong MCP: https://developers.figma.com/docs/figma-mcp-server/code-connect-integration
- Figma, "The benefits of Code Connect in MCP": https://figma.com/blog/the-benefits-of-code-connect-in-mcp
- Figma MCP server guide: https://github.com/figma/mcp-server-guide
- Onlook: https://github.com/onlook-dev/onlook
- Số liệu nội bộ: `D:\boxfox-bench\c6\agent-data\design\*\ops.jsonl` và `sessions.sqlite` (bảng `events`).
  Script đo nằm trong thư mục scratchpad của phiên này (tạm thời).
