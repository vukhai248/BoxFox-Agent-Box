# Plan 4: Agent tự tiến hóa, từ đóng gói tool tới cải tiến harness

**Ngày:** 2026-11-16 · **Trạng thái:** bản đề xuất, chờ owner duyệt. Chưa viết code.

**Mục tiêu.** Vượt lên trên skill (Plan 3): agent tự tạo **tool** chạy được, tự gói **quy trình** thành lệnh, và về sau BoxFox tự cải tiến **lớp mềm của harness** dựa trên lịch sử làm việc của chính người dùng. Mọi thay đổi do agent tự tạo đều kiểm chứng được, có người duyệt, và lùi lại được.

**Kiến trúc tóm tắt.** Một **thang tiến hóa** sáu bậc dùng chung một bộ máy: kho có phiên bản, cổng kiểm, nhãn nguồn gốc, thẻ duyệt, số liệu dùng, người dọn kho. Bậc tool thêm một **xưởng tool**: gói tool có bản kê quyền, chạy trong sandbox, phục vụ qua một máy chủ MCP của BoxFox với danh sách công cụ cố định. Bậc harness thêm một **phòng tập**: chạy lại task cũ để đo, thử biến thể ban đêm, đề bạt qua thẻ duyệt.

**Tech stack.** Python, SQLite, JSON Schema cho bản kê tool, MCP (stdio), Docker box sẵn có cho sandbox, git worktree cho chạy lại, `usage_ledger.py` cho ngân sách. React cho giao diện.

**Phụ thuộc.** Plan 3 phải xong tới K3 trước. Plan này dùng lại kho, cổng và giao diện của Plan 3.

Quy ước chung: xem đầu Plan 1.

---

## 1. Thang tiến hóa

| Bậc | Thứ được tạo ra | Ví dụ | Rủi ro | Ở đâu |
|---|---|---|---|---|
| 0 | Ghi chú | "Trang này phải dùng phím tắt để thêm dòng." | Thấp | Đã có: `browser_notes.py` |
| 1 | Skill: hướng dẫn bằng lời | "Cách chạy test của repo này." | Thấp đến vừa | Plan 3 |
| 2 | Script trong skill | `scripts/check_migrations.py` chạy lại được | Vừa | Plan này, E1 |
| 3 | **Tool**: hàm có kiểu, gọi được | `db_schema_diff(base, head)` | Vừa đến cao | Plan này, E2 và E3 |
| 4 | **Quy trình**: lệnh ghép skill và tool | `/release-check` | Vừa | Plan này, E4 |
| 5 | **Lớp mềm của harness**: prompt, bảng định tuyến, tham số điều phối | Hướng dẫn cho reviewer tốt hơn | Cao | Plan này, E5 đến E7 |
| 6 | Nhân của harness: quyền, chính sách, cổng bằng chứng | | Không chấp nhận | **Không làm** |

Càng lên cao, thứ được tạo càng mạnh và càng cần kiểm chặt. Bậc 6 bị loại theo nguyên tắc N2 của BoxFox: LLM không được tin, nên không được sửa chính cơ chế kiểm soát nó.

## 2. Nghiên cứu

### 2.1 Agent tự làm tool

