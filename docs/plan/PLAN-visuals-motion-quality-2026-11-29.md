# Kế hoạch: Visual mềm mại hơn (chuyển động, bố cục, chất lượng hình)

Viết 2026-11-29 (Claude) theo yêu cầu owner: "các hình rất cứng… cải thiện chất lượng, animation, mềm mại".
Trạng thái: **chờ owner duyệt** (xem mục 7).
Repo app: `D:\create\BoxFox-App-canvas` (`packages/ui`, `apps/desktop`); backend: `D:\create\BoxFox-Agent-Box\backend`.
Code: giao agy Gemini 4 Neon (high, lên xhigh nếu high không làm được). Claude review, kiểm live, commit neo mỗi giai đoạn.

---

## 1. Kiểm tra hiện trạng (đã làm)

### 1.1 Nguồn kiểm tra
- **Code của 17 hình** agent vẽ hôm nay trên rig c6: Claude Code Haiku, Codex GPT-6.2-Sol và Antigravity Gemini 4 Neon
  (`D:\boxfox-bench\c6\agent-data\visuals`). Mình quét bằng script để đếm từng kỹ thuật chuyển động.
- **Video mẫu owner gửi** (Gemini, sơ đồ MCP 3 tab): tách khung hình 10 fps quanh lúc đổi tab.
- **Code runtime:**
  - `lib/visual/doc.ts`: CSS giao diện trong khung và cách nạp thư viện.
  - `lib/visual/bridge.ts`: `window.bf` và cách đo chiều cao.
  - `components/conversation/VisualBlock.tsx`: khung ngoài, ảnh tĩnh, giới hạn 4 hình chạy cùng lúc.
  - `styles/index.css`: token chuyển động của app.

### 1.2 Số đo trên 17 hình

| Kỹ thuật | Số hình có | Ghi chú |
|---|---|---|
| Hiệu ứng xuất hiện (`@keyframes`) | **0/17** | Mọi hình hiện ra cùng lúc, không có nhịp |
| `transition` khi đổi trạng thái | 3/17 | Cả 3 đều của Antigravity |
| Chấm chạy theo đường (`animateMotion`) | 5/17 | **0/5** có tăng/giảm tốc (`keySplines`) |
| Đổi view bằng `display:none` | 6/17 | Đổi tức thì, khung đổi chiều cao |
| Hiệu ứng khi rê chuột (`:hover`) | 4/17 | 9/17 có nút bấm được nhưng rê chuột không thấy gì |
| Bóng, độ sâu, gradient | **0/17** | Mọi nút đều phẳng |
| Tôn trọng "giảm chuyển động" | 5/17 | Và chỉ theo hệ điều hành, không theo cài đặt của app |
| Biểu đồ có cấu hình animation | 0/4 | Codex còn **tắt hẳn** (`animation: false`) |

### 1.3 Những chỗ làm hình "cứng"

