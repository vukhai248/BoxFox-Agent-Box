# Kế hoạch: Visual linh hoạt, mềm mại, rẻ (style, bố cục, chuyển động, chi phí)

Viết 2026-11-29 (Claude), sửa lại cùng ngày theo các góp ý của owner:
- "hình rất cứng"
- "chỉ vẽ khi lời khó diễn tả hoặc user yêu cầu"
- "hình bị một khuôn, sao không vẽ dọc như paper"
- "viên thuốc hay khối vuông chỉ là style để dùng lại; hình vẽ phải linh hoạt; tối ưu thời gian và token"

Trạng thái: **chờ owner duyệt bản sửa này** (mục 9).
Repo app: `D:\create\BoxFox-App-canvas` (`packages/ui`, `apps/desktop`); backend: `D:\create\BoxFox-Agent-Box\backend`.
Code: giao agy Gemini 4 Neon (high, lên xhigh nếu high không làm được). Claude làm mẫu thiết kế, review, kiểm live, commit
neo mỗi giai đoạn.

---

## 1. Ý chính (đọc phần này là đủ)

Một hình gồm **ba lớp tách rời**. Hiện nay cả ba lớp đều do agent tự viết bằng tay, nên vừa cứng, vừa một khuôn, vừa tốn.

| Lớp | Là gì | Ai quyết | Sau khi sửa |
|---|---|---|---|
| **Style** | Hình dạng khối (viên thuốc, khối vuông bo góc kiểu Claude web, trụ DB, tròn…), màu theo loại, đường nối, nhãn, chú giải | **Runtime cung cấp sẵn** thành component | Agent chỉ ghi `class` hoặc `data-*`. Không phải viết CSS, nên ít token hơn và đẹp đều |
| **Bố cục** | Ngang, dọc từ dưới lên, lưới, lồng nhau, cột song song, sequence, ma trận… | **Agent tự chọn** theo chủ đề | Không có khuôn bắt buộc. Guide chỉ **gợi ý** cách chuyên gia hay vẽ, có ví dụ nhiều kiểu |
| **Chuyển động** | Xuất hiện, đổi tab, hover, chấm chạy, chiều cao khung | **Runtime lo hết** | Mượt mặc định cho cả hình cũ lẫn mới |

**Viên thuốc chỉ còn là một style trong thư viện**, không phải khuôn. Agent có thể dùng khối vuông, trụ, hình tròn, hoặc tự
vẽ SVG tùy ý khi component không đủ.

**Tiết kiệm token và thời gian** đến từ chính việc tách lớp:
- Agent không viết lại CSS, chuyển động, tọa độ, nhãn và mũi tên.
- Trình duyệt tự xếp bố cục (flex/grid), nên agent không phải tính tọa độ.
- Guide ngắn, đọc một lần cho cả task.

---

## 2. Hiện trạng (đã đo)

### 2.1 Chuyển động: 17 hình vẽ sáng nay (Haiku, Codex, Antigravity)
| Kỹ thuật | Số hình có |
|---|---|
| Hiệu ứng xuất hiện (`@keyframes`) | **0/17** |
| `transition` khi đổi trạng thái | 3/17 (đều của Antigravity) |
| Chấm chạy | 5/17, **0/5** có tăng/giảm tốc |
| Đổi view bằng `display:none` (khung giật) | 6/17. Ví dụ RAG: thẻ cao 719 → 545 px, mọi thứ bên dưới nhảy 174 px |
| Hover khi bấm được | 4/9 |
| Bóng, độ sâu | 0/17 |
| Theo cài đặt "Reduce motion" của app | 0/17 (chỉ 5 hình theo cài đặt của hệ điều hành) |
| Biểu đồ có animation | Codex **tắt hẳn** (`animation:false`) |

### 2.2 Một khuôn mẫu
- **Transformer:** vẽ thành sơ đồ mạng nằm ngang. Hình gốc trong paper "Attention Is All You Need" (và cách Claude web vẽ,
  xem ảnh owner gửi) là cột xếp tầng **từ dưới lên**: khối tô màu theo loại, residual nét đứt vòng bên cạnh, "× 6", có
  chú giải.
- **KV cache (Haiku):** hai hàng viên thuốc. Điều cần thấy là ma trận K/V lớn thêm một hàng ở mỗi bước decode.
- **OAuth (Haiku):** chọn đúng dạng sequence diagram nhưng vẫn mang style viên thuốc và chữ mono.
- **Nguyên nhân:** `_DIAGRAM_RECIPE` mô tả **một** kiểu (viên thuốc 170–210 px, tab, nối ngang). Guide chỉ có **một** ví dụ
  sơ đồ (`EXAMPLE_ARCH_TABS`, MCP 3 tab). Agent chép mẫu duy nhất đó.

