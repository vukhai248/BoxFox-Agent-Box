# Plan 3: Agent tự đóng gói skill và giao diện quản lý skill

**Ngày:** 2026-11-16 · **Trạng thái:** bản đề xuất, chờ owner duyệt. Chưa viết code.

**Mục tiêu.** Khi agent vừa làm xong một việc mà cách làm có thể dùng lại, nó tự đóng gói cách làm đó thành một skill. Lần sau gặp việc cùng loại, agent nào (Claude Code, Codex, Antigravity, OpenCode) cũng dùng được skill đó. Người dùng quản lý mọi skill ở một nơi: skill có sẵn, skill họ cài, skill họ tự viết, và skill agent đóng gói cho họ.

**Kiến trúc tóm tắt.** Một **kho skill** của BoxFox trên đĩa theo chuẩn `SKILL.md`, kèm một sổ phụ ghi nguồn gốc, trạng thái và số liệu dùng. Một **vòng đóng gói** chạy sau lượt làm việc, do harness kích hoạt bằng tín hiệu đo được. Skill mới vào trạng thái **đề xuất**, qua quét an toàn và người duyệt rồi mới hoạt động. Một lớp **chiếu** đưa skill tới từng CLI theo cách riêng của CLI đó. Một **người dọn kho** chạy lúc rảnh để lưu trữ skill không dùng.

**Tech stack.** Python, SQLite, PyYAML (đã dùng trong `skills/catalog.py`). MCP cho công cụ skill. React 19, TypeScript, Zustand cho giao diện.

Quy ước chung: xem đầu Plan 1.

---

## 1. Hermes làm thế nào

Nguồn: bản sao Hermes trong `research_code/hermes-agent-main/` (giấy phép MIT). Mình đọc phần đầu file và các điểm chính của `tools/skill_manager_tool.py`, `agent/background_review.py`, `agent/curator.py`, `tools/skill_usage.py`, `tools/skills_guard.py`, `tools/skill_provenance.py`. Bản sao này **không ghi commit**, và có thể mới hơn bản đã ghim trong `docs/research/`. Mình chỉ mô tả cơ chế, không chép prompt hay code.

| Thành phần | Cơ chế |
|---|---|
| **Công cụ `skill_manage`** | Agent tự tạo, vá, sửa, ghi file phụ, xóa skill. Skill mới nằm ở `~/.hermes/skills/`. Hermes coi skill là "trí nhớ thủ tục" (cách làm việc X), khác với trí nhớ khai báo (ai là người dùng, tình hình ra sao). |
| **Nhắc trong prompt** | Một câu ngắn bảo agent ghi lại quy trình không tầm thường bằng `skill_manage`. |
| **Bộ đếm nhắc** | Đếm số vòng gọi công cụ kể từ lần cuối dùng `skill_manage`. Mặc định ngưỡng là 10. Chạm ngưỡng thì cuối lượt chạy soát nền. |
| **Soát nền sau lượt** | Tách một bản sao của agent, phát lại ảnh chụp cuộc hội thoại, hỏi "có skill hay trí nhớ nào nên lưu hoặc cập nhật không". Bản sao dùng chung phần đầu prompt nên trúng cache. Nó chỉ được dùng một danh sách công cụ hẹp. Kết quả **ghi thẳng** vào kho. Cuộc hội thoại chính không bị đụng. |
| **Thứ tự ưu tiên khi soát** | (1) Vá skill đang được dùng trong phiên. (2) Mở rộng một skill bao quát sẵn có. (3) Thêm file phụ (`references/`, `templates/`, `scripts/`) vào skill sẵn có. (4) Cuối cùng mới tạo skill mới, và phải ở mức **loại việc**, không đặt tên theo một PR hay một lỗi cụ thể. |
| **Đọc trước khi ghi** | Muốn sửa skill sẵn có thì phải vừa mở nó trong chính lần soát đó. Công cụ từ chối nếu không. |
| **Skill được bảo vệ** | Skill đi kèm, skill cài từ hub, skill được ghim, skill của người dùng: agent không được sửa. |
| **Nguồn gốc ghi** | Phân biệt skill do soát nền tạo với skill do người dùng yêu cầu tạo. Người dọn kho chỉ đụng tới loại thứ nhất. |
| **Sổ dùng** | File phụ `.usage.json` theo tên skill, tách khỏi frontmatter. Đếm lần dùng, giữ trạng thái `active → stale → archived`, cờ `pinned`. |
| **Người dọn kho (curator)** | Chạy khi máy rảnh và lần chạy trước đã quá hạn (mặc định 7 ngày, rảnh ít nhất 2 giờ). Tự chuyển trạng thái theo thời gian không dùng (mặc định 14 ngày thành cũ, 30 ngày thì lưu trữ). **Không bao giờ xóa**, chỉ lưu trữ và khôi phục được. Bước gộp skill trùng bằng LLM là tùy chọn, mặc định tắt. |
| **Quét an toàn** | Quét tĩnh bằng mẫu regex, có bậc tin cậy theo nguồn và chính sách cài đặt. Với skill do agent tạo, việc quét **mặc định tắt**. |
| **Hub** | Cài skill từ GitHub và vài kho cộng đồng. |