| Nguồn | Ý chính | Bài học cho BoxFox |
|---|---|---|
| LATM, "Large Language Models as Tool Makers" (arXiv 2305.17126, ICLR 2024) | Tách hai vai: model mạnh **làm tool** (viết hàm Python dùng lại được), model rẻ **dùng tool**. Với GPT-4 làm tool và GPT-3.5 dùng tool, kết quả ngang với dùng GPT-4 cho cả hai, chi phí thấp hơn nhiều. | BoxFox có nhiều hãng và nhiều mức model. Model mạnh làm tool một lần, model rẻ dùng nhiều lần. |
| Alita (arXiv 2505.20286) | Agent gần như không có tool định sẵn, tự sinh MCP theo việc từ tài nguyên mã nguồn mở. 75,15% pass@1 trên GAIA validation. | Tool do agent sinh nên ở dạng MCP, vì đó là thứ mọi CLI đều nói được. |
| Live-SWE-agent (arXiv 2511.13646) | Bắt đầu chỉ với bash, tự viết thêm tool ngay trong lúc làm. 77,4% trên SWE-bench Verified. | Tạo tool ngay trong task là khả thi. Khác biệt của BoxFox là giữ tool lại qua các task và kiểm trước khi giữ. |
| Anthropic, "Code execution with MCP" (bài kỹ thuật, 11/2025) | Agent viết code gọi máy chủ MCP thay vì gọi từng tool, chỉ nạp tool cần dùng, và có thể lưu hàm dùng lại. Chi tiết mình chỉ nắm qua tóm tắt bên thứ ba. | Không nhồi mọi tool vào danh sách. Dùng tìm kiếm tool và nạp theo yêu cầu. |
| UCT (arXiv 2602.01983), ToolLibGen (arXiv 2510.07768) | Chuyển vết suy luận thành tool dùng lại; gom tool thành thư viện. Mình chỉ thấy qua kết quả tìm kiếm, chưa đọc. | Chỉ ghi nhận hướng. Không dựa vào chi tiết. |
| CoEvoSkills (arXiv 2604.01687) | Bộ sinh skill đi cùng một **bộ kiểm thay thế** cùng tiến hóa, không cần đáp án thật. | Tool do agent viết cần bộ kiểm độc lập với người viết. |

### 2.2 Harness tự cải tiến

Đã tổng hợp ở `boxfox-differentiation-ideas-2026-11-16.md` mục B3. Tóm lại các bài học dùng ở đây:

| Nguồn | Bài học |
|---|---|
| Darwin Gödel Machine (2505.22954) | Giữ kho lưu trữ mọi biến thể, không chỉ bản tốt nhất. |
| Meta-Harness (2603.28052) | Bộ đề xuất phải đọc được **vết thực thi** của các ứng viên trước, không chỉ điểm số. |
| SIFT (2609.19526) | Chi phí đánh giá là nút cổ chai. Dùng so cặp bằng LLM để lọc trước khi chạy đánh giá thật. |
| GEPA (2507.19457) | Tối ưu prompt bằng phản tư trên vết chạy, cần ít lần chạy hơn nhiều so với RL. |
| Hierarchical Self-Improvement (2608.08466) | Hai giới hạn: độ trung thực của phản hồi và năng lực của model nền. |
| Group-Evolving Agents (2602.04837) | Các nhánh thử nghiệm nên dùng chung kinh nghiệm. |
| SICA | Tự cải tiến có thể kẹt vì lỗi lặp. Cần trần ngân sách và điều kiện dừng. (Con số cụ thể chỉ từ nguồn thứ cấp.) |

### 2.3 An toàn

- arXiv 2510.26328: file skill là đường tấn công dễ, và quyền duyệt một lần cho việc lành có thể bị mang sang việc hại. Tool do agent viết nguy hiểm hơn skill vì nó **chạy code**.
- `HANDOFF.md` và `BoxFox-reform-master.md` đã ghi: trên Windows ở chế độ host, Job Object không chứng minh được cô lập file hay mạng. Vì vậy tool có tác dụng phụ phải chạy trong Docker box, hoặc hỏi mỗi lần.

## 3. Hiến pháp tiến hóa

Tám luật áp cho mọi bậc. Chúng được kiểm bằng code, không bằng lời dặn trong prompt.

