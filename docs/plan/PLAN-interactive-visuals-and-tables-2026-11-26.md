# Kế hoạch: Hình tương tác trong chat (Visual) + mở rộng bảng

Viết 2026-11-26 (Claude) theo yêu cầu owner. Độc lập với remote mode. Trạng thái: **owner duyệt 2026-11-26** (làm B trước rồi A V0–V1; `bf.ask` vào hàng chờ, không tự gửi; mặc định Tự động). Brief: `BRIEF-NEON-table-expand-2026-11-26.md`, `BRIEF-NEON-visuals-V0-V1-2026-11-26.md`.
Repo app: `D:\create\BoxFox-App-canvas` (`packages/ui`); backend: `D:\create\BoxFox-Agent-Box`.

Hai phần:
- **A. Visual:** agent tự tạo giao diện tương tác ngay trong khung chat (như ChatGPT vẽ phân phối Gaussian có thanh
  kéo μ, σ). Không làm sẵn từng loại hình: agent sinh theo câu hỏi (biểu đồ cột/đường/tròn từ số liệu, thang liều có thanh
  kéo, ma trận tương tác thuốc, sơ đồ quy trình…).
- **B. Mở rộng bảng:** bảng rộng trong chat có nút ở góc; bấm thì bảng mở to, chỉ có bảng đó (như Claude desktop).

Làm **B trước** (nhỏ, ~1 ngày, ai cũng dùng ngay), rồi A theo giai đoạn.

---

## Phần B — Mở rộng bảng

### B1. Hiện trạng (đã xem code)
`components/conversation/Markdown.tsx`: bảng GFM bọc trong `div.bf-table-wrap` (`overflow-x: auto`, `index.css:672`).
Khi khung chat hẹp, trình duyệt ép cột còn một hai chữ mỗi dòng (ảnh owner: cột "Hình" xuống dòng từng từ), phải kéo
ngang mới đọc được cột sau.

### B2. Làm gì
| # | Việc | Chi tiết |
|---|---|---|
| B-a | Bảng trong chat dễ đọc hơn | Mỗi cột có độ rộng tối thiểu (~14 ký tự, cột số hẹp hơn) để không bị ép thành cột chữ dọc; bóng mờ ở mép phải/trái khi còn nội dung bị khuất; thanh cuộn ngang nằm ngay dưới bảng |
| B-b | Nút "Mở rộng bảng" | Biểu tượng ⤢ ở góc trên phải của bảng, tooltip "Expand table". Luôn hiện khi bảng tràn ngang hoặc có ≥ 4 cột; các bảng khác hiện khi rê chuột/focus. Không hiện khi bảng còn đang stream (chờ bảng đóng) |
| B-c | Cửa sổ bảng | Hộp thoại gần toàn màn hình, nền tối mờ phía sau, **chỉ chứa bảng đó**. Tiêu đề = heading gần nhất phía trên bảng trong tin nhắn (ảnh owner: "Phần B – Hình minh hoạ…"), không có thì "Table". Bảng giãn theo bề rộng cửa sổ, chữ xuống dòng tự nhiên; tiêu đề cột dính khi cuộn dọc; cột đầu dính khi cuộn ngang (nếu bảng vẫn rộng hơn cửa sổ). Nút X, phím Esc, bấm ra ngoài để đóng; giữ focus trong hộp thoại, đóng xong focus quay lại nút |
| B-d | Thao tác trong cửa sổ | Sao chép bảng: **TSV** (dán thẳng vào Excel/Sheets) và Markdown; bấm tiêu đề cột để sắp xếp (chỉ trong cửa sổ, không đổi tin nhắn gốc; nhận số kiểu "1.052", "45.000đ", "68,27%") |
| B-e | Bôi đen / trích dẫn | Bôi đen trong cửa sổ vẫn tạo trích dẫn vào hàng chờ ghi chú như trong chat (`chatSelection.ts`) |
| B-f | Bàn phím, trợ năng | Nút có `aria-label`; hộp thoại `role="dialog"` có tiêu đề; Tab đi được tới nút; phím tắt khi bảng đang focus: `Enter` mở |

Không làm: sửa ô, lọc, xuất file (để sau nếu cần).