**Nhận xét từ bên ngoài** (blog, chưa kiểm): có bài chê bước tự soát là "người chấm điểm dễ dãi", vì chính agent đánh giá việc của mình. Con số "tự viết lại skill sau mỗi 15 việc" trong một bài báo không khớp với code mình đọc (ngưỡng 10 vòng gọi công cụ), nên mình không dùng.

## 2. Hiện trạng BoxFox (đã kiểm trong code ngày 2026-11-16)

| Thứ | Ở đâu | Tình trạng |
|---|---|---|
| Danh mục skill | `skills/catalog.py` | Chỉ đọc skill trong `vendor/hermes/skills` và `optional-skills`. Không có thư mục skill của người dùng. Không có skill do agent tạo. |
| Bật tắt skill | `skills/commands.py` | Bảng `skill_settings` giữ danh sách bật, có `revision`. |
| Nạp skill | `skills/lifecycle.py` | Nạp theo yêu cầu, có giới hạn kích thước và chống nạp trùng. |
| Đặc tả và sổ đăng ký | `agent_core/skill_spec.py` | Có `SkillRegistry` với `propose`, `review`, `enable`, `disable`, `pin`, và hàm `readiness`. Chỉ được gọi ở `context_surface.py:198`. **Chưa có đường nào để agent tạo skill thật.** |
| Quy trình desktop | `desktop/workflows.py` | Agent tự lưu và chạy lại chuỗi thao tác desktop theo tên. Đã chạy (commit `59e774b2`). |
| Ghi chú trang web | `browser_notes.py` | Agent ghi mẹo theo từng trang web, agent sau nhận được. Ghi chú hiện như gợi ý, không phải chỉ dẫn của người dùng. |
| Công cụ MCP cho CLI | `delegation/mcp_server.py` | Có `delegate_task`, `list_agents`, `child_status`. **Chưa có công cụ skill.** |
| Thư mục phụ cho CLI | `cli_agents/adapters.py:284,419,608` | Claude, Codex và ACP đã được truyền `--add-dir`. OpenCode 1 không có cờ này. |
| Giao diện | `BoxFox-App/.../settings/sections/Plugins.tsx` | Danh sách plugin tĩnh và nút marketplace chưa hoạt động. **Chưa có mục Skills.** |

Kết luận: BoxFox đã có hai dạng "trí nhớ thủ tục" nhỏ đang chạy (quy trình desktop, ghi chú trang web) và một sổ đăng ký skill có cổng duyệt nhưng chưa nối. Thiếu kho ghi được, vòng đóng gói, đường đưa skill tới CLI, và giao diện.

## 3. BoxFox khác Hermes ở đâu

Ba khác biệt này đến từ hoàn cảnh của BoxFox, không phải để cho khác.