1. **Vùng cấm.** Agent không được tạo, sửa hay đề xuất thay đổi cho: `permission_table.py`, `agent_core/permissions.py`, thư mục `security/`, `work_policy.py`, `evidence_gate.py`, sổ audit, và chính bộ máy tiến hóa. Kiểm bằng danh sách đường dẫn cho phép.
2. **Không tự kích hoạt thứ có tác dụng phụ.** Tool ghi file, chạy lệnh hoặc ra mạng luôn cần người duyệt.
3. **Nội dung bẩn không tự sạch lại.** Thứ sinh ra từ lượt có đọc nội dung không tin cậy mang nhãn bẩn và không tự hoạt động.
4. **Người viết không tự chấm.** Tool và thay đổi harness được soát bởi model khác hãng với model đã viết.
5. **Quyền khai báo phải khớp hành vi quan sát.** Tool khai "chỉ đọc" mà sandbox thấy nó ghi hay mở mạng thì bị từ chối.
6. **Mọi thay đổi lùi lại được.** Có phiên bản, có nút quay về. Không xóa, chỉ lưu trữ.
7. **Mọi thay đổi có dấu vết.** Ai tạo, từ task nào, ai duyệt, khi nào, bằng chứng gì. Ghi vào sổ audit.
8. **Có công tắc tắt toàn bộ.** Một công tắc trong Settings dừng mọi tự tiến hóa. Thứ đã hoạt động vẫn dùng được, không có gì mới được tạo.

## 4. Bậc 2: script trong skill (E1)

Skill của Plan 3 có thể có `scripts/`. Ở Plan 3, script chỉ là file được agent đọc và tự chạy qua terminal. Bậc này thêm:

- Script được chạy qua executor của BoxFox, trong Docker box khi có, với thời hạn và giới hạn đầu ra.
- Mỗi script có một dòng khai báo trong sổ phụ của skill: đọc gì, ghi gì, có cần mạng không.
- Trước khi skill có script được duyệt, script được chạy thử một lần trong sandbox trên ca đã ghi lại ở task nguồn. Kết quả hiện trong thẻ duyệt.

Đây là bước đệm rẻ để thử sandbox và bản kê quyền trước khi làm tool đầy đủ.

## 5. Bậc 3: xưởng tool (E2, E3)

### 5.1 Khi nào là tool, khi nào là skill

| Dấu hiệu | Nên là |
|---|---|
| Cần phán đoán, thứ tự bước thay đổi theo tình huống. | Skill |
| Đầu vào và đầu ra rõ, kết quả tất định, đã lặp lại nhiều lần. | Tool |
| Agent cứ viết lại cùng một đoạn script tạm ở nhiều task. | Tool |
| Việc cần ghép vài tool và vài bước phán đoán. | Quy trình (bậc 4) |

Một skill có thể nhắc tới tool. Tool không chứa hướng dẫn.

### 5.2 Gói tool

```
<profile>/tools/<tool-id>/
  tool.json        bản kê
  main.py          hoặc main.mjs
  tests/           test do người viết tool viết
  cases/           ca thật ghi lại từ task nguồn: đầu vào và đầu ra mong đợi
  README.md
```

Bản kê:

```json
{
  "schema": "boxfox-tool/1",
  "id": "db-schema-diff",
  "description": "Compare the database schema between two git refs.",
  "inputSchema":  { "type": "object", "properties": { "base": {"type": "string"}, "head": {"type": "string"} }, "required": ["base", "head"] },
  "outputSchema": { "type": "object" },
  "runtime": "python",
  "entry": "main.py",
  "sideEffect": "read",
  "permissions": {
    "fsRead": ["<project>"],
    "fsWrite": [],
    "network": [],
    "exec": ["git"]
  },
  "timeoutSeconds": 60,
  "idempotent": true
}
```

`sideEffect` nhận một trong bốn giá trị `read`, `write`, `execute`, `egress`, khớp với cách BoxFox đã phân loại công cụ. Thang quyền hiện có (`permission_table.py`) quyết định tool được chạy thẳng hay phải hỏi, **theo `sideEffect` và theo mức quyền của task**. Tool do agent tạo không được ưu tiên gì hơn tool sẵn.

### 5.3 Phục vụ tool cho các CLI

Vấn đề: plan memory của BoxFox-App ghi nhận bộ tool MCP của BoxFox hiện **cố định** nên không phá prompt cache. Nếu mỗi tool mới làm đổi danh sách công cụ, cache của mọi phiên bị hỏng và context phình ra.

