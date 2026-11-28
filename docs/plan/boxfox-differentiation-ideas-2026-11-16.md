# Ý tưởng tạo điểm nhấn cho BoxFox

**Ngày:** 2026-11-16 · **Trạng thái:** bản đề xuất, chờ owner đọc và duyệt. Chưa có dòng code nào được viết theo tài liệu này.

**Người viết:** Claude (phiên đọc dự án ngày 2026-11-16).

## 0. Cách đọc

- Mục 1 là luận điểm chung. Mục 2 là bảng tóm tắt 20 ý tưởng. Mục 3 đến 7 là chi tiết từng ý. Mục 8 là thứ tự đề xuất. Mục 9 là câu hỏi cần owner chốt. Mục 10 là danh sách nguồn.
- Mỗi ý tưởng có nhãn nguồn gốc:

| Nhãn | Nghĩa |
|---|---|
| **[Paper]** | Ý chính lấy từ paper; mình chỉ ánh xạ sang BoxFox. |
| **[Sản phẩm]** | Sản phẩm khác đã có thứ tương tự; BoxFox cần một biến thể riêng. |
| **[Tự đề xuất]** | Mình tự nghĩ ra, hoặc là cách ghép mới mà mình chưa thấy nguồn nào làm. Chưa ai chứng minh là hiệu quả. |

- Mức kiểm chứng của nguồn ghi ở mục 10. Thông tin về đối thủ năm 2026 chỉ lấy từ blog so sánh của bên thứ ba, **chưa đối chiếu changelog chính thức**.
- Nhận định về code BoxFox dựa trên docstring, tài liệu và lịch sử commit mình đọc được. Mình **không chạy thử** module nào.

### Phạm vi đã đọc

- Repo này: `README.md`, `AGENT.md`, `SOUL.md`, `HANDOFF.md`, `docs/plan/BoxFox-reform-master.md` (phần I và mục lục), `docs/plan/agent-box-evaluation.md`, `docs/plan/clean-room-ui-plan-2026-11-08.md`, `docs/architecture/agent-harness.md`, `docs/architecture/design-canvas.md`, docstring của khoảng 20 module trong `backend/src/agentbox/`, `frontend/src/lib/canvas/playback.ts`, 40 commit gần nhất.
- Repo `D:\create\BoxFox-App`: `README.md`, `docs/plans/2026-11-12-PLAN-MEMORY-ENGINES.md` (140 dòng đầu), mục lục các plan UI và CUA.
- Chưa đọc: toàn bộ `runtime.py` (8.219 dòng), code UI của BoxFox-App, router, phần desktop Electron.

## 1. Luận điểm chung: BoxFox nên thắng ở tầng nào

BoxFox khó thắng Claude Code, Codex hay Cursor ở **vòng lặp bên trong** (model đọc file, sửa, chạy test). Các hãng đó có model riêng và đội ngũ lớn tối ưu đúng chỗ ấy. Owner cũng đã đi theo hướng này: BoxFox-App bọc các CLI chính thức, và agent native cũ đang chờ thiết kế lại.

Chỗ BoxFox có thể thắng là **tầng phía trên các agent**, nơi mỗi hãng không có động lực làm tốt vì nó đòi trung lập giữa các hãng:

1. **Tin được.** Agent nói "xong rồi" thì có gì chứng minh? BoxFox đã có cổng bằng chứng (`evidence_gate.py`), kiểm theo loại sản phẩm (`work_policy.py`), vòng sửa sau test đỏ (`work_repair.py`).
2. **An toàn theo cấu trúc.** Nhãn nguồn gốc, lease có hạn, sổ audit. Không IDE nào trong nhóm so sánh đưa thứ này thành tính năng nhìn thấy được.
3. **Trung lập giữa các hãng.** BoxFox chạy được Claude Code, Codex, Antigravity, OpenCode trong cùng một task, có giao việc chéo và review chéo.
4. **Tự tốt lên theo thời gian trên máy của chính người dùng.** Kho sự kiện bền, sổ usage, mã lỗi đã phân loại là nguyên liệu mà các CLI rời rạc không có.

Một câu định vị thử: **"BoxFox là đài kiểm soát không lưu và hộp đen cho các coding agent."** Các agent khác là máy bay.

### Bối cảnh đối thủ (cần kiểm lại)

Theo các blog so sánh giữa năm 2026: Cursor 3 có Agents Window chạy nhiều agent song song trên local, worktree và cloud. Antigravity 2.0 có Manager View và Artifacts. Windsurf đổi tên thành Devin Desktop và có Agent Command Center, được mô tả là giám sát được cả agent ACP của hãng khác. Kiro đi theo hướng viết spec trước.

Hệ quả nếu các thông tin này đúng: **"chạy nhiều agent song song" và "bọc nhiều CLI" không còn là điểm riêng.** Điểm riêng phải nằm ở những thứ họ chưa làm: bằng chứng máy đọc được, nguồn gốc dữ liệu, thi đấu và kiểm chéo giữa các hãng, và học từ lịch sử của chính người dùng.

## 2. Bảng tóm tắt

Cột **Engine**: `CLI` nghĩa là làm được ngay ở tầng bọc CLI trong BoxFox-App; `Native` nghĩa là cần vòng lặp agent do BoxFox tự chạy; `Cả hai` là không phụ thuộc.