1. **Engine chính là CLI của hãng khác.** Hermes tự chạy vòng lặp agent nên tách bản sao soát nền dễ dàng. BoxFox phải đưa skill tới Claude Code, Codex, Antigravity, OpenCode, mỗi cái có cơ chế skill riêng. Cần lớp chiếu (mục 4.3) và cách soát riêng (mục 4.5).
2. **Tín hiệu máy đo được thay cho tự đánh giá.** BoxFox đã ghi mã lỗi, số vòng sửa sau test đỏ, kết quả cổng bằng chứng. Các tín hiệu này quyết định khi nào nên đóng gói và skill có ích hay không, thay cho việc hỏi agent "anh thấy mình làm tốt không".
3. **Cổng duyệt và nhãn nguồn gốc.** Hermes ghi thẳng vào kho và mặc định không quét skill do agent tạo. BoxFox đặt nguyên tắc "nội dung bẩn không tự sạch lại" (N5). Paper arXiv 2510.26328, mà README của BoxFox trích, cho thấy file skill là đường tấn công rất dễ. Skill do agent viết vì thế phải qua cổng.

## 4. Thiết kế

### 4.1 Định dạng skill

Theo chuẩn Agent Skills mà Claude Code, Codex và Hermes cùng dùng:

```
<skill-id>/
  SKILL.md          frontmatter: name, description  +  thân bài
  references/       tài liệu chi tiết, đọc khi cần
  templates/        file mẫu để chép và sửa
  scripts/          lệnh chạy lại được
```

BoxFox **không thêm trường riêng vào frontmatter**. Mọi thông tin quản lý nằm ở sổ phụ (mục 4.2). Nhờ vậy file skill vẫn dùng được nguyên vẹn ở mọi công cụ khác.

### 4.2 Kho và sổ phụ

```
<profile>/skills/
  bundled/     chỉ đọc, đi kèm BoxFox
  installed/   người dùng cài từ thư mục, file nén, Git
  mine/        người dùng tự viết
  agent/       agent đóng gói
  .archive/    skill đã lưu trữ, khôi phục được
  .history/    các phiên bản cũ của từng skill
```

Skill theo project nằm ở `<project>/.boxfox/skills/` khi người dùng chọn phạm vi project.

Sổ phụ là một bảng SQLite, mỗi skill một dòng:

| Trường | Ý nghĩa |
|---|---|
| `id`, `origin` | `bundled`, `installed`, `mine`, `agent`. |
| `scope` | `global` hoặc id project. |
| `state` | `proposed`, `active`, `disabled`, `stale`, `archived`, `quarantined`. |
| `pinned` | Người dọn kho không đụng tới. |
| `source_task`, `source_turn`, `created_by` | Skill sinh ra từ task nào, lượt nào, CLI và model nào. |
| `taint` | Nhãn nguồn gốc: lượt nguồn có đọc nội dung không tin cậy không, và là nội dung gì. |
| `scan` | Kết quả quét: `safe`, `caution`, `dangerous`, kèm danh sách phát hiện. |
| `review` | Ai duyệt (người dùng, hoặc agent khác hãng), kết luận, ghi chú. |
| `sha256`, `version` | Mã băm nội dung và số phiên bản. |
| `views`, `uses`, `last_used` | Số lần được mở, số task có dùng, lần dùng gần nhất. |
| `helped`, `hurt` | Số task có dùng skill mà qua kiểm ngay lần đầu, và số task phải sửa lại. |

`SkillCatalog` được mở rộng để đọc nhiều gốc. `SkillRegistry` sẵn có (`propose`, `review`, `enable`, `disable`, `pin`) trở thành lớp điều khiển trạng thái.

### 4.3 Đưa skill tới từng CLI

Hai đường, dùng cùng lúc.

**Đường A, cơ chế skill gốc của CLI.** Tốt nhất vì CLI tự biết khi nào gọi skill và người dùng gọi được bằng `/tên`.

