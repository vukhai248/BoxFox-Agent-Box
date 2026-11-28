# Plan 2b: Design Canvas, agent thao tác thật và màn hình dùng thử được

**Ngày:** 2026-11-17 · **Thay cho:** mục 4.5 và mục 6 của `PLAN-2-design-canvas-2026-11-16.md`. Các mục còn lại của Plan 2 (cách ly, chụp app thật, luồng duyệt, so mock với code) vẫn giữ.
**Tiêu chí nghiệm thu chính:** đặc tả animation owner gửi ngày 2026-11-17 (mục 11, mười tiêu chí) và video `Quay màn hình 2026-11-16 220034.mp4`.

---

## 1. Vì sao bản hiện tại trông như "dán HTML"

Bản D1 (app `feat/design-canvas`, commit `1060583`, `0ed3ed8`) đi đường tắt: agent ghi một file `.html`, canvas đọc file và hiện nguyên trang. Bốn lý do khiến nó đơ:

1. **Agent không thao tác trên canvas.** Nó ghi cả file trong một lần. Canvas chỉ nhận kết quả cuối, nên không có gì để diễn: không con trỏ, không khung rỗng, không nội dung hiện dần.
2. **Không có bộ phát.** Plan 2 mục 4.5 mô tả bộ phát, nhưng D3 (thao tác) và D4 (bộ phát) chưa làm. Thứ duy nhất có là vệt sáng 2,6 giây khi file đổi.
3. **Nút và ô nhập bị chặn.** Đoạn mã của BoxFox trong frame chặn mọi cú bấm vào `a, button, input`. Mã JavaScript của chính bản mock bị bộ làm sạch xóa.
4. **Không chạy được mã của mock trong app desktop.** Frame `srcdoc` thừa hưởng CSP của app, nên chỉ chạy được đúng một đoạn mã đã khai báo bằng mã băm.

Video cho thấy khung trắng có viền xuất hiện trước, mỗi màn hình có con trỏ tím riêng với nhãn hai chấm, nội dung lấp dần từ trên xuống, frame dài ra. Bản hiện tại không có điểm nào trong số đó.

## 2. Hướng sửa

Ba thay đổi, theo thứ tự quan trọng:

1. **Agent sửa canvas bằng công cụ, không bằng file.** Công cụ `mock_*` qua máy chủ MCP của BoxFox (CLI nào cũng có). Mỗi lời gọi là một thao tác nhỏ có địa chỉ: chèn một khối, đổi chữ, kéo một khối sang chỗ khác. Mỗi thao tác thật sinh một chuyển động.
2. **Bộ phát chạy bên trong frame.** Con trỏ nằm ở lớp phủ của canvas, nhưng việc mở khung, dịch các khối bên dưới, gõ chữ, nhấc và thả khối diễn ra trong DOM thật của frame.
3. **Frame là bản dùng thử.** Mã của mock chạy được, nút bấm được, ô nhập gõ được, tab chuyển được, link giữa các màn hình đưa canvas tới màn hình đích. Mạng vẫn bị chặn hoàn toàn.

Đường ghi file vẫn giữ để agent cũ vẫn dùng được, nhưng có thêm bước so khác biệt để diễn lại thay đổi (mục 6).

## 3. Frame dùng thử được

### 3.1 Nguồn gốc riêng cho frame

Trong app desktop, frame không dùng `srcdoc` nữa. Main process đăng ký giao thức riêng `bf-frame:` (`protocol.registerSchemesAsPrivileged` với `standard: true, secure: true`, không `supportFetchAPI`, không `corsEnabled`).

- Renderer gửi HTML của frame qua IPC `canvas:frame-put` và nhận về `bf-frame://doc/<id>-<version>`. Main giữ tài liệu trong bộ nhớ, giới hạn số tài liệu và dung lượng, xóa khi frame bị gỡ.
- Trả về kèm header CSP riêng của frame, không thừa hưởng CSP của app:
  `default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; media-src data: blob:; connect-src 'none'; form-action 'none'; frame-src 'none'; base-uri 'none'`.