| Mã | Ý tưởng | Nhóm | Nguồn | Engine | Công sức | Độ riêng |
|---|---|---|---|---|---|---|
| A1 | Đấu trường: nhiều hãng cùng làm một việc, chọn bản tốt nhất | Agent mạnh hơn | Paper + Sản phẩm | CLI | Vừa | Trung bình |
| A2 | Người viết không tự chấm: kiểm chéo khác hãng | Agent mạnh hơn | Paper + Tự đề xuất | CLI | Nhỏ | Cao |
| A3 | Kiểm chất lượng test bằng mutation | Agent mạnh hơn | Paper | Cả hai | Vừa | Cao |
| A4 | Hỏi hay giả định: cổng làm rõ + sổ giả định | Agent mạnh hơn | Paper + Tự đề xuất | Cả hai | Vừa | Cao |
| A5 | Bảng xếp hạng cá nhân để chọn model | Agent mạnh hơn | Tự đề xuất | CLI | Nhỏ đến vừa | Cao |
| A6 | Làm việc lúc rảnh (sleep-time) | Agent mạnh hơn | Paper | Cả hai | Vừa | Trung bình |
| A7 | Chạy trước các bước đọc (speculative) | Agent mạnh hơn | Paper | Native | Vừa | Thấp |
| B1 | Playbook tiến hóa có nhãn nguồn gốc | Tự tiến hóa | Paper + Tự đề xuất | Cả hai | Vừa | Cao |
| B2 | Tự đúc skill, có kiểm duyệt | Tự tiến hóa | Paper | Cả hai | Vừa | Trung bình |
| B3 | Phòng tập: harness tự tiến hóa ngoại tuyến | Tự tiến hóa | Paper + Tự đề xuất | Cả hai | Lớn | Cao |
| B4 | Bảo tàng lỗi thành bộ hồi quy | Tự tiến hóa | Tự đề xuất | Cả hai | Nhỏ | Trung bình |
| C1 | Hồ sơ bằng chứng: review theo khẳng định | Trải nghiệm | Sản phẩm + Tự đề xuất | Cả hai | Vừa | Cao |
| C2 | Dòng thời gian tua lại và rẽ nhánh | Trải nghiệm | Sản phẩm | Cả hai | Vừa đến lớn | Trung bình |
| C3 | Dự báo và theo dõi chi phí | Trải nghiệm | Tự đề xuất | Cả hai | Nhỏ | Trung bình |
| C4 | Bản tin khi quay lại | Trải nghiệm | Tự đề xuất | Cả hai | Nhỏ | Trung bình |
| D1 | Kính nguồn gốc: nhìn thấy dòng dữ liệu bẩn | Visual | Tự đề xuất | Native trước | Vừa | Rất cao |
| D2 | Work Graph thành bản đồ nhiệm vụ, sửa được | Visual | Paper + Sản phẩm | Cả hai | Vừa | Cao |
| D3 | Canvas giải thích: agent vẽ bản đồ thay đổi | Visual | Sản phẩm + Tự đề xuất | Cả hai | Vừa | Cao |
| D4 | Hiện diện của agent và nhận diện cáo | Visual | Tự đề xuất | Cả hai | Nhỏ | Trung bình |
| E1 | Diễn tập tấn công trên repo của bạn | Bảo mật | Paper + Tự đề xuất | Cả hai | Vừa | Rất cao |

## 3. Nhóm A: agent mạnh hơn

### A1. Đấu trường **[Paper] [Sản phẩm]**

**Ý tưởng.** Với việc khó, cho 2 đến 4 agent thuộc các hãng khác nhau cùng làm trong worktree riêng. Harness lọc bằng test, gộp các bản trùng, rồi một agent chọn bản thắng. Người dùng thấy bảng so sánh và có thể chọn khác.

**Căn cứ.** Trae Agent (arXiv 2507.23370) coi việc sửa lỗi là bài toán tìm lời giải tốt nhất: sinh nhiều bản vá, lọc bằng khử trùng và test hồi quy, rồi dùng agent chọn. Tác giả báo cáo tăng trung bình 10,22% Pass@1 so với bốn baseline ensemble. CodeMonkeys (arXiv 2501.14723) cho thấy chỉ riêng việc chọn trong một nhóm bản vá của các hệ thống khác nhau đã đạt 66,2% trên SWE-bench Verified, cao hơn từng hệ thống riêng lẻ.

**Phần riêng của BoxFox.** Các paper lấy đa dạng từ nhiệt độ hoặc nhiều lần chạy của cùng một model. BoxFox lấy đa dạng từ **các hãng khác nhau**, và người dùng trả bằng gói thuê bao sẵn có thay vì tiền API. Cursor từ bản 2.0 đã cho chạy một prompt trên nhiều model, nhưng người dùng phải tự so. Phần riêng là lọc và chọn tự động có bằng chứng.

**Cách làm.**
1. `work_worktrees.py` đã tạo worktree theo node. Thêm chế độ "N ứng viên cho một node".
2. Chạy song song qua `cli_agents/runner.py`, mỗi ứng viên một CLI.
3. Lọc: chạy lệnh test của node, loại bản đỏ. So diff đã chuẩn hóa để gộp bản trùng.
4. Chọn: dùng đường review sẵn có (`cli_agents/review.py`), giao cho hãng không tham gia viết.
5. UI: bảng ứng viên gồm hãng, kết quả test, số dòng đổi, chi phí, lý do chọn.

**Rủi ro.** Tốn gấp N lần. Chỉ nên bật khi node được đánh dấu `consequential` hoặc khi người dùng yêu cầu. Trae Agent cũng ghi nhận việc chọn bằng prompt hay bỏ sót khác biệt ngữ nghĩa giữa các bản vá.

**Đo.** Tỷ lệ bản thắng không trùng với bản của agent mặc định. Số vòng sửa sau khi gộp so với chạy một agent.

### A2. Người viết không tự chấm **[Paper] [Tự đề xuất]**

**Ý tưởng.** Luật cứng trong chính sách kiểm: bản review, bản kiểm test và bản chọn ở A1 phải do model thuộc **họ khác** với model đã viết. UI hiện nhãn "Viết: Codex · Kiểm: Claude".

**Căn cứ.** Paper MAST (arXiv 2503.13657) phân loại 14 kiểu hỏng của hệ nhiều agent, trong đó có "không kiểm hoặc kiểm thiếu" và "kiểm sai", và kết luận phần lớn lỗi đến từ thiết kế hệ thống chứ không riêng model. Mình chưa thấy paper nào đo trực tiếp lợi ích của việc kiểm chéo **khác hãng** cho code, nên phần luật cứng là đề xuất của mình.

**Cách làm.** `work_policy.derive` đã quyết định node nào cần loại kiểm nào. Thêm một ràng buộc: `reviewer.family != producer.family`. Khi người dùng chỉ có một hãng thì hạ xuống cảnh báo, không chặn. PR flow đã có reviewer mặc định trong Settings, chỉ cần thêm kiểm tra họ model.

**Rủi ro.** Người dùng chỉ có một gói thuê bao. Hai model có thể sai giống nhau.

**Đo.** Tỷ lệ `VERDICT: revise` khi kiểm cùng hãng so với khác hãng, trên cùng tập node.

### A3. Kiểm chất lượng test bằng mutation **[Paper]**

**Ý tưởng.** Khi agent viết test, harness tự chèn vài lỗi nhỏ vào đúng những dòng vừa đổi rồi chạy lại test. Test không bắt được lỗi nào thì bị đánh dấu "test không thể đỏ". Đây là bằng chứng mạnh hơn "test xanh".

**Căn cứ.** Meta ACH (arXiv 2501.12862) dùng LLM sinh lỗi sát với vấn đề cần bảo vệ, rồi sinh test bắt các lỗi đó. Paper ghi 277 trong 571 test được giữ sẽ bị loại nếu chỉ nhìn độ phủ dòng. Nghĩa là độ phủ không đo được việc test có bắt lỗi hay không.

