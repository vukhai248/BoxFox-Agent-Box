# Plan 2: Design Canvas, không gian mock giao diện có agent thao tác trực tiếp

**Ngày:** 2026-11-16 · **Trạng thái:** bản đề xuất, chờ owner duyệt. Chưa viết code.

**Mục tiêu.** Design Canvas là một không gian làm việc để **thống nhất giao diện trước khi sửa code**. Agent chép các màn hình hiện có của app người dùng lên canvas, sửa bản mock theo yêu cầu, hỏi "đúng chưa?". Chỉ khi người dùng đồng ý thì mới sửa code thật. Trong lúc agent làm, người dùng thấy con trỏ của agent di chuyển và giao diện được dựng dần, giống video Stitch.

**Kiến trúc tóm tắt.** Mỗi màn hình trên canvas là một **frame chứa HTML thật** trong iframe cách ly. Agent sửa mock bằng một bộ **thao tác trên DOM có định danh** (`boxfox.mock.v1`). Một **bộ phát** biến từng thao tác thật thành chuyển động: con trỏ đi tới, viền chọn, khung rỗng mở ra, nội dung hiện dần. Mock nằm trong kho riêng của BoxFox và không bao giờ chạm repo. Mock đã duyệt trở thành **bản đặc tả** cho việc sửa code, và là mốc so sánh sau khi sửa xong.

**Tech stack.** React 19, TypeScript, Tailwind 4, Zustand 5 (BoxFox-App). Electron 41 và CDP để chụp màn hình app (đã có `apps/desktop/src/browser/`). iframe `srcdoc` có `sandbox` và CSP. Web Animations API và kỹ thuật FLIP cho chuyển động. Backend Python, SQLite và file. Công cụ cho agent đi qua MCP.

Quy ước chung: xem đầu Plan 1.

---

## 1. Điều mình thấy trong video

Mình đã tách khung hình từ file `Quay màn hình 2026-11-16 220034.mp4` (22 giây, 1320×752) và đối chiếu với bản mô tả của owner. Mô tả khớp. Vài chi tiết đáng ghi thêm:

1. **Frame là giao diện thật, không phải hình vẽ.** Bốn màn hình di động có chữ, bảng, nút, màu thật. Đây là HTML được render, không phải hình chữ nhật và nhãn.
2. **Khung trắng rỗng xuất hiện trước, nội dung sau.** Có khung trắng viền mảnh với con trỏ tím đứng ở góc dưới phải, một hai giây sau khung đó có nội dung.
3. **Frame cao dần.** Bốn frame có chiều cao khác nhau và dài thêm khi agent thêm phần mới ở cuối.
4. **Frame đang chờ bị phủ tối.** Một số frame tối đi trong khi frame khác sáng và đang được sửa.
5. **Có vệt màu tím hồng ở mép frame đang được sinh.**
6. **Mỗi frame có con trỏ riêng**, cùng lúc. Con trỏ chuột trắng của người dùng đứng yên ở giữa.
7. **Con trỏ dừng ở đúng chỗ đang đổi**: đầu một dòng tiêu đề, góc một card, cạnh một nút.

Điểm 1 quyết định toàn bộ kiến trúc bên dưới.

## 2. Hiện trạng (đã kiểm trong code ngày 2026-11-16)