- `<iframe sandbox="allow-scripts">`, **không** `allow-same-origin`, không `allow-popups`, không `allow-top-navigation`, không `allow-modals`. Nguồn gốc của frame là nguồn gốc rỗng, không đọc được gì của app.
- Main chặn mọi điều hướng của frame ra khỏi `bf-frame:` (`will-frame-navigate`), và mọi yêu cầu mạng từ frame bằng `session.webRequest` cho chắc.
- Chromium xếp `bf-frame:` vào site khác app, nên frame chạy ở tiến trình riêng. Vòng lặp vô hạn trong mock không treo app. **Phải kiểm ở bước dò C0**, không giả định.

Bản web (chế độ mock, chỉ để dev) giữ `srcdoc` và chạy được mã vì CSP dev đã cho `'unsafe-inline'`.

Khi đã có nguồn gốc riêng, đoạn mã `FRAME_RUNTIME` không cần mã băm trong CSP của app nữa. Bỏ phần băm trong `apps/desktop/vite.config.ts`.

### 3.2 Làm sạch HTML, bản mới

- Giữ `<script>` nội tuyến và thuộc tính `on*` của mock. Đây là mã của bản mẫu.
- Bỏ `<script src>`, `<link rel=stylesheet>` ngoài, `<iframe>`, `<object>`, `<embed>`, `<base>`, `<meta http-equiv>`. URL `http(s):` trong `src` và `url()` bị bỏ, vì CSP sẽ chặn chúng.
- Gắn `data-bf-id` cho phần tử như cũ.

### 3.3 Hai chế độ của canvas

| Chế độ | Bấm vào frame | Lăn chuột trên frame | Phím |
|---|---|---|---|
| **Dùng thử** (mặc định) | Đi vào mock: nút chạy, ô nhập gõ được. | Kéo canvas. Ctrl + lăn thì zoom. | Vào ô nhập đang chọn. |
| **Chọn** | Chọn phần tử, viền xanh, hiện thanh nhỏ "Nhờ agent sửa chỗ này" và ô ghi chú. | Kéo canvas. | Phím tắt canvas. |

- Đổi chế độ ở thanh công cụ, phím `V` (chọn) và `P` (dùng thử). Giữ `Space` để kéo canvas ở cả hai chế độ.
- Frame cao bằng nội dung nên không có thanh cuộn trong frame. Đoạn mã của BoxFox trong frame chuyển sự kiện lăn ra canvas qua `postMessage`.
- Khi agent đang diễn trên một frame, frame đó tạm không nhận thao tác của người dùng. Người dùng bấm vào thì bộ phát nhảy tới trạng thái thật rồi trả quyền.
- Nút **Tải lại** trên tiêu đề frame đưa mock về trạng thái ban đầu.

### 3.4 Link giữa các màn hình

- `<a href="02-drink.html">` hoặc phần tử có `data-bf-goto="02-drink"` khi bấm ở chế độ dùng thử: đoạn mã trong frame chặn điều hướng và báo ra ngoài. Canvas trượt tới frame đích (400–600 ms) và nháy viền frame đó.
- Tên đích được khớp với `source` hoặc tiêu đề frame. Không khớp thì bỏ qua, không mở gì.
- Sau này có thể vẽ mũi tên luồng giữa các frame. Không làm ở plan này.

## 4. Dịch vụ mock và công cụ cho agent

### 4.1 Nơi đặt

Backend repo này, gói mới `backend/src/agentbox/design_mock/`. Độc lập với `runtime.py` và `design_runtime.py`, như Plan 2 mục 5.