- BoxFox dựng một **thư mục chiếu** `<profile>/cli-skills/` chứa bản sao các skill đang hoạt động, đặt đúng cấu trúc mà từng CLI mong đợi (ví dụ `.claude/skills/<id>/`).
- Claude Code: tài liệu chính thức ghi rằng skill trong `.claude/skills/` của các thư mục truyền qua `--add-dir` được nạp. BoxFox đã truyền `--add-dir` cho Claude, nên chỉ cần thêm thư mục chiếu vào danh sách.
- Cách này **không ghi gì vào repo và không ghi vào thư mục nhà của người dùng**. Skill của BoxFox chỉ có mặt khi CLI chạy qua BoxFox.
- Codex và ACP cũng nhận `--add-dir`, nhưng việc chúng có nạp skill từ đó không thì **chưa kiểm**. Đây là việc của K0.
- Thư mục chiếu được dựng lại khi kho đổi. BoxFox giữ một file kê khai mã băm để biết nó đang đồng bộ.

**Đường B, công cụ MCP.** Chạy được với mọi CLI, kể cả khi đường A không dùng được.

| Công cụ | Việc |
|---|---|
| `skills_list(query?)` | Danh mục ngắn: id, tên, mô tả. |
| `skill_view(id, file?)` | Nội dung `SKILL.md` hoặc một file phụ. |
| `skill_propose(...)` | Đề xuất skill mới hoặc bản sửa (mục 4.4). |
| `skill_feedback(id, verdict, note)` | Agent báo skill sai, thiếu bước, hoặc lỗi thời. |

Đoạn gợi ý mà BoxFox nối vào mỗi lượt có thêm một dòng nhắc có danh mục skill và cách mở.

### 4.4 Skill mới đi qua cổng nào

```
đề xuất ──> kiểm hình thức ──> quét an toàn ──> gắn nhãn nguồn gốc ──┬─ sạch, ít rủi ro, chính sách cho phép ──> hoạt động
                                                                    └─ còn lại ──> thẻ trong Inbox ──> người dùng quyết định
```

1. **Kiểm hình thức.** Có `name` và `description`. Tên ở mức loại việc: không chứa số PR, chuỗi lỗi, ngày tháng. Kích thước trong giới hạn. Mô tả nói rõ khi nào dùng.
2. **Quét an toàn.** Tìm lệnh phá hoại, đẩy dữ liệu ra ngoài, sửa file cấu hình của agent, chỉ dẫn ẩn, đường dẫn tới thông tin bí mật. Kết quả có ba mức.
3. **Nhãn nguồn gốc.** Nếu các lượt nguồn có đọc trang web, tài liệu ngoài, hoặc file của một thư mục chưa tin cậy, skill mang nhãn bẩn và ghi rõ nguồn nào.
4. **Chính sách kích hoạt**, người dùng chọn trong Settings:

| Chính sách | Hành vi |
|---|---|
| **Hỏi** (mặc định) | Mọi skill mới thành thẻ trong Inbox và một thẻ nhỏ trong chat: Giữ, Sửa, Bỏ. |
| **Tự động với skill ít rủi ro** | Skill không có `scripts/`, quét ra `safe`, không mang nhãn bẩn thì tự hoạt động và có thông báo. Còn lại vẫn hỏi. |
| **Tắt** | Agent không đề xuất skill. |

5. **Skill có `scripts/`** cần thêm một lượt soát bởi agent **khác hãng** với agent đã viết, và luôn phải có người duyệt.
6. **Skill mang nhãn bẩn** không bao giờ tự hoạt động, bất kể chính sách.

**Sửa skill sẵn có.**
- Skill `agent`: agent được đề xuất bản vá. Bản vá đi qua cùng cổng. Phiên bản cũ vào `.history/`.
- Skill `bundled`, `installed`, `mine`, hoặc đã ghim: agent không được sửa. Nó chỉ gửi được `skill_feedback`, hiện thành gợi ý cho người dùng.
- Luật đọc trước khi ghi: bản vá phải dựa trên nội dung vừa mở trong chính lần làm việc đó.

### 4.5 Khi nào thì đóng gói

Hai lối.

**Lối trước mặt.** Agent có công cụ `skill_propose` và một dòng nhắc. Người dùng cũng có nút "Package this task as a skill" và lệnh `/skill`.

