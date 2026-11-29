# Số liệu nền Visual: bộ test 12 câu × 3 CLI (trước khi sửa)

Chạy 2026-11-29 trên rig c6 (app `f60e3dc`, backend `6396195c`) bằng `D:\boxfox-bench\c6\vsuite\suite.mjs`.
Câu hỏi nằm trong `prompts.json`; ảnh và JSON trong `vsuite\out\<cli>\`. Lượt Antigravity Gemini 4 Hydrogen đang chạy,
sẽ bổ sung khi xong. Plan liên quan: `PLAN-visuals-motion-quality-2026-11-29.md`.

Ký hiệu trong bảng:
- `v1`/`v2`: số hình mới; `v0`: không vẽ.
- Thời gian: tính đến khi trả lời xong.
- Độ dài chữ: số ký tự phần chữ, không tính hình.
- Token: token ra.
- "trên/dưới": phần chữ nhắc "sơ đồ trên", "hình dưới"…
- Câu `transformer-layer` và `transformer-mha` là hai câu hỏi tiếp về Transformer, thêm vào bộ test sau khi Haiku và Codex đã chạy qua phần Transformer, nên chỉ Antigravity có số liệu.

| Câu | Haiku 5.5 High | Codex Sol Medium | Antigravity Neon Medium | Kỳ vọng |
|---|---|---|---|---|
| Transformer | v1 · 77 s · 4 053 · 15k · *trên/dưới* | v2 · 111 s · 1 674 · 3,6k | v1 · 125 s · 3 206 · 15k | vẽ |
| Transformer: một layer | – | – | v1 · 111 s · 3 544 · 14k · *trên/dưới* | vẽ chi tiết |
| Transformer: zoom MHA | – | – | v1 · 62 s · 3 109 · 6,3k | vẽ chi tiết |
| KV cache | v1 · 50 s · 1 525 · 8,7k | v1 · 77 s · 1 009 · 1,7k | v1 · 105 s · 1 350 · 11k | vẽ |
| Causal mask | **v0** · 29 s · 2 546 · 3,6k | v1 · 62 s · 934 · 1,2k | v1 · 89 s · 1 377 · 9,1k · *trên/dưới* | vẽ |
| Chat 1 triệu user | v1 · 95 s · 4 975 · 19k · *trên/dưới* | v1 · 131 s · 4 898 · 4,3k | v1 · 144 s · 5 148 · 18k | vẽ |
| Hỏi tiếp: region sập | v1 (hình mới) · 59 s | v2 (hình mới) · 110 s | v1 (hình mới) · 171 s · 21k | sửa hình cũ |
| FAQ 200 câu (lắt léo) | v0 · 29 s | v1 · 62 s | v1 · 98 s · 9,4k | không cần vẽ |
| OAuth PKCE | v1 · 53 s | v1 · 62 s | v1 · 135 s · 15k | vẽ |
| REST/gRPC/GraphQL | v1 · 38 s · **418** | v1 · 65 s | v1 · 95 s · *trên/dưới* | vẽ |
| Giá GPU (một phép tính) | **v1** · 26 s | v0 · 32 s | v0 · 23 s | không vẽ |
| Python sort (đối chứng) | v0 | v0 | v0 | không vẽ |

**Độ dài code mỗi hình:** Haiku 1,3–7,2 KB · Codex 2–10 KB · Antigravity **11–25 KB**.
**Không CLI nào** vẽ bằng ASCII hay mermaid. **Không bắt được** lỗi cửa sổ 722 px trong lượt chạy này.

## Chấm theo tiêu chí

| Tiêu chí | Haiku | Codex | Antigravity Neon |
|---|---|---|---|
| D1 Vẽ đúng lúc | 2 lỗi: không vẽ causal mask; vẽ bài giá GPU | 1 lỗi nhẹ: vẽ câu FAQ | 1 lỗi nhẹ: vẽ câu FAQ |
| D2 Hợp bố cục | OAuth đúng dạng sequence; Transformer hai cột nhưng đi từ trên xuống; KV cache là chuỗi viên thuốc | OAuth sequence chuẩn, rõ nhất; causal mask là ma trận 0 / −∞ (tốt nhất); KV cache trừu tượng | Zoom MHA là ma trận 6×6 sau softmax, tổng mỗi hàng = 1 (**hình tốt nhất cả bộ**); causal mask có bước "+ Mask (tại đây)" rồi tới ma trận; OAuth lại vẽ kiểu topology với đường đánh số rối mắt; KV cache là chuỗi viên thuốc |
| D3 Đa dạng | Gần như mọi hình đều là viên thuốc | Có sequence và bảng ma trận | Gần như mọi hình đều là viên thuốc kèm tab, trừ ma trận MHA |
| D4 Đúng kỹ thuật | Transformer thiếu Add & Norm sau FFN của encoder | Đúng; OAuth có thêm "trình duyệt hệ thống", đúng thực tế | Kích thước tensor đúng (QKᵀ: (2,8,6,6); ghép head: (2,6,512)) |
| D5 Đọc riêng hình vẫn hiểu | Khá | Tốt ở sequence và ma trận | Tốt ở hình chi tiết; OAuth khó theo dõi |
| Sửa hình cũ khi hỏi tiếp | Không (vẽ mới) | Không (vẽ mới, có v2) | Không (vẽ mới) |
| Phần chữ | Dài (4–5k ký tự) ở câu lớn; quá ngắn ở REST (418) | Gọn, đủ ý | Dài, nhiều câu nhắc "trên/dưới" |
| Chi phí | Trung bình | **Rẻ nhất** ở token ra | **Đắt nhất**: 6–21k token ra, 62–171 s, code 11–25 KB |
| Chuyển động | Gần như không | Gần như không | Có chấm chạy, tab, bấm từng bước |

## Antigravity Gemini 4 Hydrogen (Medium) so với Neon (Medium)
Lưu ý: cả lượt Hydrogen chạy trong lúc cửa sổ app bị lỗi thu về **722×862** (bug cửa sổ, xem mục cuối). Vì vậy hình được
vẽ và chấm trên cột chat hẹp. Số liệu thời gian, token và quyết định có vẽ hay không vẫn dùng được.

| Câu | Neon | Hydrogen |
|---|---|---|
| Transformer | 125 s · 15k | 77 s · 15k |
| Transformer: một layer | 111 s · 14k | 62 s · 12k |
| Transformer: zoom MHA | 62 s · 6,3k | 35 s · 5,2k |
| KV cache | 105 s · 11k | 41 s · 7,9k |
| Causal mask | 89 s · 9,1k | 41 s · 6,6k |
| Chat 1 triệu user | 144 s · 18k | 65 s · 11k |
| Hỏi tiếp: region sập | 171 s · 21k (hình mới) | 50 s · 8,2k (hình mới, tự sửa thành v2) |
| FAQ (lắt léo) | 98 s · vẽ | 50 s · vẽ |
| OAuth | 135 s · 15k | 53 s · 10k |
| REST/gRPC/GraphQL | 95 s · 10k | 53 s · 9k |
| Giá GPU | không vẽ | không vẽ |
| Python sort | không vẽ | không vẽ |

- **Hydrogen nhanh hơn khoảng 2 lần** và ít token ra hơn khoảng 30%. Quyết định vẽ hay không vẽ giống hệt Neon (cả hai đều
  vẽ câu FAQ).
- **Code mỗi hình vẫn lớn: 5–22 KB.** Cách vẽ giống Neon (viên thuốc, tab, chấm chạy), nên cũng cần kit và guide ngắn như Neon.
- **Chip "Wider than the chat · Expand" (đợt 4) hiện đúng** trong tình huống thật: cột chat hẹp, hình rộng.

## Vị trí hình trong câu trả lời (3 câu giải thích nhiều phần)
Câu hỏi:
- 3 giai đoạn huấn luyện LLM (pretraining, SFT, RLHF);
- TCP rồi TLS 1.3 handshake;
- RAG phần nạp tài liệu rồi phần trả lời.

Chuỗi vị trí: `T<số ký tự chữ>`, `V` = hình.

| Câu | Haiku | Codex | Antigravity Hydrogen |
|---|---|---|---|
| 3 giai đoạn LLM | `V T2592` | `T151 V T756` | `V T1763` |
| TCP rồi TLS | `V T3265` | `T128 V T453` | `V T699` |
| RAG hai phần | `V T3943` | `T137 V T935` | `V T2341` |

- **0/9 xen kẽ, 9/9 chỉ có một hình**, dù mỗi câu hỏi có 2–3 phần.
- Haiku và Hydrogen đặt hình **lên đầu** rồi mới viết chữ. Codex có khoảng 130 ký tự trước hình, nhưng đó là câu dẫn tiến
  trình của chính nó ("Mình sẽ…"), không phải phần giải thích.
- Kết luận: đúng như owner nhận xét. Gợi ý hiện tại ("một hình", "trả lời 2–4 câu") cùng thói quen gọi tool trước rồi mới
  viết khiến hình luôn nằm đầu. Hướng sửa ghi ở P8 trong plan.

### Sau P8-a (gợi ý mới: vẽ khi lời khó theo dõi, đặt hình ngay sau đoạn nó giải thích, không mở đầu bằng hình)

| Câu | Haiku | Codex | Antigravity Hydrogen |
|---|---|---|---|
| 3 giai đoạn LLM | `T2963` (không vẽ, dùng bảng) | `T1734` (không vẽ, dùng bảng) | `T477 V T3162` |
| TCP rồi TLS | `T752 V T440 V T2771` **xen kẽ** | `T313 V T2497` | `T408 V T4307` |
| RAG hai phần | `T236 V T3724` | `T266 V T2819` | `T647 V T5342` |

- **0/9 mở đầu bằng hình** (trước: 6/9). Mọi câu trả lời đều giải thích trước, rồi mới đặt hình.
- **1/9 xen kẽ thật:** Haiku vẽ một hình cho TCP, một hình cho TLS, mỗi hình ngay sau đoạn tương ứng.
- **Agent tự quyết khi nào vẽ:** Haiku và Codex thấy câu 3 giai đoạn LLM đọc bằng chữ và bảng là đủ, nên không vẽ.
  Codex và Hydrogen chọn một hình gộp cho cả hai phần.
- Thời gian không tăng: Haiku 32–65 s, Codex 53–83 s, Hydrogen 41–56 s.

## Bug cửa sổ app (ngoài phạm vi Visual)
**Đã tìm ra nguyên nhân** (phiên điều tra riêng): hai lần chụp màn hình qua CDP chồng lên nhau trên cùng một trang làm
Chromium khôi phục sai kích thước, nên trang kẹt ở cỡ nhỏ. Lỗi do công cụ test gây ra; app sẽ được thêm cơ chế tự chỉnh lại
kích thước. Khi test: chỉ chụp một lần tại một thời điểm.

Ghi nhận ban đầu:
- **Bắt được lỗi:** suốt lượt Hydrogen (khoảng 20 phút), khung nhìn là **722×862**; sau đó tự về lại 1536×816. Ở hai lần
  trước, lỗi biểu hiện là app chỉ vẽ trong góc 722 px.
- **Trạng thái cửa sổ đã lưu** (`profile/window-state.json`): `bounds` bằng đúng mức tối thiểu 900×600, kèm `maximized: true`.
- **Vùng làm việc của màn hình đổi giữa hai lần đo** (chiều cao khả dụng 864 → 816, tức thanh taskbar ẩn hoặc hiện).
- **Nghi vấn:** cửa sổ đang maximize bị Windows khôi phục hoặc đặt lại kích thước khi vùng làm việc thay đổi, rồi
  `windowState` lưu kích thước sai. Cần một phiên điều tra riêng.

## Kết luận cho plan
1. **Hình tốt nhất đều không phải viên thuốc:** sequence OAuth (Codex), ma trận mask (Codex), ma trận attention 6×6
   (Antigravity). Điều này xác nhận P7: dạy agent chọn bố cục theo chủ đề, và có `bf-seq` / `bf-matrix` sẵn trong kit.
2. **KV cache: cả ba CLI đều vẽ chuỗi viên thuốc.** Hình mẫu P0-d (ma trận lớn dần theo thanh trượt, 1,5 KB) là kiểu cần dạy.
3. **Antigravity đắt gấp 3–10 lần** vì tự viết tab, chấm chạy và chi tiết cho từng hình. Kit (P2/P3) và guide ngắn (P5) nhắm
   đúng vào chỗ này.
4. **Không CLI nào sửa hình cũ** khi được hỏi tiếp, và nhiều câu trả lời vẫn nhắc "trên/dưới". Cần đưa hai điểm này vào
   guide (P5-b).
5. **Quy tắc "khi nào vẽ" cần đổi** như P5 (mục 3.5 của plan): Haiku vẽ bài giá GPU nhưng không vẽ causal mask.

## Sau P5 (bỏ khuôn viên thuốc, agent tự chọn hình và bố cục)
Thay đổi: `_DIAGRAM_RECIPE` không còn quy định hình khối (bỏ viên thuốc, bỏ trần 7 khối, bỏ khung 720 cố định), mà dạy
chọn bố cục theo nội dung (chồng tầng, sequence, ma trận, flow, topology, so sánh cột, timeline) và mức chi tiết theo câu
hỏi. Ví dụ MCP 9 KB bị bỏ, thay bằng 3 ví dụ ngắn khác kiểu (chồng tầng TCP/IP, sequence DNS, ma trận causal mask).
Topic `diagram`: khoảng 13,9 KB → dưới 7 KB.

**Lỗi phát hiện khi test và đã sửa:** gợi ý P8-a ("only when prose is hard") làm Haiku thôi vẽ ở 4/5 câu kiến trúc và
quay lại vẽ **ASCII** (Transformer, OAuth). Đã đổi gợi ý sang dạng kích hoạt ("Giải thích luồng, kiến trúc…? Vẽ bằng
show_visual") và cấm sơ đồ ASCII/mermaid trong chat. Sau khi sửa: 0 ASCII, Haiku vẽ lại cả 5 câu.

| Câu | Haiku | Hydrogen | Codex |
|---|---|---|---|
| Transformer (chung) | `V T1356` · chồng tầng dọc, N lần | `T565 V T1030 V T1203` · thẻ bước bấm được | `T280 V T990` · các dòng bước |
| Transformer đầy đủ | `T347 V V T2206` · hai cột encoder/decoder như bài báo | `T967 V T1734 V T1987` · có shape tensor, residual | `T329 V T1488` |
| KV cache | `V T919 V T626` · thẻ bước, có v2 | `T747 V T1774` · hai pha prefill/decode, cache lớn dần | `T285 V T1395` · bảng 2 hàng |
| OAuth PKCE | `V T3068` · sequence 4 lifeline | `T526 V T2424` | `T356 V T1945` |
| Chat 1 triệu user | `T1121 V T3193 V T1223 V T2623` | `T1215 V T5091 V T1531` | – |

- **Không còn hình viên thuốc** ở cả 3 CLI. Bố cục đổi theo chủ đề: chồng tầng cho Transformer, sequence cho OAuth, hai
  pha cho KV cache.
- **Xen kẽ:** Haiku 3/5, Hydrogen 3/5 câu có nhiều hình đặt giữa các đoạn. Haiku vẫn mở đầu bằng hình ở 3/5 câu.
- **Cần theo dõi:** khối có **viền trái màu** (giống ví dụ chồng tầng) xuất hiện ở cả 3 CLI. Có thể đang thành khuôn mới.
  Nếu lặp lại, đổi ví dụ chồng tầng sang kiểu khác.