| # | Hiện tượng | Bằng chứng | Nguyên nhân gốc |
|---|---|---|---|
| H1 | Hình bật ra, không có nhịp | 0/17 có keyframes. Khung nhảy từ chiều cao agent đặt (ví dụ 420) sang chiều cao đo được (348) trong 1 khung hình | Runtime không có hiệu ứng xuất hiện. `VisualBlock` đặt `height` trực tiếp, không có transition |
| H2 | Đổi tab làm cả chat giật | Sơ đồ RAG của Antigravity: thẻ cao 719 → 545 px, mọi thứ bên dưới nhảy 174 px | View ẩn/hiện bằng `display:none`, các tab cao khác nhau. Video Gemini cũng đổi tab tức thì, nhưng **hai tab cao bằng nhau** nên không giật |
| H3 | Đổi trạng thái không có chuyển tiếp | Codex: cả 4 hình không có chuyển động nào. Nút "Mô phỏng lỗi" đổi màu tức thì | Runtime chỉ có transition 120 ms cho `button`. Agent phải tự viết phần còn lại |
| H4 | Chấm chạy máy móc | Đi đều tăm tắp, bật/tắt đột ngột ở hai đầu. Cùng 1,8 s cho mọi đường nên đoạn ngắn chạy chậm, đoạn dài chạy nhanh | Công thức đợt 2 chỉ dạy `animateMotion` tuyến tính |
| H5 | Hình học cứng | Chỗ rẽ vuông 90° (sơ đồ EC2 tỏa nhánh), nét đứt vuông "2 4", viền 1,25 px phẳng. Chú thích tiếng Việt dùng font mono nên trông như terminal | Công thức đợt 2–3 yêu cầu mono cho phụ đề và không nói gì về bo góc |
| H6 | Rê chuột không có phản hồi | 9/17 hình bấm được, 4/17 có hover | Không có kiểu mặc định cho nút sơ đồ |
| H7 | Biểu đồ trông "mặc định" | Tooltip đen kiểu Chart.js, ô chú giải nét đứt to, điểm cuối bị cắt, cột mọc cùng lúc | Không đặt `Chart.defaults` theo giao diện app |
| H8 | Không theo cài đặt "Reduce motion" của app | Khung chỉ thấy `prefers-reduced-motion` của hệ điều hành | Chưa truyền cài đặt app vào khung |
| H9 | Hình ngoài màn hình vẫn chạy | Tối đa 4 khung live, chấm chạy kể cả khi đã cuộn qua | `IntersectionObserver` chỉ bật lên, không bao giờ tắt |
| H10 | Bố cục lỗi lặp lại qua 4 đợt | Chữ tràn nút, đường cắt nhãn nhóm, khoảng trống thừa | Agent tự tính tọa độ từng pixel. Công thức càng dài càng khó làm đúng |
| H11 | Chất lượng phụ thuộc agent | Sơ đồ của Antigravity dài 10–18k ký tự (tự làm tab, chấm, chi tiết), nghĩ 1–1,5 phút trước khi vẽ. Hình của Codex chỉ 2–3,5k ký tự, không chuyển động | Mọi "độ mượt" đều do agent tự code |

### 1.4 Kết luận
Gốc rễ là **runtime trong khung không có sẵn gì về chuyển động và hình học**: mỗi agent phải tự viết, nên kết quả không
đều và thường cứng. Thêm quy tắc vào công thức (như đợt 2–4) chỉ đỡ một phần, vì agent vẫn phải tự tính từng pixel.

Hướng sửa:
1. **Đưa độ mượt vào runtime** thành mặc định. Cả hình cũ lẫn hình mới đều hưởng, agent không phải làm gì thêm.
2. **Có bộ vẽ sơ đồ kiểu khai báo (diagram kit).** Agent chỉ khai báo nút, đường và nhóm. Runtime tự căn chữ, bo góc,
   đặt nhãn, chạy chấm và chuyển cảnh.
3. **Dạy agent dùng bộ mới.** Công thức ngắn đi, hình ít ký tự hơn và vẽ nhanh hơn.

---

## 2. Mục tiêu và thông số thiết kế

### 2.1 Nguyên tắc
- **Liên tục:** không có gì nhảy. Chiều cao, vị trí và màu đều đổi dần.
- **Có nhịp:** nội dung hiện theo thứ tự đọc (nhóm → nút → đường → chấm chạy), không bật ra một lúc.
- **Phản hồi:** cái gì bấm được thì có phản ứng khi rê chuột, khi nhấn và khi chọn bằng bàn phím.
- **Tiết chế:** chuyển động để người xem hiểu luồng, không để trang trí. Tôn trọng "Reduce motion".
- **Nhất quán với app:** dùng đúng token của app: `--motion-fast` 120 ms, `--motion-base` 180 ms, `--motion-slow` 240 ms,
  `--ease-standard` `(0.2,0,0,1)`, `--ease-enter` `(0.05,0.7,0.1,1)`, `--ease-exit` `(0.3,0,0.8,0.15)`.