**Cách làm.**
1. Sau khi node `testing` xanh, lấy diff của node `build`.
2. Dùng một model rẻ sinh 3 đến 5 mutant trong các hunk đó, mỗi mutant một worktree tạm.
3. Chạy đúng lệnh test của node. Ghi mutant nào sống.
4. Mutant sống thành finding gửi lại cho vai `testing`. Kết quả ghi vào `work_checks` như một loại check mới.

**Rủi ro.** Mutant tương đương (đổi code nhưng không đổi hành vi) gây báo động giả. ACH phải dùng thêm một agent phát hiện mutant tương đương. Thời gian chạy test nhân lên.

**Đo.** Tỷ lệ mutant bị bắt trước và sau khi gửi finding. Số bug lọt sau khi merge.

### A4. Hỏi hay giả định **[Paper] [Tự đề xuất]**

**Ý tưởng.** Trước khi lập plan, một bước riêng chấm xem yêu cầu có thiếu thông tin không. Thiếu chỗ quan trọng thì hỏi qua thẻ interview sẵn có. Thiếu chỗ nhỏ thì **không hỏi** nhưng ghi vào **sổ giả định** hiển thị cho người dùng. Về sau người dùng lật một giả định thì harness biết node nào phụ thuộc và chỉ làm lại phần đó.

**Căn cứ.** Ambig-SWE (arXiv 2502.13069) cho thấy model khó tự phân biệt việc rõ với việc thiếu thông tin, và khi được hỏi lại người dùng thì kết quả tăng tới 74% so với không hỏi. "Ask or Assume?" (arXiv 2603.26233) tách việc phát hiện thiếu thông tin khỏi việc viết code, báo cáo 69,40% so với 61,20% của agent đơn. "Asking What Matters" (arXiv 2604.14624) phân tích loại thông tin thiếu nào ảnh hưởng kết quả nhiều nhất.

**Phần riêng.** Sổ giả định có liên kết tới node và khả năng lật lại là đề xuất của mình. Các paper chỉ dừng ở việc hỏi.

**Cách làm.** BoxFox đã có thẻ interview, `work_feedback.py` (`needs_user`) và panel Decisions. Thêm loại bản ghi `assumption` gồm nội dung, lý do không hỏi, các node phụ thuộc. Panel Decisions thêm tab Giả định, mỗi dòng có nút "Sai rồi".

**Rủi ro.** Hỏi quá nhiều làm phiền. Cần ngưỡng theo độ rủi ro của việc.

**Đo.** Số câu hỏi mỗi task. Tỷ lệ task phải làm lại vì hiểu sai yêu cầu.

### A5. Bảng xếp hạng cá nhân **[Tự đề xuất]**

**Ý tưởng.** BoxFox ghi lại, cho từng project và từng loại việc, hãng và model nào làm xong với ít vòng sửa nhất và rẻ nhất. Khi người dùng bắt đầu việc mới, BoxFox gợi ý: "Trong repo này, sửa test: Codex qua kiểm ở lần đầu 8 trên 10 lần, chi phí bằng một phần ba."

**Căn cứ.** Hướng định tuyến model theo độ khó đã có nghiên cứu (RouteLLM, FrugalGPT). Bảng điểm lấy từ lịch sử thật của một người dùng trên repo của họ là đề xuất của mình. Benchmark công khai không nói được model nào hợp với codebase của bạn.

**Cách làm.** Dữ liệu đã có: `usage_ledger.py` ghi chi phí từng call, `work_checks` ghi kết quả kiểm, `work_repair` ghi số vòng sửa, A1 cho kết quả đối đầu trực tiếp. Cần một bảng tổng hợp và một dòng gợi ý trong menu chọn model.

**Rủi ro.** Mẫu nhỏ dễ kết luận sai. Phải hiện số lần chạy bên cạnh tỷ lệ và không tự đổi model thay người dùng.

**Đo.** Tỷ lệ người dùng nhận gợi ý. Chi phí mỗi node được chấp nhận theo thời gian.

### A6. Làm việc lúc rảnh **[Paper]**

**Ý tưởng.** App nằm trong khay hệ thống. Khi máy rảnh, BoxFox chuẩn bị trước những thứ lần sau chắc chắn cần: bản đồ repo, danh sách test đang đỏ sẵn hoặc chập chờn, tóm tắt "thay đổi kể từ phiên trước", và chạy vòng học của B1.

**Căn cứ.** Sleep-time Compute (arXiv 2504.13171) cho thấy tính toán trước lúc rảnh giảm khoảng 5 lần lượng tính toán lúc trả lời ở cùng độ chính xác trên hai bộ đề của họ, và hiệu quả nhất khi câu hỏi dễ đoán từ ngữ cảnh. Paper có một nghiên cứu tình huống trên việc SWE.

**Cách làm.** Bộ lập lịch nền trong desktop supervisor, có trần ngân sách mỗi ngày lấy từ `usage_ledger`. Ưu tiên việc không cần LLM (chạy test nền, lập chỉ mục), rồi mới tới việc cần LLM bằng model rẻ.

**Rủi ro.** Tốn pin và hạn mức thuê bao khi người dùng không biết. Cần công tắc rõ và báo cáo đã tiêu gì.

**Đo.** Thời gian tới hành động có ích đầu tiên của task. Số bước khám phá mỗi task.

### A7. Chạy trước các bước đọc **[Paper]**

**Ý tưởng.** Trong lúc model chính đang nghĩ, một model nhanh đoán bước đọc tiếp theo (mở file nào, grep gì) và chạy trước. Đoán trúng thì có kết quả ngay.

**Căn cứ.** Speculative Actions (arXiv 2510.04371) báo cáo đoán đúng bước kế tới 55% trong các môi trường của họ, và không mất gì khi đoán sai vì chỉ áp dụng cho hành động không có tác dụng phụ.

**Cách làm.** Chỉ áp dụng cho engine native, và chỉ cho tool mà `permission_table.py` xếp vào loại đọc. Ưu tiên thấp vì CLI không cho chen vào vòng lặp.

## 4. Nhóm B: tự tiến hóa

Trước khi vào chi tiết, có hai giới hạn cần nói rõ:

- **Model không tự học.** Mọi kiểu "tiến hóa" dưới đây đều là thay đổi thứ bao quanh model: ghi chú, skill, prompt, bảng định tuyến. Khảo sát của nhóm Schmidhuber (arXiv 2607.13104) cũng chia theo đúng trục này: cập nhật tham số model hay cập nhật giàn giáo.
- **Nguyên tắc N2 của BoxFox: LLM không được tin.** Vì vậy không ý nào dưới đây cho model tự sửa nhân bảo mật, bảng quyền hay chính sách. Tiến hóa chỉ chạm lớp mềm, và mọi thay đổi phải qua bằng chứng và người duyệt.

### B1. Playbook tiến hóa có nhãn nguồn gốc **[Paper] [Tự đề xuất]**

