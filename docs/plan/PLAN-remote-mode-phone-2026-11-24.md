# Kế hoạch: Remote mode — điều khiển BoxFox từ điện thoại (bản 3)

Viết 2026-11-24, sửa 2026-11-25 (bản 2: BoxFox Connect, không cài gì trên PC), **sửa 2026-11-26 (bản 3)**: owner chốt
điện thoại dùng **app riêng (native)** vì sẽ tích hợp nhiều thứ, giao diện web không đủ. Trạng thái: R0 (gateway + Wi-Fi)
đã code và kiểm bằng curl; bản 3 thêm mục 4.6 (app native), bản đồ code `apps/mobile` (8.2) và lộ trình M0 (mục 9).
Phạm vi: điện thoại trước (iPhone và Android). Tablet, nhiều PC: để sau.

---

## 0b. Thay đổi so với bản 2 (2026-11-26)

| Bản 2 | Bản 3 |
|---|---|
| Điện thoại dùng web app (PWA) do PC phục vụ, "không cài gì" | Điện thoại dùng **app BoxFox riêng** (Expo / React Native, iOS + Android). Trên PC vẫn không cài gì thêm. Bản web remote giữ lại làm đường dự phòng/dev, không phát triển thêm giao diện |
| Khóa thiết bị bằng WebCrypto, cần HTTPS (secure context) | Khóa thiết bị lưu trong Keychain (iOS) / Keystore (Android); không phụ thuộc secure context của trình duyệt |
| Thông báo bằng Web Push; iPhone phải "thêm vào màn hình chính" | Thông báo native (APNs / FCM) do relay gửi; có nút trên thông báo, Live Activity, widget |
| App luôn cùng phiên bản với PC (PC phục vụ) | App và PC cập nhật riêng → cần **bắt tay phiên bản API** (`apiVersion`) và báo "cập nhật app/PC" khi lệch |
| — | Tích hợp native: camera/quét QR trong app, chia sẻ từ app khác vào BoxFox, giọng nói, Face ID, file, rung, deep link `boxfox://` |

## 0. Thay đổi so với bản 1

| Bản 1 | Bản 2 |
|---|---|
| Đường mặc định: Tailscale (phải cài app Tailscale trên PC + điện thoại, tạo tài khoản, bật HTTPS trong trang quản trị) | Đường mặc định: **BoxFox Connect** tích hợp sẵn: bật một công tắc trên PC, quét QR bằng camera điện thoại, xong. Không cài gì thêm |
| Relay để "sau cùng" | Relay (control plane) là một phần của lộ trình chính |
| Cổng remote chỉ nghe nội bộ, an toàn nhờ Tailscale | Cổng remote nhận kết nối từ Internet qua tunnel → xác thực phải đủ mạnh cho Internet ngay từ R1 (khóa gắn thiết bị) |
| Tailscale / LAN là đường chính | Tailscale / LAN thành tùy chọn "Nâng cao" cho người rành kỹ thuật |

## 1. Mục tiêu

Owner rời máy tính vẫn làm việc được với các task đang chạy trên PC:

1. Xem task nào đang chạy, đang chờ gì, xong chưa.
2. Đọc hội thoại (markdown, code, LaTeX), gửi tin nhắn tiếp, kèm ảnh chụp.
3. **Duyệt quyền / duyệt plan / trả lời câu hỏi của agent** trên điện thoại: lý do chính phải có remote.
4. Nhận **thông báo** khi lượt chạy xong, cần duyệt, lỗi.
5. Xem canvas/slide, review thay đổi code, ghi chú cho agent.

**Tiêu chí trải nghiệm (bắt buộc, bản 3):** người dùng mới, lần đầu, chỉ làm:
1. Trên PC: Settings → Remote → bật "Dùng BoxFox trên điện thoại" → hiện QR (kèm link tải app BoxFox).
2. Trên điện thoại: cài app BoxFox (App Store / Google Play), mở app, bấm "Quét QR" (hoặc quét QR bằng camera hệ thống:
   link mở thẳng app nhờ universal link / app link; chưa cài thì mở trang tải app).
3. Bấm "Cho phép" trên PC (xác nhận thiết bị mới).

Không tài khoản bên thứ ba, không cài gì trên PC, không cấu hình mạng/router. App điện thoại là thứ duy nhất phải cài.

Không phải mục tiêu: chạy agent trên điện thoại. Máy làm việc vẫn là PC; điện thoại chỉ là màn hình điều khiển.

## 2. Hiện trạng (đã kiểm trong code)

| Phần | Hiện có | Hệ quả cho remote |
|---|---|---|
| Backend (harness aiohttp) | Chỉ nhận host loopback. Token `BOXFOX_HARNESS_TOKEN` (Bearer) | Không mở thẳng ra mạng; cần cổng ở giữa |
| Luồng sự kiện | SSE chung `GET /api/agent/stream?after=<seq>`, có con trỏ tiếp tục, ping 15 s | Hợp mạng điện thoại chập chờn |
| Client (`packages/client`) | Đọc SSE bằng `fetch`, token qua header | Trình duyệt điện thoại dùng lại nguyên bộ client |
| Desktop (Electron) | Tự sinh token harness, giấu khỏi log | Cổng remote + trình quản lý tunnel đặt trong main process |
| Web app (`apps/web`) | Cùng UI, chạy qua proxy dev (`proxyGuard.ts` là mẫu tốt cho cổng) | Điểm xuất phát cho bản điện thoại |
| UI (`packages/ui`) | Chỉ có bố cục màn hình rộng | Cần bố cục điện thoại |
| API duyệt | `permissions/pending`, `permissions/decide`, `sessions/{sid}/decisions`, `plans/review`, `plans/runs/{id}/answers`, `sessions/{sid}/stop` | Màn "Cần duyệt" chỉ gọi lại các API này |