### 2.2 Thông số chuyển động

| Sự kiện | Thời lượng | Easing | Chi tiết |
|---|---|---|---|
| Khung xuất hiện (khi `ready`) | 240 ms | enter | Mờ → rõ, nhích lên 6 px. Khung chờ (shimmer) mờ dần 180 ms |
| Khung đổi chiều cao | 240 ms | standard | Lần đo đầu tiên cũng chuyển dần. Giảm chuyển động thì đổi tức thì |
| Nội dung trong khung xuất hiện | 320 ms mỗi khối, cách nhau 40 ms | enter | Tổng ≤ 700 ms, để ảnh tĩnh chụp ở 1 200 ms luôn đủ |
| Sơ đồ xuất hiện | Nhóm 200 ms → nút cách nhau 45 ms (phóng 0,96 → 1) → đường và nhãn 220 ms → chấm bắt đầu chạy | enter | Theo thứ tự luồng |
| Đổi tab | View cũ mờ đi 120 ms, view mới hiện 200 ms và nhích 4 px | exit / enter | Thanh chọn trượt 240 ms. **Chiều cao giữ nguyên** |
| Rê chuột lên nút hoặc nút sơ đồ | 120 ms | standard | Viền sáng lên, nhích 1 px. Chỉ hiện con trỏ tay khi bấm được |
| Chọn một bước | 180 ms | standard | Phần khác mờ còn 35%, đường liên quan chuyển màu nhấn |
| Ô chi tiết đổi nội dung | Mờ chéo 160 ms, chiều cao đổi 200 ms | standard | |
| Chấm chạy | ~120 px/s (mỗi đoạn 1,2–3,2 s) | `(0.45,0,0.2,1)` | Mờ vào 12% đầu và mờ ra 12% cuối, quầng sáng 6 px, nghỉ 0,4 s giữa hai vòng |
| Biểu đồ | 700 ms; trễ 35 ms mỗi điểm (tối đa 400 ms); hover 150 ms | easeOutQuart | Cột mọc lần lượt, đường vẽ dần |
| Số KPI | 600 ms | easeOutCubic | Đếm lên khi xuất hiện |
| **Giảm chuyển động** | Chỉ mờ dần 120 ms | linear | Không vòng lặp, không chạy lần lượt (stagger), không đếm số, không chấm chạy |

### 2.3 Giao diện sơ đồ (mềm hơn)

| Phần | Hiện tại | Đề xuất |
|---|---|---|
| Nút | Viên thuốc, viền 1,25 px, phẳng | Viên thuốc cao 56–72, viền 1 px `--bf-border-strong`, bóng rất nhẹ (tối: `0 1px 2px rgba(0,0,0,.35)`; sáng: `0 1px 2px rgba(27,26,23,.08)`) |
| Nút trọng tâm | Nền nhấn 28% | Nền nhấn 20%, viền nhấn, quầng 10 px màu nhấn 30%. Lúc xuất hiện "thở" một lần |
| Chữ | Tiêu đề 15 sans; phụ đề 12 **mono** | Tiêu đề 14,5/600 sans; phụ đề 12 **sans** `--bf-text-2`. Mono chỉ cho cổng, giao thức, đường dẫn (`:443`, `TCP :5432`) |
| Icon | Không có | Tùy chọn: icon 16 px bên trái tiêu đề, bộ ~24 icon (Lucide, giấy phép ISC): user, server, database, cloud, bot, tool, lock… |
| Đường nối | Nét đứt vuông "2 4", góc 90°, mũi tên tam giác | Nét **chấm tròn** (`stroke-dasharray: 0 6`, đầu tròn, dày 2, `--bf-text-3` 60%). **Góc bo r = 12**. Mũi tên chữ V nhỏ bo tròn |
| Nhãn trên đường | Hộp agent tự đặt kích thước | Viên thuốc tự co theo chữ, đặt đúng giữa đường, che nét |
| Nhóm | Nét đứt, nhãn mono nghiêng | Nét đứt bo 16, nền phủ rất nhẹ (`--bf-text` 2,5%), nhãn 11 px sans đậm `--bf-text-3`. Nhóm tự bao các nút bên trong (cách 18 px) |
| Thanh tab | Viên thuốc, đổi tức thì | Như cũ, thêm **nền chọn trượt** sang tab mới |