### 2.3 Chi phí: bộ test 12 câu đang chạy, số liệu tới giờ
| | Haiku | Codex Sol Medium | Antigravity Neon Medium |
|---|---|---|---|
| Code mỗi hình | 1,3–7,2 KB | 2–10 KB | **11–25 KB** |
| Token ra mỗi câu có hình | 3–19k (phần chữ dài) | 1,2–8,4k | 6–18k |
| Thời gian mỗi câu có hình | 26–95 s | 62–131 s | 62–144 s |
| Đọc guide | Mỗi câu | Mỗi câu | Mỗi câu |

- Guide topic `diagram` dài **13,9 KB** (≈ 4k token), bị đọc lại ở **mọi** câu. Riêng ví dụ MCP đã chiếm 8,5 KB.
- Codex còn tốn 130–720k token vào mỗi câu (phần lớn có cache), do prompt và plugin riêng của Codex. Phần này ngoài tầm của
  BoxFox, không xử lý.

### 2.4 Các lỗi khác đã thấy
- **Hình sai kỹ thuật:** Transformer của Haiku thiếu Add & Norm sau FFN ở nhánh encoder.
- **Lỗi bố cục lặp lại qua 4 đợt sửa** (chữ tràn, đường cắt nhãn, khoảng trống thừa), vì agent tự tính tọa độ.
- **Quy tắc vẽ theo chủ đề, không theo độ khó:** câu giá GPU chỉ là một phép tính vẫn bị vẽ; câu causal mask (cần ma trận nhất)
  thì Haiku lại không vẽ.
- **Ép trả lời 2–4 câu sau hình:** đi ngược ý owner là phải giải thích kỹ cho user.
- **Câu hỏi tiếp tạo hình mới** thay vì sửa hình cũ (Haiku).

---

## 3. Thiết kế đích

### 3.1 Lớp style: thư viện component (runtime cung cấp, agent dùng lại)

**Hình dạng khối** (`data-shape`, agent chọn tùy ý, trộn được trong một hình):

| Shape | Trông thế nào | Hợp cho |
|---|---|---|
| `block` (**mặc định**) | Khối chữ nhật bo 6–8, viền 1 px, nền tô nhạt theo loại, tiêu đề 13,5/600 và dòng phụ 11,5. **Kiểu Claude web** | Bước tính toán, layer, module, gần như mọi thứ |
| `pill` | Viên thuốc (bo bằng nửa chiều cao) | Dịch vụ, tác nhân, điểm vào/ra |
| `cylinder` | Trụ | Database, storage, cache |
| `circle` | Tròn | Trạng thái (state machine), sự kiện |
| `actor` | Khối có icon người hoặc thiết bị ở trên | Người dùng, client trong sequence |
| `note` | Khối viền đứt, chữ nhỏ | Ghi chú, điều kiện |
| `chip` | Nhãn nhỏ | Nhãn trên đường, cổng, kích thước tensor |

**Màu theo loại** (`data-kind`), một bảng màu dùng chung cho mọi kiểu hình, có bản sáng và tối:

| Kind | Dùng cho | Gợi ý màu (tối) |
|---|---|---|
| `io` | Đầu vào/ra, dữ liệu | Xám trung tính |
| `compute` | Attention, xử lý chính | Tím |
| `transform` | FFN, biến đổi, mã hóa | Xanh lá |
| `service` | Dịch vụ, API, máy chủ | Xanh dương |
| `store` | DB, cache, hàng đợi | Hổ phách |
| `security` | Auth, firewall, ranh giới tin cậy | Đỏ nhạt |
| `focus` | Thành phần đang nói tới | Màu nhấn của app |

**Chú giải** tự sinh từ các `data-kind` có trong hình (như hàng "Attention · Feed-forward · Đầu vào/ra" trong ảnh Claude web).
Agent không phải viết.

**Đường nối:** nét liền mảnh, hoặc chấm tròn khi muốn thể hiện luồng; góc bo r = 10–12; mũi tên chữ V nhỏ. Nhãn là `chip`
tự co, đặt giữa đoạn dài nhất, tự né viền nhóm, và nằm phía trên đường khi đoạn quá ngắn. Kiểu `skip` cho residual: nét
đứt vòng bên cạnh.

**Nhóm:** khung viền đứt bo 12, nền phủ rất nhẹ, nhãn góc trên trái (ví dụ "Encoder layer × 6"). Tự bao nội dung bên
trong vì bố cục do trình duyệt tính.