**Lối soát nền.** Harness quyết định có soát hay không, dựa trên tín hiệu của lượt vừa xong:

| Tín hiệu | Nguồn dữ liệu sẵn có |
|---|---|
| Lượt có nhiều vòng gọi công cụ (ngưỡng khởi đầu 10, giống Hermes). | Luồng sự kiện của lượt. |
| Có vòng sửa rồi mới qua kiểm: agent đã sai, rồi tìm ra cách đúng. | `work_repair.py`, `work_checks.py`. |
| Một mã lỗi lặp lại rồi được vượt qua. | `failures.py`, chữ ký lỗi trong `adaptive_main.py`. |
| Người dùng sửa cách làm, giọng văn hoặc định dạng. | Tin nhắn của người dùng ngay sau câu trả lời. |
| Cùng một chuỗi lệnh xuất hiện ở từ ba task trở lên. | Kho sự kiện, so chuỗi lệnh đã chuẩn hóa. |
| Một skill được mở trong lượt mà sau đó agent vẫn phải làm khác đi. | Sự kiện `skill_view` so với kết quả. |

Không có tín hiệu nào thì **không soát**. Mục tiêu là ít đề xuất nhưng đáng giữ, vì mỗi đề xuất tốn sự chú ý của người dùng.

**Ai soát.** Vì engine là CLI, có hai cách:

1. **Rẽ nhánh phiên của chính CLI đó.** Claude Code có cờ `--fork-session` dùng kèm `--resume` (đã kiểm bằng `--help` trên máy owner, bản 2.1.310): tạo phiên mới từ phiên cũ, trúng cache phần đầu, và không làm bẩn phiên chính. Phiên soát chạy ở chế độ chỉ-hỏi, chỉ được dùng các công cụ skill.
2. **Model rẻ đọc bản tóm lượt của BoxFox.** Dùng khi CLI không rẽ nhánh được. BoxFox đã lưu lời người dùng, câu trả lời cuối và sự kiện công cụ của mỗi lượt.

Phiên soát nhận kèm các tín hiệu máy đo ở bảng trên như dữ kiện, và theo **thứ tự ưu tiên** học từ Hermes, viết lại bằng lời của BoxFox:
1. Vá skill đã được dùng trong lượt, nếu được phép sửa.
2. Mở rộng một skill bao quát sẵn có.
3. Thêm file phụ vào skill sẵn có.
4. Tạo skill mới ở mức loại việc.
5. Không làm gì, nếu không có gì đáng giữ. Đây là kết quả hợp lệ.

Prompt cho phiên soát là nội dung mới viết cho BoxFox. Không chép prompt của Hermes.

**Ngân sách.** Mỗi lần soát có trần token và được ghi vào `usage_ledger.py` với nhãn riêng, để người dùng thấy vòng tự cải thiện tốn bao nhiêu.

### 4.6 Skill có ích không

- Mỗi lần skill được mở trong một task, sổ phụ ghi lại.
- Khi task kết thúc, kết quả kiểm của task cộng vào `helped` hoặc `hurt` của các skill đã mở.
- Hai con số này hiện trong giao diện. Chúng là **tương quan**, không phải bằng chứng nhân quả: một task thành công không chứng minh skill đã giúp. Giao diện ghi rõ điều đó.
- Skill có `hurt` cao được đưa lên đầu danh sách cần xem lại.

### 4.7 Người dọn kho

Chạy khi app rảnh và lần chạy trước đã quá hạn. Thông số khởi đầu lấy theo Hermes vì chưa có số đo riêng:

| Quy tắc | Giá trị khởi đầu |
|---|---|
| Khoảng cách giữa hai lần chạy | 7 ngày |
| Không dùng thì thành `stale` | 14 ngày |
| Không dùng thì `archived` | 30 ngày |

- Chỉ đụng skill `agent`. Không đụng skill ghim.
- Chỉ lưu trữ, không xóa. Khôi phục bằng một nút.
- Việc gộp skill trùng nhau bằng LLM mặc định tắt. Khi bật, kết quả gộp là một đề xuất đi qua cổng ở mục 4.4.
- Mỗi lần chạy để lại một báo cáo ngắn xem được trong giao diện.