Giải pháp: máy chủ MCP của BoxFox thêm đúng **ba công cụ cố định**:

| Công cụ | Việc |
|---|---|
| `tool_search(query)` | Tìm trong các tool đang hoạt động. Trả id, mô tả, schema đầu vào. |
| `tool_call(id, args)` | Chạy một tool. |
| `tool_propose(...)` | Đề xuất tool mới hoặc bản sửa. |

Danh sách công cụ của MCP không đổi khi thêm tool. Agent tìm tool khi cần. Đây cũng là hướng mà bài "Code execution with MCP" khuyến nghị: không nạp sẵn mọi tool.

Đoạn gợi ý mỗi lượt có một dòng: có tool riêng của người dùng, tìm bằng `tool_search`.

### 5.4 Chạy tool

1. `tool_call` tới backend.
2. Kiểm `args` theo `inputSchema`.
3. Hỏi thang quyền theo `sideEffect`. Cần hỏi thì hiện thẻ xin quyền như mọi công cụ khác.
4. Chạy trong sandbox:
   - Có Docker box: chạy trong box, chỉ gắn các đường dẫn trong `permissions`, mạng tắt trừ khi có khai báo.
   - Chỉ có host: tool `read` chạy với thư mục làm việc là project. Tool `write`, `execute`, `egress` hỏi mỗi lần, vì host không bảo đảm cô lập.
5. Kiểm đầu ra theo `outputSchema`, cắt theo giới hạn kích thước.
6. Ghi sự kiện, số liệu dùng, và nhãn nguồn gốc của kết quả.

### 5.5 Tạo tool: xưởng

**Kích hoạt.**
- Agent gọi `tool_propose`.
- Người dùng bấm "Turn this into a tool" trên một script trong chat, hoặc gõ `/tool`.
- Harness phát hiện: cùng một dạng script tạm xuất hiện ở từ ba task trở lên (so lệnh đã chuẩn hóa trong kho sự kiện). Khi đó gợi ý cho agent ở cuối lượt, như vòng soát nền của Plan 3.

**Dây chuyền kiểm.** Mỗi trạm ghi kết quả vào thẻ duyệt.

| Trạm | Việc | Trượt thì |
|---|---|---|
| 1. Bản kê | `tool.json` đúng schema, id không trùng, mô tả đủ. | Trả lại cho người viết. |
| 2. Quét tĩnh | Cùng bộ quét với skill, thêm kiểm import và lời gọi hệ thống so với `permissions`. | Trả lại, hoặc cách ly nếu nguy hiểm. |
| 3. Test của người viết | Chạy `tests/` trong sandbox. | Trả lại. |
| 4. Chạy lại ca thật | Chạy tool trên `cases/` ghi từ task nguồn, so với đầu ra đã có. | Trả lại. |
| 5. Quan sát hành vi | Sandbox ghi mọi file bị ghi và mọi kết nối mạng bị thử. So với `permissions`. | **Từ chối** nếu vượt khai báo. |
| 6. Soát khác hãng | Một agent khác hãng đọc code và bản kê, viết thêm ít nhất một test, kết luận `ok` hoặc `revise`. | Trả lại kèm nhận xét. |
| 7. Người duyệt | Thẻ hiện: tool làm gì, quyền gì, kết quả sáu trạm, task nguồn. | Bỏ hoặc sửa. |

Tool `read` sạch, qua đủ sáu trạm đầu, có thể tự hoạt động nếu người dùng chọn chính sách đó. Mọi tool khác luôn qua trạm 7.

**Vai làm tool và vai dùng tool.** Theo LATM: việc viết tool giao cho model mạnh, việc dùng tool thì model nào cũng làm được. Người dùng chọn model làm tool trong Settings.

### 5.6 Vòng đời