**Chữ:** sans cho chữ thường. Mono **chỉ** cho mã, cổng, kích thước tensor (`:443`, `[B,T,D]`, `512 → 2048`).

### 3.2 Lớp bố cục: tự do, có sẵn công cụ xếp
**Cách làm chính: khối là HTML, trình duyệt tự xếp, runtime vẽ đường nối lên trên.**
- Khối là thẻ HTML: `div` có class `bf-node`.
- Bố cục dùng flex/grid qua các class dựng sẵn:
  - `bf-row`: hàng ngang.
  - `bf-col`: cột dọc; `data-dir="up"` để xếp từ dưới lên như paper.
  - `bf-grid`: lưới.
  - `bf-group`: nhóm có khung, lồng được vào nhau.
  - `bf-lanes`: các cột song song.
- Đường nối khai báo trên khối, ví dụ `data-to="ffn"` hoặc `data-to="dec:K, V"`. Runtime vẽ chúng trong một lớp SVG phủ
  lên và vẽ lại khi kích thước đổi.

**Vì sao chọn cách này:**
- **Linh hoạt:** bất kỳ bố cục nào CSS làm được (ngang, dọc, lưới, lồng, hai cột encoder/decoder…).
- **Hết lỗi chữ tràn và khoảng trống thừa:** khối tự co theo chữ, khung tự bao nội dung.
- **Ít token:** không có tọa độ. Một encoder layer khoảng 15 dòng, xem ví dụ dưới.
- **Co theo khung chat hẹp:** bố cục tự xuống dòng.

**Các bố cục đặc thù có component riêng** (runtime tự xếp, agent chỉ khai báo):
- `bf-seq`: sequence diagram. Các bên tham gia ở hàng đầu, mỗi bên có đường đời; thông điệp đánh số đi từ trên xuống; có hộp
  ghi chú và khung `alt`.
- `bf-matrix`: lưới ô có nhãn hàng/cột, tô màu theo giá trị, rê chuột hiện số, thanh trượt "bước" (ví dụ KV cache lớn
  dần, causal mask).
- `bf-tensor`: khối chữ nhật tỉ lệ theo kích thước, ghi `[B,T,D]`, mũi tên biến đổi (chia head, reshape).

**SVG vẽ tay vẫn được phép** cho hình mà component không làm được: đường cong, minh họa, hình học, đồ thị hàm. Class style và
màu theo loại dùng được cả trong SVG. Runtime có thêm hàm `bf.path(points)` để vẽ đường bo góc.

**Ví dụ: một encoder layer kiểu paper (≈ 0,9 KB):**
```html
<div class="bf-group" data-label="Encoder layer × 6">
  <div class="bf-col" data-dir="up">
    <div class="bf-node" data-kind="io" id="in">Layer input<small>[B, T, 512]</small></div>
    <div class="bf-node" data-kind="compute" id="mha" data-to="an1">Multi-head attention<small>8 heads · d_k 64</small></div>
    <div class="bf-node" data-kind="io" id="an1" data-to="ffn">Add &amp; norm</div>
    <div class="bf-node" data-kind="transform" id="ffn" data-to="an2">Feed-forward<small>512 → 2048 → 512</small></div>
    <div class="bf-node" data-kind="io" id="an2" data-to="out">Add &amp; norm</div>
    <div class="bf-node" data-kind="io" id="out">Layer output</div>
  </div>
  <i data-edge="in>mha"></i><i data-edge="in>an1" data-style="skip"></i><i data-edge="an1>an2" data-style="skip"></i>
</div>
```

### 3.3 Gợi ý chọn bố cục theo chủ đề (không bắt buộc)
Guide đưa bảng này để agent tham khảo. Agent được phép trộn hoặc tự sáng tạo. Với hình đã có dạng kinh điển (hình
Transformer trong paper, sequence OAuth…), nên theo bố cục kinh điển vì người đọc đã quen.

| Chủ đề | Bố cục hay dùng | Ví dụ |
|---|---|---|
| Kiến trúc mạng neural, chồng giao thức, các tầng phần mềm | Cột từ dưới lên, residual bên cạnh, nhóm "× N" | Transformer, ResNet, OSI |
| Giao thức, gọi API, xác thực | Sequence (`bf-seq`) | OAuth PKCE, TLS, thanh toán |
| Luồng xử lý, vòng lặp agent | Hàng ngang, vòng quay lại | RAG, agentic RAG, CI/CD |
| Máy, mạng, ranh giới bảo mật | Nhóm lồng nhau (VPC → subnet), nhãn cổng | MCP trên EC2, hệ thống chat |
| Mask, attention, bố cục bộ nhớ | Ma trận (`bf-matrix`), có thanh trượt bước | Causal mask, KV cache |
| Kích thước dữ liệu, chia head | Khối tensor (`bf-tensor`) | D = 512 → 8 × 64 |
| Trạng thái | Nút tròn, mũi tên cong | Vòng đời đơn hàng |
| Phân cấp | Cây từ trên xuống | Cấu trúc repo |
| Mốc thời gian | Trục ngang | Lịch sử phiên bản |
| So sánh phương án | Các cột song song cùng cấu trúc (`bf-lanes`) hoặc tab | 1 EC2 so với nhiều EC2 |