### B3. File
| File | Việc |
|---|---|
| `components/conversation/TableBlock.tsx` (mới) | Thay phần `table()` trong `Markdown.tsx`: bọc bảng, đo tràn (`ResizeObserver`, `scrollWidth > clientWidth`), nút mở rộng, bóng mép |
| `components/conversation/TableExpandDialog.tsx` (mới) | Hộp thoại, tiêu đề, sắp xếp, sao chép; dùng lại primitive dialog sẵn có của `packages/ui` |
| `lib/tableData.ts` (mới) | Rút bảng (từ node hast) thành `{header, rows, align}`; xuất TSV/Markdown; so sánh để sắp xếp (số kiểu Việt và Anh, %, tiền) |
| `styles/index.css` | Độ rộng tối thiểu cột, bóng mép, cột/tiêu đề dính |

Tests: `tableData` (TSV có tab/xuống dòng trong ô, Markdown có `|`, sắp xếp "1.052" > "999", "68,27%", ô trống);
`TableBlock` (nút hiện khi tràn / ≥ 4 cột, ẩn khi đang stream); dialog (Esc đóng, focus trả về, tiêu đề lấy từ heading).
Kiểm thật: app lab, bảng 3 cột + bảng 6 cột rộng, khung chat hẹp như ảnh owner, sáng/tối.

---

## Phần A — Visual: giao diện tương tác do agent tạo

### A1. Mục tiêu
- Agent trả lời bằng một **khung tương tác nằm trong chat** khi hình ảnh giúp hiểu nhanh hơn chữ: phân phối xác suất có
  thanh kéo, biểu đồ số liệu (cột, đường, tròn, heatmap), thang liều theo CrCl, tổng liều 24 giờ theo giờ, ma trận tương
  tác, sơ đồ quy trình, máy tính nhỏ.
- **Linh hoạt:** agent viết HTML/SVG/JS cho từng câu hỏi (không có bộ khuôn cố định). BoxFox chỉ cung cấp: chỗ chạy an
  toàn, thư viện vẽ dùng sẵn, bộ màu/chữ theo giao diện BoxFox, và hướng dẫn cách làm đẹp.
- Số liệu thật (ví dụ "tháng này bao nhiêu đơn bị sót"): agent lấy số bằng công cụ của nó (đọc file, chạy truy vấn), rồi
  **nhúng số vào visual**. Visual tự nó không được gọi mạng hay đọc máy.

### A2. Agent tạo visual bằng cách nào
| Đường | Dành cho | Cách |
|---|---|---|
| **Công cụ MCP `show_visual`** (chính) | Claude Code, agy, Codex, OpenCode — đều đã nối MCP server `boxfox` (`delegation/mcp_server.py`) | `show_visual({title, code, height?})`: `code` là SVG hoặc HTML (không cần `<html>`/`<head>`). BoxFox kiểm (lint), lưu, hiện trong chat ngay chỗ lượt đó |
| `visual_guide` (MCP) | Như trên | Agent gọi trước lần vẽ đầu (như `read_me` của Claude): trả hướng dẫn theo nhóm `chart`, `diagram`, `interactive`, `data`, `math`; biến màu/chữ; thư viện có sẵn; ví dụ ngắn. Chỉ tải khi cần → không tốn token cho lượt thường |
| Khối code ```` ```bf-visual ```` (dự phòng) | Agent không có MCP (provider API thường) | Markdown thấy khối này thì hiện như visual, có nút "Xem mã" |

Mỗi visual có id và **phiên bản**: agent sửa visual cũ (`show_visual({id, code})`) thì ra v2, chat hiện bản mới, xem
lại được bản cũ (giống lịch sử frame canvas).

### A3. Chạy an toàn (visual là mã không tin cậy)
Agent có thể bị prompt injection (đọc trang web/tài liệu độc), nên visual được coi như mã lạ:
- Chạy trong **iframe sandbox** `allow-scripts` (không `allow-same-origin`, không form, không popup, không điều hướng
  trang cha), dùng đúng cơ chế của frame canvas: desktop phục vụ qua `bf-frame://` có CSP ở header, web dùng `srcdoc` +
  CSP meta (`lib/canvas/frameDoc.ts`).
- CSP: `connect-src 'none'`, không tải script/ảnh/font từ ngoài; ảnh chỉ `data:`/`blob:`. Không gửi được dữ liệu ra
  ngoài, không đọc được gì của BoxFox.