Giống skill: trạng thái `proposed`, `active`, `disabled`, `stale`, `archived`, `quarantined`. Có phiên bản, quay về được, số lần gọi, tỷ lệ lỗi, thời gian chạy trung bình. Người dọn kho của Plan 3 xử lý luôn tool.

Thêm một quy tắc riêng: tool lỗi liên tiếp nhiều lần (ngưỡng đặt sau khi có số đo) tự chuyển sang `disabled` và báo người dùng.

### 5.7 Giao diện

Mục Settings › Skills của Plan 3 đổi tên thành **Skills & Tools** hoặc thêm tab **Tools**. Mỗi tool có:

- Mô tả, schema đầu vào dạng bảng, bản kê quyền dạng đọc được ("Reads: project. Writes: nothing. Network: none. Runs: git").
- Kết quả bảy trạm của phiên bản hiện tại.
- Code, test và ca thật, chỉ đọc. Nút mở trong trình soạn thảo.
- Số liệu dùng. Lịch sử phiên bản.
- Nút chạy thử với đầu vào tự nhập.
- Hành động: Enable, Disable, Pin, Archive, Export, Delete.

## 6. Bậc 4: gói quy trình thành lệnh (E4)

Một **quy trình** là một file khai báo: tên, mô tả, tham số, và một chuỗi bước. Mỗi bước là "mở skill X", "gọi tool Y với tham số", hoặc "một đoạn chỉ dẫn".

- Quy trình đăng ký vào danh mục lệnh của Plan 1 với nguồn `agent` hoặc `user`, nên chạy được bằng `/tên`.
- Bước tất định (tool) do BoxFox chạy thẳng, không tốn lượt model. Bước cần phán đoán thì giao cho agent.
- Agent đề xuất quy trình khi thấy cùng một chuỗi skill và tool được dùng theo cùng thứ tự ở nhiều task.
- Cổng duyệt như skill. Quy trình thừa hưởng mức rủi ro cao nhất của các bước bên trong.

Quy trình desktop sẵn có (`desktop/workflows.py`) là một dạng đặc biệt của bậc này và có thể hiện chung giao diện.

## 7. Bậc 5: phòng tập (E5 đến E7)

### 7.1 Thứ gì được phép tiến hóa

Một **sổ bề mặt tiến hóa** liệt kê từng thứ agent được đề xuất thay đổi, kèm kiểu và giới hạn. Ngoài sổ này là vùng cấm.

| Bề mặt | Ví dụ | Giới hạn |
|---|---|---|
| Đoạn gợi ý BoxFox nối vào mỗi lượt | Cách nhắc về tool, skill | Độ dài tối đa |
| Hướng dẫn cho reviewer | Hướng dẫn review PR, hướng dẫn soát skill và tool | Phải giữ dòng kết luận `ok` / `revise` |
| Prompt của phiên soát nền | Plan 3 | Giữ thứ tự ưu tiên |
| Bảng định tuyến | Loại việc nào giao cho CLI và model nào | Chỉ trong các lựa chọn người dùng đã bật |
| Tham số điều phối | Số vòng sửa tối đa, khi nào gọi Debug | Trong khoảng định sẵn |
| Nội dung skill `agent` | | Qua cổng của Plan 3 |

### 7.2 Bộ đề cá nhân

- Mỗi task đã được người dùng chấp nhận và có test tự chứa có thể thành một **ca**: commit gốc, prompt, lệnh kiểm, kết quả mong đợi.
- Task phụ thuộc mạng hoặc dịch vụ ngoài không được nhận.
- Ca nằm trong máy người dùng, không đưa lên Git.
- Bộ đề chia thành tập thử và **tập giữ lại**. Chỉ đề bạt khi thắng trên tập giữ lại.
- Các lỗi của harness đã gặp cũng thành ca (ý "bảo tàng lỗi" trong tài liệu ý tưởng).

### 7.3 Vòng lặp ban đêm