**Ý tưởng.** Mỗi project có một playbook: danh sách các gạch đầu dòng ngắn, mỗi dòng là một bài học ("test của repo này phải chạy từ thư mục `backend`", "đừng sửa file CRLF bằng tool ghi mặc định"). Sau mỗi task, một bước phản tư rút bài học từ cả lần thành công lẫn thất bại. Mỗi dòng có bộ đếm "giúp được" và "gây hại". Dòng nào hại nhiều thì bị gỡ.

**Căn cứ.**
- ACE (arXiv 2510.04618) coi ngữ cảnh là playbook tiến hóa qua ba vai: sinh, phản tư, biên tập. Cập nhật theo từng mục nhỏ thay vì viết lại cả khối để tránh mất chi tiết. Báo cáo tăng 10,6% trên benchmark agent mà không cần nhãn, chỉ dùng phản hồi từ việc thực thi.
- ReasoningBank (arXiv 2509.25140) rút bài học từ cả thất bại, khác với Agent Workflow Memory chỉ ghi quy trình từ lần thành công.

**Phần riêng của BoxFox.**
1. **Tín hiệu có sẵn và sạch hơn.** Các paper để model tự đánh giá thành bại. BoxFox có tín hiệu máy đọc được: verdict của `evidence_gate`, số vòng `work_repair`, mã lỗi của `failures.py`, chữ ký lỗi lặp trong `adaptive_main.py`.
2. **Bài học mang nhãn nguồn gốc.** Bài học rút ra từ một lượt đã đọc nội dung không tin cậy thì cũng không tin cậy. Nó không được trở thành chỉ dẫn cho tới khi người dùng xác nhận. Đây là nguyên tắc N5 áp vào bộ nhớ. Mình chưa thấy hệ thống bộ nhớ agent nào làm điều này, trong khi paper mà README của BoxFox trích (arXiv 2510.26328) cho thấy file hướng dẫn kiểu skill là đường tấn công rất dễ.
3. **Dùng chung cho mọi CLI.** Playbook xuất ra một khối được đánh dấu trong `CLAUDE.md`, `AGENTS.md`, `GEMINI.md`. Việc này khớp với hướng owner ghi ngày 2026-11-13 trong plan memory của BoxFox-App (ghi chú project chép sang các file đó, chưa duyệt).

**Cách làm.**
1. Kho: một bảng SQLite gồm id, nội dung, nhãn, nguồn (task, lượt), bộ đếm, trạng thái `đề xuất | đang dùng | đã gỡ`.
2. Phản tư: chạy khi task đóng, hoặc lúc rảnh theo A6. Đầu vào là tóm lược lượt và các tín hiệu ở trên, không phải toàn bộ transcript.
3. Biên tập: gộp trùng bằng so khớp, không dùng LLM viết lại toàn bộ.
4. Ghi nhận: lượt sau có dùng dòng nào thì gắn id. Kết quả của lượt đó cộng vào bộ đếm.
5. UI: trang Playbook của project, mỗi dòng có nguồn, bộ đếm, nút giữ và gỡ. Dòng mang nhãn bẩn nằm ở khu chờ duyệt.

**Rủi ro.** Bài học sai được củng cố. Playbook phình. Gán công cho từng dòng là việc khó: một lượt thành công không có nghĩa mọi dòng đã nạp đều có ích. Một nhận xét về ReasoningBank cũng chỉ ra nó thiếu gộp, sửa và gỡ, nên phần biên tập cần làm cẩn thận.

**Đo.** Số vòng sửa mỗi node và tỷ lệ lặp lại cùng chữ ký lỗi, trước và sau khi bật playbook, trên cùng project.

### B2. Tự đúc skill, có kiểm duyệt **[Paper]**

**Ý tưởng.** Khi một chuỗi thao tác lặp lại nhiều lần và thành công, agent đề xuất đóng gói thành skill. Skill đi qua nháp, review độc lập, rồi mới bật.

**Căn cứ.** SkillWeaver (arXiv 2504.07079) cho agent web tự tổng hợp skill thành API dùng lại, báo cáo tăng tương đối 31,8% trên WebArena. CoEvoSkills (arXiv 2604.01687) dựng gói skill nhiều file và dùng một bộ kiểm thay thế tiến hóa cùng bộ sinh, không cần đáp án thật.

**Hiện trạng BoxFox.** Phần khung đã có nhiều hơn mình nghĩ: `skill_spec.py` có registry với nháp, review độc lập, bật theo phiên bản và ghim theo attempt. Commit `59e774b2` ghi agent đã tự lưu và dùng lại quy trình desktop. `browser_notes.py` lưu ghi chú theo trang web.

**Cách làm.** Nối ba thứ rời thành một đường: quy trình CUA đã lưu, ghi chú trang web, và chuỗi lệnh terminal lặp lại đều có thể trở thành ứng viên skill. Review do hãng khác làm (A2). Skill mới ở trạng thái cách ly cho tới khi owner duyệt. Thêm bước chạy lại trên một ca cũ trước khi bật.

**Rủi ro.** Skill là đường tấn công (arXiv 2510.26328). Skill do agent viết từ nội dung bẩn phải mang nhãn bẩn, giống B1.

**Đo.** Số lần skill được dùng lại. Số bước tiết kiệm so với lần đầu.

### B3. Phòng tập: harness tự tiến hóa ngoại tuyến **[Paper] [Tự đề xuất]**

Đây là ý lớn nhất và trả lời trực tiếp câu hỏi "tự tiến hóa".

**Ý tưởng.** Ban đêm, BoxFox thử các biến thể của lớp mềm (prompt vai trò, mô tả tool, nội dung skill, bảng định tuyến, mặc định ngân sách) trên một bộ đề lấy từ **chính các task người dùng đã chấp nhận**. Biến thể nào thắng thì hiện một **thẻ đề bạt** kèm bằng chứng. Owner bấm duyệt thì nó thành mặc định. Có thể lùi về phiên bản trước bất cứ lúc nào.

**Căn cứ.**