### 4.8 Gom các dạng trí nhớ thủ tục đã có

Quy trình desktop và ghi chú trang web hiện là hai kho riêng. Ở giai đoạn đầu **không chuyển dữ liệu**. Chỉ hiện chúng trong cùng giao diện Skills dưới hai tab riêng, để người dùng thấy mọi thứ agent đã học ở một chỗ và xóa được.

### 4.9 Giao diện quản lý

**Vị trí:** Settings › Skills, ngay dưới Plugins.

**Bộ lọc:**

| Tab | Nội dung |
|---|---|
| Available | Skill đi kèm BoxFox. |
| Installed | Skill người dùng cài. |
| Mine | Skill người dùng tự viết. |
| Packaged by BoxFox | Skill agent đóng gói. |
| Proposed | Skill chờ duyệt, có số đếm. |
| Workflows, Site notes | Hai dạng ở mục 4.8. |
| Archived | Skill đã lưu trữ. |

**Mỗi dòng:** tên, mô tả một dòng, nhãn nguồn, phạm vi, công tắc bật tắt, số lần dùng và lần dùng gần nhất, ghim.

**Ngăn chi tiết:**
- `SKILL.md` hiển thị dạng đọc, và cây file phụ.
- Với skill của agent: liên kết tới task và lượt đã sinh ra nó, CLI và model đã viết.
- Kết quả quét và nhãn nguồn gốc, nói rõ nguồn nào làm nó bẩn.
- Lịch sử phiên bản có so sánh hai bản, và nút quay về bản cũ.
- Nó đang được chiếu tới CLI nào.
- `helped` và `hurt`, kèm ghi chú đây là tương quan.
- Hành động: Enable, Disable, Pin, Edit, Archive, Restore, Copy to project, Export, Delete. Delete chỉ có ở skill `mine` và `agent`, và có hỏi lại.

**Hành động chung:** New skill, Package this task as a skill, Install (thư mục, file nén, URL Git), chọn chính sách kích hoạt, tạm dừng người dọn kho.

**Ngoài Settings:**
- Thẻ trong chat khi có skill mới: tên, một dòng mô tả, ba nút.
- Mục trong Inbox cho skill chờ duyệt.
- Menu `/` hiện skill gọi được (Plan 1).

## 5. Thay đổi theo file

### Repo này (backend)

| File | Việc |
|---|---|
| `skills/store.py` (mới) | Kho nhiều gốc, sổ phụ, lịch sử phiên bản, lưu trữ và khôi phục. |
| `skills/catalog.py` | Đọc từ kho mới, giữ nguồn `bundled` hiện tại. |
| `skills/guard.py` (mới) | Kiểm hình thức và quét an toàn. |
| `skills/packager.py` (mới) | Tín hiệu kích hoạt, chạy phiên soát, thứ tự ưu tiên, ngân sách. |
| `skills/projection.py` (mới) | Dựng thư mục chiếu cho từng CLI, file kê khai. |
| `skills/curator.py` (mới) | Người dọn kho. |
| `skills/usage.py` (mới) | Ghi lần mở, cộng `helped` và `hurt` khi task đóng. |
| `agent_core/skill_spec.py` | Nối `SkillRegistry` vào kho mới. |
| `delegation/mcp_server.py` | Thêm bốn công cụ skill. |
| `cli_agents/adapters.py` | Thêm thư mục chiếu vào `--add-dir`. |
| `cli_agents/runner.py` | Móc cuối lượt gọi `packager`. Hỗ trợ rẽ nhánh phiên. |
| `api/routes_settings.py`, `api/server.py` | Route liệt kê, chi tiết, đổi trạng thái, lịch sử, cài đặt, đề xuất, báo cáo dọn kho. |

### BoxFox-App (UI)