### 2.4 Biểu đồ (đặt mặc định, agent không cần viết)

| Phần | Đề xuất |
|---|---|
| Font và màu | Font sans của app; chữ `--bf-text-2`; lưới `--bf-grid`; bỏ đường trục |
| Tooltip | Nền `--bf-surface`, viền `--bf-border-strong`, bo 10, đệm 10, chấm màu tròn |
| Chú giải | Chấm tròn 8 px, cách nhau 14 (sửa ô nét đứt to của Antigravity) |
| Cột | Bo 6 ở đầu cột, rộng tối đa 44 px |
| Đường | Cong mượt kiểu `monotone` (không vọt quá số liệu thật), dày 2,25, đầu tròn. Điểm 3 px viền màu nền, rê chuột 6 px |
| Vùng dưới đường | Hàm phụ trợ tô gradient từ 24% xuống 0% |
| Mép | Đệm trên 8, phải 16; đường và điểm không bị cắt (sửa lỗi điểm tháng 12 của Codex) |
| Ưu tiên | Tùy chọn agent đặt luôn thắng mặc định |

---

## 3. Các giai đoạn

### P0. Chuẩn bị và trang mẫu tham chiếu
Người làm: Claude. Cỡ: nhỏ.

| # | Việc |
|---|---|
| P0-a | Kiểm live và commit neo đợt 4: chip "Wider than the chat · Expand" và hai quy tắc công thức. Code đã xong, chưa commit |
| P0-b | Quay video **trước** (cùng rig c6, cùng cỡ cửa sổ) cho 3 cảnh: sơ đồ RAG của Antigravity (xuất hiện, đổi tab, bấm bước); sơ đồ MCP của Codex; biểu đồ doanh thu. Lưu `docs/plan/visual-motion-before-2026-11-29.mp4` |
| P0-c | **Trang mẫu tham chiếu** `docs/plan/visual-motion-reference.html`. Một sơ đồ MCP 3 tab và một biểu đồ, có công tắc "Hiện tại / Đề xuất", "Sáng / Tối" và "Giảm chuyển động". Dùng đúng token và thông số mục 2. Đây là mẫu thiết kế để bạn duyệt **cảm giác** trước khi giao code, không phải code sản phẩm. Neon sẽ chép theo |

**Nghiệm thu:** bạn xem trang mẫu và chốt hoặc chỉnh thông số. Sau đó mới giao P1.

### P1. Khung ngoài mượt (app)
Người làm: Neon high. Cỡ: nhỏ–vừa.

| # | Việc |
|---|---|
| P1-a | Chiều cao khung đổi dần 240 ms thay vì nhảy. Giảm chuyển động thì đổi tức thì. Khi chat đang bám đáy thì vẫn bám đáy |
| P1-b | Khung chờ có shimmer, giữ tới `ready`, rồi khung hiện dần 240 ms. Đổi qua lại giữa ảnh tĩnh và khung live thì mờ chéo 180 ms |
| P1-c | **Dừng khi ngoài màn hình.** `IntersectionObserver` theo dõi cả lúc ra lẫn lúc vào và gửi `{type:"visibility", visible}`. Trong khung: `svg.pauseAnimations()` / `unpauseAnimations()` cho mọi SVG, class `bf-paused` để dừng CSS animation, và `bf.onVisibility(fn)` cho code agent tự dừng vòng lặp |
| P1-d | **Truyền cài đặt "Reduce motion" của app** (system/on/off, kết hợp với hệ điều hành) vào khung. Thêm build option `motion` và message `{type:"motion"}` khi bạn đổi cài đặt. Trong khung có `<html data-motion="reduced|full">` và `bf.motion` |
| P1-e | Phần đầu thẻ nhẹ hơn: ẩn chip "v1" khi chỉ có một phiên bản; các icon màu `--fg-3`, rõ lên khi rê chuột hoặc focus |