| Thứ | Ở đâu | Tình trạng |
|---|---|---|
| Canvas vector | `frontend/src/lib/canvas/` (app cũ) | Hình, card, connector, nét bút, pan/zoom, undo. Kiểu Excalidraw. Node `webview` chỉ là iframe theo URL. |
| Giao thức canvas | `agent-protocol.ts`, `design_runtime.py` | `boxfox.canvas.v1`: `CREATE_NODE`, `CONNECT_NODES`, `UPDATE_NODE`, `DELETE_NODE`, và `directive` nhắm một node. |
| Phát lại | `playback.ts`, `useCanvasPlayback.ts`, `AgentCursor.tsx` | Có con trỏ agent, đường cong Bézier, node lớn dần, gõ chữ, trạng thái "đang sinh", giảm chuyển động, nút bỏ qua. Ba luật trung thực: không bịa hình học, mọi thời lượng có trần, kết thúc đúng cảnh thật. |
| Kịch bản thử không cần LLM | `demoScripts.ts` | Có, chưa commit. |
| Việc đang dở | nhánh `design/ui` | 23 file thay đổi chưa commit, khoảng 2.000 dòng thêm, phần lớn ở canvas và phát lại. |
| Chế độ Design của agent native | `design_runtime.py` (2.008 dòng) | Bảy pha: làm rõ, brief, duyệt danh sách chạm, vẽ, ghi, soát, bàn giao. Có cổng chặn ghi code khi danh sách chạm chưa duyệt. |
| App mới | `BoxFox-App/.../views/Design.tsx` | Chỉ liệt kê run và các mục canvas ở dạng đọc. Ghi rõ "editing the canvas from the app is not available yet". |
| Trình duyệt trong app | `BoxFox-App/apps/desktop/src/browser/` | Có điều khiển trang qua CDP, đọc cây trợ năng, chọn phần tử, lớp phủ con trỏ agent. |

**Khoảng cách chính.** Canvas hiện tại vẽ **card mô tả** giao diện. Yêu cầu mới cần **giao diện thật** chép từ app của người dùng. Phần toán pan/zoom, phần phát lại và con trỏ dùng lại được. Phần nội dung của frame phải làm mới.

## 3. Nghiên cứu

- **Stitch** (theo blog bên thứ ba, chưa có nguồn chính thức): bản tháng 3/2026 là canvas vô hạn có Design Agent và Agent Manager chạy nhiều hướng thiết kế song song. Có `DESIGN.md` lưu quy tắc thiết kế, đã mở đặc tả nháp tháng 4/2026. Có máy chủ MCP để agent code đọc thiết kế. Bản tháng 5/2026 phát trực tiếp việc agent làm lên canvas. Stitch sinh màn hình mới từ prompt. **BoxFox khác ở chỗ bắt đầu từ app thật của người dùng** và nối tới code thật.
- **tldraw**: từ bản 4.0, chạy production cần khóa license, không có khóa thì trình soạn ngừng hiển thị sau 5 giây. Một trang đánh giá ghi giá khoảng 6.000 USD mỗi năm (chưa xác minh). Không phù hợp.
- **React Flow (xyflow)**: theo trí nhớ của mình là MIT, chưa kiểm lại trong phiên này.
- **rrweb-snapshot**: MIT. Chụp DOM thành cấu trúc tuần tự hóa được và dựng lại được, tự đổi đường dẫn tương đối thành tuyệt đối. Snyk xếp mức bảo trì là không còn hoạt động.

**Lựa chọn nền canvas.** Dùng lại lõi canvas của chính BoxFox (`geometry.ts`, `scene.ts`, `playback.ts` là TypeScript thuần, không phụ thuộc DOM) và chuyển sang BoxFox-App. Đây là code của owner, không phải code ZCode, nên không vướng clean room. Không thêm thư viện canvas ngoài.

## 4. Thiết kế

### 4.1 Frame là gì

```
Canvas (thế giới pan/zoom)
 ├─ Frame "1. Order Queue"        390×auto   iframe srcdoc, sandbox
 ├─ Frame "2. Order Detail"       390×auto
 ├─ Frame "3. Intervention Form"  390×auto
 └─ Lớp phủ: con trỏ agent, viền chọn, lớp tối, ghi chú   (tọa độ thế giới)
```

- Mỗi frame là một tài liệu HTML tĩnh trong `<iframe srcdoc sandbox>`.
- Dùng iframe chứ không dùng Shadow DOM vì media query, đơn vị viewport và `position: fixed` phải tính theo **chiều rộng của frame** (390 cho di động, 1280 cho desktop). Chỉ iframe làm được điều đó.
- Mỗi phần tử trong frame có thuộc tính `data-bf-id` ổn định, gắn lúc chụp. Agent và bộ phát tham chiếu phần tử bằng id này, không bằng selector dễ vỡ.
- Chiều cao frame tự theo nội dung. Một đoạn mã nhỏ của BoxFox trong iframe đo và báo ra ngoài.