- Cầu nối hẹp qua `postMessage`, BoxFox kiểm từng tin:
  - `bf.resize(h)`: tự chỉnh chiều cao (đã có logic tương tự `canvasFrameHeight`).
  - `bf.ask(text)`: đưa câu hỏi vào **hàng chờ ghi chú** cạnh ô chat (người dùng thấy và tự gửi), **không tự gửi** —
    tránh visual độc tự ra lệnh cho agent.
  - `bf.state.get/set`: nhớ vị trí thanh kéo, tab đang chọn, theo từng visual (≤ 16 KB).
  - `bf.theme`: biến màu sáng/tối hiện tại; đổi theme thì visual nhận sự kiện.
- Giới hạn: mã ≤ 200 KB, dữ liệu nhúng ≤ 2 MB (lớn hơn: agent tóm tắt/gom nhóm trước); CPU treo > 5 s thì dừng
  iframe, hiện "Visual bị dừng".

### A4. Thư viện có sẵn trong visual (đóng gói, không tải mạng)
Ghim phiên bản, giấy phép MIT/BSD/ISC, ghi vào `THIRD_PARTY_NOTICES.md`; nạp bằng `<script src="bf-lib:chart">` (BoxFox
chèn nội dung thư viện vào tài liệu; chỉ nạp thư viện visual có dùng).
| Thư viện | Dùng cho |
|---|---|
| Chart.js | Cột, đường, tròn, vùng, phân tán — đa số biểu đồ số liệu |
| D3 (các module chọn lọc: scale, shape, axis, array) | Hình tùy biến: phân phối, heatmap, ma trận, timeline |
| KaTeX (đã có trong app) | Công thức trong visual |
| Bộ CSS BoxFox nhỏ | Biến màu, chữ, thanh kéo, nút, ô nhập, bảng — để mọi visual hợp giao diện BoxFox, sáng/tối, tiếng Việt |

### A5. Trong chat trông như thế nào
- Khung visual nằm trong tin nhắn, bo góc như thẻ, tiêu đề nhỏ + nút góc: **Mở rộng** (toàn màn hình như bảng ở phần
  B), **Mở trong Canvas** (thành một frame trên canvas để sửa tiếp bằng công cụ canvas sẵn có), **Tải ảnh PNG**,
  **Tải HTML**, **Xem mã**, chọn phiên bản.
- **Ghi chú lên visual:** dùng lại cơ chế chọn thành phần + ghi chú của canvas (`ownerEdit`, hàng chờ ghi chú): chọn
  một cột biểu đồ / một ô ma trận → ghi "tách theo khoa" → gửi cho agent → agent ra v2.
- Hiệu năng: chỉ chạy visual đang ở trong màn hình; tối đa 4 visual sống cùng lúc, còn lại hiện ảnh tĩnh (dùng lại
  `liveFrames`/`FrameStillCache`); cuộn tới thì chạy lại, giữ trạng thái nhờ `bf.state`.
- Lúc agent đang tạo: khung chờ có hiệu ứng nhẹ; lỗi lint thì hiện lỗi cho agent tự sửa (không hiện visual hỏng).
- Xuất hội thoại / remote điện thoại: visual có ảnh tĩnh thay thế; app điện thoại (M-ext) hiện trong WebView cùng luật.

### A6. Khi nào agent nên dùng (tránh spam)
Học từ cổng design canvas (`design_mock/gate.py`):
- Hướng dẫn trong mô tả công cụ: **dùng** khi có tham số người dùng muốn thử (μ, σ, liều, cân nặng), so sánh nhiều số,
  xu hướng theo thời gian, cấu trúc/quy trình, ma trận; **không dùng** cho câu trả lời ngắn, danh sách đơn giản, bảng
  nhỏ (bảng markdown là đủ), hay khi người dùng chỉ hỏi định nghĩa.
- Người dùng bảo "vẽ / trực quan / visual / biểu đồ" → luôn dùng.
- Cài đặt: **Visual: Tự động / Chỉ khi tôi yêu cầu / Tắt** (mặc định Tự động). Tắt thì công cụ không được đưa cho agent.
- Đo sau V2: tỉ lệ visual mà người dùng có tương tác / mở rộng / ghi chú; visual không ai đụng tới nhiều → siết hướng dẫn.

### A7. Chất lượng (lint trước khi hiện)
Dùng lại tinh thần `design_mock/lint.py`: không URL ngoài, không `fetch`/`XMLHttpRequest`/`WebSocket`, không
`eval`/`new Function` ngoài thư viện; trục và nhãn có chữ; tương phản đủ ở cả sáng/tối (dùng biến màu thay mã màu cứng);
font có dấu tiếng Việt (luật `font-fallback` đã có); thanh kéo có nhãn và giá trị; biểu đồ có tiêu đề và đơn vị; kích
thước. Lỗi chặn → trả về agent qua kết quả công cụ để tự sửa (tối đa 2 lần).