**Một hay nhiều hình:** khi giải thích theo từng phần (như Claude web vẽ lần lượt đầu vào → attention → multi-head → layer), được
vẽ **2–4 hình nhỏ xen kẽ với lời giải thích**, mỗi hình một ý. Tab chỉ dùng cho các phương án thay thế nhau.

### 3.4 Lớp chuyển động (runtime lo, không đổi so với bản trước)
| Sự kiện | Thông số |
|---|---|
| Khung xuất hiện | 240 ms, mờ → rõ, nhích lên 6 px; khung chờ shimmer mờ dần 180 ms |
| Khung đổi chiều cao | Chuyển dần 240 ms; giảm chuyển động thì đổi tức thì |
| Nội dung xuất hiện | Theo thứ tự đọc (nhóm → khối → đường → nhãn → chấm chạy), mỗi khối 320 ms, cách nhau 40–45 ms, tổng ≤ 700 ms |
| Đổi tab | View cũ mờ 120 ms, view mới 200 ms + nhích 4 px; nền chọn trượt 240 ms; **chiều cao giữ nguyên** |
| Hover | 120 ms: viền sáng, nhích 1 px; con trỏ tay chỉ khi bấm được |
| Chọn một khối | 180 ms: phần khác mờ 35%, đường liên quan đổi màu nhấn; ô chi tiết đổi chữ bằng mờ chéo 160 ms |
| Chấm chạy | ~120 px/s (1,2–3,2 s/đoạn), easing `(0.45,0,0.2,1)`, mờ ở hai đầu, nghỉ 15% mỗi vòng; chạy khi hình đang hiện, dừng khi ra khỏi màn hình |
| Biểu đồ | 700 ms easeOutQuart, trễ 35 ms mỗi điểm (tối đa 400 ms); đường `monotone`; tooltip và chú giải theo giao diện app; không cắt điểm cuối |
| Số KPI | Đếm lên 600 ms |
| Giảm chuyển động | Chỉ mờ dần 120 ms; không vòng lặp, không stagger, không đếm số |

Token theo app: 120/180/240 ms; easing `(0.2,0,0,1)`, `(0.05,0.7,0.1,1)`, `(0.3,0,0.8,0.15)`.

### 3.5 Khi nào vẽ và cách trả lời (guide và gợi ý)
- **Vẽ khi user yêu cầu, hoặc khi lời khó theo dõi:**
  - từ 3 thành phần nối với nhau trở lên;
  - có nhánh, vòng lặp hay nhiều tầng;
  - có cấu trúc ma trận hay không gian;
  - chuỗi số mà hình dạng mới là điều quan trọng.
- **Không vẽ khi** vài câu hay một bảng nhỏ là đủ: định nghĩa, một phép tính, so sánh ngắn, câu hỏi về code.
- **Không bao giờ** vẽ bằng ASCII hay mermaid trong markdown thay cho Visual.
- **Phần chữ giải thích đủ sâu** theo câu hỏi và bám theo hình, nhưng không chép lại nhãn trong hình. Bỏ quy tắc "2–4 câu".
- **Hình phải đúng kỹ thuật:** đối chiếu từng thành phần chuẩn trước khi vẽ.
- **Khi user hỏi sâu hơn:** vẽ hình chi tiết của phần đó (hình mới, hoặc view chi tiết), không nhồi thêm chữ vào khối cũ.
  Khi cấu trúc đổi thì sửa hình cũ (`id`, v2).

---

## 4. Mục tiêu chi phí và thời gian

| Mã | Chỉ số | Hiện tại | Mục tiêu |
|---|---|---|---|
| C1 | Code mỗi hình | Antigravity 11–25 KB; Codex 2–10 KB; Haiku 1,3–7,2 KB | Thường ≤ 3 KB, tối đa 6 KB |
| C2 | Guide phải đọc | 13,9 KB mỗi câu (topic `diagram`) | Bảng tra component ≤ 3 KB + một topic bố cục ≤ 1,5 KB. **Đọc một lần mỗi task** khi CLI giữ phiên giữa các lượt (P5 kiểm từng CLI xem có giữ không) |
| C3 | Token ra mỗi câu có hình | Antigravity 6–18k | Giảm ≥ 40% với cùng câu hỏi |
| C4 | Thời gian thêm vì vẽ | Antigravity 62–144 s mỗi câu | Câu có hình chậm hơn câu cùng loại không hình ≤ 30 s |