| File | Việc |
|---|---|
| `store.py` | Frame, phiên bản (`v0001.html` …), nhật ký thao tác `ops.jsonl`, trong `<profile>/design/<session>/`. |
| `ops.py` | Kiểm, làm sạch, gắn id, áp thao tác lên HTML bằng `lxml.html` (đã có trong môi trường). |
| `tools.py` | Định nghĩa và xử lý công cụ MCP. |
| `events.py` | Phát sự kiện `design_mock` vào luồng sự kiện của task. |

Gắn vào: `delegation/mcp_bridge.py` (tên công cụ, cho phép trước với Claude và Codex như `todo_write`), `delegation/mcp_server.py` (liệt kê công cụ), một route đọc frame trong `api/`.

### 4.2 Công cụ

| Công cụ | Tham số | Trả về |
|---|---|---|
| `mock_frames` | không | id, tên, chiều rộng, phiên bản của mọi frame. |
| `mock_outline` | `frame`, `node?`, `depth?` | Dàn ý: id, thẻ, chữ rút gọn. Không trả HTML. |
| `mock_read` | `frame`, `node` | HTML của đúng một khối. |
| `mock_edit` | `ops[]` (tối đa 20) | Id mới của các phần tử vừa thêm, phiên bản mới, hoặc lỗi. |

Mô tả công cụ dặn agent: **dựng màn hình theo từng phần, mỗi lời gọi `mock_edit` một phần** (thanh trên, khối chính, danh sách, thanh dưới). Đây là điều làm canvas dựng dần trong thời gian thật. Một lời gọi chứa cả trang thì chỉ có một lần diễn.

### 4.3 Thao tác

| Thao tác | Tham số | Chuyển động (mục 5) |
|---|---|---|
| `frame.create` | `title`, `width` (390, 768, 1280), `head?` (CSS chung) | Khung trắng mở ra ở chỗ trống tiếp theo. |
| `node.insert` | `frame`, `anchor`, `position` (`before`, `after`, `append`, `prepend`), `html` | Dựng khối mới. |
| `node.replace` | `frame`, `node`, `html` | Khối cũ mờ thành khung giữ chỗ, khối mới dựng lại. |
| `node.remove` | `frame`, `node` | Khối mờ và thu lại, các khối dưới dịch lên. |
| `node.text` | `frame`, `node`, `text` | Gõ chữ nếu là tiêu đề hoặc nhãn ngắn, còn lại hiện theo nhóm. |
| `node.attrs` | `frame`, `node`, `class?`, `style?`, `attrs?` | Đổi kiểu chuyển mượt. |
| `node.move` | `frame`, `node`, `anchor`, `position` | **Kéo thả**: con trỏ nắm khối, khối nhấc lên, đi theo con trỏ, chỗ đích mở ra, thả xuống. |
| `node.copy` | `from: {frame, node}`, `to: {frame, anchor, position}` | Nhân bản: bóng mờ của khối đi từ nguồn sang đích, kể cả sang frame khác. |
| `input.fill` | `frame`, `node`, `value` | Con trỏ tới ô nhập, chữ được gõ vào ô. |
| `frame.regenerate` | `frame`, `html` | Diễn kiểu "tái tạo" của đặc tả mục 7. Chỉ cho thay đổi cấu trúc lớn. |
| `frame.rename`, `frame.remove` | | |

Luật giữ từ Plan 2: id không tồn tại thì từ chối kèm vài id gần nhất, không đoán. HTML trong thao tác được làm sạch như mục 3.2. Backend là nơi áp và giữ phiên bản.

### 4.4 Sự kiện tới app

Mỗi lô áp xong, backend phát một sự kiện vào luồng của task:

```json
{"type": "design_mock", "kind": "ops", "frame": "f1", "version": 7,
 "agent": {"id": "<session hoặc child id>", "label": "Gemini"},
 "ops": [{"op": "node.insert", "anchor": "n12", "position": "after", "html": "<div data-bf-id=\"n31\">…</div>"}]}
```