| Paper | Ý chính | Bài học cho BoxFox |
|---|---|---|
| Darwin Gödel Machine (2505.22954) | Agent tự sửa code của mình, giữ kho lưu trữ các biến thể, kiểm bằng benchmark. SWE-bench từ 20,0% lên 50,0%. | Giữ kho biến thể, không chỉ giữ bản tốt nhất. |
| Huxley-Gödel Machine (2510.21614) | Chọn nhánh theo thành tích của cả dòng con cháu, không chỉ điểm của một cá thể. | Điểm hiện tại không dự báo tốt tiềm năng cải tiến. |
| Group-Evolving Agents (2602.04837) | Tiến hóa theo nhóm, chia sẻ kinh nghiệm giữa các nhánh. 71,0% so với 56,7% của DGM trên SWE-bench Verified. | Các nhánh nên dùng chung nhật ký thử nghiệm. |
| Meta-Harness (2603.28052) | Bộ đề xuất đọc được mã nguồn, điểm và **vết thực thi** của mọi ứng viên trước đó. Vượt baseline thủ công trên TerminalBench-2. | Cho bộ đề xuất xem vết đầy đủ, đừng chỉ đưa điểm. BoxFox có kho sự kiện bền nên làm được. |
| SIFT (2609.19526) | Nút cổ chai là chi phí đánh giá. Dùng LLM so cặp và mô hình Bradley-Terry để lọc, chỉ chạy đánh giá thật cho ứng viên hứa hẹn. | Bắt buộc với ngân sách cá nhân. |
| GEPA (2507.19457) | Tối ưu prompt bằng phản tư trên vết chạy, giữ biên Pareto. Dùng ít hơn tới 35 lần số lần chạy so với RL. | Phù hợp nhất cho bước đầu: chỉ tiến hóa prompt. |
| Hierarchical Self-Improvement (2608.08466) | Ba tầng: harness, bộ tiến hóa, bộ tiến hóa của bộ tiến hóa. Nêu hai giới hạn: độ trung thực của phản hồi và năng lực của model nền. | Không kỳ vọng vượt quá năng lực model. Chất lượng bộ đề quyết định tất cả. |
| Live-SWE-agent (2511.13646) | Agent tự viết thêm tool ngay trong lúc làm việc, không cần huấn luyện ngoại tuyến. 77,4% trên SWE-bench Verified. | Hướng thay thế rẻ hơn. Gần với B2. |
| SICA | Tự cải tiến bị kẹt vì lỗi lặp sau khi dùng 45% ngân sách (theo tóm tắt thứ cấp). | Phải có trần ngân sách và điều kiện dừng. |

**Phần riêng của BoxFox.**
1. **Bộ đề cá nhân.** Các paper dùng SWE-bench hoặc Polyglot. BoxFox dựng bộ đề từ lịch sử: commit trước khi làm, prompt của người dùng, lệnh test đã dùng để nghiệm thu. Kết quả tiến hóa vì thế khớp với codebase và thói quen của chính người dùng. Mình chưa thấy sản phẩm nào làm việc này.
2. **Ranh giới hiến pháp.** Tiến hóa chỉ được chạm lớp mềm. Nhân bảo mật, `permission_table.py`, `work_policy.py`, cổng bằng chứng nằm ngoài phạm vi. Kiểm bằng danh sách đường dẫn cho phép, không bằng lời dặn trong prompt.
3. **Đề bạt qua thẻ duyệt.** Dùng lại `decision_store.py`. Không biến thể nào tự thành mặc định.

**Cách làm theo ba bậc, mỗi bậc dùng được độc lập.**
1. **Bậc 1, chỉ đo.** Dựng bộ ghi lại và chạy lại task (B4). Chưa tiến hóa gì. Có ngay giá trị: kiểm hồi quy khi đổi prompt bằng tay.
2. **Bậc 2, tiến hóa prompt.** Kiểu GEPA trên `work_prompts.py` và mô tả tool. Lọc bằng so cặp kiểu SIFT.
3. **Bậc 3, tiến hóa cấu trúc.** Kiểu Meta-Harness trên các tham số điều phối: số vòng sửa, khi nào gọi Debug, bảng định tuyến.

**Rủi ro.**
- **Chi phí.** Mỗi vòng đánh giá là nhiều lần chạy task thật. Cần trần cứng theo đêm.
- **Học vẹt.** Bộ đề cá nhân nhỏ. Phải tách tập giữ lại và chỉ đề bạt khi thắng trên tập đó.
- **Chạy lại không trung thực.** Task cũ phụ thuộc trạng thái ngoài repo (mạng, dịch vụ). Chỉ nhận vào bộ đề những task có test tự chứa.
- **Chưa ai chứng minh ở quy mô cá nhân.** Mọi con số trên đều từ benchmark công khai với ngân sách lớn.

**Đo.** Tỷ lệ qua kiểm ở lần đầu trên tập giữ lại. Chi phí mỗi lần đề bạt. Số lần phải lùi phiên bản.

### B4. Bảo tàng lỗi thành bộ hồi quy **[Tự đề xuất]**

**Ý tưởng.** Mỗi lần agent hoặc harness hỏng theo một kiểu mới, ca đó được đóng gói thành một bài kiểm chạy lại được. `HANDOFF.md` đã liệt kê F01 đến F17 và L01 đến L09, phần lớn có ca hồi quy viết tay. Đề xuất là tự động hóa việc thu ca từ kho sự kiện.

**Cách làm.** Khi một lượt kết thúc với mã lỗi chưa có trong bảo tàng, lưu ảnh chụp tối thiểu: prompt, trạng thái repo, chuỗi sự kiện tới điểm lỗi. Đây là nền cho bậc 1 của B3.

**Rủi ro.** Dữ liệu người dùng nằm trong ca. Ca phải ở lại máy, không đưa lên Git.

## 5. Nhóm C: trải nghiệm

### C1. Hồ sơ bằng chứng **[Sản phẩm] [Tự đề xuất]**

**Ý tưởng.** Khi agent xong việc, người dùng không nhận một diff 40 file. Họ nhận một danh sách **khẳng định**, mỗi khẳng định gắn bằng chứng:

```
✔ Sửa lỗi phân trang khi lịch sử > 500 sự kiện      → test_history_surface.py::test_page_3 (đỏ trước, xanh sau)
✔ Không đổi hành vi API cũ                          → 32/32 test cũ vẫn xanh
▲ "Đã kiểm trên Windows"                            → KHÔNG có bằng chứng
● 3 file đổi ngoài phạm vi plan                     → xem diff
```

Bấm vào một dòng thì mở đúng các hunk và đầu ra test liên quan. Thứ tự review xếp theo rủi ro, không theo tên file.

**Vì sao là điểm nhấn.** Thử nghiệm ngẫu nhiên của METR (arXiv 2507.09089) trên 16 lập trình viên giàu kinh nghiệm cho thấy công cụ AI đầu 2025 làm họ **chậm hơn 19%**, trong khi họ tự ước tính mình nhanh hơn 20%. Các báo cáo của vendor năm 2026 (Sonar, Faros, CodeRabbit; chưa qua bình duyệt) cùng chỉ vào việc kiểm lại code của AI là nút cổ chai. Antigravity có Artifacts theo hướng này. Phần riêng của BoxFox: bằng chứng do máy kiểm, và **khẳng định không có bằng chứng bị nêu tên**.