Cách đo: bộ test ghi `tokens` (in/out) và thời gian mỗi câu; độ dài code lấy từ store. Chạy cùng 12 câu × 3 CLI trước và sau.

---

## 5. Các giai đoạn

### P0. Chuẩn bị, mẫu thiết kế (Claude)
| # | Việc | Trạng thái |
|---|---|---|
| P0-a | Kiểm live và commit đợt 4 | **Xong** (`f60e3dc`, `6396195c`) |
| P0-b | Bộ test 12 câu × 3 CLI, số liệu nền | **Đang chạy** |
| P0-c | Trang mẫu chuyển động `docs/plan/visual-motion-reference.html` (MCP 3 tab, biểu đồ, KPI) | **Xong**, đã kiểm trong khung Browser |
| P0-d | **Mẫu kit bố cục** `docs/plan/visual-kit-prototype.html`. Có cùng CSP với khung Visual (không dùng eval, không mạng) và ba hình viết bằng cách khai báo: Transformer cột dọc kiểu paper (**2 660 ký tự**, so với 24 KB khi Antigravity tự vẽ), KV cache dạng ma trận có thanh trượt bước kèm công thức bộ nhớ (**1 481**), OAuth dạng sequence (**645**) | **Xong**, kiểm e2e trong khung Browser (xem dưới) |

**Kết quả kiểm e2e P0-d:**
- Không có lỗi JS.
- Khung rộng 760 px và 400 px: 0 chữ tràn khối, 0 khối tràn khung, đường nối vẽ lại đúng khi đổi cỡ.
- Ở 400 px, Transformer vẫn giữ hai cột encoder/decoder nhờ chế độ gọn theo container query.
- Thanh trượt cập nhật ma trận và công thức (t = 6 → 768 KB).
- Bấm khối: phần liên quan nổi lên, ô chi tiết đổi chữ.
- Giao diện sáng và tối đều đúng.

**Bài học đưa vào P3:**
- Đường nối phải **tự tránh khối**: thử mọi cặp cạnh, có đường vòng chữ U, chấm điểm theo độ dài, số khúc rẽ và số khối bị cắt.
- Khi không thể tránh, kit **cảnh báo** để agent đổi bố cục. Ví dụ: K và V cache đặt cạnh nhau thì đường nối buộc phải cắt qua; xếp dọc thì sạch.
- Nhiều đích nối ngăn cách bằng `;`, vì nhãn như "K, V" chứa dấu phẩy.
- Cần **chế độ gọn** cho khung hẹp: khối nhỏ lại thay vì xếp chồng mất bố cục.
- Hiệu ứng xuất hiện chỉ chạy một lần; khi vẽ lại do đổi cỡ thì không mờ lại từ đầu.
| P0-e | Quay video "trước" cho 3 cảnh | Sau khi bộ test chạy xong |

### P1. Khung ngoài mượt (app). Neon high, cỡ nhỏ–vừa
| # | Việc |
|---|---|
| P1-a | Chiều cao khung đổi dần 240 ms; khi chat đang bám đáy thì vẫn bám đáy |
| P1-b | Khung chờ shimmer tới `ready` rồi hiện dần; đổi giữa ảnh tĩnh và khung live thì mờ chéo |
| P1-c | Dừng khi ngoài màn hình: message `visibility`, `svg.pauseAnimations()`, class `bf-paused`, `bf.onVisibility` |
| P1-d | Truyền cài đặt "Reduce motion" của app vào khung: `motion` lúc dựng, message `motion` khi đổi, `html[data-motion]`, `bf.motion` |
| P1-e | Phần đầu thẻ nhẹ hơn: ẩn chip "v1" khi chỉ có một phiên bản; icon mờ, rõ khi rê chuột |

- **File:** `VisualBlock.tsx`, `bridge.ts`, test.
- **Nghiệm thu:** test bằng fake timers; kiểm live đổi tab thấy khung co dần, cuộn ra ngoài thì SMIL dừng, Reduce motion tới được khung.