| File | Việc |
|---|---|
| `packages/protocol/src/skills.ts` (mới) | Kiểu skill, `SkillsApi`. |
| `packages/client/src/harness/skills.ts` (mới) | Gọi API. Dữ liệu giả trong `fakeHarness.ts`. |
| `packages/ui/src/state/skillStore.ts` (mới) | Trạng thái. |
| `packages/ui/src/components/settings/sections/Skills.tsx` (mới) | Màn hình quản lý. |
| `packages/ui/src/components/skills/SkillDetail.tsx`, `SkillDiff.tsx`, `SkillProposalCard.tsx` (mới) | Chi tiết, so sánh phiên bản, thẻ đề xuất. |
| `packages/ui/src/components/settings/settingsIndex.ts` | Đăng ký mục Skills. |
| `packages/ui/src/components/spaces/InboxSpace.tsx` | Thêm loại mục "skill chờ duyệt". |

## 6. Các giai đoạn

### K0. Bước dò (khoảng 1 ngày)

| Câu hỏi | Cách kiểm |
|---|---|
| Claude Code có nạp skill từ `.claude/skills/` của thư mục `--add-dir` không, khi chạy `-p`? | Đặt một skill thử, đọc `init.skills`. |
| Codex, Antigravity, OpenCode nạp skill từ đâu? Có dùng được thư mục ngoài repo không? | Thử từng cái. |
| `--resume` kèm `--fork-session` có trúng cache và không đổi phiên gốc không? | Chạy thử, đọc usage và id phiên. |
| CLI khác có cách rẽ nhánh phiên không? | Đọc `--help` và tài liệu. |
| `SkillRegistry` hiện nối tới đâu, bảng nào đã tồn tại? | Đọc `context_surface.py` và schema. |

**Đầu ra:** `docs/plan/K0-skills-probe-evidence.md`.

### K1. Kho và giao diện đọc
Kho nhiều gốc, sổ phụ, danh mục. Settings › Skills với các tab Available, Installed, Mine. Bật, tắt, ghim. Xem chi tiết.
**Nghiệm thu:** người dùng thấy và bật tắt được mọi skill hiện có. Test cho kho và route.

### K2. Skill tới được CLI, người dùng tự viết và cài
Lớp chiếu, bốn công cụ MCP (chưa có `skill_propose`). Tạo, sửa, xóa skill `mine`. Cài từ thư mục và file nén.
**Nghiệm thu:** viết một skill trong giao diện, mở một task Claude Code, skill xuất hiện trong `init.skills` và gọi được bằng `/tên`. Với CLI không hỗ trợ đường A, agent mở được skill qua `skill_view`.

### K3. Agent đề xuất skill, có cổng
`skill_propose`, kiểm hình thức, quét, trạng thái `proposed`, thẻ trong chat và Inbox, ba chính sách, nút "Package this task as a skill", lệnh `/skill`.
**Nghiệm thu:** yêu cầu agent đóng gói việc vừa làm, skill hiện ở tab Proposed, bấm Giữ thì hoạt động và dùng được ở task sau. Skill có lệnh nguy hiểm bị quét bắt. Agent không sửa được skill `bundled`.

### K4. Soát nền tự động
Tín hiệu kích hoạt, phiên soát rẽ nhánh hoặc model rẻ, thứ tự ưu tiên, nhãn nguồn gốc, ngân sách.
**Nghiệm thu:** một task có vòng sửa rồi qua kiểm sinh ra đúng một đề xuất. Một task đơn giản không sinh đề xuất nào. Một task có đọc trang web sinh skill mang nhãn bẩn và không tự hoạt động dù chính sách là tự động. Chi phí soát hiện trong sổ usage.

### K5. Số liệu dùng, người dọn kho, lịch sử
`helped` và `hurt`, chuyển trạng thái theo thời gian, lưu trữ và khôi phục, so sánh phiên bản và quay về. Hai tab Workflows và Site notes.
**Nghiệm thu:** skill không dùng quá hạn chuyển sang lưu trữ và khôi phục được. Quay về phiên bản cũ hoạt động. Skill ghim không bị đụng.

### K6. Cài từ Git và gộp skill
Cài từ URL Git kèm quét theo bậc tin cậy. Bước gộp skill trùng bằng LLM, mặc định tắt.

