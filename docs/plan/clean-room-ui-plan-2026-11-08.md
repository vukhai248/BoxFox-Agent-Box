# Plan clean room thật cho giao diện BoxFox (thay thế BFox/ZCode)

**Ngày:** 2026-11-08 · **Trạng thái:** nháp, chờ owner chốt §1

## 0. Mục tiêu và vì sao phải đổi cách làm

Mục tiêu: có một ứng dụng desktop/web **không còn là bản phái sinh của ZCode**, không mang nghĩa vụ Apache-2.0 của ZCode, không còn biến/comment tiếng Trung, và dùng license do owner chọn.

Cách làm hiện tại trong `research_code/BFox` (refactor từng cụm, giữ nguyên UI/UX tới từng pixel) **không đạt được mục tiêu này**. Lý do: người viết đọc source ZCode rồi viết lại, nên kết quả vẫn là bản phái sinh. Đổi tên, tách file hay dịch comment không làm mất tính phái sinh. Tracker của BFox (§2.2) cũng đã tự ghi nhận điều này.

Clean room thật cần ba thứ:

1. **Tách người**: bên "bẩn" (đã đọc source) chỉ viết đặc tả hành vi. Bên "sạch" (chưa từng đọc source) viết code chỉ từ đặc tả.
2. **Đặc tả không chứa biểu đạt**: không có code, tên biến/hàm/file, cấu trúc module, comment, chuỗi UI hay design token lấy từ ZCode.
3. **Hồ sơ chứng minh**: ai đọc gì, đặc tả nào đi qua cổng kiểm duyệt, code sạch được viết từ đâu.

> Lưu ý trung thực: dùng AI agent làm "bên sạch" là cách làm mới, chưa có tiền lệ pháp lý rõ. Plan này giảm rủi ro hết mức có thể, nhưng không phải tư vấn pháp lý. Nếu sản phẩm sẽ bán hoặc phân phối rộng, nên hỏi luật sư trước khi phát hành.

## 1. Quyết định owner cần chốt trước khi chạy

| # | Câu hỏi | Đề xuất |
|---|---|---|
| D1 | Giao diện mới: **sao chép bố cục/look ZCode** hay **thiết kế riêng**? | **Thiết kế riêng.** Sao chép nguyên giao diện là sao chép biểu đạt, làm clean room mất ý nghĩa. Ý tưởng chung (sidebar + chat + panel phải, có tab) thì dùng được vì phổ biến. |
| D2 | Phạm vi bản đầu | Chỉ các tính năng BoxFox cần (§3). Không dựng lại 9.000 file ZCode. |
| D3 | Runtime Agent | Dùng **backend Python BoxFox** hiện có. Không đặc tả, không viết lại `zcode-cli`, không dùng `zcode-protocol`; tự thiết kế protocol theo API BoxFox. |
| D4 | Vị trí repo sạch | Repo/thư mục mới, ví dụ `D:\create\boxfox-app`, git history mới, **không** nằm trong `research_code/`. |
| D5 | License sản phẩm | Owner chọn (MIT, proprietary…). Dependency mã nguồn mở (React, Electron…) vẫn giữ license riêng của chúng; điều đó bình thường và không liên quan tới ZCode. |
| D6 | Trong lúc chờ: BFox | Giữ `LICENSE` và khôi phục `NOTICE.md` trong BFox, **không phân phối** BFox ra ngoài. BFox chỉ là bản tham chiếu để bên bẩn quan sát. |

## 2. Vai trò và ranh giới

| Vai | Ai | Được đọc | Không được |
|---|---|---|---|
| **Bên bẩn (spec writer)** | Session này và các session đã đọc `research_code/`; owner | ZCode/BFox source, app BFox đang chạy | Viết code cho repo sạch; dán code/identifier vào spec |
| **Cổng kiểm duyệt (gatekeeper)** | Owner, hoặc một session review riêng | Spec + danh sách "từ cấm" | Thêm chi tiết từ source vào spec |
| **Bên sạch (implementer)** | **Session mới**, chỉ mở repo sạch và thư mục `specs/` đã duyệt | Spec đã duyệt, API backend BoxFox, docs công khai của thư viện | Đọc `research_code/`, BFox, ZCode, screenshot BFox, repo GitHub ZCode |

Cách cưỡng chế ranh giới với session sạch:
- Mở session ở thư mục repo sạch, không thêm `research_code` vào session.
- Đặt `.claude/settings.json` trong repo sạch với rule `deny` cho `Read`/`Grep`/`Glob`/`Bash` trỏ tới `D:/create/BoxFox-Agent-Box/research_code/**`, đồng thời chặn WebFetch tới repo ZCode.
- Prompt mở đầu của session sạch phải khai rõ: "Không tìm, đọc hay nhớ lại source ZCode/BFox; chỉ làm theo `specs/`."
- Owner không dán code, ảnh chụp hay tên biến từ BFox vào session sạch.

## 3. Phạm vi bản đầu (đề xuất, chốt ở D2)

Theo tính năng người dùng, không theo cấu trúc package ZCode:

1. **Khung app**: cửa sổ Electron, sidebar project/task, thanh tab, chia pane, theme sáng/tối.
2. **Project & workspace**: thêm/sửa/xoá project, chọn thư mục, hỏi trust thư mục.
3. **Hội thoại**: ô soạn (text, @file, đính kèm), luồng stream, block tool call, thẻ xin quyền và duyệt, dừng/thử lại.
4. **Panel làm việc**: cây file + xem trước, terminal, diff Git cơ bản.
5. **Settings**: provider/model (qua router BoxFox), quyền, giao diện.
6. **Các mảng riêng của BoxFox**: nhãn nguồn gốc, lease, audit, sandbox screen. Phần này lấy từ BoxFox chứ không từ ZCode.