- **File:** `VisualBlock.tsx`, `bridge.ts` (thêm loại message và xử lý trong khung), `visual.test.ts`, `VisualBlock.test.tsx`.
- **Nghiệm thu:** test bằng fake timers và mock `matchMedia`. Kiểm live:
  - Đổi tab ở sơ đồ RAG cũ thì khung co **dần**.
  - Cuộn hình ra khỏi màn hình thì SMIL dừng (`svg.animationsPaused()` = true).
  - Bật "Reduce motion" trong Settings thì khung nhận `data-motion="reduced"`.

### P2. Runtime mềm mặc định trong khung (app)
Người làm: Neon high, lên xhigh nếu high không làm được. Cỡ: vừa.

| # | Việc |
|---|---|
| P2-a | Thêm token chuyển động vào `VISUAL_THEME_CSS`. **Mọi quy tắc mới bọc trong `:where()`** (độ ưu tiên 0) để CSS của agent luôn thắng |
| P2-b | Chuyển tiếp mặc định cho `button`, `[role=tab]`, `input`, `select`, `.bf-tile` và phần tử SVG có `data-bf-focusable`: màu, nền, viền, độ mờ, `transform`, 120–180 ms |
| P2-c | **Nhịp xuất hiện tự động.** Các khối con trực tiếp của `body` (hoặc `.bf-card > *`) hiện dần cách nhau 40 ms, tổng ≤ 700 ms. Tắt bằng `data-bf-enter="off"` |
| P2-d | **Tab khai báo.** Agent viết `data-bf-tabs` + `role="tab"` + `data-bf-view`; runtime lo phần còn lại: gắn sự kiện, phím ←/→/Home/End, aria, lưu `bf.state`, nền chọn trượt, mờ chéo. Các view **xếp chồng trong cùng một ô grid**, nên chiều cao luôn bằng view cao nhất và không còn giật. View là `<g>` trong cùng một SVG cũng được |
| P2-e | `data-bf-count` để số KPI đếm lên. `data-status="ok|warn|down"` để thẻ đổi màu dần (ví dụ nút "Mô phỏng lỗi") |
| P2-f | Mẫu thẻ mềm có sẵn: `.bf-tile` (bo 12, viền mờ, nền `--bf-surface-2`, có hover), lưới `.bf-kpis`, `.bf-badge` |
| P2-g | Runtime viết bằng TypeScript trong `lib/visual/kit/` và build ra chuỗi giống `lib/canvas` (lấy `apps/desktop/scripts/build-frame-runtime.mjs` làm mẫu), để vitest test được trực tiếp. Tối đa 18 KB |

- **File:** `doc.ts`, `lib/visual/kit/*` (mới), script build, test.
- **Nghiệm thu:**
  - Chụp lại 17 hình đã lưu, so trước và sau: không hình nào vỡ, và các hình tự có hover và chuyển tiếp.
  - Một hình viết bằng `data-bf-tabs` đổi tab mà chiều cao đổi 0 px.

### P3. Bộ vẽ sơ đồ (diagram kit, app)
Người làm: Neon xhigh. Cỡ: lớn.