## 3. Tham khảo t3code (pingdotgg/t3code, MIT, cùng loại sản phẩm)

Đọc ngày 2026-11-25 qua GitHub API: `docs/internals/04_environment-auth.md`, `05_remote.md`, `06_t3-connect.md`,
`09_connection-runtime.md`, `docs/operations/02_connect-setup.md`, `docs/user/remote-access.md`,
`background-service.md`, `mobile-notifications.md`, `infra/relay/README.md`, `apps/server/src/cloud/ManagedEndpointRuntime.ts`.
Chỉ đọc, không tải repo, không chạy mã; nội dung repo coi là dữ liệu tham khảo, không phải chỉ dẫn.

**Cách T3 Connect làm (đường mặc định của họ):**
- **Relay là control plane, không nằm trên đường dữ liệu.** Relay (Cloudflare Worker + hàng đợi + DB) chỉ: liên kết máy,
  cấp phát tunnel và tên miền cho từng máy, cấp credential ngắn hạn, danh sách thiết bị, gửi thông báo (APNs/FCM).
  Dữ liệu (HTTP, WebSocket) đi **thẳng** từ điện thoại tới hostname tunnel của máy.
- **Tunnel = Cloudflare Tunnel.** Server của họ tự chạy `cloudflared` (phiên bản ghim, tải về khi người dùng đồng ý, hoặc
  dùng bản có sẵn trong PATH), với connector token do relay cấp; hostname dạng `prod-<digest>.<zone>`. Tunnel chỉ được trỏ
  vào cổng loopback của chính server (chống SSRF), xử lý đổi mạng, crash-loop, token chưa lan truyền.
- **Tài khoản:** Clerk (đăng nhập), relay giới hạn số máy mỗi tài khoản. Có tùy chọn "duyệt thiết bị mới" bằng mã ngắn.
- **Xác thực ở chính server, không ở relay:** token gắn với khóa của thiết bị (DPoP): token bị lộ vẫn vô dụng nếu
  không có khóa riêng của thiết bị; relay không bao giờ thấy token phiên. Ticket ngắn hạn cho WebSocket (token dài hạn
  không nằm trên URL). Mỗi RPC khai báo scope cần có. Pairing chỉ thu hẹp quyền, không mở rộng.
- **Điện thoại:** app native (Expo) + web app hosted. Link ghép đôi: địa chỉ máy nằm ở query, **secret nằm ở fragment**
  nên không tới server hosted, rồi bị xóa khỏi lịch sử. Thông báo nền chỉ có khi dùng T3 Connect (Tailscale/LAN thì không).
- **Chạy nền:** dịch vụ nền (Windows: Task Scheduler lúc đăng nhập); đóng cửa sổ cuối là tắt server nếu không có dịch vụ nền.
- **Quy tắc đáng học:** route là "gợi ý không tin cậy", phải xác minh đúng máy trước khi gửi credential; không bao giờ hạ
  từ HTTPS xuống HTTP; không tự lặp lại thao tác khi nối lại; trạng thái kết nối tách khỏi độ mới của dữ liệu.

**BoxFox lấy gì / khác gì:**
| Hạng mục | BoxFox |
|---|---|
| Tunnel | Cloudflare Tunnel, `cloudflared` do BoxFox tự quản (ghim phiên bản + kiểm SHA-256, tải khi người dùng bật lần đầu, hoặc đóng gói sẵn trong bộ cài) |
| Relay | Một Cloudflare Worker nhỏ của BoxFox: đăng ký máy, cấp tunnel + hostname, gửi Web Push. Không nằm trên đường dữ liệu |
| Tài khoản | Giai đoạn đầu **không cần tài khoản**: mỗi bản cài có cặp khóa riêng, relay nhận diện máy bằng khóa đó. Tài khoản (nếu cần, để quản lý nhiều máy/thiết bị) để sau |
| App điện thoại | **(bản 3)** App native Expo / React Native như t3code (họ cũng có app Expo). Web remote do PC phục vụ chỉ còn là đường dự phòng |
| Xác thực | Học DPoP: khóa thiết bị P-256 sinh trong app, lưu trong Keychain/Keystore, mỗi request ký bằng khóa đó |
| Thông báo | APNs (iOS) / FCM (Android) do relay gửi; nội dung tối thiểu |

## 4. Kiến trúc

```
App BoxFox (điện thoại)   ──HTTPS──▶  Cloudflare edge  ──tunnel──▶  cloudflared (PC)  ──▶  Remote Gateway 127.0.0.1:3150  ──▶  Harness (loopback)
        ▲                                                                                     (desktop main)
        └── APNs / FCM ◀── BoxFox Relay (Cloudflare Worker): đăng ký máy, cấp tunnel, gửi push ◀── Gateway báo sự kiện
```

### 4.1 Đường kết nối (cùng đi vào một Gateway)
| Đường | Dành cho | Cài thêm | Ghi chú |
|---|---|---|---|
| **BoxFox Connect** (mặc định) | Mọi người | Không | Cloudflare Tunnel do BoxFox quản; hostname riêng cho mỗi máy; có thông báo đẩy |
| Wi-Fi nhà (LAN) | Thử nhanh, không Internet | Không | HTTP nội bộ, dữ liệu không mã hóa trên Wi-Fi → chỉ để thử/phát triển; mặc định tắt, có cảnh báo; Windows sẽ hỏi cho phép trên mạng riêng. App native vẫn dùng được khóa thiết bị ở đây (không cần secure context), nhưng ai nghe lén Wi-Fi vẫn đọc được nội dung. Bản dựng phát hành của app chỉ cho HTTP tới địa chỉ mạng riêng |
| Tailscale | Người đã dùng Tailscale | Có (họ đã có sẵn) | Mục "Nâng cao" |