### A8. Bản đồ code
| Nơi | File | Việc |
|---|---|---|
| Backend | `agentbox/visuals/{store,lint,guide,tools}.py` (mới) | Lưu visual + phiên bản theo session; lint; nội dung `visual_guide`; định nghĩa `show_visual` |
| Backend | `delegation/mcp_server.py` | Thêm 2 công cụ vào MCP `boxfox` (theo cài đặt Visual) |
| Backend | `api/routes_visuals.py` (mới) | `GET` visual + phiên bản, `PUT` state; sự kiện `visual.created/updated` vào luồng SSE |
| Protocol | `packages/protocol/src/visual.ts` | Kiểu `VisualPart {id, version, title, code, libs, height}` |
| Client | `packages/client/src/harness/translate.ts` | Dịch sự kiện visual thành phần của tin nhắn |
| UI | `components/conversation/VisualBlock.tsx`, `VisualExpand.tsx` | Khung, nút, phiên bản, mở rộng |
| UI | `lib/visual/{doc,bridge,libs}.ts` | Dựng tài liệu sandbox (dựa trên `frameDoc.ts`), cầu nối postMessage có kiểm, chèn thư viện |
| Desktop | `bf-frame://` | Phục vụ tài liệu visual như frame canvas |

### A9. Lộ trình
| Giai đoạn | Nội dung | Xong khi |
|---|---|---|
| **V0 Khung chạy** | Sandbox + CSP + cầu nối (`resize`, `state`, `theme`), khối ```` ```bf-visual ````, VisualBlock, Mở rộng, ảnh tĩnh | Dán tay một visual Gaussian (thanh kéo μ, σ, vùng μ±kσ) → chạy đúng trong chat, sáng/tối, không gọi mạng được (test thử `fetch` bị chặn) |
| **V1 Agent tạo được** | MCP `show_visual` + `visual_guide`, lưu + phiên bản, lint, sự kiện SSE, thư viện Chart.js/D3/KaTeX + CSS BoxFox | Claude Code (Haiku) và agy tự vẽ: Gaussian, biểu đồ cột số liệu từ file CSV, thang liều CrCl; agent sửa → v2 |
| **V2 Tương tác 2 chiều** | `bf.ask` vào hàng chờ, ghi chú lên thành phần visual, Mở trong Canvas, tải PNG/HTML | Chọn một cột → ghi chú → agent ra v2 đúng ý |
| **V3 Dùng đúng lúc** | Cài đặt Visual, hướng dẫn khi dùng/không dùng, đo tỉ lệ dùng; bộ đề 30 câu (15 nên vẽ, 15 không) như đã làm cho gate canvas | ≥ 26/30 đúng; lượt không vẽ không tăng token đáng kể |
| **V4 Điện thoại** | Visual trong app Android (WebView cùng luật) | Mở được trên máy thật |

### A10. Rủi ro
| Rủi ro | Giảm |
|---|---|
| Visual độc (prompt injection) | Sandbox không same-origin, CSP không mạng, cầu nối hẹp, `bf.ask` không tự gửi |
| Tốn token (mã HTML dài) | Thư viện + CSS có sẵn nên mã ngắn; hướng dẫn chỉ tải khi cần; giới hạn 200 KB; sửa bằng phiên bản mới thay vì gửi lại cả hội thoại |
| Agent spam visual | Hướng dẫn dùng/không dùng, cài đặt, đo ở V3 |
| Nhiều iframe làm chậm chat | Tối đa 4 sống, còn lại ảnh tĩnh |
| Số liệu sai trên hình đẹp | Hướng dẫn bắt buộc ghi nguồn số liệu dưới hình; nút "Xem dữ liệu" hiện bảng số đã nhúng |

### A11. Cần owner chốt
1. `bf.ask` (nút trong visual hỏi tiếp agent): **đưa vào hàng chờ để người dùng gửi** (đề xuất, an toàn) hay tự gửi luôn
   như ChatGPT?
2. Mặc định cài đặt Visual: **Tự động** (đề xuất) hay "Chỉ khi tôi yêu cầu"?
3. Thứ tự: làm **B (bảng) trước** rồi A, như đề xuất?

Cách làm như các phần trước: brief cho Gemini 4 Neon (xhigh cho sandbox/cầu nối/MCP, high cho giao diện), Claude review,
chạy test, kiểm trên app lab.