- `html` trong sự kiện là bản **đã làm sạch và đã gắn id**, giống từng byte với cái backend đã lưu. Trình duyệt chèn đúng đoạn đó, nên DOM sau khi diễn bằng DOM của phiên bản đã lưu.
- Thêm `kind: "frame"` (tạo, đổi tên, gỡ) và `kind: "agent"` (`started`, `idle`, `completed`).
- App mở canvas thì đọc trạng thái đầy đủ qua `GET /api/design-mock/{session}/frames`, rồi chỉ nghe sự kiện.
- `client/src/harness/translate.ts` dịch `design_mock` thành sự kiện của app. `workAreaOf` đã gom `design_*` vào vùng Design.

### 4.5 Gợi ý cho agent

Khi task có canvas đang mở hoặc người dùng gõ `/design`, runner thêm một gợi ý ngắn vào lượt (như `todos.PROMPT_HINT`): dùng `mock_*` để thiết kế, dựng từng phần, không ghi file HTML vào project. Với 3 màn hình trở lên, gợi ý dùng `delegate_task` cho mỗi màn hình một helper. Mỗi helper có id riêng, nên có con trỏ riêng và chạy song song đúng như video.

## 5. Bộ phát

### 5.1 Chia việc

- **Canvas (ngoài frame):** con trỏ của từng agent, nhãn, đường đi, lớp tối của frame đang chờ, viền quanh cả frame, viền gradient tím hồng ở mép frame đang sinh. Tọa độ thế giới, co theo `1/zoom`.
- **Trong frame (`frameRuntime`):** chèn, mở khung, hiện nội dung theo nhóm, gõ chữ, nhấc và thả, FLIP cho các khối bị dịch. Báo hình chữ nhật của phần tử ra ngoài để con trỏ đi đúng chỗ.
- **Hàng chờ (`player.ts`, ngoài frame):** mỗi agent một hàng. Mỗi thao tác thành một chuỗi bước: `cursor_move → element_focus → element_create/content_update/layout_update → element_complete`. Tên bước theo đặc tả mục 9.

Đoạn mã trong frame giờ to hơn. Viết thành file TypeScript riêng, build thành một chuỗi, không viết tay một dòng như hiện tại.

### 5.2 Từng chuyển động

**Dựng một khối mới (`node.insert`).**
1. Con trỏ đi tới điểm chèn (250–700 ms, đường cong nhẹ, ease-out).
2. Viền tím quanh vùng đích (150–250 ms).
3. Khối thật được chèn với chiều cao 0, nội dung trong suốt. Khung trắng viền tím mở ra tới chiều cao thật (250–500 ms). Các khối bên dưới dịch xuống bằng FLIP. Frame cao lên liên tục.
4. Con cháu hiện theo thứ tự tài liệu, theo nhóm (150–350 ms mỗi nhóm): khung và nền trước, chữ và biểu tượng sau, nút và huy hiệu cuối. Mờ dần kèm thu nhỏ rất nhẹ (0.98 → 1).
5. Tiêu đề chính và chữ trong nút ngắn được gõ (20–35 ms mỗi ký tự, trần 900 ms). Chữ dài thì hiện theo dòng.
6. Viền tắt, con trỏ dừng 200 ms rồi đi tiếp.

**Kéo thả (`node.move`).** Con trỏ tới khối, đổi hình bàn tay nắm. Khối nhấc lên (bóng đổ, tỉ lệ 1.02). Chỗ cũ khép lại, khối đi theo con trỏ tới đích, chỗ đích mở ra, thả xuống. Con trỏ và khối dùng cùng đường đi và cùng thời lượng (400–900 ms).

**Điền chữ (`input.fill`, `node.text`).** Con trỏ tới ô, viền tím, dấu nháy hiện, từng ký tự xuất hiện. Với `node.text` dài: chữ cũ mờ, chữ mới hiện theo dòng.