Agent chỉ khai báo, runtime tự tính:
```html
<svg viewBox="0 0 720 400" data-bf-diagram>
  <g class="bf-group" data-label="VPC · Private subnet" data-contains="mcp,db"></g>
  <g class="bf-node" data-id="agent" data-x="160" data-y="80" data-icon="bot" data-detail="Gọi tool qua MCP client">
    <text class="t">LangGraph Agent</text><text class="s">Python · MCP client</text></g>
  <g class="bf-node" data-id="mcp" data-x="520" data-y="80" data-focus><text class="t">MCP server</text><text class="s">Container :8000</text></g>
  <path class="bf-edge" data-from="agent" data-to="mcp" data-label="HTTP :8000" data-flow="1"/>
</svg>
```

| # | Việc |
|---|---|
| P3-a | **Nút:** runtime đo chữ (`getBBox`), vẽ hoặc nới viên thuốc cho vừa (mỗi bên đệm 20), giữ tâm, `rx` = nửa chiều cao. Hết lỗi chữ tràn nút |
| P3-b | **Đường:** `data-from`/`data-to` tự nối hai cạnh gần nhau bằng đường vuông góc; hoặc agent cho `data-points`. Runtime tạo `d` **bo góc r = 12**, mũi tên chữ V, và nhãn `data-label` tự co đặt giữa đường |
| P3-c | **Chấm chạy:** `data-flow="1..n"` theo thứ tự luồng, theo đúng thông số mục 2.2. Có chế độ `data-bf-flow="sequence"`: một "token" đi lần lượt qua các bước, hợp với pipeline và RAG |
| P3-d | **Nhóm:** `data-contains` tự bao các nút thành viên (cách 18, chừa 22 cho nhãn). Đường đi vào nhóm tránh vùng nhãn. Nếu vẫn cắt thì runtime ghi cảnh báo |
| P3-e | **Cắt khoảng trống:** viewBox cao = đáy nội dung + 20, lấy **chung cho mọi view** để đổi tab không giật |
| P3-f | **Chọn bước:** bấm hoặc nhấn Enter trên nút thì nút và các đường liên quan nổi lên, phần còn lại mờ 35%. Ô `[data-bf-detail]` hiện `data-detail` của nút (mờ chéo). Có `data-ask` thì hiện nút "Hỏi sâu hơn" gọi `bf.ask` |
| P3-g | **Rê chuột:** viền sáng, nhích 1 px. Chỉ hiện con trỏ tay khi nút có chi tiết. Dùng phím Tab được, có vòng focus |
| P3-h | **Icon:** chỉ nhúng sprite khi có `data-icon` |
| P3-i | Phần hình học (bo góc, tìm đường vuông góc, điểm giữa đường, ước lượng bề rộng chữ) viết thành **hàm thuần** để vitest test. Phần đo DOM thì kiểm live (jsdom không đo được SVG) |

- **Nghiệm thu:**
  - 3 sơ đồ mẫu viết bằng kit (MCP 3 tab, vòng lặp RAG, EC2 tỏa nhánh), mỗi cái ≤ 6 KB. Hiện nay sơ đồ của Antigravity dài 10–18 KB.
  - Probe đo được: 0 chữ tràn, 0 đường cắt nhãn, khoảng trống ≤ 24 px, đổi tab 0 px.

### P4. Biểu đồ đẹp mặc định (app, khi nạp `bf-lib:chart`)
Người làm: Neon high. Cỡ: nhỏ.

| # | Việc |
|---|---|
| P4-a | Chèn script đặt `Chart.defaults` theo mục 2.4, ngay sau thư viện Chart.js trong `doc.ts`. Không ghi đè tùy chọn agent đã đặt |
| P4-b | Khi đổi giao diện sáng/tối, cập nhật màu mặc định **trước** khi code của agent vẽ lại (đăng ký `bf.onTheme` trước) |
| P4-c | Giảm chuyển động thì đặt `animation: false`. Thêm hàm `bf.kit.fill(ctx, color)` để tô gradient vùng dưới đường |