**Cách ly.** HTML trong frame đến từ trang web và từ agent, nên là nội dung không tin cậy.
- Làm sạch trước khi đưa vào: bỏ `<script>`, thuộc tính `on*`, URL `javascript:`, `<iframe>` lồng, form có `action`.
- `sandbox="allow-scripts"` **không** kèm `allow-same-origin`. CSP chỉ cho chạy đoạn mã của BoxFox bằng nonce, chặn mọi kết nối mạng trừ ảnh và font đã lưu cục bộ.
- Đoạn mã của BoxFox trong iframe chỉ làm ba việc: áp thao tác DOM, chạy chuyển động, báo kích thước và vị trí phần tử qua `postMessage`.

### 4.2 Đưa app của người dùng lên canvas

Đây là bước "copy 11 giao diện".

**Đường chính: app đang chạy.**
1. Agent (hoặc người dùng) khởi động dev server của project.
2. Agent lập **danh sách màn hình**: đọc cấu hình router và menu, mở từng đường dẫn trong trình duyệt của BoxFox. Danh sách hiện cho người dùng duyệt, thêm, bớt. Màn hình cần đăng nhập thì người dùng tự đăng nhập trong trình duyệt của app.
3. Với mỗi màn hình, BoxFox chụp qua CDP:
   - bản tuần tự hóa DOM kèm CSS đã gộp và đường dẫn đã đổi thành tuyệt đối;
   - ảnh, font được tải về kho cục bộ của task;
   - một ảnh PNG toàn trang để làm ảnh thu nhỏ và để so sánh sau này;
   - kích thước viewport lúc chụp.
4. Kết quả thành một frame có trạng thái `captured`. Bản chụp gốc được giữ nguyên, mọi sửa đổi nằm ở phiên bản sau.

**Vì sao cách này cho mock sát thật.** Bản chụp mang theo toàn bộ CSS của app. Khi agent thêm một nút mới, nó dùng lại đúng class đã có trong trang, nên nút mới trông giống hệ thống thiết kế của app mà không cần ai mô tả hệ thống đó.

**Đường phụ, làm sau.**
- App không chạy được hoặc không phải web: chụp ảnh màn hình, model nhìn ảnh và dựng lại HTML. Độ sát thấp hơn, frame mang nhãn `reconstructed`.
- Chưa có app (dự án mới): agent sinh frame từ mô tả, dùng `DESIGN.md` nếu có.

**Phương án chụp DOM** chọn ở bước dò D0, giữa ba ứng viên: rrweb-snapshot, bộ tuần tự hóa tự viết tiêm qua CDP, và `Page.captureSnapshot` (MHTML). Tiêu chí: độ sát so với ảnh chụp, kích thước, có gắn được `data-bf-id` không.

### 4.3 Thao tác mock: giao thức `boxfox.mock.v1`

Agent không gửi lại cả trang. Nó gửi các thao tác nhỏ có địa chỉ.

| Thao tác | Tham số chính | Ý nghĩa |
|---|---|---|
| `frame.create` | `title`, `width`, `html?`, `from?` | Tạo frame trống, hoặc nhân bản một frame có sẵn. |
| `frame.capture` | `url` hoặc `route` | Chụp một màn hình thật thành frame. |
| `node.insert` | `frame`, `anchor` (id), `position` (`before` / `after` / `append` / `prepend`), `html` | Chèn một khối mới. |
| `node.replace` | `frame`, `node`, `html` | Thay một khối. |
| `node.remove` | `frame`, `node` | Gỡ một khối. |
| `node.text` | `frame`, `node`, `text` | Đổi chữ. |
| `node.attrs` | `frame`, `node`, `class?`, `style?`, `attrs?` | Đổi kiểu hoặc thuộc tính. |
| `frame.regenerate` | `frame`, `html` | Dựng lại cả frame. Chỉ dùng cho thay đổi cấu trúc lớn. |
| `frame.resize`, `frame.move`, `frame.rename`, `frame.remove` | | Quản lý frame. |