**Tái tạo (`frame.regenerate`).** Theo đặc tả mục 7: viền quanh cả frame, lớp tối, nội dung cũ mờ thành khung giữ chỗ, khối mới hiện từ trên xuống, bỏ lớp tối. App so DOM cũ và mới, khối không đổi thì giữ nguyên, không diễn lại.

**Frame đang chờ.** Frame có agent gắn vào nhưng đang chờ lượt thì phủ tối nhẹ (200–350 ms). Frame đang sửa thì sáng và có viền gradient ở mép.

**Agent đang nghĩ.** Trong lúc model sinh tham số cho lời gọi tiếp theo, chưa có thao tác nào. Con trỏ đứng ở chỗ cuối, nhãn hai chấm nhấp nháy chậm. Đây là thời gian chờ thật, không bịa chuyển động.

### 5.3 Luật trung thực (giữ từ Plan 2)

- Chỉ diễn thao tác đã được backend áp thật. Không con trỏ đi lang thang.
- Mọi thời lượng có trần. Hàng chờ của một frame dồn quá 4 giây thì các bước giữa được rút ngắn, bước cuối giữ nguyên.
- Kết thúc luôn đúng phiên bản đã lưu.
- `prefers-reduced-motion` hoặc nút bỏ qua: áp ngay, không diễn.
- Người dùng bấm vào frame đang diễn: nhảy tới trạng thái thật.

### 5.4 Nhiều agent

Mỗi agent một màu trong dải tím (tím, tím hồng, tím xanh) và nhãn ngắn khi rê chuột ("Gemini · helper 2"). Mỗi frame có khóa: hai agent sửa cùng một frame thì backend từ chối agent thứ hai kèm lời nhắn. Các hàng chờ chạy độc lập.

### 5.5 Kịch bản thử không cần LLM

`packages/ui/src/lib/canvas/demoOps.ts`: bốn màn hình quán cà phê, bốn agent, mỗi agent 6–10 lô thao tác có đủ chèn, gõ, kéo thả, điền ô, tái tạo. Nút "Chạy thử" trong canvas ở bản dev. Dùng để chỉnh chuyển động và để test.

## 6. Đường ghi file (agent không dùng công cụ)

Agent cũ hoặc agent không nghe gợi ý vẫn ghi file `.html`. Canvas vẫn hiện, nhưng có diễn:

- **File mới:** canvas dựng màn hình theo khối cấp cao từ trên xuống, với con trỏ của agent đó, như một chuỗi `node.insert`. Trần 6 giây mỗi màn hình.
- **File ghi lại:** app so DOM cũ và mới (theo `data-bf-id` nếu có, không thì theo vị trí và thẻ). Khối thêm, gỡ, đổi chữ thành chuỗi thao tác tương ứng và diễn như mục 5.
- Đây vẫn là thay đổi thật, chỉ diễn sau khi file đã ghi xong. Mỗi frame có nhãn nhỏ "từ file" để phân biệt.

## 7. Các giai đoạn

| Giai đoạn | Nội dung | Ai làm |
|---|---|---|
| C1 | Frame tĩnh, pan, zoom, export, theo file agent ghi. | **Đã xong** (D1). |
| C0 | Bước dò ngắn: giao thức `bf-frame:` chạy ở tiến trình riêng không, CSP header có áp không, vòng lặp vô hạn có treo app không, lăn chuột chuyển ra ngoài được không. Ghi vào `docs/plan/C0-canvas-frame-probe.md`. | Hydrogen |
| C2 | Frame dùng thử: giao thức riêng, làm sạch bản mới, hai chế độ, chuyển lăn chuột, link giữa màn hình, nút tải lại. | Hydrogen |
| C3 | Dịch vụ mock, bốn công cụ, sự kiện, route đọc, gợi ý cho agent. Canvas áp thao tác ngay, chưa diễn. | Hydrogen |
| C4 | Bộ phát đầy đủ mục 5, kịch bản thử, test. | Hydrogen |
| C5 | Diễn cho đường ghi file (mục 6). | Hydrogen |
| C6 | Chạy thật với Gemini 3.8 Flash qua agy: "thiết kế app cà phê 4 màn hình", quay lại qua CDP, chấm theo 10 tiêu chí. | Claude kiểm |
| Sau | Lưu canvas, chụp app thật (D2), vòng hỏi và duyệt (D5), mock sang code và so lại (D6) của Plan 2. | |