```
chọn bề mặt ──> bộ đề xuất đọc vết chạy cũ ──> sinh biến thể
        ──> lọc bằng so cặp (rẻ) ──> chạy lại K ca trong worktree (đắt, có trần)
        ──> kiểm trên tập giữ lại ──> thẻ đề bạt ──> người dùng duyệt ──> thành mặc định
```

- Bộ đề xuất được đọc: nội dung bề mặt hiện tại, vết chạy của các ca thất bại, kho các biến thể đã thử và điểm của chúng.
- Lọc bằng so cặp: một model chấm "biến thể A hay B hợp lý hơn với các vết lỗi này", chỉ vài ứng viên đứng đầu mới được chạy thật.
- Chạy thật: mỗi ca một worktree ở commit gốc, chạy CLI với cấu hình biến thể, chạy lệnh kiểm.
- Thẻ đề bạt hiện: thay đổi gì (so sánh hai bản), thắng thua từng ca, chi phí, rủi ro. Người dùng bấm duyệt thì biến thể thành mặc định, bản cũ vào lịch sử.
- Trần ngân sách mỗi đêm lấy từ `usage_ledger.py`. Hết trần thì dừng. Không có tiến triển sau một số đêm thì tự tạm dừng và báo.

### 7.4 Ba bước, mỗi bước dùng được độc lập

| Bước | Nội dung | Giá trị ngay cả khi dừng ở đây |
|---|---|---|
| E5 | Chỉ ghi ca và chạy lại để đo. Không tiến hóa gì. | Có bộ kiểm hồi quy khi sửa prompt bằng tay. |
| E6 | Tiến hóa các bề mặt dạng văn bản. | Hướng dẫn và prompt khớp với codebase của người dùng. |
| E7 | Tiến hóa bảng định tuyến và tham số điều phối. | Chọn model và số vòng sửa theo số đo thật. |

## 8. Thay đổi theo file

### Repo này (backend)

| File | Việc |
|---|---|
| `evolution/registry.py` (mới) | Kho chung cho skill, tool, quy trình: phiên bản, trạng thái, nguồn gốc, số liệu. Mở rộng từ `skills/store.py` của Plan 3. |
| `evolution/constitution.py` (mới) | Tám luật ở mục 3: danh sách đường dẫn cấm, kiểm quyền khai báo, công tắc tắt. |
| `tools_forge/manifest.py` (mới) | Schema `boxfox-tool/1`, kiểm bản kê. |
| `tools_forge/pipeline.py` (mới) | Bảy trạm kiểm. |
| `tools_forge/runner.py` (mới) | Chạy tool trong sandbox, quan sát hành vi. |
| `tools_forge/detect.py` (mới) | Phát hiện script tạm lặp lại. |
| `delegation/mcp_server.py` | Thêm `tool_search`, `tool_call`, `tool_propose`. |
| `permission_table.py` | Thêm dòng cho tool do người dùng và agent tạo, theo `sideEffect`. Đây là thay đổi do **người** viết, không thuộc phạm vi tiến hóa. |
| `workflows/recipes.py` (mới) | Quy trình bậc 4. |
| `evolution/bench.py` (mới) | Ghi ca, chạy lại trong worktree. |
| `evolution/lab.py` (mới) | Vòng lặp ban đêm, kho biến thể, thẻ đề bạt. |
| `evolution/surfaces.py` (mới) | Sổ bề mặt tiến hóa. |
| `api/` | Route cho tool, quy trình, bộ đề, thẻ đề bạt. |

### BoxFox-App (UI)

| File | Việc |
|---|---|
| `packages/protocol/src/tools.ts`, `evolution.ts` (mới) | Kiểu dữ liệu. |
| `packages/ui/src/components/settings/sections/Tools.tsx` (mới) | Tab Tools. |
| `packages/ui/src/components/tools/ToolDetail.tsx`, `ToolProposalCard.tsx` (mới) | Chi tiết, thẻ duyệt có kết quả bảy trạm. |
| `packages/ui/src/components/settings/sections/Evolution.tsx` (mới) | Chính sách, công tắc tắt, ngân sách ban đêm, lịch sử thay đổi. |
| `packages/ui/src/components/evolution/PromotionCard.tsx` (mới) | Thẻ đề bạt. |
| `packages/ui/src/components/spaces/InboxSpace.tsx` | Thêm loại mục "tool chờ duyệt" và "đề bạt chờ duyệt". |