Quy tắc:
- Backend là nơi áp thao tác và giữ phiên bản. Mỗi lô thao tác tạo một phiên bản mới của frame, kèm ai làm và từ lượt nào.
- Thao tác tham chiếu id không tồn tại thì bị từ chối kèm danh sách id gần nhất. Không đoán.
- HTML trong thao tác được làm sạch như mục 4.1 và được gắn `data-bf-id` mới cho phần tử mới.
- `frame.regenerate` được bộ phát so với bản cũ (morph DOM) để chỉ phần thật sự đổi mới có chuyển động.

**Công cụ cho agent** (đi qua MCP, nên Claude Code, Codex, Antigravity, OpenCode đều dùng được):

| Công cụ | Trả về |
|---|---|
| `mock_frames()` | Danh sách frame: id, tên, trạng thái, phiên bản. |
| `mock_outline(frame, node?, depth?)` | **Dàn ý** gọn của DOM: id, thẻ, vai trò, chữ rút gọn. Không trả cả HTML, để tiết kiệm token. |
| `mock_read(frame, node)` | HTML của đúng một khối. |
| `mock_capture(route)` | Chụp một màn hình thật. |
| `mock_edit(ops[])` | Áp một lô thao tác. |
| `mock_ask(question, frames[], options?)` | Dừng lại và hỏi người dùng, kèm frame liên quan. |
| `mock_screenshot(frame, node?)` | Ảnh của frame hoặc một khối, để agent tự kiểm bằng mắt. |

### 4.4 Luồng mock, xác nhận, rồi mới sửa code

```
yêu cầu ──> chụp màn hình ──> sửa mock ──> hỏi "đúng chưa?" ──┬─ chưa ──> sửa mock (lặp)
                                                             └─ đúng ──> đặc tả đã duyệt
                                                                              │
                                    so mock với màn hình thật <── sửa code thật
```

Một **đề xuất mock** đi qua các trạng thái:

`capturing → drafting → awaiting_owner → approved → implementing → verifying → done`, và có thể rẽ sang `rejected`.

**Ví dụ theo lời owner.** App có 11 màn hình. Người dùng nói "thêm A".
1. Agent chụp 11 màn hình (hoặc chỉ những màn hình liên quan, người dùng duyệt danh sách).
2. Agent nhân bản các frame bị ảnh hưởng thành bản mock, thêm A vào đó. Người dùng thấy con trỏ agent làm việc.
3. Thẻ hỏi hiện trong chat và trên canvas: "Mình đã thêm A ở màn hình 3 và 7. Đúng ý chưa?" kèm ba nút: Đúng rồi, Sửa lại, Bỏ.
4. Người dùng bấm vào một phần tử trong frame và ghi chú "nút này phải ở bên trái". Agent sửa mock. Lặp lại.
5. Người dùng bấm Đúng rồi. Lúc này mới có **đặc tả đã duyệt**.
6. Một task code bình thường bắt đầu, nhận đặc tả làm đầu vào.
7. Code xong, BoxFox chụp lại màn hình thật và đặt cạnh mock để so.

**Quy tắc cứng.**
- Mock nằm trong kho của task (`<profile>/design/<task>/`). Không có đường nào để thao tác mock ghi vào repo.
- Trước khi có đặc tả đã duyệt, agent trong luồng này không được sửa file giao diện của project. Đây là cùng ý với cổng "danh sách chạm chưa duyệt thì không ghi" đã có trong `design_runtime.py`.
- Chỉ hành động của người dùng mới tính là duyệt. Lời agent nói "người dùng đã đồng ý" không có giá trị.

**Đặc tả đã duyệt gồm:**
- HTML trước và sau của từng frame bị đổi, kèm mã băm.
- Danh sách thay đổi bằng lời, rút từ nhật ký thao tác ("thêm nút Export vào đầu trang màn hình 3").
- Ảnh trước và sau.
- Ghi chú của người dùng.
- Gợi ý vị trí code: với mỗi khối bị đổi, đường dẫn component nguồn nếu tìm được. Trình duyệt trong app đã có phần đọc thông tin phần tử; ở bản dev của React có thể lấy vị trí nguồn. Không tìm được thì để trống, không đoán.