Ngoài phạm vi bản đầu: plugin store, remote/VPS/mobile, web share, automation scheduler, Android, CUA plugin.

## 4. Các giai đoạn

### P0 — Dựng phòng sạch (làm ngay hôm nay)

- [ ] Owner chốt D1–D6.
- [ ] BFox: khôi phục `NOTICE.md` từ `ZCode-main`, sửa `README.md` bị `config_value`, ghi chú "chỉ tham chiếu nội bộ".
- [ ] Tạo repo sạch `boxfox-app` (git mới), gồm `specs/`, `PROVENANCE.md`, `.claude/settings.json` với rule chặn ở §2, và `LICENSE` theo D5.
- [ ] Tạo `specs/FORBIDDEN.md`: danh sách từ/identifier cấm xuất hiện trong spec và code sạch (zcode, zai, tên package `@zcode/*`, tên component/store đặc trưng của ZCode). Danh sách do bên bẩn sinh tự động từ source, chỉ gồm tên, không kèm code.
- [ ] Ghi `PROVENANCE.md`: ai thuộc bên nào, ngày tiếp xúc source.

### P1 — Đặc tả hành vi (bên bẩn)

Mỗi tính năng ở §3 có một file `specs/NN-<tên>.md`, viết theo mẫu:

- **Mục đích** và **người dùng làm gì** (user story).
- **Hành vi quan sát được**: trạng thái, chuyển trạng thái, lỗi, phím tắt, khả năng truy cập. Mô tả bằng lời, không giả mã.
- **Dữ liệu**: field nào, ý nghĩa gì. Mô tả bằng khái niệm, không lấy tên field ZCode; tốt nhất là ánh xạ trực tiếp sang API BoxFox.
- **Tiêu chí nghiệm thu**: kịch bản kiểm thử bằng lời (Given/When/Then).
- **Không ghi**: tên file, module, hàm, biến, CSS class, màu/khoảng cách cụ thể, chuỗi UI nguyên văn, cấu trúc thư mục, thuật toán đặc thù.

Nguồn ưu tiên khi viết spec: (1) nhu cầu của BoxFox, (2) quan sát app BFox đang chạy, (3) đọc source chỉ để hiểu ca biên. Thông tin lấy từ source chỉ được viết lại dưới dạng hành vi.

### P2 — Cổng kiểm duyệt

- [ ] Chạy kiểm tự động: grep spec theo `FORBIDDEN.md`, chặn khối code, chặn chuỗi tiếng Trung.
- [ ] Owner đọc và duyệt: "spec này có thể do người chưa từng thấy ZCode viết ra không?"
- [ ] Ký duyệt trong `PROVENANCE.md` (spec, ngày, người duyệt), rồi mới chuyển spec cho bên sạch.

### P3 — Thiết kế giao diện mới (bên sạch hoặc owner)

- [ ] Viết design system riêng: token màu, typography, khoảng cách, component cơ bản. Không mở `DESIGN.md` hay CSS của ZCode.
- [ ] Có thể tham khảo design system công khai khác (ví dụ Radix/shadcn primitives có license MIT) và ghi nguồn.
- [ ] Mockup các màn chính, owner duyệt.

### P4 — Triển khai (bên sạch)

- [ ] Session sạch nhận spec đã duyệt và API BoxFox; tự chọn kiến trúc và stack (React/Electron/Tailwind đều là thư viện công khai, dùng được).
- [ ] Code, comment và identifier viết bằng tiếng Anh, không có tiếng Trung.
- [ ] Mỗi tính năng có test theo tiêu chí nghiệm thu trong spec.
- [ ] Câu hỏi của bên sạch gửi về bên bẩn **bằng văn bản**. Bên bẩn trả lời bằng cách cập nhật spec, đi qua lại P2, không trả lời bằng code.

### P5 — Kiểm chứng độc lập

- [ ] Bên bẩn chạy công cụ so trùng code (ví dụ `jscpd`, so token/AST) giữa repo sạch và ZCode. Chỉ báo **tỷ lệ và vị trí trong repo sạch**, không chép đoạn ZCode sang bên sạch.
- [ ] Kiểm assets: logo, icon, font, ảnh phải mới hoặc có license riêng rõ ràng.
- [ ] Sinh danh sách third-party notices cho dependency thật sự dùng, bằng tool như `license-checker`.

### P6 — Tích hợp và nghỉ hưu BFox

- [ ] Nối app sạch vào backend, router và desktop supervisor của BoxFox.
- [ ] Khi app sạch đủ tính năng §3: ngừng dùng BFox, giữ BFox ngoài mọi bản phân phối.

## 5. Bắt đầu ngay

1. Owner trả lời D1–D6.
2. Session bẩn (session này) làm P0: khôi phục NOTICE/README trong BFox, tạo khung repo sạch, `FORBIDDEN.md`, `PROVENANCE.md` và rule chặn.
3. Session bẩn viết spec đầu tiên `specs/01-app-shell.md`, rồi qua cổng P2.
4. Owner mở **session mới** ở repo sạch để bắt đầu P3/P4 với spec đã duyệt.