Thứ tự đổi so với Plan 2: chuyển động và tương tác làm trước, chụp app thật làm sau, vì đó là chỗ owner đang thấy thiếu.

## 8. Nghiệm thu

**C2.** Trong app desktop: bốn màn hình cà phê có nút `+`/`−` đổi số lượng, tab đổi danh mục, ô mã giảm giá gõ được, bấm "Add to Cart" thì canvas trượt sang màn giỏ hàng. Một mock có `fetch("https://…")` bị chặn. Một mock có `while(true){}` không làm app treo. Không còn mã băm trong CSP của app.

**C3.** pytest cho từng thao tác: áp đúng, id sai bị từ chối kèm gợi ý, `<script src>` bị bỏ, khóa frame từ chối agent thứ hai, phiên bản tăng đúng. Một lượt agy thật gọi được `mock_edit` và frame hiện trên canvas.

**C4.** Mười tiêu chí của đặc tả mục 11, cộng:
- Kéo thả nhìn thấy được: khối rời chỗ cũ, đi theo con trỏ, chỗ đích mở ra.
- Gõ chữ vào ô nhập nhìn thấy được.
- Tắt chuyển động thì DOM cuối giống hệt khi có chuyển động (test so DOM).
- Pan và zoom trong lúc diễn không làm con trỏ lệch khỏi phần tử.

**C6.** Owner xem bản quay và thấy giống video Stitch ở năm điểm: khung rỗng trước, con trỏ tím riêng từng màn hình, nội dung lấp dần, frame dài ra, frame đang chờ phủ tối.

## 9. Rủi ro

| Rủi ro | Cách giảm |
|---|---|
| Model gửi cả trang trong một lời gọi, nên chỉ có một lần diễn. | Mô tả công cụ và gợi ý dặn dựng từng phần. Lô lớn vẫn được diễn theo từng khối cấp cao. |
| Chờ model sinh tham số lâu, canvas đứng yên. | Trạng thái "đang nghĩ" trung thực. Sau này: Claude Code gửi tham số từng phần, chưa nối trong adapter. |
| Mã của mock chạy trong app. | Nguồn gốc rỗng, tiến trình riêng, CSP không mạng, chặn điều hướng. Kiểm ở C0. |
| Thao tác chèn DOM xong nhưng mã của mock đã gắn sự kiện từ trước, phần tử mới không bấm được. | Hết lô, frame nào có `<script>` thì nạp lại phiên bản đã lưu, chuyển mờ chéo 150 ms. |
| Chuyển động quá chậm so với việc thật. | Trần thời lượng, dồn hàng chờ, nút bỏ qua. |
| Màu và hình con trỏ giống hệt Stitch. | Dùng dải tím của BoxFox, hình mũi tên riêng (Q3 của Plan 2 vẫn chờ owner). |

## 10. Câu hỏi cho owner

| # | Câu hỏi | Đề xuất |
|---|---|---|
| Q7 | Chế độ mặc định khi mở canvas là dùng thử hay chọn? | Dùng thử. |
| Q8 | Đường ghi file có diễn lại không, hay chỉ diễn khi agent dùng công cụ? | Có diễn, gắn nhãn "từ file". |
| Q9 | Agent có được tự bấm thử trong mock (con trỏ bấm nút để kiểm luồng) không? | Để sau C6. Cần thêm công cụ `mock_interact`. |