**So mock với thật sau khi code.**
- Chụp lại đúng màn hình đó.
- So cấu trúc: phần tử mới trong mock có mặt trong trang thật không, chữ có khớp không.
- So ảnh: vùng khác biệt được tô lên.
- Kết quả là một mục bằng chứng trong báo cáo cuối: "màn hình 3: khớp", "màn hình 7: nút lệch vị trí".
- Frame thật mới được đặt cạnh frame mock trên canvas.

Mock là **gợi ý hướng đi**, không phải yêu cầu khớp từng điểm ảnh. Ngưỡng so ảnh vì thế chỉ để chỉ chỗ khác, không để chặn.

### 4.5 Bộ phát: từ sự kiện thật đến chuyển động

Nguyên tắc giữ từ bộ phát hiện có: **chỉ diễn lại việc đã thật sự xảy ra**, mọi thời lượng có trần, kết thúc đúng trạng thái thật, tôn trọng cài đặt giảm chuyển động, người dùng chạm vào là nhảy về trạng thái thật.

**Ánh xạ sự kiện.** Tên bên trái theo bản mô tả của owner.

| Sự kiện | Nguồn thật | Hiển thị |
|---|---|---|
| `agent_started` | Agent con nhận việc trên một frame. | Con trỏ hiện ở mép frame. Frame bỏ lớp tối. |
| `cursor_move` | Agent bắt đầu gọi `mock_outline`, `mock_read` hoặc `mock_edit` có `anchor`. | Con trỏ đi tới khối đích. |
| `element_focus` | Tham số `frame` và `node` của lời gọi công cụ đã rõ, dù HTML còn đang được sinh. | Viền tím quanh khối. Vệt sáng "đang sinh". |
| `element_create` | `node.insert` đã áp. | Khung rỗng mở ra, các khối bên dưới dịch xuống. |
| `content_update` | Cùng thao tác, phần nội dung. Hoặc `node.text`, `node.replace`. | Nội dung hiện theo nhóm. |
| `layout_update` | `node.attrs`, `frame.resize`, hoặc hệ quả của chèn và gỡ. | Dịch chuyển mượt (FLIP). |
| `frame_regenerate` | `frame.regenerate`. | Viền quanh cả frame, lớp tối, phần đổi hiện lại dần. |
| `element_complete` | Lô thao tác đã áp xong. | Viền tắt. |
| `agent_completed` | Agent con kết thúc. | Con trỏ mờ dần. |

**Điểm quan trọng về tính thật.** Claude Code chạy với `--include-partial-messages`, nên BoxFox nhận được tham số của lời gọi công cụ **khi nó còn đang được sinh**. Vì vậy `element_focus` có thể hiện đúng lúc agent bắt đầu viết khối đó, và vệt "đang sinh" kéo dài đúng bằng thời gian model thật sự sinh HTML. Khoảng dừng của con trỏ là thời gian làm việc thật, không phải thời gian bịa. Với CLI không phát tham số từng phần, `element_focus` hiện lúc lời gọi hoàn tất và có một khoảng dừng tối thiểu ngắn.

**Trình tự dựng một khối mới** (theo mục 5 và 6 của bản mô tả):
1. Con trỏ tới vị trí chèn.
2. Viền hiện.
3. Chèn khối thật vào DOM với chiều cao 0 và nội dung trong suốt. Vì là DOM thật, trình duyệt tự tính lại bố cục.
4. Chiều cao mở ra tới kích thước thật. Các khối bên dưới dịch xuống nhờ FLIP. Frame cao lên theo.
5. Con của khối hiện lần lượt theo thứ tự tài liệu, theo nhóm: cấu trúc trước, chữ và biểu tượng sau, màu nền và viền cuối cùng.
6. Viền tắt, con trỏ đi tiếp.

Không gõ từng ký tự cho mọi dòng. Chỉ tiêu đề chính dùng hiệu ứng chữ chạy.