### 4.2 Remote Gateway (desktop main process)
Harness **giữ nguyên chỉ nghe loopback**. Gateway nghe `127.0.0.1:3150`; `cloudflared` trỏ tunnel vào đúng cổng này và
không gì khác. Thứ tự xử lý cố định cho mọi request: giới hạn tần suất → xác thực thiết bị → kiểm scope → route →
ghi audit. Gateway phục vụ bản web điện thoại, chuyển `/api/*` tới harness bằng harness token (điện thoại không bao giờ
biết token này), SSE không đệm, báo relay các sự kiện cần đẩy thông báo.

Vì gateway giờ **đối mặt Internet** (hostname khó đoán nhưng không bí mật), yêu cầu từ R1:
- Không có request nào được qua khi chưa ghép đôi, trừ `/remote/health` và trang ghép đôi.
- Token gắn khóa thiết bị (kiểu DPoP); thu hồi có hiệu lực ngay; khóa tạm IP khi thử sai nhiều lần.
- Không lộ thông tin trong lỗi (401/403 trống), không phục vụ file ngoài bản build, CSP chặt.

### 4.3 Relay (Cloudflare Worker của BoxFox)
- `POST /v1/machines` (ký bằng khóa máy): đăng ký máy → tạo Cloudflare Tunnel + DNS `m-<id>.connect.<domain>`, trả
  connector token. Một máy = một tunnel; xóa máy = xóa tunnel.
- `POST /v1/push` (ký bằng khóa máy): gửi Web Push tới các subscription điện thoại của máy đó; nội dung tối thiểu
  ("Task X cần duyệt"), không chứa hội thoại.
- Chống lạm dụng: giới hạn số máy mỗi IP/ngày, giới hạn push, có thể thêm "máy phải là bản BoxFox ký số" sau.
- Không lưu dữ liệu hội thoại. Lưu: id máy, khóa công khai, id tunnel, subscription push (đã mã hóa bởi trình duyệt).
- Chi phí dự kiến: Cloudflare Tunnel miễn phí; Worker gói free/5 USD; một tên miền (~10 USD/năm).

### 4.4 Cloudflare: ai phải làm gì, gói miễn phí được tới đâu (kiểm tài liệu Cloudflare 2026-11-25)

**Người dùng cuối: không làm gì với Cloudflare** (không tài khoản, không cấu hình). Mọi tunnel nằm trong **một tài khoản
Cloudflare của BoxFox**, do relay tạo qua API; máy người dùng chỉ nhận một connector token và chạy `cloudflared` với token
đó.

**Owner (một lần, khi làm R0/R3):** tạo tài khoản Cloudflare (gói Free), thêm một tên miền vào Cloudflare (ví dụ
`boxfox.app`; mua ~10 USD/năm nếu chưa có), tạo API token chỉ có quyền Tunnel + DNS của zone đó, deploy relay (Worker).

**Giới hạn đã kiểm:**
| Mục | Gói Free | Hệ quả |
|---|---|---|
| Quick tunnel (`trycloudflare.com`, không cần tài khoản) | Tối đa 200 request đồng thời, **không hỗ trợ SSE** (edge gom `text/event-stream`), không cam kết uptime, chỉ để thử | **Không dùng được để thử cập nhật trực tiếp** → R0 dùng tunnel có tên trong tài khoản của owner |
| Tunnel có tên | 1.000 tunnel/tài khoản miễn phí; thêm 4,5 USD/tunnel/tháng (tự mua, "Tunnels for Platforms" dành đúng cho kiểu mỗi khách một tunnel) | Đủ cho ~1.000 máy trước khi tốn tiền |
| Route hostname | 50.000/tài khoản | Không phải giới hạn |
| Bản ghi DNS mỗi zone | Zone Free tạo sau 2024-09-01: 200 bản ghi (tài liệu Cloudflare có chỗ ghi khác, cần kiểm lại khi tạo zone) | Mỗi máy một hostname → **khoảng 200 máy trên một zone Free**; vượt thì nâng zone (Pro 3.500) hoặc chia nhiều zone |
| Replica mỗi tunnel | 25 | Không phải giới hạn |
| Worker (relay) | Gói Free đủ cho giai đoạn đầu; gói trả phí ~5 USD/tháng khi đông người dùng | Chi phí nhỏ |

Kết luận: tài khoản Free đủ cho owner và vài trăm người dùng đầu tiên; mở rộng thì chi phí chính là DNS (nâng zone) rồi
tới tunnel vượt 1.000.

### 4.5 Bản web trên điện thoại (bản 3: chỉ còn dự phòng / dev)
Đã có từ R0 (`apps/web` `build:remote`). Giữ chạy được, không thêm tính năng; app native là đường chính.
- Phục vụ từ chính PC qua tunnel (`https://m-<id>.connect.<domain>/`): luôn khớp phiên bản PC, không cần hosting riêng.
  (Web app hosted chung để quản lý nhiều PC: để sau, như t3code.)
- QR trên PC: `https://m-<id>.connect.<domain>/pair#c=<mã ghép đôi một lần>`; fragment không tới server, bị xóa khỏi
  lịch sử ngay.