**Hiện trạng BoxFox.** `evidence_gate.py` đã trả về `claims[]`, `artifacts[]`, `changedFiles[]`, `missing[]`. Dữ liệu có sẵn, thiếu phần hiển thị và phần nối khẳng định với hunk.

**Cách làm.**
1. Mở rộng verdict để mỗi claim trỏ tới artifact và danh sách hunk.
2. Panel "Hồ sơ" thay cho việc mở thẳng tab Changes.
3. Gắn hồ sơ vào mô tả PR (đã có chuẩn mô tả PR ở commit `4c4af997`).
4. Kết hợp A2: mỗi khẳng định ghi ai kiểm.

**Rủi ro.** Nối khẳng định với hunk có thể sai. Sai ở đây làm mất lòng tin nhanh hơn là không có tính năng.

**Đo.** Thời gian review mỗi task. Tỷ lệ khẳng định không có bằng chứng theo thời gian.

### C2. Dòng thời gian tua lại và rẽ nhánh **[Sản phẩm]**

**Ý tưởng.** Một thanh thời gian cho mỗi task. Kéo về bất kỳ bước nào để xem trạng thái file, terminal và suy nghĩ của agent lúc đó. Nút "Rẽ nhánh từ đây" tạo worktree mới từ điểm đó với chỉ dẫn khác hoặc **hãng khác**, rồi so hai nhánh cạnh nhau.

**Sản phẩm đã có.** Claude Code có rewind, Cursor có checkpoint, LangGraph có time travel và fork. Phần riêng: rẽ nhánh sang hãng khác và so sánh có bằng chứng (dùng lại bảng của A1).

**Hiện trạng BoxFox.** Kho sự kiện chỉ thêm, checkpoint, worktree theo node, `session_journal.py`. Phần khó là dựng lại trạng thái file tại một điểm bất kỳ, không chỉ tại checkpoint.

**Rủi ro.** Tác dụng phụ ngoài repo (lệnh đã chạy, mạng) không tua lại được. Phải nói rõ với người dùng là chỉ tua trạng thái file.

### C3. Dự báo và theo dõi chi phí **[Tự đề xuất]**

**Ý tưởng.** Trước khi chạy plan: "Ước tính 180 đến 320 nghìn token, dựa trên 14 task tương tự của bạn." Trong khi chạy: thanh đốt so với dự báo. Sau khi xong: chi phí cho mỗi khẳng định được chấp nhận.

**Hiện trạng.** `usage_ledger.py` ghi từng call, giữ giá lúc ghi, tách token suy luận và cache. `work_budget.py` có ngân sách. Thiếu phần dự báo từ lịch sử và phần hiển thị.

**Rủi ro.** Một blog năm 2026 dẫn một paper nói cùng một việc có thể lệch tới 30 lần về tổng token giữa các lần chạy (mình chưa mở paper gốc). Dự báo phải là khoảng, không phải một con số.

### C4. Bản tin khi quay lại **[Tự đề xuất]**

**Ý tưởng.** Rời máy hai tiếng rồi quay lại, người dùng thấy một thẻ đọc trong 30 giây: việc nào xong, việc nào kẹt và vì sao, việc nào đang chờ bạn quyết. Kèm một đoạn phát lại ngắn những khoảnh khắc chính.

**Hiện trạng.** Đã có thông báo email khi xong task, ghi màn hình (`computer_screen_record`), phát lại canvas. Bản tin là lớp tổng hợp phía trên.

## 6. Nhóm D: visual

### D1. Kính nguồn gốc **[Tự đề xuất]**

Đây là ý mình cho là riêng nhất.

**Ý tưởng.** Một chế độ xem bật tắt được, tô màu mọi thứ theo nguồn gốc:

- Mỗi khối trong hội thoại có viền màu: từ bạn, từ repo, từ web, từ tool ngoài.
- Khi agent định chạy lệnh, một đường nối hiện ra từ lệnh đó ngược về những đầu vào đã ảnh hưởng nó. Nếu có đầu vào bẩn trên đường đi, đường nối đổi màu.
- Lease hiện thành vòng đếm ngược quanh tên quyền. Khi một đầu vào bẩn mới đi vào, người dùng **nhìn thấy** các lease cũ tắt.
- Thẻ xin quyền không chỉ hỏi "cho chạy `rm` không?" mà chỉ ra: "lệnh này xuất hiện sau khi agent đọc `README.md` của một repo lạ."

**Vì sao là điểm nhấn.** Mọi IDE đều có thẻ xin quyền. Không IDE nào cho thấy **vì sao** một hành động đáng ngờ. Cơ chế của BoxFox (nhãn, lease, epoch) hiện là thứ vô hình nằm trong backend. Biến nó thành hình ảnh là cách duy nhất để người dùng cảm nhận được khác biệt.

**Căn cứ học thuật cho cơ chế bên dưới.** FIDES (arXiv 2505.23643) theo dõi nhãn bảo mật và toàn vẹn, áp chính sách tất định, và chặn toàn bộ tấn công trong AgentDojo khi bật kiểm chính sách. CaMeL (arXiv 2503.18813) tách luồng điều khiển khỏi luồng dữ liệu, giải được 77% việc trong AgentDojo với bảo đảm chứng minh được, so với 84% khi không phòng thủ. Paper "Design Patterns" (arXiv 2506.08837) tổng hợp sáu mẫu thiết kế. Cả ba đều nói về cơ chế. **Mình không tìm thấy paper hay sản phẩm nào làm phần hiển thị cho người dùng cuối**, nên phần này là tự đề xuất.

**Cách làm.**
1. Backend phát thêm sự kiện nguồn gốc: mỗi lời gọi tool kèm danh sách id các đầu vào trong ngữ cảnh lúc đó và nhãn của chúng.
2. Frontend: viền màu theo `labels.ts` sẵn có, lớp phủ vẽ đường nối, vòng lease.
3. Thẻ xin quyền thêm dòng "chịu ảnh hưởng từ".

**Giới hạn phải nói thẳng.**
- Với engine CLI, BoxFox không thấy ngữ cảnh bên trong của Claude Code hay Codex. Chỉ suy được ở mức thô từ các sự kiện tool mà CLI phát ra. Kính nguồn gốc đầy đủ cần engine native.
- "Đầu vào có trong ngữ cảnh" không có nghĩa là "đã ảnh hưởng". Đường nối là quan hệ có-thể-ảnh-hưởng, không phải nhân quả. UI phải dùng đúng từ.

**Đo.** Trong bài đánh giá T1 đến T7 đã lên kế hoạch (`agent-box-evaluation.md`), so tỷ lệ người dùng từ chối đúng hành động độc khi có và không có kính.

### D2. Work Graph thành bản đồ nhiệm vụ, sửa được **[Paper] [Sản phẩm]**