**Thông số** lấy theo bảng của owner:

| Thành phần | Thời lượng |
|---|---|
| Con trỏ đi giữa hai vùng gần | 250–700 ms |
| Viền chọn hiện | 150–250 ms |
| Khối hiện dần | 200–400 ms |
| Mở rộng vùng chứa | 250–500 ms |
| Dịch chuyển bố cục | 250–450 ms |
| Một nhóm nội dung | 150–350 ms |
| Lớp tối | 200–350 ms |

Easing kiểu ease-out. Không dùng hiệu ứng bay vào, xoay, phóng to mạnh.

**Bắt kịp.** Nếu thao tác đến nhanh hơn tốc độ phát, hàng chờ được nén: mỗi frame có trần tổng thời lượng, vượt trần thì các bước giữa được rút ngắn, bước cuối giữ nguyên. Không bao giờ để hình ảnh chậm hơn thực tế quá vài giây.

**Nhiều agent.** Mỗi agent con có id, màu và nhãn riêng. Mỗi frame có **khóa**: một lúc chỉ một agent sửa một frame. Mỗi sự kiện mang id agent. Các frame chạy song song độc lập.

**Con trỏ.** Mũi tên nhỏ kèm nhãn viên thuốc. Nằm ở lớp phủ của canvas, tọa độ thế giới, tự co theo `1/zoom` để giữ kích thước (điều `AgentCursor.tsx` đang làm). Vị trí đích lấy từ hình chữ nhật của phần tử do đoạn mã trong iframe báo ra, đổi sang tọa độ thế giới.

**Trạng thái frame nhìn một cái là biết:** đang sửa (sáng, có viền và con trỏ), đang chờ (phủ tối nhẹ), đã xong (bình thường), cần người dùng xem (chấm nhắc ở tiêu đề).

### 4.6 Bố cục màn hình

- Canvas chiếm cả vùng làm việc, mở từ workbench hoặc bằng lệnh `/canvas`.
- Khung chat thu gọn được ở bên trái, như ảnh chụp owner gửi.
- Thanh công cụ dọc bên phải: chọn, kéo canvas, chọn vùng, bút ghi chú, bình luận, chèn ảnh.
- Góc dưới: undo, redo, mức zoom.
- Góc trên: Export (HTML, PNG), và nút duyệt đề xuất.
- Tiêu đề frame: tên, nhãn trạng thái (`Captured`, `Mock v3`, `Approved`, `Implemented`), nhãn agent khi đang được sửa.
- Bấm một phần tử trong frame: viền chọn, menu "Ask agent to change this", ô ghi chú.

### 4.7 Hiệu năng

- Pan và zoom chỉ đổi `transform` của lớp thế giới.
- Frame ngoài màn hình hoặc ở mức zoom nhỏ được thay bằng **ảnh thu nhỏ**. Chỉ giữ một số iframe sống cùng lúc (ngưỡng chọn sau khi đo ở D0).
- Frame đang được agent sửa luôn là iframe sống.

## 5. Dữ liệu và file

**Kho của task:**
```
<profile>/design/<task>/
  frames/<frameId>/v0001.html … vNNNN.html
  frames/<frameId>/shots/*.png
  assets/<hash>.<ext>
  proposals/<id>.json
  ops.jsonl
```

**Repo này (backend):**

| File | Việc |
|---|---|
| `design_mock/store.py` (mới) | Frame, phiên bản, đề xuất, nhật ký thao tác. |
| `design_mock/ops.py` (mới) | Kiểm và áp thao tác, gắn id, làm sạch HTML. |
| `design_mock/capture.py` (mới) | Điều phối chụp qua trình duyệt của app. |
| `design_mock/compare.py` (mới) | So cấu trúc và so ảnh giữa mock và thật. |
| `design_mock/tools.py` (mới) | Bảy công cụ ở mục 4.3, đăng ký vào máy chủ MCP của BoxFox. |
| `api/` | Route đọc frame, đề xuất, và luồng sự kiện `design_mock`. |
| `host_ports.py` | Cổng cho dịch vụ này. |