## 9. Các giai đoạn

### E0. Nền chung và bước dò (khoảng 2 ngày)
- Tổng quát hóa kho của Plan 3 thành `evolution/registry.py`.
- Viết `constitution.py` và test cho danh sách cấm.
- Dò: Docker box có ghi lại được file bị ghi và kết nối mạng bị thử của một tiến trình không? Chạy tool Python qua box mất bao lâu? Các CLI có gọi được `tool_search` và `tool_call` một cách tự nhiên không?

**Đầu ra:** `docs/plan/E0-evolution-probe-evidence.md`.

### E1. Script trong skill chạy qua sandbox
**Nghiệm thu:** một skill có script được chạy thử trong box khi duyệt, kết quả hiện trong thẻ.

### E2. Gói tool và phục vụ qua MCP, tạo bằng tay
Bản kê, kho, `tool_search` và `tool_call`, chạy trong sandbox, nối thang quyền, tab Tools. Tool do người dùng viết hoặc do agent viết khi được yêu cầu trực tiếp.
**Nghiệm thu:** người dùng thêm một tool `read`, hai CLI khác nhau tìm và gọi được nó. Tool `write` hiện thẻ xin quyền. Danh sách công cụ MCP không đổi trước và sau khi thêm tool.

### E3. Xưởng tool tự động
`tool_propose`, bảy trạm, phát hiện script lặp, thẻ duyệt, soát khác hãng, vòng đời.
**Nghiệm thu:** một tool khai `read` nhưng có ghi file bị trạm 5 từ chối. Một tool sạch đi hết dây chuyền và dùng được ở task sau. Tool sinh từ lượt có đọc trang web mang nhãn bẩn và không tự hoạt động.

### E4. Quy trình thành lệnh
**Nghiệm thu:** một quy trình ghép một skill và một tool chạy được bằng `/tên` trên hai CLI.

### E5. Bộ đề và chạy lại, chỉ đo
**Nghiệm thu:** từ lịch sử có ít nhất một số ca chạy lại ổn định (cùng cấu hình, chạy hai lần, kết quả kiểm giống nhau). Báo cáo ghi ca nào không ổn định và vì sao.

### E6. Tiến hóa bề mặt văn bản
**Nghiệm thu:** một đêm chạy sinh ra tối đa một thẻ đề bạt có bằng chứng trên tập giữ lại, trong trần ngân sách. Duyệt rồi lùi lại được.

### E7. Tiến hóa định tuyến và tham số
Chỉ làm sau khi E6 chạy ổn một thời gian.

## 10. Đo lường

| Số đo | Ý nghĩa |
|---|---|
| Tỷ lệ đề xuất tool qua dây chuyền | Chất lượng người viết tool. |
| Số lần tool bị trạm 5 từ chối | Bản kê quyền có trung thực không. |
| Số lần gọi lại mỗi tool, tỷ lệ lỗi | Tool có ích và ổn định không. |
| Số vòng gọi công cụ của task có dùng tool so với trước | Tool có rút ngắn việc không. |
| Tỷ lệ qua kiểm ngay lần đầu trên tập giữ lại, trước và sau mỗi lần đề bạt | Phòng tập có cải thiện thật không. |
| Số lần phải lùi phiên bản | Đề bạt có sai không. |
| Token cho tự tiến hóa mỗi tuần | Giá của toàn bộ việc này. |

## 11. Rủi ro