### P2. Runtime nền trong khung (app). Neon high, cỡ vừa
| # | Việc |
|---|---|
| P2-a | Token chuyển động, bảng màu theo loại (mục 3.1) cho sáng và tối, trong `VISUAL_THEME_CSS`. Mọi quy tắc bọc `:where()` để CSS của agent luôn thắng |
| P2-b | Chuyển tiếp mặc định cho nút, tab, input, khối của kit |
| P2-c | Nhịp xuất hiện tự động (tắt bằng `data-bf-enter="off"`) |
| P2-d | Tab khai báo (`data-bf-tabs`): các view xếp chồng nên không giật, nền chọn trượt, mờ chéo, phím mũi tên, lưu `bf.state` |
| P2-e | `data-bf-count` (đếm số), `data-status` (đổi màu dần), `.bf-tile`, `.bf-kpis`, `.bf-badge` |
| P2-f | Runtime viết bằng TypeScript trong `lib/visual/kit/`, build ra chuỗi giống `lib/canvas` (`apps/desktop/scripts/build-frame-runtime.mjs`). Tối đa 24 KB, nạp một lần mỗi khung |

- **Nghiệm thu:** 17 hình cũ không vỡ và tự có hover/chuyển tiếp; tab khai báo đổi tab mà chiều cao đổi 0 px.

### P3. Kit style và bố cục (app). Neon xhigh, cỡ lớn, làm theo mẫu P0-d
| # | Việc |
|---|---|
| P3-a | **Component style:** `bf-node` với `data-shape` (block mặc định, pill, cylinder, circle, actor, note, chip), `data-kind` tô màu, `<small>` cho dòng phụ, `data-icon` tùy chọn (bộ ~24 icon nhúng khi cần) |
| P3-b | **Bố cục:** `bf-row`, `bf-col` (`data-dir="up"`), `bf-grid`, `bf-group` (`data-label`, lồng được), `bf-lanes`. Đều là CSS flex/grid; agent vẫn được thêm CSS riêng |
| P3-c | **Đường nối:** `data-to="id"` / `data-to="id:nhãn"` trên khối, hoặc `<i data-edge="a>b" data-style="skip|flow|dashed">`. Runtime tìm cạnh gần nhất, vẽ đường vuông góc bo góc, mũi tên, nhãn chip (né viền nhóm, nằm trên đường khi đoạn ngắn), residual vòng bên cạnh. Vẽ lại khi kích thước đổi (`ResizeObserver`) |
| P3-d | **Chú giải tự sinh** từ các `data-kind` đang dùng (tắt bằng `data-legend="off"`) |
| P3-e | **Component đặc thù:** `bf-seq` (sequence), `bf-matrix` (ma trận + thanh trượt bước), `bf-tensor` (khối tỉ lệ) |
| P3-f | **Tương tác:** hover; chọn khối (phần khác mờ, đường liên quan sáng, ô `[data-bf-detail]` hiện `data-detail`, nút "Hỏi sâu hơn" gọi `bf.ask` nếu có `data-ask`); `data-drill` mở view chi tiết, có dòng đường dẫn để quay lại |
| P3-g | **Chấm chạy** trên đường có `data-style="flow"`: theo thông số mục 3.4; chế độ `sequence` cho một "token" đi lần lượt qua các bước |
| P3-h | **SVG vẽ tay:** class style và màu theo loại dùng được trong SVG; `bf.path(points, r)` vẽ đường bo góc; tự nới viên thuốc SVG khi chữ tràn |
| P3-i | Phần hình học (tìm đường, bo góc, đặt nhãn, né viền nhóm) viết thành hàm thuần để vitest test; phần DOM kiểm live bằng probe |

- **Nghiệm thu:** ba hình ở P0-d làm lại bằng kit thật, mỗi hình ≤ 3 KB; probe đo được 0 chữ tràn, 0 đường cắt nhãn,
  khoảng trống ≤ 24 px; hiển thị đúng ở khung chat rộng 400 px và 760 px.

### P4. Biểu đồ đẹp mặc định (app). Neon high, cỡ nhỏ
| # | Việc |
|---|---|
| P4-a | Đặt `Chart.defaults` (mục 3.4) ngay sau thư viện Chart.js; tùy chọn agent đặt luôn thắng mặc định |
| P4-b | Cập nhật màu khi đổi sáng/tối **trước** khi code agent vẽ lại |
| P4-c | Giảm chuyển động thì đặt `animation:false`; hàm `bf.kit.fill(ctx, color)` để tô gradient |

- **Nghiệm thu:** biểu đồ cũ của Codex và Antigravity tự đẹp hơn mà không đổi code.