Dịch vụ này **không** nằm trong `runtime.py` hay `design_runtime.py`. Nó độc lập với engine, để CLI nào cũng dùng được và để việc thiết kế lại agent native không ảnh hưởng tới nó.

**BoxFox-App (UI):**

| File | Việc |
|---|---|
| `packages/protocol/src/design.ts` (mới) | Kiểu frame, thao tác, sự kiện, đề xuất. |
| `packages/ui/src/lib/canvas/` (mới, chuyển từ app cũ) | Hình học, pan/zoom, lập kế hoạch phát. |
| `packages/ui/src/components/canvas/CanvasWorkspace.tsx` (mới) | Khung không gian làm việc. |
| `.../canvas/FrameNode.tsx` (mới) | iframe, ảnh thu nhỏ, tiêu đề, trạng thái. |
| `.../canvas/frameRuntime.ts` (mới) | Đoạn mã chạy trong iframe. |
| `.../canvas/AgentCursorLayer.tsx` (mới) | Con trỏ, viền, lớp tối. |
| `.../canvas/player.ts` (mới) | Hàng chờ sự kiện thành bước chuyển động. |
| `.../canvas/ProposalCard.tsx` (mới) | Thẻ hỏi và duyệt. |
| `apps/desktop/src/browser/` | Thêm lệnh chụp DOM. |

## 6. Các giai đoạn

### D0. Bước dò (2 đến 3 ngày)

| Câu hỏi | Cách kiểm |
|---|---|
| Phương án chụp DOM nào sát nhất? | Chụp 3 trang thật của một project mẫu bằng ba phương án, so với ảnh chụp. |
| iframe có `sandbox` và CSP chạy được đoạn mã của BoxFox và chặn được mã lạ không? | Thử với HTML có chèn script. |
| 12 frame cùng lúc có mượt không? Bao nhiêu iframe sống là vừa? | Đo tốc độ khung hình khi pan và zoom. |
| Claude Code có phát tham số công cụ từng phần đủ sớm để hiện `element_focus` không? | Ghi luồng sự kiện của một lời gọi công cụ dài. |
| Có lấy được vị trí component nguồn từ phần tử DOM ở bản dev không? | Thử trên một app React và một app Vue. |

**Đầu ra:** `docs/plan/D0-canvas-probe-evidence.md` và quyết định cho từng dòng.

### D1. Canvas và frame tĩnh
Chuyển lõi canvas sang BoxFox-App. Frame từ file HTML, pan, zoom, ảnh thu nhỏ, chọn, di chuyển, export.
**Nghiệm thu:** mở 11 file HTML mẫu thành 11 frame, pan và zoom mượt, export PNG từng frame.

### D2. Chụp app của người dùng
Danh sách màn hình, luồng duyệt, chụp qua CDP, gắn `data-bf-id`, lưu tài nguyên.
**Nghiệm thu:** từ một project mẫu đang chạy, chụp được đủ danh sách màn hình thành frame. Mỗi frame so với ảnh chụp thật không lệch quá ngưỡng đặt ở D0.

### D3. Thao tác mock và công cụ cho agent
Giao thức, kho phiên bản, bảy công cụ MCP. Áp thao tác chưa có chuyển động. Undo theo phiên bản.
**Nghiệm thu:** một agent CLI thêm được một khối vào một frame qua `mock_edit`, id sai bị từ chối đúng cách, HTML có script bị làm sạch. Test pytest cho từng thao tác.

### D4. Bộ phát
Con trỏ, viền, dựng dần, dịch chuyển bố cục, tái tạo frame, nhiều agent, bắt kịp, giảm chuyển động, bỏ qua. Có kịch bản thử không cần LLM.
**Nghiệm thu:** mười tiêu chí ở mục 11 của bản mô tả của owner. Thêm: tắt hiệu ứng thì trạng thái cuối giống hệt.