## 7. Đo lường

| Số đo | Ý nghĩa |
|---|---|
| Tỷ lệ đề xuất được giữ | Vòng đóng gói có đề xuất thứ đáng giữ không. Tỷ lệ thấp thì siết tín hiệu kích hoạt. |
| Số lần dùng lại mỗi skill | Skill có được dùng thật không. |
| Số vòng gọi công cụ của task có dùng skill so với task cùng loại trước đó | Skill có rút ngắn việc không. |
| Tỷ lệ `hurt` | Skill có gây hại không. |
| Token cho soát nền mỗi tuần | Giá của vòng tự cải thiện. |

Chưa có ngưỡng mục tiêu. Ngưỡng đặt sau khi có số đo của vài tuần đầu.

## 8. Rủi ro

| Rủi ro | Cách giảm |
|---|---|
| Kho phình ra với skill vụn. | Tín hiệu kích hoạt chặt, ưu tiên vá hơn tạo mới, tên ở mức loại việc, người dọn kho. |
| Skill sai được dùng đi dùng lại. | `hurt`, `skill_feedback`, quay về phiên bản cũ. |
| Skill độc từ nội dung bẩn. | Nhãn nguồn gốc, quét, không tự hoạt động, soát khác hãng cho skill có script. |
| Người dùng mệt vì thẻ duyệt. | Chính sách tự động cho skill ít rủi ro. Gom thẻ vào Inbox, không chặn việc đang làm. |
| CLI không nạp skill từ thư mục ngoài. | Đường B qua MCP. |
| Soát nền tốn token. | Chỉ chạy khi có tín hiệu, trần mỗi lần, hiện chi phí. |
| Số `helped` và `hurt` bị hiểu là nhân quả. | Ghi chú rõ trong giao diện. |

## 9. Câu hỏi cần owner chốt

| # | Câu hỏi | Đề xuất |
|---|---|---|
| Q1 | Chính sách kích hoạt mặc định? | Hỏi. Người dùng tự chuyển sang tự động khi đã tin. |
| Q2 | Skill của BoxFox có ghi vào thư mục nhà (`~/.claude/skills`) để dùng được cả ngoài BoxFox không? | Không. Chỉ chiếu qua `--add-dir`. Có nút Export cho ai muốn. |
| Q3 | Skill mặc định ở phạm vi toàn cục hay project? | Agent đề xuất phạm vi. Bài học gắn với một codebase thì là project. Cách dùng một công cụ chung thì toàn cục. |
| Q4 | Mục Skills đứng riêng hay là một tab trong Plugins? | Mục riêng, ngay dưới Plugins, đúng như owner mô tả. |
| Q5 | Có chuyển quy trình desktop và ghi chú trang web vào kho skill không? | Chưa. Chỉ hiện chung giao diện. Xem lại sau K5. |
| Q6 | Soát nền dùng model nào khi không rẽ nhánh được phiên? | Model rẻ nhất của hãng đã tham gia task, theo đúng nguyên tắc trong plan memory của BoxFox-App. |

## 10. Nguồn

- Hermes: bản sao cục bộ trong `research_code/hermes-agent-main/`, các file nêu ở mục 1. Đã đọc phần đầu file và các đoạn chính.
- Tài liệu Claude Agent SDK về skill, `--add-dir`, `init.skills`: <https://code.claude.com/docs/en/agent-sdk/slash-commands.md> (đã đọc toàn văn).
- arXiv 2510.26328, "Agent Skills Enable a New Class of Realistic and Trivially Simple Prompt Injections" (đã mở trang arXiv ở phiên trước).
- arXiv 2604.01687, CoEvoSkills, ý dùng bộ kiểm riêng cho skill (đã mở trang arXiv ở phiên trước).
- Nhận xét về điểm yếu của bước tự soát trong Hermes: blog bên thứ ba qua kết quả tìm kiếm, chưa kiểm.
- Cờ `--fork-session`: đã kiểm bằng `claude --help`, bản 2.1.310.