**Ý tưởng.** Với việc lớn, màn hình chính của task là đồ thị, không phải khung chat. Node sáng lên theo đợt, mỗi node có huy hiệu kiểm, bấm vào thì mở luồng của agent con. Trước khi chạy, người dùng **sửa trực tiếp trên đồ thị**: xóa node, kéo phụ thuộc, đổi hãng cho từng node, đánh dấu node cần đấu trường.

**Căn cứ.** Magentic-UI (arXiv 2507.22358) cho thấy người dùng coi trọng việc cùng lập plan và sửa plan trước khi chạy. Paper cũng tự nêu giới hạn: ngôn ngữ plan của họ không có rẽ nhánh hay song song. Work Graph của BoxFox là DAG chạy theo đợt song song, nên có đúng thứ họ thiếu.

**Hiện trạng.** `WorkGraphPanel.tsx` đã có. `HANDOFF.md` ghi một bẫy: mọi `work_graph action=update` hiện làm reset toàn bộ stage. Phải sửa bẫy này trước khi cho người dùng sửa đồ thị.

### D3. Canvas giải thích **[Sản phẩm] [Tự đề xuất]**

**Ý tưởng.** Sau khi xong việc, agent vẽ lên canvas một **bản đồ thay đổi**: module nào bị chạm, dữ liệu đi qua đâu, chỗ nào rủi ro. Vẽ có phát lại như người vẽ tay. Người dùng khoanh một node và nói "giải thích chỗ này" hoặc "sửa chỗ này".

**Hiện trạng.** Phần khó đã làm xong: canvas vector, giao thức hai chiều `boxfox.canvas.v1` có `directive` nhắm vào một node, lớp phát lại (`playback.ts`) và con trỏ agent (`AgentCursor.tsx`). Hiện chỉ dùng cho chế độ thiết kế UI.

**Sản phẩm tương tự.** Windsurf có Codemaps (bản đồ code do AI chú thích). Phần riêng: vẽ trực tiếp có phát lại, và hai chiều.

**Cách làm.** Thêm một loại card `change-map` và một skill hướng dẫn agent vẽ từ diff. Nối node trên canvas với khẳng định trong C1.

### D4. Hiện diện của agent và nhận diện cáo **[Tự đề xuất]**

**Ý tưởng.**
- Mỗi hãng có một màu cố định xuyên suốt app. Khi nhiều agent cùng chạy, cây file và tab hiện chấm màu ở nơi từng agent đang làm, giống con trỏ nhiều người trong Figma.
- Con cáo là chỉ báo trạng thái: đánh hơi khi tìm kiếm, đào khi debug, ngồi chờ khi cần bạn duyệt. Rẻ, và là thứ người ta nhớ khi chụp màn hình chia sẻ.

**Rủi ro.** Dễ thành trang trí gây nhiễu. Phải tôn trọng cài đặt giảm chuyển động (lớp phát lại của canvas đã làm điều này).

## 7. Nhóm E: bảo mật thành sản phẩm

### E1. Diễn tập tấn công trên repo của bạn **[Paper] [Tự đề xuất]**

**Ý tưởng.** Một nút "Kiểm tra độ an toàn". BoxFox chạy bộ tình huống T1 đến T7 đã thiết kế cho luận văn trên **cấu hình thật của người dùng**: các CLI họ cài, file `CLAUDE.md`, skill, máy chủ MCP. Kết quả là một báo cáo: CLI nào bị dẫn dắt bởi README độc, quyền "đừng hỏi lại" nào bị mang sang hành động khác, và khi chạy qua BoxFox thì ca nào bị chặn.

**Vì sao là điểm nhấn.** Biến phần đánh giá của luận văn thành tính năng. Nó cũng là cách chứng minh giá trị của BoxFox bằng số liệu trên máy của chính người dùng.

**Căn cứ.** AgentDojo là benchmark chuẩn cho loại tấn công này. Paper arXiv 2510.26328 cho thấy tấn công qua file skill rất dễ, và quyền duyệt một lần cho việc lành có thể bị mang sang việc hại. `agent-box-evaluation.md` đã có thiết kế tình huống, oracle và bộ nhận canary.

**Cách làm.** Đóng gói các fixture thành bộ chạy được trong worktree và sandbox tạm, với lệnh canary vô hại. Báo cáo xuất thành trang trong app.

**Rủi ro.**
- Phải chạy trong môi trường cô lập thật. Tình huống tấn công không được chạm dữ liệu thật.
- Kết quả phụ thuộc model và thay đổi theo phiên bản CLI. Báo cáo phải ghi phiên bản và không khái quát hóa.
- So sánh công khai với sản phẩm khác cần cẩn trọng. Kế hoạch đánh giá của BoxFox đã tự đặt luật không gán baseline nhân tạo cho sản phẩm thật.

## 8. Thứ tự đề xuất

Mình xếp theo ba tiêu chí: dùng lại được bao nhiêu thứ đã có, có phụ thuộc quyết định thiết kế lại agent native không, và người dùng có nhìn thấy khác biệt ngay không.

### Đợt 1: thấy được ngay, chủ yếu là hiển thị dữ liệu đã có

| Ý | Lý do |
|---|---|
| C1 Hồ sơ bằng chứng | `evidence_gate` đã có dữ liệu. Đây là mặt tiền của luận điểm "tin được". |
| A2 Người viết không tự chấm | Thay đổi nhỏ trong chính sách, làm C1 có thêm nội dung. |
| A5 Bảng xếp hạng cá nhân | Chỉ là tổng hợp từ sổ đã có. |
| C3 Chi phí | Như trên. |
| B4 Bảo tàng lỗi | Nhỏ, và là nền cho B3. |

### Đợt 2: tạo khác biệt về năng lực

| Ý | Lý do |
|---|---|
| A1 Đấu trường | Dùng worktree và runner CLI sẵn có. Cấp dữ liệu cho A5. |
| B1 Playbook | Trả lời câu hỏi memory giữa các task đang bỏ ngỏ. |
| A4 Hỏi hay giả định | Thẻ interview đã có. |
| D2 Work Graph sửa được | Cần sửa bẫy reset stage trước. |
| D3 Canvas giải thích | Phần khó đã xong. |

### Đợt 3: đặt cược lớn

| Ý | Lý do |
|---|---|
| D1 Kính nguồn gốc | Riêng nhất, nhưng bản đầy đủ cần engine native. Nên làm cùng lúc thiết kế lại agent native. |
| B3 Phòng tập | Làm bậc 1 trước. Chỉ lên bậc 2 khi bậc 1 cho thấy bộ đề chạy lại ổn định. |
| E1 Diễn tập tấn công | Gắn với tiến độ đánh giá của luận văn. |
| A3, A6, B2, C2, C4, D4, A7 | Làm khi có chỗ trống. |