### P5. Guide và gợi ý (backend). Neon high, cỡ vừa
| # | Việc |
|---|---|
| P5-a | **Viết lại guide theo lớp:** `core` (quy tắc chung ≤ 1,5 KB); `kit` (bảng tra component, bố cục, đường nối, ≤ 3 KB); các topic bố cục nhỏ (`stack`, `sequence`, `flow`, `topology`, `matrix`, `tensor`, `compare`, `chart`, `math`), mỗi topic ≤ 1,5 KB, kèm một ví dụ ≤ 1 KB viết bằng kit. **Bỏ** `_DIAGRAM_RECIPE` một khuôn và ví dụ MCP 8,5 KB |
| P5-b | **Mô tả tool và gợi ý:** quy tắc "khi nào vẽ" mới (mục 3.5); được phép 2–4 hình nhỏ mỗi câu; "đọc `visual_guide` một lần mỗi task"; "dùng component của kit, chỉ vẽ SVG tay khi kit không đủ". Giữ giới hạn mô tả ≤ 900 và gợi ý ≤ 450 ký tự |
| P5-c | **Lint gợi ý** (cảnh báo, không chặn): `animation:false`; view ẩn/hiện bằng `display:none` mà không dùng `data-bf-tabs`; hình trên 8 KB; sơ đồ nhiều khối tự vẽ bằng tọa độ mà không dùng kit |
| P5-d | Ví dụ trong guide phải **đa dạng**: ít nhất 5 bố cục khác nhau và 3 shape khác nhau, để agent không chép theo một mẫu |

- **Nghiệm thu:** pytest; tổng guide nếu đọc mọi topic ≤ 16 KB; một lượt đọc thường gặp (`core` + `kit` + một topic) ≤ 6 KB.

### P6. Kiểm tra tổng. Claude, cộng Neon xhigh chấm độc lập
| # | Việc |
|---|---|
| P6-a | Probe tự động trên rig: các tiêu chí ở mục 6 |
| P6-b | Chạy lại bộ test 12 câu × 3 CLI (Haiku, Codex Sol Medium, Antigravity Neon Medium); so với số liệu nền P0-b |
| P6-c | Video trước/sau 3 cảnh |
| P6-d | Kiểm: Reduce motion, sáng/tối, phóng to, ảnh tĩnh khi có hơn 4 hình, xuất PNG/HTML, hiệu năng 4 hình live, khung chat hẹp |
| P6-e | Neon xhigh chấm độc lập theo rubric, dựa trên số đo |

---

### P8. Hình nằm đúng chỗ trong lời giải thích (owner 2026-11-29)
**Vấn đề.** Hình luôn nằm đầu câu trả lời, chữ theo sau ("Sơ đồ trên là…"). Cách tự nhiên là: giải thích phần A thì hình A
nằm ngay đó, sang phần B thì hình B nằm dưới phần B.

**Nguyên nhân (một phần do BoxFox).** Gợi ý gửi agent ghi "gọi `visual_guide` rồi `show_visual` cho **một** hình… sau đó
trả lời 2–4 câu", tức là ép vẽ trước, viết sau và chỉ một hình. Ngoài ra, vị trí của hình phụ thuộc vào thứ tự agent gọi
tool so với lúc viết chữ: hình nằm ở chỗ tool được gọi.

| # | Việc | Chi tiết |
|---|---|---|
| P8-a | **Gợi ý (backend, cùng P5-b)** | Bỏ "một hình" và "2–4 câu". Khi giải thích theo phần: viết phần A, gọi `show_visual` cho A, rồi viết tiếp phần B và gọi `show_visual` cho B. Mỗi hình đặt ngay sau đoạn nó minh họa. Không mở đầu bằng hình trừ khi hình chính là câu trả lời. Cách này dùng được với CLI hiển thị chữ xen giữa các lần gọi tool (Claude Code, Codex) |
| P8-b | **Dấu đặt hình (app + backend), cách chắc chắn cho mọi CLI** | Agent có thể vẽ hết trước, rồi trong phần chữ cuối đặt dấu `[[visual:vis-2]]` ở đúng chỗ. App vẽ hình **tại dấu đó** và thu thẻ hình ở vị trí cũ thành một dòng nhỏ (hoặc ẩn đi). `show_visual` trả về id cùng hướng dẫn đặt dấu. Dấu sai id thì hiện chữ gốc, không vỡ trang |
| P8-c | **Đo (bộ test)** | Script đã ghi chuỗi vị trí, ví dụ `T120 V T800 V T300`. Thêm 3 câu giải thích nhiều phần (3 giai đoạn huấn luyện LLM, TCP rồi TLS handshake, RAG nạp tài liệu rồi trả lời). Đạt khi: có ≥ 2 hình **xen kẽ** với ≥ 80 ký tự chữ giữa chúng, và câu trả lời mở đầu bằng chữ |

## 6. Cách chấm