- **Nghiệm thu:** 2 biểu đồ cũ (đường của Codex, cột của Antigravity) tự đẹp hơn mà không đổi code agent: điểm cuối không bị cắt, chú giải chấm tròn, cột mọc lần lượt.

### P5. Dạy agent dùng bộ mới (backend)
Người làm: Neon high. Cỡ: vừa.

| # | Việc |
|---|---|
| P5-a | Viết lại `_DIAGRAM_RECIPE` theo kit (ngắn hơn, ≤ 2 600 ký tự). Thay `EXAMPLE_ARCH_TABS` bằng bản viết bằng kit (≤ 6 KB, lấy từ P0-c và P3) |
| P5-b | Topic `chart` và `data` thêm: "đừng tự viết transition hay keyframes, runtime đã lo"; "đừng tắt animation biểu đồ"; "chữ tiếng Việt dùng sans, mono chỉ cho mã và cổng" |
| P5-c | Thêm cảnh báo lint: `animation: false`; ẩn/hiện view bằng `display:none` mà không dùng `data-bf-tabs`; sơ đồ SVG tự vẽ nhiều nút mà không dùng class của kit |
| P5-d | Giữ nguyên giới hạn: mô tả tool ≤ 900, gợi ý ≤ 450 ký tự |

- **Nghiệm thu:** pytest đạt; độ dài công thức đúng giới hạn; các ví dụ lint sạch.

### P6. Kiểm tra tổng
Người làm: Claude, cộng Neon xhigh chấm độc lập. Cỡ: vừa.

| # | Việc |
|---|---|
| P6-a | Viết probe `D:\boxfox-bench\c6\vprobe.mjs` đo các tiêu chí ở mục 5 trên mọi khung đang live |
| P6-b | Chạy lại 4 câu hỏi × 3 CLI (Claude Code Haiku, Codex Sol Medium, Antigravity Neon Medium). So trước và sau: thời gian vẽ, số ký tự, điểm rubric |
| P6-c | Quay video **sau** cho đúng 3 cảnh ở P0-b, ghép trước/sau gửi bạn |
| P6-d | Kiểm: Reduce motion; sáng/tối; phóng to; ảnh tĩnh khi có hơn 4 hình; xuất PNG/HTML (khi xuất thì dừng chấm chạy ở trạng thái cuối); hiệu năng với 4 hình live (đo CPU lúc rảnh qua CDP) |
| P6-e | Neon xhigh chấm độc lập theo rubric (nhắc nó: chấm theo số đo, không theo cảm tính) |

---

## 4. Thứ tự và phụ thuộc
```
P0 ──► P1 ─┐
      P4 ─┴─► P2 ──► P3 ──► P5 ──► P6
```
- P1 và P4 sửa các file khác nhau (`VisualBlock`/`bridge` và `doc.ts`/`kit`), nên chạy song song được.
- P2 sau P4 vì cùng sửa `doc.ts`. P3 cần runtime và token của P2. P5 dạy những API mà P2–P4 tạo ra.
- **Hình cũ hưởng ngay** từ P1, P2 và P4: khung mượt, hover và chuyển tiếp, biểu đồ đẹp. P3 và P5 chỉ áp dụng cho hình mới.
- Mỗi giai đoạn: Neon code → Claude review, chạy test, build app, kiểm live → commit neo.

---

## 5. Cách chấm