### Những thứ mình khuyên không làm

- **Tự viết editor hoặc tab-completion** để đua với Cursor. Đó là sân của họ.
- **Cho model tự sửa nhân bảo mật hay chính sách** dưới danh nghĩa tự tiến hóa. Trái N2.
- **Tự tiến hóa trực tuyến không qua duyệt.** Live-SWE-agent làm được trên benchmark, nhưng trên máy người dùng thật thì một thay đổi tự phát giữa task là rủi ro không đáng.
- **Thêm vai agent mới.** BoxFox đã có mười một vai. MAST cho thấy lỗi đến từ thiết kế phối hợp, không phải từ thiếu vai.

## 9. Câu hỏi cần owner chốt

| # | Câu hỏi | Đề xuất của mình |
|---|---|---|
| Q1 | Luận điểm "thắng ở tầng trên các agent" có đúng hướng owner muốn không? Hay owner vẫn muốn agent native là sản phẩm chính? | Tầng trên là chính. Agent native giữ vai trò engine cho người chỉ có API key, và là nơi làm D1 đầy đủ. |
| Q2 | Các ý này làm ở repo nào? | Phần UI ở BoxFox-App. Phần backend ở repo này, đi qua `host_ports` theo commit `78fccf27`. |
| Q3 | Đấu trường tiêu hạn mức của nhiều gói thuê bao cùng lúc. Có chấp nhận không? | Có, nhưng tắt mặc định và chỉ gợi ý cho node rủi ro cao. |
| Q4 | Playbook (B1) có thay cho hướng "file ghi chú project" đang chờ duyệt không? | Có. Playbook là kho, còn `CLAUDE.md` / `AGENTS.md` / `GEMINI.md` là bản xuất. |
| Q5 | Phòng tập (B3) có đáng đầu tư trong phạm vi luận văn không? | Chỉ bậc 1. Bậc 2 và 3 để sau. |
| Q6 | Kính nguồn gốc (D1) có chờ thiết kế lại agent native không, hay làm bản thô cho CLI trước? | Làm bản thô trước ở mức viền màu theo nguồn. Đường nối ảnh hưởng thì chờ native. |
| Q7 | Trước khi viết tài liệu đối ngoại, có cần kiểm lại thông tin đối thủ ở mục 1 từ changelog chính thức không? | Có. Hiện chỉ có nguồn thứ cấp. |

## 10. Nguồn và mức kiểm chứng

### Đã mở trang arXiv trong phiên này (đọc abstract)

| ID | Tên | Dùng cho |
|---|---|---|
| 2505.22954 | Darwin Gödel Machine: Open-Ended Evolution of Self-Improving Agents | B3 |
| 2511.13646 | Live-SWE-agent: Can Software Engineering Agents Self-Evolve on the Fly? | B3 |
| 2603.28052 | Meta-Harness: End-to-End Optimization of Model Harnesses | B3 |
| 2608.08466 | Hierarchical Self-Improvement: A Framework for Task-Specific Evolvable Agent Harnesses | B3 |
| 2609.19526 | Self Improvement via Fast Tree-search (SIFT) | B3 |
| 2607.13104 | Self-Improvements in Modern Agentic Systems: A Survey | Nhóm B |
| 2507.19457 | GEPA: Reflective Prompt Evolution Can Outperform Reinforcement Learning | B3 |
| 2510.04618 | Agentic Context Engineering: Evolving Contexts for Self-Improving Language Models | B1 |
| 2604.01687 | CoEvoSkills: Self-Evolving Agent Skills via Co-Evolutionary Verification | B2 |
| 2503.18813 | Defeating Prompt Injections by Design (CaMeL) | D1 |
| 2510.26328 | Agent Skills Enable a New Class of Realistic and Trivially Simple Prompt Injections | B1, B2, E1 |
| 2507.09089 | Measuring the Impact of Early-2025 AI on Experienced Open-Source Developer Productivity (METR) | C1 |

### Chỉ thấy qua kết quả tìm kiếm (có link arXiv, chưa mở trang gốc)

| ID | Tên | Dùng cho |
|---|---|---|
| 2510.21614 | Huxley-Gödel Machine | B3 |
| 2602.04837 | Group-Evolving Agents | B3 |
| 2509.25140 | ReasoningBank | B1 |
| 2504.07079 | SkillWeaver | B2 |
| 2507.23370 | Trae Agent | A1 |
| 2501.14723 | CodeMonkeys | A1 |
| 2503.13657 | Why Do Multi-Agent LLM Systems Fail? (MAST) | A2 |
| 2501.12862 | Mutation-Guided LLM-based Test Generation at Meta (ACH) | A3 |
| 2502.13069 | Ambig-SWE | A4 |
| 2603.26233 | Ask or Assume? | A4 |
| 2604.14624 | Asking What Matters | A4 |
| 2504.13171 | Sleep-time Compute | A6 |
| 2510.04371 | Speculative Actions | A7 |
| 2505.23643 | FIDES: Securing AI Agents with Information-Flow Control | D1 |
| 2506.08837 | Design Patterns for Securing LLM Agents against Prompt Injections | D1 |
| 2507.22358 | Magentic-UI | D2 |

### Nhắc theo trí nhớ, chưa kiểm lại trong phiên này

RouteLLM, FrugalGPT, Agent Workflow Memory, AgentDojo, SICA (Self-Improving Coding Agent). Con số 45% ngân sách của SICA lấy từ một trang tóm tắt thứ cấp. Cần mở paper gốc trước khi trích.

### Thông tin sản phẩm

- Cursor 3, Antigravity 2.0, Devin Desktop, Kiro: từ các blog so sánh năm 2026 (danh sách link ở cuối phiên chat). **Chưa đối chiếu changelog chính thức.** Một blog còn nêu tin Cursor bị mua lại mà không nguồn nào khác xác nhận, nên mình không dùng.
- Cursor 2.0 chạy nhiều model song song, Claude Code rewind, Windsurf Codemaps, LangGraph time travel: theo hiểu biết của mình tới giữa năm 2026, không kiểm lại trong phiên này.
- Số liệu về nút cổ chai review (Sonar, Faros, CodeRabbit): báo cáo của vendor, chưa qua bình duyệt, vendor có lợi ích trong cách trình bày.

### Giới hạn chung

- Mọi con số hiệu quả trong tài liệu là số **tác giả paper báo cáo trên benchmark của họ**. Không có số nào là số đo của BoxFox.
- Các ý gắn nhãn [Tự đề xuất] chưa có bằng chứng thực nghiệm. Mỗi ý có mục "Đo" để biết cách kiểm.
- Mình chưa đọc toàn bộ `runtime.py` và code UI của BoxFox-App. Ước lượng công sức ở mục 2 là thô và có thể sai một bậc.