- Service worker: chỉ cache khung app + nhận push; không cache hội thoại lâu dài.

### 4.6 App điện thoại native (bản 3)

**Chọn nền tảng: Expo (React Native, TypeScript), một mã cho iOS + Android.**
| Lựa chọn | Lý do chọn / bỏ |
|---|---|
| **Expo / React Native** (chọn) | Cùng TypeScript + React với PC; dùng lại nguyên `@boxfox/protocol` và `@boxfox/client` (thuần TS, đọc SSE bằng `fetch`); có sẵn module camera, secure store, notifications, biometrics, share; t3code cũng làm vậy; build iOS trên mây (EAS) nên không cần máy Mac |
| Capacitor (bọc web UI) | Nhanh nhưng vẫn là giao diện web — đúng thứ owner nói là không đủ |
| Swift + Kotlin riêng | Trải nghiệm tốt nhất nhưng hai mã, không dùng lại TS; chỉ dùng cho phần nhỏ bắt buộc native (widget, Live Activity) qua module Expo |

**Dùng lại / viết mới:**
- Dùng lại: `@boxfox/protocol` (kiểu dữ liệu), `@boxfox/client` (transport, SSE, projection). `fetch` truyền vào từ
  `expo/fetch` (hỗ trợ đọc stream). Không dùng `packages/ui` (DOM); logic thuần (định dạng, hàng chờ ghi chú…) tách dần
  sang package chung khi app cần, không sao chép.
- Viết mới: màn hình native (danh sách task, màn task, ô chat, thẻ duyệt), render markdown native; nội dung cần HTML
  (canvas frame, slide, LaTeX khó) hiển thị trong WebView cô lập (không cầu nối JS, không mạng ngoài) hoặc ảnh tĩnh.

**Kết nối & bảo mật trong app:**
- Một "chủ kết nối" duy nhất cho mỗi PC (học t3code): tự nối lại có backoff, khi app quay lại foreground thì dò phiên
  cũ trước rồi mới nối lại; trạng thái kết nối tách khỏi độ mới của dữ liệu; nối lại không tự gửi lại thao tác.
- Bắt tay phiên bản: `GET /remote/health` trả `apiVersion`; app biết dải nó hỗ trợ, lệch thì hiện "Cập nhật app" hoặc
  "Cập nhật BoxFox trên PC" thay vì lỗi lạ.