| Mã | Tiêu chí | Đạt khi |
|---|---|---|
| D1 | Vẽ đúng lúc | Vẽ ở câu khó diễn tả hoặc khi được yêu cầu; không vẽ ở câu đối chứng, câu một phép tính, câu so sánh ngắn |
| D2 | Hợp bố cục | Transformer → cột dọc; OAuth → sequence; mask và KV cache → ma trận; triển khai → nhóm lồng nhau |
| D3 | Đa dạng | 12 câu dùng ≥ 5 bố cục và ≥ 3 shape khác nhau |
| D4 | Đúng kỹ thuật | Không thiếu thành phần chuẩn (Claude chấm tay, Neon xhigh chấm lại) |
| D5 | Dễ hiểu | Đọc riêng hình (không đọc chữ) vẫn nắm được ý chính; có chú giải khi tô màu theo loại |
| Q1–Q3 | Bố cục sạch | 0 chữ tràn, 0 đường cắt nhãn, khoảng trống ≤ 24 px |
| M1–M8 | Mượt | Không giật khung; chuyển tiếp 120–320 ms; xuất hiện có nhịp ≤ 700 ms; chấm có easing; hover đủ; biểu đồ đạt; Reduce motion không còn vòng lặp; ngoài màn hình thì dừng |
| C1–C4 | Rẻ | Theo mục 4 |
| A1 | Không vẽ bằng chữ | 0 sơ đồ ASCII hoặc mermaid |

---

## 7. Thứ tự
```
P0 (mẫu kit) ──► P1 ─┐
                 P4 ─┴─► P2 ──► P3 ──► P5 ──► P6
```
- P1 và P4 sửa các file khác nhau nên chạy song song được. P2 sau P4 vì cùng sửa `doc.ts`. P3 cần P2. P5 dạy API của P2–P4.
- Hình cũ hưởng ngay từ P1, P2 và P4. P3 và P5 cho hình mới linh hoạt và rẻ hơn.
- Mỗi giai đoạn: Neon code → Claude review, test, build, kiểm live → commit neo.

## 8. Rủi ro
| Rủi ro | Cách xử lý |
|---|---|
| CSS của kit đè CSS của agent | `:where()`, độ ưu tiên 0; tắt được bằng `data-bf-kit="off"` |
| Đường nối HTML vẽ sai khi khung đổi cỡ | Vẽ lại theo `ResizeObserver`; probe kiểm ở khung rộng 400 và 760 px |
| Agent bỏ qua kit, vẫn vẽ SVG tay dài | Runtime vẫn làm mượt; lint cảnh báo khi hình trên 8 KB; ví dụ trong guide đều viết bằng kit |
| Kit thành một khuôn mới | Ví dụ đa dạng (P5-d); bảng bố cục chỉ là gợi ý; vẫn cho vẽ SVG tay |
| Chuyển động làm hỏng ảnh tĩnh hoặc PNG | Xuất hiện xong trước 700 ms; khi xuất thì dừng chấm ở trạng thái cuối |
| Nặng máy | Dừng khi ngoài màn hình; tối đa 16 chấm mỗi khung |
| Sandbox | Không thêm quyền, không mạng, CSP giữ nguyên |

## 9. Cần owner duyệt
1. **Tách ba lớp** như mục 1: style là component dùng lại (viên thuốc và khối vuông kiểu Claude web chỉ là hai trong số các
   shape), bố cục do agent tự chọn, chuyển động do runtime lo.
2. **Cách làm bố cục chính:** khối HTML do trình duyệt xếp, runtime vẽ đường nối lên trên (mục 3.2). SVG vẽ tay vẫn được phép.
3. **Cho phép 2–4 hình nhỏ xen kẽ lời giải thích** trong một câu trả lời, như Claude web.
4. **Bước tiếp theo:** Claude làm P0-d (ba hình mẫu bằng kit: Transformer kiểu paper, KV cache ma trận, OAuth sequence, có đếm
   ký tự) để bạn xem trước khi giao Neon.
5. Mặc định nếu bạn không đổi: chấm chạy liên tục khi hình đang hiện trên màn hình; icon chỉ hiện khi agent khai báo.

## 10. Ghi chú
- **Lời dẫn tiến trình và kiểu trả lời chung:** bỏ qua theo quyết định của owner 2026-11-29. Đó là việc của từng CLI (Codex
  đã tự viết câu dẫn).
- **Đợt 4 đã xong:** app `f60e3dc` (chip "Wider than the chat · Expand"), backend `6396195c` (thứ tự vẽ chấm/nhãn, đệm mép
  biểu đồ).
- **Bug app đang theo dõi:** đôi khi app chỉ vẽ trong góc 722 × 352 (đã gặp 2 lần). Bộ test ghi kích thước mỗi câu để bắt lại.