| Mã | Tiêu chí | Đo bằng | Đạt khi |
|---|---|---|---|
| M1 | Không giật khung | Chiều cao khung trước và sau khi đổi tab hoặc chọn bước | Đổi 0 px, hoặc đổi dần ≥ 200 ms |
| M2 | Đổi trạng thái có chuyển tiếp | `transition-duration` đọc được của phần tử bị đổi | 120–320 ms |
| M3 | Xuất hiện có nhịp | Có animation lúc vào; thời gian từ đầu tới cuối | ≤ 700 ms, có thứ tự |
| M4 | Đường và chấm mềm | Chỗ rẽ có bo; chấm có `keySplines` và mờ hai đầu; tốc độ tính theo độ dài | Đủ cả ba |
| M5 | Phản hồi khi rê chuột | Có `:hover` hoặc focus ring trên phần bấm được | 100% phần bấm được |
| M6 | Biểu đồ | Bật animation, đường monotone, tooltip và chú giải theo giao diện app, không cắt điểm | Đủ |
| M7 | Giảm chuyển động | Bật cài đặt app → đếm vòng lặp đang chạy | 0 vòng lặp |
| M8 | Hiệu năng | Hình ngoài màn hình; CPU lúc rảnh với 4 hình live | Dừng hẳn; ≤ 3% |
| Q1 | Chữ không tràn | Hộp bao của chữ so với hộp bao của nút | 0 lỗi |
| Q2 | Đường không cắt chữ | Đường giao với hộp bao của nhãn | 0 lỗi |
| Q3 | Không có khoảng trống thừa | Mép trên và mép dưới nội dung | ≤ 24 px |
| Q4 | Gọn | Số ký tự mỗi sơ đồ | ≤ 6 KB với kit |

---

## 6. Rủi ro và cách giữ an toàn

| Rủi ro | Cách xử lý |
|---|---|
| CSS mặc định đè CSS của agent | Mọi quy tắc runtime bọc `:where()` (độ ưu tiên 0). Có `data-bf-enter="off"` và `data-bf-kit="off"` để tắt |
| Chuyển động làm hỏng ảnh tĩnh hoặc PNG | Hiệu ứng xuất hiện xong trước 700 ms, ảnh tĩnh chụp ở 1 200 ms. Khi xuất thì đặt `data-bf-capture` để dừng chấm và nhảy tới trạng thái cuối |
| Nặng máy | Dừng khi ngoài màn hình; tối đa 16 chấm mỗi khung; quầng sáng chỉ cho chấm và nút trọng tâm. Đo ở P6-d |
| jsdom không đo được SVG | Hình học viết thành hàm thuần để test; phần DOM kiểm live bằng probe |
| Agent không dùng kit | Runtime vẫn làm mượt hình viết tay (P1, P2, P4). Lint nhắc dùng kit, và ví dụ trong guide đều viết bằng kit |
| Khung cao dần làm chat không bám đáy | Kiểm riêng ở P1, có test |
| An toàn sandbox | Không thêm quyền nào: không mạng, CSP giữ nguyên. API mới chỉ để vẽ giao diện |

---

## 7. Cần owner quyết định
1. **Duyệt hướng:** đưa độ mượt vào runtime và làm bộ vẽ sơ đồ khai báo, thay vì tiếp tục chỉ sửa công thức cho agent.
2. **Cho Claude tự làm trang mẫu tham chiếu ở P0-c** (mẫu thiết kế, không phải code sản phẩm) để bạn xem cảm giác chuyển
   động trước khi giao Neon. Quy tắc hiện tại là code chỉ giao Neon, nên mình cần bạn cho phép.
3. **Chấm chạy:** chạy liên tục khi hình đang hiện trên màn hình (giống video Gemini, đề xuất mặc định), hay chạy 3 vòng
   rồi dừng.
4. **Icon trong nút sơ đồ:** có hay không (đề xuất: có, chỉ khi agent khai báo `data-icon`).

## 8. Ghi chú: đợt 4 (đang dở)
Code đã xong, chưa commit:
- **App:** chip "Wider than the chat · Expand" hiện khi hình rộng hơn khung chat. Neon báo tsc sạch và 32 test đạt;
  Claude chưa tự chạy lại test và chưa kiểm live.
- **Backend:** thêm hai quy tắc, thứ tự vẽ chấm/nhãn và đệm mép biểu đồ. 60 test đạt (Claude đã chạy).

Kiểm live và commit làm ở P0-a.