- Secret (R0) / khóa thiết bị (R1) chỉ nằm trong `expo-secure-store` (Keychain/Keystore), không trong AsyncStorage, không log.
- R1+: điện thoại ghi nhớ khóa công khai của PC lúc ghép đôi (chống mạo danh PC, mối đe dọa #5).
- Khóa app bằng Face ID/vân tay (tùy chọn); thao tác nguy hiểm luôn hỏi lại sinh trắc học.
- Bản phát hành: chỉ HTTPS, trừ địa chỉ mạng riêng khi người dùng bật chế độ Wi-Fi.

**Tích hợp native (lý do có app riêng), theo thứ tự:**
| Nhóm | Tính năng | Giai đoạn |
|---|---|---|
| Kết nối | Quét QR trong app; deep link `boxfox://` + universal/app link `https://…/pair` | M0 (QR), R1 (link) |
| Thông báo | APNs/FCM; nút "Cho phép / Từ chối" ngay trên thông báo (mở khóa + Face ID trước khi gửi); chạm mở đúng task | R3 |
| Theo dõi | Live Activity (iOS) / Live Update (Android 16) cho task đang chạy; widget màn hình chính | M-ext |
| Nhập liệu | Ảnh/camera đính kèm; giọng nói (nhận dạng của hệ điều hành); chọn file | R2 (ảnh), M-ext |
| Chia sẻ | Share sheet: chia sẻ link/ảnh/đoạn chữ từ app khác vào BoxFox thành task mới hoặc ghi chú | M-ext |
| Khác | Rung phản hồi, chế độ tối, Siri Shortcuts / App Actions ("Hỏi BoxFox…") | M-ext |

**Phát hành:**
| | Android | iPhone |
|---|---|---|
| Thử (M0) | Expo Go (cài từ Play Store) quét QR của máy dev, hoặc APK nội bộ | Expo Go (App Store) quét QR của máy dev |
| Từ khi cần module ngoài Expo Go (Live Activity, widget, push thật) | Development build (APK) qua EAS Build | Development build qua EAS Build; cần **Apple Developer Program (99 USD/năm)** |
| Phát hành | Google Play (25 USD một lần), thử nội bộ trước | TestFlight → App Store |

Chi phí/tài khoản mới owner phải lo (không gấp cho M0): tài khoản Expo (miễn phí, cho EAS Build), Apple Developer
(nếu thử trên iPhone ngoài Expo Go), Google Play Console, Firebase project (FCM, miễn phí).

## 5. Bảo mật

### 5.1 Ghép đôi
1. PC tạo mã ghép đôi một lần (hết hạn 5 phút, dùng 1 lần, sai 5 lần thì khóa) và hiện QR.
2. App quét QR / mở link → tạo cặp khóa thiết bị ECDSA P-256 (bản 3: lưu trong Keychain/Keystore qua secure store;
   khóa phần cứng Secure Enclave/StrongBox khi có module) → gửi khóa công khai + mã ghép đôi + tên thiết bị; nhận và
   ghi nhớ khóa công khai của PC.
3. PC hiện "Điện thoại *iPhone của …* muốn kết nối — Cho phép / Từ chối". Chỉ khi bấm Cho phép mới cấp phiên.

### 5.2 Phiên và quyền
- Phiên gắn khóa thiết bị: mỗi request kèm chữ ký ngắn hạn (method + path + thời điểm + nonce); gateway chặn replay.
- Scope theo thiết bị, chọn lúc ghép đôi (mặc định 3 scope đầu): `tasks:read`, `tasks:operate`, `approvals:decide`,
  `tasks:create`, `review:read`, `terminal:read`. Đổi quyền = ghép lại; nối lại không đổi quyền.
- **Luôn chặn từ điện thoại**: bật Full access, sửa luật quyền vĩnh viễn, cài đặt bảo mật/provider/API key, xóa task/
  project, terminal tương tác, điều khiển chuột-bàn phím, đổi cài đặt Remote. Duyệt lệnh shell nguy hiểm: yêu cầu xác
  thực lại trên điện thoại (WebAuthn/Face ID) trước khi gửi.
- Thiết bị không dùng 30 ngày phải ghép lại. Thu hồi trên PC cắt luồng đang mở ≤ 1 giây. Công tắc tắt khẩn cấp đóng
  tunnel ngay.

### 5.3 Quyền riêng tư (phải nói rõ với người dùng)
Cloudflare Tunnel giải mã TLS ở edge của Cloudflare: Cloudflare về kỹ thuật có thể thấy nội dung đi qua (như mọi dịch vụ
web dùng Cloudflare). Relay của BoxFox không thấy nội dung. Nếu cần riêng tư tuyệt đối: thêm lớp mã hóa đầu-cuối ở tầng
ứng dụng (giai đoạn sau) hoặc dùng LAN/Tailscale.

### 5.4 Mô hình mối đe dọa (ai có thể tấn công, chặn bằng gì)

| # | Kẻ tấn công / sự cố | Họ muốn | Chặn bằng | Giai đoạn |
|---|---|---|---|---|
| 1 | Người lạ trên Internet tìm ra hostname của máy | Điều khiển agent trên PC | Không ghép đôi thì mọi route (trừ health, trang ghép đôi) trả 401 trống; mã ghép đôi dùng 1 lần, 5 phút, cần bấm Cho phép trên PC; giới hạn tần suất ở gateway và ở edge Cloudflare | R1 |
| 2 | Lộ link/QR/token (chụp màn hình, log, gửi nhầm) | Dùng lại phiên | Token gắn khóa thiết bị: không có khóa riêng (không xuất được khỏi trình duyệt) thì token vô dụng; secret chỉ ở fragment, bị xóa khỏi lịch sử; không bao giờ ghi token vào log | R1 |
| 3 | Bắt lại request cũ (replay) | Lặp một thao tác (ví dụ duyệt quyền) | Chữ ký request có thời điểm + nonce; gateway nhớ nonce trong cửa sổ ngắn; thao tác duyệt có id duy nhất, backend chỉ nhận một lần | R1 |
| 4 | Mất điện thoại / điện thoại bị mượn | Dùng app đang mở | Thu hồi trên PC (cắt luồng ≤ 1 s); khóa app bằng Face ID/vân tay (passkey/WebAuthn) sau N phút không dùng; thao tác nguy hiểm luôn hỏi lại | R1 thu hồi, R2 khóa app |
| 5 | **Mạo danh PC** (relay hoặc DNS bị chiếm, trỏ hostname sang máy kẻ xấu để lừa điện thoại) | Lấy dữ liệu, giả lệnh duyệt | Lúc ghép đôi, điện thoại **ghi nhớ khóa công khai của PC**; mỗi lần kết nối PC phải ký một thử thách bằng khóa đó; sai là điện thoại từ chối, không gửi gì (học quy tắc "route là gợi ý không tin cậy" của t3code) | R1 |
| 6 | Relay của BoxFox bị hack | Chiếm máy người dùng | Relay **không cấp được phiên**: phiên chỉ sinh ra từ ghép đôi có xác nhận trên PC (khác t3code, nơi relay là broker được tin). Relay chỉ có thể làm gián đoạn dịch vụ hoặc trỏ sai hostname (bị chặn ở #5). Khóa API Cloudflare của relay chỉ có quyền tunnel + DNS của zone Connect | R3 |
| 7 | Nội dung độc trong câu trả lời của agent (HTML/JS lẫn trong markdown, link lừa) | Chạy mã trong trang điện thoại để dùng khóa thiết bị | CSP chặt (không inline script, không eval, chỉ `'self'`), làm sạch markdown/HTML khi render, Trusted Types; link ngoài mở tab mới có cảnh báo; thao tác nguy hiểm hỏi lại Face ID nên XSS không tự duyệt được | R0 CSP, R2 render |
| 8 | Lợi dụng điện thoại để phá máy (vô tình hoặc cố ý) | Bật Full access, xóa dữ liệu, mở terminal | Danh sách luôn chặn (mục 5.2), scope theo thiết bị, chỉ làm được trên PC | R0 bảng, R1 thực thi |
| 9 | Người dùng khác trên cùng PC (Windows nhiều tài khoản) | Gọi vào cổng 127.0.0.1:3150 | Gateway vẫn đòi xác thực thiết bị như từ Internet; không tin kết nối loopback | R0 |
| 10 | Chuỗi cung ứng: `cloudflared` giả, bản cập nhật bị chèn | Chạy mã lạ trên PC | Chỉ tải từ bản phát hành chính thức, ghim phiên bản + SHA-256, hỏi trước; hoặc đóng gói trong bộ cài đã ký | R0 |
| 11 | Cloudflare (hoặc ai có quyền ở edge) đọc dữ liệu | Xem hội thoại, mã nguồn | Nói rõ với người dùng (5.3); tùy chọn **mã hóa đầu-cuối tầng ứng dụng**: khóa trao đổi lúc ghép đôi, nội dung request/sự kiện mã hóa giữa điện thoại và PC, Cloudflare chỉ thấy dữ liệu đã mã hóa | Sau (R5+) |
| 12 | Thông báo đẩy lộ nội dung trên màn hình khóa | Đọc hội thoại | Nội dung đẩy tối thiểu ("Task X cần duyệt"), không chứa hội thoại; chi tiết chỉ tải khi mở app đã mở khóa | R3 |
| 13 | Tấn công từ chối dịch vụ | Làm PC/agent quá tải | Rate limit ở edge (luật Cloudflare) + gateway; giới hạn kích thước request; không chạy việc nặng khi chưa xác thực | R1 |

Kiểm thử bảo mật bắt buộc trước khi bật cho người dùng ngoài owner (R5): `/security-review` trên toàn bộ `remote/` và
relay; kịch bản tấn công theo bảng trên (mỗi dòng ít nhất một test tự động); rà log không chứa token; một người ngoài
xem lại thiết kế ghép đôi + chữ ký request.

## 6. Tính năng trên điện thoại (ưu tiên)

**P0 (bản tối thiểu):** danh sách task theo trạng thái; màn task (hội thoại, phân trang, tin mới trực tiếp); ô chat (gửi,
đính ảnh, Stop, chọn CLI/model); hộp **Cần duyệt**; trạng thái kết nối + tự nối lại + hàng đợi gửi khi mất mạng.
**P1:** thông báo đẩy; Review diff; Canvas/Slide (ảnh tĩnh, 1 frame sống, trình chiếu); ghi chú & trích dẫn (hàng chờ
chung); bảng Context + Compact; output lệnh (chỉ đọc).
**P2:** giọng nói (bàn phím giọng nói trước), tạo task mới, ảnh chụp màn hình Browser/Desktop của agent, tablet.

## 7. Giao diện

**Điện thoại:** điều hướng dưới (Tasks · Cần duyệt · Hoạt động · Cài đặt); màn task toàn màn hình, ô chat dính đáy, né
bàn phím và vùng an toàn; side pane → bảng trượt từ đáy; thẻ duyệt nút lớn, lệnh nguy hiểm tô cảnh báo; chữ ô nhập
≥ 16 px; chế độ tối theo hệ thống; kiểm font tiếng Việt.

**PC — Settings → Remote:** một công tắc "Dùng BoxFox trên điện thoại"; lần đầu: giải thích ngắn + đồng ý tải bộ kết
nối (nếu chưa đóng gói sẵn); trạng thái (Đang kết nối / Sẵn sàng / Lỗi, kèm cách sửa); nút "Thêm điện thoại" → QR; danh
sách thiết bị (tên, lần dùng cuối, quyền, Thu hồi); giữ máy thức khi remote bật; "Nâng cao": LAN, Tailscale. Thanh
trạng thái: biểu tượng điện thoại khi có thiết bị đang kết nối; mỗi thao tác từ điện thoại ghi Audit.

## 8. Bản đồ code cố định (mọi giai đoạn bám theo)

**Desktop — `apps/desktop/src/remote/`:**
| File | Vai trò | Giai đoạn |
|---|---|---|
| `index.ts` | RemoteService: bật/tắt, trạng thái, IPC với UI | R0 khung; R1 ghép đôi; R3 push; R6 chạy nền |
| `gateway.ts` | Pipeline cố định: rate limit → xác thực → scope → route → audit | R0 |
| `auth.ts` | `RemoteAuth` / `RemoteIdentity {id, label, scopes}`; R0 secret tạm | R1 `DeviceAuth` (khóa thiết bị, chữ ký request, chống replay) thay vào cùng giao diện |
| `pairing.ts` | Mã ghép đôi một lần, xác nhận trên PC | R1 |
| `policy.ts` | Bảng scope ↔ route + danh sách luôn chặn; route lạ = chặn | R0 bảng; R4 thêm route |
| `proxy.ts` | Chuyển tới harness, SSE không đệm, timeout theo route | R0 |
| `streams.ts` | Sổ luồng đang mở theo thiết bị, cắt khi thu hồi | R0; R1 thu hồi |
| `static.ts` | Phục vụ bản web điện thoại, CSP | R0; R2 bố cục; R3 service worker |
| `connector.ts` | Quản lý `cloudflared`: tìm/tải bản ghim + kiểm SHA-256 (chỉ khi người dùng đồng ý), chạy với token, sức khỏe, tự khởi động lại có giới hạn, che token trong log, chỉ trỏ tới `127.0.0.1:<gateway>` | R0 quick tunnel; R3 tunnel có tên do relay cấp |
| `relayClient.ts` | Khóa máy (tạo 1 lần, lưu an toàn), đăng ký với relay, xin connector token, gửi push | R3 |
| `lan.ts`, `tailscale.ts` | Đường nâng cao | R5 |
| `store.ts`, `audit.ts`, `rateLimit.ts` | Cấu hình (secret chỉ lưu băm), nhật ký JSONL, giới hạn tần suất | R0 |

**Relay — repo/thư mục mới `infra/relay/` (Cloudflare Worker):** `machines` (đăng ký, tunnel, DNS), `push` (Web Push
VAPID), `abuse` (giới hạn). R3.

**Web dự phòng — `apps/web` chế độ "remote"** (`build:remote` → `dist-remote`): đã có từ R0, giữ nguyên.

### 8.2 App điện thoại — `apps/mobile` (bản 3, package `@boxfox/mobile`)
| Đường dẫn | Vai trò | Giai đoạn |
|---|---|---|
| `app/_layout.tsx`, `app/(tabs)/{tasks,approvals,activity,settings}.tsx`, `app/task/[id].tsx`, `app/connect.tsx` | Expo Router: điều hướng dưới, màn task, màn kết nối | M0 |
| `src/connection/link.ts` | Đọc link/QR (`http(s)://host:port/#t=<secret>`; R1 thêm mã ghép đôi); chỉ nhận http cho địa chỉ mạng riêng | M0; R1 |
| `src/connection/credentials.ts` | Secret / khóa thiết bị trong `expo-secure-store`; không bao giờ log | M0 secret; R1 khóa + ký request |
| `src/connection/machines.ts` | Danh sách PC đã nối (tên, địa chỉ, lần cuối) — phần không bí mật | M0 |
| `src/connection/client.ts` | Dựng transport của `@boxfox/client` với `expo/fetch`, `baseUrl` = gateway, bắt tay `apiVersion` | M0 |
| `src/connection/supervisor.ts` | Chủ kết nối duy nhất: backoff có giới hạn, dò khi foreground/đổi mạng, trạng thái kết nối | M0 khung; R2 đầy đủ |
| `src/state/*` | Store (zustand) cho danh sách task, sự kiện task, hàng duyệt; chỉ ghi khi cập nhật xong | M0 |
| `src/ui/*` | Thành phần: TaskRow, MessageView (markdown), Composer, ApprovalCard, ConnectionBanner | M0; R2 hoàn thiện |
| `src/platform/{notifications,biometrics,share,haptics}.ts` | Lớp bọc module native, để test bằng bản giả | R1–M-ext |
| `src/**/*.test.ts` | Test logic thuần (không import `react-native`) chạy bằng vitest của repo | M0 |

Gateway thêm cho app: `apiVersion` trong `/remote/health`; R1 `/remote/pair/*`; R3 `/remote/push/register`.

Harness không đổi trong toàn bộ lộ trình (trừ metadata "nguồn: thiết bị X" cho Audit, nếu cần).

## 9. Lộ trình và tiêu chí nghiệm thu

| Giai đoạn | Nội dung | Xong khi | Ước lượng |
|---|---|---|---|
| **R0 Khung + thử thật** | Gateway, policy, proxy SSE, static, secret tạm, `connector.ts` chạy **tunnel có tên** bằng connector token owner tạo thủ công trong tài khoản Cloudflare Free (quick tunnel không dùng được vì không hỗ trợ SSE), bản web remote tối thiểu. Nếu owner chưa có tên miền: thử tạm qua Wi-Fi (LAN) | **2026-11-25: code xong, kiểm curl qua Wi-Fi** (401/200/403). Phần tunnel chờ tài khoản Cloudflare | 3–4 ngày |
| **M0 App native khung + Wi-Fi** (bản 3) | `apps/mobile` Expo: quét QR/dán link, secret trong secure store, danh sách task, màn task với sự kiện trực tiếp, gửi tin, Stop, thẻ duyệt quyền (Cho phép một lần / Từ chối), bắt tay `apiVersion`; chạy trong Expo Go | Owner trên điện thoại thật, cùng Wi-Fi: quét QR, thấy task, mở task, thấy tin mới trực tiếp, gửi tin, duyệt một yêu cầu quyền; typecheck + test + `expo export` sạch | 4–5 ngày |
| **R1 Xác thực cho Internet** | Ghép đôi QR + xác nhận trên PC, khóa thiết bị + ký request, scope, thu hồi, audit, công tắc tắt | Test: không ghép đôi → 401; token lộ nhưng không có khóa → 401; replay → 401; thu hồi → cắt SSE ≤ 1 s; mã ghép đôi dùng lại/hết hạn → thất bại | 4–5 ngày |
| **R2 MVP điện thoại** | P0: danh sách, màn task, ô chat, Stop, Cần duyệt, nối lại | Agent hỏi quyền → duyệt trên điện thoại → chạy tiếp; mất mạng 2 phút không mất tin | 5–7 ngày |
| **R3 BoxFox Connect + thông báo** | Relay (Worker): đăng ký máy, tunnel có tên + hostname cố định, Web Push; desktop chuyển từ quick tunnel sang tunnel có tên | Người dùng mới làm đúng 3 bước ở mục 1; khóa màn hình điện thoại, agent chờ duyệt → thông báo ≤ 10 s | 6–8 ngày |
| **R4 Màn làm việc** | P1: Review, Canvas/Slide, ghi chú, Context, output lệnh | Mỗi màn chạy ở 390 px, có test, kiểm máy thật | 6–8 ngày |
| **R5 Hoàn thiện** | Hiệu năng (task 1.000+ sự kiện mở < 2 s), offline, trợ năng, tiếng Việt, LAN/Tailscale nâng cao, `/security-review`, kiểm thử xâm nhập cơ bản | Không lỗi mức cao; owner dùng thật 1 tuần | 4–5 ngày |
| **R6 Chạy nền** | Backend + gateway + tunnel chạy không cần cửa sổ (Windows Task Scheduler), desktop nối vào khi mở | Đóng cửa sổ, khóa màn hình: điện thoại vẫn dùng được; dịch vụ chết tự lên lại ≤ 1 phút | 3–4 ngày |
| **M-ext Tích hợp native** | Live Activity / Live Update, widget, share sheet, giọng nói, Siri/App Actions, nút duyệt trên thông báo | Từng tính năng có test + kiểm máy thật; cần development build | Theo từng mục |
| Sau | Tài khoản nhiều PC, phát hành App Store / Google Play, mã hóa đầu-cuối tầng ứng dụng | Theo nhu cầu | — |

Bản 3: R2 và R4 làm trên app native (`apps/mobile`), không làm bố cục điện thoại trong `packages/ui`. R3 đổi Web Push
thành APNs/FCM.

Cách làm: mỗi giai đoạn một brief cho Gemini 4 Neon (xhigh cho gateway/xác thực/relay/kết nối, high cho giao diện),
Claude review, chạy test, kiểm trực tiếp (máy thật qua Expo Go / development build).

## 10. Rủi ro

| Rủi ro | Cách giảm |
|---|---|
| Gateway lộ ra Internet | Không ghép đôi thì không qua; khóa thiết bị + chữ ký request; giới hạn tần suất; lỗi không lộ thông tin; audit; thu hồi tức thì; `/security-review` trước khi phát hành |
| Phụ thuộc Cloudflare | Gateway không phụ thuộc loại tunnel (connector là một module); LAN/Tailscale vẫn chạy; có thể đổi nhà cung cấp tunnel |
| Giới hạn gói Free (DNS ~200 hostname/zone, 1.000 tunnel) | Đủ giai đoạn đầu; theo dõi số máy; nâng zone / mua thêm tunnel khi cần (mục 4.4) |
| PC ngủ / tắt | Giữ máy thức khi bật remote; R6 chạy nền; điện thoại báo "PC ngoại tuyến từ …" |
| Thông báo iPhone | Bản 3: app native + APNs (cần Apple Developer) |
| App và PC lệch phiên bản | `apiVersion` bắt tay; PC giữ tương thích ít nhất một phiên bản API cũ; app báo rõ cần cập nhật bên nào |
| Duyệt App Store (app điều khiển máy tính từ xa) | Nói rõ chức năng trong mô tả; không tải mã chạy từ xa vào app; tài khoản demo/PC demo cho người duyệt |
| Expo Go chỉ chạy SDK mới nhất, thiếu module riêng | M0 bám SDK mà Expo Go hiện hỗ trợ; từ M-ext chuyển sang development build |
| Relay bị lạm dụng (tạo tunnel miễn phí) | Giới hạn theo IP/khóa máy, giới hạn push, có thể yêu cầu tài khoản sau |
| Tải `cloudflared` | Chỉ từ bản phát hành chính thức, ghim phiên bản + SHA-256, hỏi người dùng trước; hoặc đóng gói sẵn trong bộ cài |

## 11. Cần owner chốt

1. ~~Duyệt hướng BoxFox Connect~~ — **đã duyệt 2026-11-25**.
2. **Tên miền và tài khoản Cloudflare Free** — giờ cần ngay từ R0 (quick tunnel không hỗ trợ SSE): owner có sẵn chưa,
   dùng tên miền nào? Owner tự tạo tài khoản và API token (Claude không tạo tài khoản, không nhập thông tin thanh toán).
3. Giai đoạn đầu **không cần tài khoản người dùng** (đề xuất), hay muốn có tài khoản ngay?
4. ~~Điện thoại chính để thử là iPhone hay Android?~~ — **Android trước** (owner chốt 2026-11-26). M0 thử bằng Expo Go
   Android; development build = APK (EAS Build hoặc Gradle cục bộ), Play Console để sau. iOS vẫn giữ tương thích trong
   code nhưng chưa kiểm máy thật.
5. Mức quyền mặc định cho điện thoại: **Duyệt** (đề xuất)? Duyệt lệnh shell nguy hiểm có cần Face ID/PIN không?
6. Cho R0 thử thật: đồng ý để tôi **tải `cloudflared` bản chính thức** (GitHub releases của Cloudflare, kiểm SHA-256) vào
   thư mục lab, chạy với connector token của tunnel owner tạo?
7. (bản 3) Thử M0 bằng **Expo Go** trên điện thoại của owner (cài từ store)? Sau M0: tạo tài khoản Expo (EAS Build),
   và nếu dùng iPhone thì Apple Developer Program (99 USD/năm) — owner tự tạo, Claude không nhập thông tin thanh toán.

---

Nguồn:
- t3code: `docs/internals/04_environment-auth.md`, `05_remote.md`, `06_t3-connect.md`, `09_connection-runtime.md`;
  `docs/operations/02_connect-setup.md`; `docs/user/remote-access.md`, `background-service.md`,
  `mobile-notifications.md`; `infra/relay/README.md`; `apps/server/src/cloud/ManagedEndpointRuntime.ts`
  (https://github.com/pingdotgg/t3code)
- WebKit, Web Push for Web Apps on iOS and iPadOS: https://webkit.org/?p=13878
- Apple, Sending web push notifications in web apps and browsers:
  https://developer.apple.com/documentation/usernotifications/sending-web-push-notifications-in-web-apps-and-browsers
- Tailscale Serve (đường nâng cao): https://tailscale.com/docs/features/tailscale-serve
- Cloudflare Quick Tunnels: https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/
- Cloudflare Tunnels for Platforms: https://developers.cloudflare.com/tunnel/features/tunnels-for-platforms/
- Cloudflare One account limits: https://developers.cloudflare.com/cloudflare-one/account-limits/
- Cloudflare DNS records (giới hạn theo gói): https://developers.cloudflare.com/dns/manage-dns-records/