| Rủi ro | Cách giảm |
|---|---|
| Tool độc hoặc tool có lỗi phá dữ liệu. | Sandbox, bản kê quyền, trạm 5, soát khác hãng, người duyệt, thang quyền khi chạy. |
| Sandbox trên host Windows yếu. | Tool có tác dụng phụ chạy trong Docker box hoặc hỏi mỗi lần. Ghi rõ giới hạn này trong giao diện. |
| Danh sách tool đổi làm hỏng cache. | Ba công cụ MCP cố định, tìm tool theo yêu cầu. |
| Kho tool phình, tool trùng nhau. | Người dọn kho, `tool_search` trả tool sẵn có trước khi cho đề xuất mới. |
| Tool hỏng khi môi trường đổi. | Tự `disabled` khi lỗi liên tiếp, chạy lại `cases/` định kỳ lúc rảnh. |
| Phòng tập học vẹt bộ đề nhỏ. | Tập giữ lại, chỉ đề bạt khi thắng ở đó. |
| Chạy lại task cũ không ổn định. | E5 đo độ ổn định trước, loại ca chập chờn. |
| Chi phí ban đêm. | Trần cứng, tự tạm dừng khi không tiến triển. |
| Chưa ai chứng minh tự tiến hóa hiệu quả ở quy mô một người dùng. | Mỗi bước có giá trị riêng. Dừng được ở bất kỳ bước nào. |
| Người dùng mất kiểm soát thứ agent đã đổi. | Lịch sử thay đổi ở một chỗ, công tắc tắt, lùi lại bằng một nút. |

## 12. Câu hỏi cần owner chốt

| # | Câu hỏi | Đề xuất |
|---|---|---|
| Q1 | Tool chạy ở đâu khi máy không có Docker? | Tool `read` chạy trên host. Tool khác hỏi mỗi lần. |
| Q2 | Ngôn ngữ của tool? | Python trước, vì backend đã có runtime Python đi kèm bộ cài. Node sau. |
| Q3 | Tool `read` sạch có được tự hoạt động không? | Mặc định không. Có tùy chọn bật. |
| Q4 | Phòng tập nằm trong phạm vi luận văn không? | Chỉ E5. E6 và E7 để sau. |
| Q5 | Danh sách vùng cấm ở mục 3 đủ chưa? | Owner rà lại, vì đây là ranh giới quan trọng nhất của cả plan. |
| Q6 | Tool có chia sẻ được giữa các máy hoặc với người khác không? | Chỉ Export và Import bằng tay. Chưa làm chợ tool. |
| Q7 | Thứ tự giữa bốn plan? | Plan 1 (S1, S2) trước vì là bề mặt chung. Plan 3 tới K3. Plan 2 song song vì ít phụ thuộc. Plan 4 sau cùng. |

## 13. Nguồn

**Đã mở trang arXiv (phiên này hoặc phiên trước):** 2505.20286 (Alita), 2511.13646 (Live-SWE-agent), 2604.01687 (CoEvoSkills), 2505.22954 (DGM), 2603.28052 (Meta-Harness), 2609.19526 (SIFT), 2507.19457 (GEPA), 2608.08466 (HSI), 2510.26328 (tấn công qua skill).

**Chỉ qua kết quả tìm kiếm:** 2305.17126 (LATM), 2602.01983 (UCT), 2510.07768 (ToolLibGen), 2602.04837 (GEA), bài "Code execution with MCP" của Anthropic (<https://www.anthropic.com/engineering/code-execution-with-mcp>, mình chưa đọc bài gốc).

**Theo trí nhớ hoặc nguồn thứ cấp:** SICA.

**Code BoxFox:** `delegation/mcp_server.py`, `permission_table.py` (chỉ biết là tồn tại, chưa đọc nội dung), `usage_ledger.py`, `work_worktrees.py`, `desktop/workflows.py`, và ghi chú về sandbox Windows trong `BoxFox-reform-master.md` mục I.3.

**Giới hạn.** Mọi con số hiệu quả là số tác giả báo cáo trên benchmark của họ. Không số nào đo trên BoxFox. Phần xưởng tool bảy trạm và phòng tập là thiết kế của mình ghép từ các ý trên, chưa ai kiểm chứng ở dạng này.