### D5. Vòng hỏi và duyệt
Thẻ đề xuất, ghi chú trên phần tử, ba nút, lặp sửa. Lệnh `/mock`.
**Nghiệm thu:** chạy trọn ví dụ "thêm A" tới bước duyệt. Trước khi duyệt, thử ghi file giao diện của project bị chặn.

### D6. Từ mock sang code và so lại
Đặc tả đã duyệt, bàn giao cho task code, chụp lại, so cấu trúc và ảnh, mục bằng chứng.
**Nghiệm thu:** sau khi code, canvas hiện frame thật cạnh frame mock và báo cáo liệt kê màn hình nào khớp.

### D7. Mở rộng
Dựng lại từ ảnh cho app không phải web. Sinh frame mới từ mô tả. Nhập `DESIGN.md`. Nhiều phương án cho một frame.

## 7. Rủi ro

| Rủi ro | Cách giảm |
|---|---|
| Chụp không sát: canvas, WebGL, iframe khác nguồn, font. | Ảnh PNG làm phương án dự phòng cho vùng không chụp được. Ghi rõ vùng nào là ảnh. |
| Trang cần đăng nhập hoặc dữ liệu. | Người dùng đăng nhập trong trình duyệt của app. Chụp đúng thứ đang thấy. |
| HTML lớn làm tốn token. | Agent làm việc qua dàn ý và đọc từng khối. |
| Nội dung trang chứa chỉ dẫn độc cho agent. | Nội dung chụp mang nhãn không tin cậy và được đưa cho agent như dữ liệu. |
| Dữ liệu cá nhân trong bản chụp. | Lưu cục bộ trong kho của task. Không đưa lên Git. Export là hành động có chủ ý của người dùng. |
| Hiệu ứng làm chậm việc. | Trần thời lượng, bắt kịp, nút bỏ qua. |
| Mock không khả thi khi code. | Bước so lại báo chỗ lệch. Mock là hướng đi, không phải cam kết từng điểm ảnh. |
| Việc đang dở trên nhánh `design/ui` bị bỏ phí. | Phần toán phát lại được chuyển sang app mới. Owner quyết định số phận của phần còn lại (Q1). |

## 8. Câu hỏi cần owner chốt

| # | Câu hỏi | Đề xuất |
|---|---|---|
| Q1 | Làm ở BoxFox-App hay tiếp tục ở `frontend/` cũ, nơi đang có 2.000 dòng chưa commit? | BoxFox-App. Chuyển phần thư viện thuần sang. Commit phần dở trên nhánh cũ để không mất. |
| Q2 | Frame là HTML thật trong iframe, thay cho card vẽ hiện tại? | Có. Không có cách khác để chép giao diện thật. Card vẽ vẫn giữ cho sơ đồ và ghi chú. |
| Q3 | Màu con trỏ agent: tím như Stitch, hay màu riêng của BoxFox, hay màu theo hãng CLI? | Màu riêng của BoxFox cho agent chính, màu theo hãng khi nhiều CLI cùng làm. Tránh giống hệt Stitch. |
| Q4 | Phiên bản đầu chỉ hỗ trợ app web chạy được ở máy? | Có. App di động và desktop gốc để D7. |
| Q5 | Chế độ `/design` bảy pha hiện có: giữ, hay thay bằng luồng mới? | Luồng mới là dịch vụ riêng. Chế độ cũ giữ nguyên cho tới khi quyết định về agent native. |
| Q6 | Khi nào agent tự đề nghị làm mock trước? | Khi yêu cầu chạm giao diện và ảnh hưởng từ hai màn hình trở lên, agent hỏi một lần. Người dùng có thể tắt. |

## 9. Nguồn

- Video của owner: đã tách khung hình và xem trực tiếp.
- Code BoxFox: các file nêu ở mục 2, đã đọc phần đầu và danh sách hàm.
- Stitch: blog bên thứ ba (danh sách link ở cuối phiên chat). Chưa có nguồn chính thức của Google.
- tldraw: trang license và ghi chú phát hành của tldraw qua kết quả tìm kiếm.
- rrweb-snapshot: trang npm và Snyk qua kết quả tìm kiếm.
- React Flow MIT: theo trí nhớ, chưa kiểm.
