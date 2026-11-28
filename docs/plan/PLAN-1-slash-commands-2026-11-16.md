# Plan 1: Lệnh gạch chéo `/` và quản lý lệnh

**Ngày:** 2026-11-16 · **Trạng thái:** bản đề xuất, chờ owner duyệt. Chưa viết code.

**Mục tiêu.** Gõ `/` trong ô soạn tin thì thấy một danh sách duy nhất gồm: toàn bộ lệnh của CLI đang chạy task (Claude Code, Codex, Antigravity, OpenCode), lệnh riêng của BoxFox, skill, và lệnh của project. Có một màn hình quản lý các lệnh đó.

**Kiến trúc tóm tắt.** Một **danh mục lệnh hợp nhất** ở backend gom lệnh từ nhiều nguồn về một kiểu bản ghi chung. Mỗi lệnh khai báo **cách chạy** (BoxFox tự xử lý, chuyển nguyên văn cho CLI, mở terminal, hoặc ánh xạ sang giao diện BoxFox). Frontend chỉ đọc danh mục và hiển thị.

**Tech stack.** Backend Python (aiohttp, SQLite) trong repo này. UI React 19, TypeScript, Tailwind 4, Zustand 5 trong `D:\create\BoxFox-App`. Test: pytest, vitest.

**Quy ước chung cho cả bốn plan.**
- UI làm ở BoxFox-App (clean room: không đọc `research_code/BFox`, `ZCode`). Backend làm ở repo này, đi qua `host_ports`.
- Chuỗi hiển thị trong app là tiếng Anh. Code và comment tiếng Anh.
- Mỗi giai đoạn dưới đây sau khi được duyệt sẽ có bản chia việc chi tiết riêng (file, test, lệnh chạy) trước khi giao cho Codex viết.

---

## 1. Hiện trạng (đã kiểm trong code ngày 2026-11-16)

| Thứ | Ở đâu | Tình trạng |
|---|---|---|
| Bộ lệnh của agent native | `backend/src/agentbox/skills/commands.py` | Có `CommandRegistry`: lệnh sẵn (`help`, `skills`, `agents`, `status`, `context`, `skill`, `compact`, `stop`, `btw`, các lệnh vai, ba lệnh mode `plan` / `research` / `design`), bí danh skill, bảng `custom_commands` có `revision`. |
| API lệnh | `api/server.py:732-736` | `GET/POST /api/agent/commands`, `POST /commands/resolve`, `PUT/DELETE /commands/{slug}`. |
| Ô soạn tin của app mới | `BoxFox-App/packages/ui/src/components/conversation/Composer.tsx` | Chỉ có menu dấu `+` (`ComposerMenu`). **Chưa có** bắt phím `/`. |
| Bảng lệnh Ctrl+K | `packages/ui/src/components/palette/` | Có `CommandPalette`, `commands.tsx`, `fuzzy.ts`. Chỉ chứa hành động của app. |
| Adapter Claude Code | `cli_agents/adapters.py:273-308` | Chạy `claude -p --output-format stream-json`. Đọc sự kiện `system/init` nhưng chỉ lấy `session_id` và `model`, **bỏ qua** `slash_commands`. |
| Adapter ACP (Antigravity, OpenCode 2) | `cli_agents/adapters.py:574+`, `acp_shim.py` | Xử lý `agent_message_chunk`, `agent_thought_chunk`, `tool_call`. **Chưa xử lý** `available_commands_update`. |
| Mở cùng phiên trong terminal | commit `6b10645d`, `CliTerminal.tsx` | Có. Dùng được để chạy lệnh chỉ hoạt động ở chế độ tương tác. |

**Hai điểm phát hiện thêm khi viết brief (2026-11-16), cần kiểm ở S0:**

- Lượt có route CLI đi thẳng vào runner của CLI (`api/routes_sessions.py:140`) và **không** qua `CommandRegistry.resolve`. Vì vậy trong một task CLI, các lệnh BoxFox như `/plan` hay `/btw` hiện đang tới CLI dưới dạng chữ thường. Phần lớn lệnh sẵn của BoxFox hôm nay chỉ chạy được ở task của agent native.
- Runner nối đoạn gợi ý của BoxFox **vào sau** prompt (`cli_agents/runner.py:237-250`). Dấu `/` vẫn đứng đầu, nhưng đoạn gợi ý trở thành một phần tham số của lệnh. Với lệnh nhận tham số tự do như `/compact`, điều này có thể làm sai lệnh.

Kết luận: phần lệnh riêng của BoxFox đã có nền. Phần thiếu là (a) lấy lệnh của từng CLI, (b) gộp thành một danh sách, (c) menu `/` và màn hình quản lý ở app mới.

## 2. Nghiên cứu: mỗi CLI cho biết lệnh của nó bằng cách nào

### 2.1 Claude Code (đã đọc tài liệu chính thức)

- Sự kiện `system/init` có trường `slash_commands`: **chỉ là mảng tên**, không kèm mô tả. Danh sách trộn lệnh sẵn, skill đi kèm, skill người dùng gọi được, và file trong `.claude/commands/`.
- Lệnh cần terminal tương tác (ví dụ `/theme`, `/terminal-setup`) **không có** trong danh sách đó.
- Gửi lệnh bằng cách đặt `/tên tham_số` ngay đầu prompt.
- Tên không khớp lệnh nào: Claude Code gửi nguyên văn cho model như tin nhắn thường, tốn một lượt model.
- Tên khớp lệnh sẵn nhưng không dùng được trong phiên: trả về câu `... isn't available in this environment.` và không tốn lượt model.
- Skill có `user-invocable: false` không xuất hiện trong danh sách.
- MCP prompt cũng có thể hiện thành lệnh.

Hệ quả cho thiết kế:
1. Tên lệnh lấy từ `init`. Mô tả và gợi ý tham số phải lấy từ nguồn khác: đọc frontmatter của file skill và file lệnh trên đĩa, cộng một bảng tĩnh mô tả lệnh sẵn do BoxFox giữ theo phiên bản CLI.
2. `init` chỉ đến khi một lượt đã bắt đầu. Task mới chưa có lượt nào thì cần một cách lấy danh sách không tốn lượt model. Đây là việc của bước dò ở S0.
3. Owner muốn **hiển thị đủ lệnh của Claude Code**. Lệnh chỉ chạy được ở chế độ tương tác vẫn phải hiện, nhưng chạy bằng đường khác (mục 3.3).

### 2.2 ACP: Antigravity và OpenCode 2 (đã đọc đặc tả)

- Agent gửi thông báo `session/update` với `sessionUpdate: "available_commands_update"` và mảng `availableCommands`. Mỗi lần gửi **thay toàn bộ** danh sách cũ.
- Mỗi lệnh có `name` (không có dấu `/`), `description`, và `input.hint` tùy chọn.
- Ở ACP v2, danh sách còn nằm trong phản hồi `session/new` và `session/resume`.
- Chạy lệnh: gửi `session/prompt` với văn bản bắt đầu bằng `/tên`. Phần sau tên là tham số.

Đây là nguồn sạch nhất: có sẵn tên, mô tả, gợi ý.

### 2.3 Codex (nguồn thứ cấp, mâu thuẫn nhau)

- Lệnh `/` của Codex chủ yếu thuộc giao diện tương tác.
- Custom prompt cũ bị thay bằng skill trong `.agents/skills/`.
- Có nguồn nói `codex exec "/review"` chạy được, có nguồn nói không. **Chưa xác minh.**
- Máy owner có `codex-cli 0.160.0`. Cần thử trực tiếp ở S0.

### 2.4 OpenCode 1 (nguồn thứ cấp)

- `GET /api/command` trả lệnh tùy biến, lệnh MCP và lệnh skill.
- Lệnh sẵn như `/compact`, `/clear` nằm cứng trong giao diện tương tác và không có trong API.

### 2.5 Tóm tắt

| CLI | Tên lệnh | Mô tả | Lệnh chỉ-tương-tác |
|---|---|---|---|
| Claude Code | `init.slash_commands` | Quét file + bảng tĩnh | Không có trong `init`, lấy từ bảng tĩnh |
| Antigravity, OpenCode 2 (ACP) | `availableCommands` | Có sẵn | Tùy agent, bổ sung bằng bảng tĩnh |
| Codex | Quét `.agents/skills/` + bảng tĩnh | Frontmatter + bảng tĩnh | Bảng tĩnh |
| OpenCode 1 | `GET /api/command` | Có sẵn | Bảng tĩnh |

## 3. Thiết kế

### 3.1 Bản ghi lệnh hợp nhất

```ts
interface CommandEntry {
  id: string;            // ổn định: "<source>:<name>", ví dụ "cli.claude:compact", "boxfox:arena"
  name: string;          // thứ người dùng gõ sau dấu "/"
  description: string;
  argumentHint?: string; // ví dụ "[file] [focus]"
  source: "boxfox" | "cli" | "skill" | "project" | "user" | "mcp" | "agent";
  cli?: string;          // khi source = "cli": "claude" | "codex" | "agy" | "opencode"
  origin?: string;       // đường dẫn file hoặc tên plugin, để người dùng biết lệnh từ đâu
  run: "boxfox" | "prompt" | "terminal" | "mapped";
  mappedTo?: string;     // khi run = "mapped": id hành động của app
  available: boolean;
  unavailableReason?: string;
  trust: "builtin" | "owner" | "project" | "agent";
  hidden: boolean;       // người dùng đã ẩn
  pinned: boolean;
}
```

### 3.2 Nguồn và cách gom

Backend có một module mới `cli_agents/commands.py`. Mỗi adapter cung cấp `list_commands(project)` gom từ ba lớp:

1. **Bảng tĩnh** theo CLI và phiên bản: file JSON trong repo, liệt kê lệnh sẵn kèm mô tả, gợi ý tham số và cách chạy. Đây là nơi duy nhất biết các lệnh chỉ-tương-tác.
2. **Quét đĩa**: thư mục lệnh và skill ở mức project và mức người dùng. Chỉ đọc frontmatter.
3. **Dữ liệu sống**: `init.slash_commands`, `availableCommands`, hoặc `GET /api/command`. Lớp này bổ sung những tên hai lớp trên không biết (plugin, MCP prompt) và đánh dấu lệnh nào thật sự có trong phiên.

Kết quả được cache theo khóa (CLI, phiên bản, project, thời điểm sửa của các thư mục lệnh). Làm mới khi mở task, khi thư mục lệnh thay đổi, và sau mỗi `init` mới.

Lệnh của BoxFox lấy từ `CommandRegistry` sẵn có, cộng một sổ đăng ký phía app cho lệnh thuần giao diện (mục 3.6).

### 3.3 Bốn cách chạy

| `run` | Ý nghĩa | Ví dụ |
|---|---|---|
| `boxfox` | BoxFox tự xử lý, không gửi cho CLI. | `/btw`, `/stop`, `/plan`, và các lệnh tầng trên sau này. |
| `prompt` | Gửi nguyên văn `/tên tham_số` cho CLI ở đầu prompt. | `/compact`, `/code-review`, skill và lệnh tùy biến của CLI. |
| `terminal` | Mở terminal trên **cùng phiên** của task, điền sẵn lệnh, người dùng bấm Enter. | Lệnh chỉ-tương-tác như `/login`, `/config`, `/theme`. |
| `mapped` | BoxFox có chức năng tương đương, mở chức năng đó. | `/model` mở bộ chọn model. `/permissions` mở thang quyền. `/clear` tạo task mới. `/resume` mở lịch sử. |

Nhờ `terminal` và `mapped`, mọi lệnh của CLI đều hiện trong danh sách và đều có đường chạy. Mỗi dòng có một nhãn nhỏ cho biết nó chạy kiểu nào.

Hai điều phải bảo đảm với `prompt`:
- Dấu `/` phải đứng **đầu** văn bản gửi đi. Ở lượt là lệnh, runner không được nối đoạn gợi ý của BoxFox nếu S0 cho thấy đoạn đó lọt vào tham số của lệnh.
- Kết quả không tốn lượt model (ví dụ đầu ra của `/context`, hoặc câu báo không dùng được) hiển thị thành **ghi chú hệ thống**, không phải tin nhắn của agent.

### 3.4 Trùng tên

Các tên như `plan`, `compact`, `review`, `help`, `status`, `context`, `skills`, `agents` có cả ở BoxFox lẫn ở CLI.

Đề xuất:
1. Trong menu, lệnh trùng tên hiện **cả hai dòng**, mỗi dòng có nhãn nguồn.
2. Khi chọn từ menu, ô soạn tin giữ lệnh dưới dạng **thẻ có cấu trúc** (mang `id`), không phải chữ trần. Không còn mơ hồ.
3. Khi gõ tay rồi Enter mà không chọn: BoxFox giữ một **danh sách tên dành riêng** ngắn và công khai. Tên trong danh sách đó do BoxFox xử lý. Mọi tên khác chuyển cho CLI.
4. Màn hình quản lý có mục "Conflicts" cho phép đổi lựa chọn mặc định theo từng tên.

Danh sách tên dành riêng là quyết định của owner (câu hỏi Q2).

### 3.5 Lệnh tùy biến dùng được trên mọi CLI

Lệnh tùy biến của BoxFox là một mẫu prompt có `$ARGUMENTS`. BoxFox **tự mở mẫu** rồi gửi văn bản đã mở cho CLI đang chạy. Vì vậy một lệnh viết một lần chạy được trên Claude Code, Codex, Antigravity và OpenCode mà không cần chép file vào thư mục riêng của từng CLI.

Đây là lợi thế của vị trí tầng trên: "một lệnh, mọi agent".

Backend đã có bảng `custom_commands`. Cần thêm trường phạm vi (toàn cục hoặc theo project).

### 3.6 Chỗ cắm cho lệnh tầng trên sau này

Owner muốn `/` là nơi phát triển các lệnh riêng của BoxFox. Thiết kế một **sổ đăng ký đóng góp lệnh**: mỗi tính năng khai báo lệnh của nó bằng dữ liệu, không sửa code menu.

```ts
interface CommandContribution {
  name: string;
  description: string;
  argumentHint?: string;
  params?: ParamSpec[];   // tham số có kiểu: model, file, task, lựa chọn
  when?: (ctx: CommandContext) => boolean;  // khi nào lệnh có nghĩa
  handler: { kind: "ui"; action: string } | { kind: "backend"; route: string } | { kind: "template"; prompt: string };
}
```

Tên đề xuất giữ chỗ cho các tính năng đã bàn (chưa cam kết làm): `/arena`, `/evidence`, `/fork`, `/handoff`, `/mock`, `/canvas`, `/skill`, `/tool`, `/cost`, `/playbook`.

Bảng lệnh Ctrl+K và menu `/` đọc **cùng một sổ**. Menu `/` chỉ lọc ra những lệnh có nghĩa trong ô soạn tin.

### 3.7 Menu `/` trong ô soạn tin

- Bật khi `/` là ký tự đầu của tin nhắn. Có thêm nút `/` trên thanh công cụ của ô soạn tin.
- Dùng lại `ComposerMenu`, `useComposerPopover` và `fuzzy.ts` sẵn có.
- Nhóm theo thứ tự: Recent, BoxFox, tên CLI của task, Skills, Project. Khi có chữ tìm kiếm thì xếp theo điểm khớp.
- Mỗi dòng: tên, mô tả một dòng, nhãn nguồn, nhãn cách chạy, gợi ý tham số.
- Phím: mũi tên để chọn, Tab để điền tên, Enter để chạy, Esc để đóng.
- Sau khi điền tên, gợi ý tham số hiện thành chữ mờ. Lệnh BoxFox có `params` thì mở bộ chọn tương ứng (model, file).
- Khi agent đang chạy: lệnh `boxfox` như `/btw`, `/stop` chạy ngay. Lệnh `prompt` vào hàng chờ.
- Lệnh không dùng được vẫn hiện, mờ đi, kèm lý do.

### 3.8 Màn hình quản lý

Thêm mục **Settings › Commands**, đặt cạnh Plugins và Skills.

- Lọc theo nguồn: BoxFox, từng CLI, Skills, Project, Custom.
- Mỗi dòng: tên, mô tả, nguồn, đường dẫn gốc, cách chạy, số lần dùng, công tắc ẩn/hiện, ghim.
- Tạo, sửa, xóa lệnh tùy biến: tên, mô tả, gợi ý tham số, mẫu prompt, phạm vi. Có ô xem trước văn bản sẽ gửi.
- Mục Conflicts cho tên trùng.
- Nút làm mới danh sách của từng CLI và thời điểm quét gần nhất.

### 3.9 An toàn

Lệnh và skill nằm trong repo là **nội dung không tin cậy**. Paper arXiv 2510.26328 (đã mở trong phiên trước) cho thấy file hướng dẫn kiểu skill là đường tấn công rất dễ.

- Lệnh từ project mang `trust: "project"` và có nhãn rõ trong menu.
- Lần đầu chạy một lệnh từ project trong một thư mục chưa tin cậy: hiện đường dẫn file và nội dung trước khi gửi.
- Màn hình quản lý hiện cảnh báo với file lệnh có dòng chạy shell tự động (cú pháp `` !`lệnh` `` của Claude Code) và hiện trường `allowed-tools` nếu có.
- BoxFox không tự bật lệnh nào do agent tạo ra (liên quan Plan 3 và Plan 4).

## 4. Thay đổi theo file

### Repo này (backend)

| File | Việc |
|---|---|
| `cli_agents/commands.py` (mới) | Gom ba lớp nguồn, cache, kiểu `CommandEntry`. |
| `cli_agents/command_tables/*.json` (mới) | Bảng tĩnh lệnh sẵn theo CLI và phiên bản. |
| `cli_agents/adapters.py` | Claude: đọc `slash_commands` và `skills` từ `init`. ACP: xử lý `available_commands_update` và `availableCommands`. Mỗi adapter thêm `list_commands`. |
| `cli_agents/acp_shim.py` | Chuyển tiếp thông báo danh sách lệnh. |
| `cli_agents/runner.py` | Bảo đảm `/` đứng đầu prompt. Nhận diện kết quả không tốn lượt model. |
| `skills/commands.py` | Thêm phạm vi cho lệnh tùy biến, tùy chọn ẩn/ghim/ưu tiên khi trùng tên, bộ đếm lần dùng. |
| `api/routes_settings.py`, `api/server.py` | `GET /api/agent/commands?session=<id>` trả danh mục hợp nhất. Route lưu tùy chọn. |
| `host_ports.py` | Cổng cho danh mục lệnh. |

### BoxFox-App (UI)

| File | Việc |
|---|---|
| `packages/protocol/src/commands.ts` (mới) | `CommandEntry`, `CommandsApi`. |
| `packages/client/src/harness/commands.ts` (mới) | Gọi API, cache theo task. Thêm dữ liệu giả vào `fakeHarness.ts`. |
| `packages/ui/src/state/commandStore.ts` (mới) | Danh mục, tùy chọn, sổ đóng góp lệnh. |
| `packages/ui/src/components/conversation/SlashMenu.tsx` (mới) | Menu `/`. |
| `packages/ui/src/components/conversation/Composer.tsx` | Bắt phím `/`, thẻ lệnh, chữ mờ gợi ý tham số, nút `/`. |
| `packages/ui/src/components/palette/commands.tsx` | Đọc cùng sổ đóng góp lệnh. |
| `packages/ui/src/components/settings/sections/Commands.tsx` (mới) | Màn hình quản lý. |
| `packages/ui/src/components/settings/settingsIndex.ts` | Đăng ký mục Commands. |

## 5. Các giai đoạn

### S0. Bước dò (khoảng 1 ngày, không viết code sản phẩm)

Mục đích: thay các chỗ "chưa xác minh" ở mục 2 bằng số đo trên máy owner.

| Câu hỏi | Cách kiểm |
|---|---|
| Có lấy được `init` của Claude Code mà không tốn lượt model không? | Chạy `claude -p` với một lệnh sẵn không gọi model, đọc `init`, ghi lại token đã dùng. |
| `init` có `slash_commands` khi chạy `-p --output-format stream-json` không? Có những tên nào? | Ghi lại sự kiện thật làm fixture. |
| Lệnh nào của Claude Code không có trong `init`? | So với tài liệu lệnh chính thức, lập bảng tĩnh. |
| `codex exec "/tên"` có chạy lệnh không? | Thử với `codex-cli 0.160.0`. |
| Antigravity và OpenCode 2 có gửi `availableCommands` không? Ở v1 hay v2? | Ghi log ACP của một phiên thật. |
| Đoạn gợi ý tool của BoxFox có đứng sau `/tên` không? | Đọc `runner.py`, thử một lệnh. |

**Đầu ra:** một file `docs/plan/S0-slash-probe-evidence.md` có bảng kết quả, và các fixture sự kiện.

### S1. Menu `/` với lệnh BoxFox

- Sổ đóng góp lệnh, `commandStore`, `SlashMenu`, bắt phím trong `Composer`.
- Nối với `GET /api/agent/commands` hiện có.
- Bảng lệnh Ctrl+K đọc cùng sổ.

**Nghiệm thu:** gõ `/` thấy lệnh BoxFox, lọc mờ hoạt động, Tab điền tên, Enter chạy `/btw` và `/stop`. Test vitest cho lọc, phím và trạng thái đang chạy.

### S2. Lệnh Claude Code

- Bảng tĩnh, quét đĩa, đọc `init`.
- Bốn cách chạy. Hiển thị ghi chú hệ thống cho kết quả không tốn lượt.
- Xử lý trùng tên theo mục 3.4.

**Nghiệm thu:** trong một task Claude Code, menu hiện đủ lệnh so với bảng S0. `/compact` chạy qua `prompt`. Một lệnh chỉ-tương-tác mở terminal đúng phiên. `/model` mở bộ chọn model. Test adapter dùng fixture S0.

### S3. Antigravity, OpenCode, Codex

- ACP: `available_commands_update` và `availableCommands`.
- OpenCode 1: `GET /api/command`.
- Codex: quét skill và bảng tĩnh, theo kết quả S0.

**Nghiệm thu:** đổi CLI của task thì nhóm lệnh CLI trong menu đổi theo. Danh sách cập nhật khi agent gửi thông báo mới.

### S4. Màn hình quản lý và lệnh tùy biến

- Settings › Commands đầy đủ như mục 3.8.
- Lệnh tùy biến mở mẫu phía BoxFox, có phạm vi.
- Các biện pháp an toàn ở mục 3.9.

**Nghiệm thu:** tạo một lệnh tùy biến, chạy nó trên hai CLI khác nhau, kết quả gửi đi giống nhau. Ẩn một lệnh thì nó biến khỏi menu. Lệnh từ project chưa tin cậy hiện bước xem trước.

### S5. Tham số có kiểu và lệnh tầng trên đầu tiên

- `params` với bộ chọn model, file, task.
- Đăng ký lệnh đầu tiên của tính năng tầng trên nào được duyệt trước (ví dụ `/skill` của Plan 3 hoặc `/mock` của Plan 2).

**Nghiệm thu:** một tính năng mới thêm được lệnh chỉ bằng khai báo, không sửa `SlashMenu`.

## 6. Rủi ro

| Rủi ro | Cách giảm |
|---|---|
| Bảng tĩnh lỗi thời khi CLI ra bản mới. | Khóa theo phiên bản. Lớp dữ liệu sống bổ sung tên mới với mô tả trống. Có kiểm tra trong CI so bảng với fixture. |
| Không lấy được danh sách trước lượt đầu mà không tốn token. | Dùng bảng tĩnh và quét đĩa cho lượt đầu, hòa giải sau `init` đầu tiên. |
| Người dùng gõ lệnh không tồn tại, tốn một lượt model. | Cảnh báo trước khi gửi nếu tên không có trong danh mục. |
| Lệnh từ repo lạ là đường tấn công. | Mục 3.9. |
| Danh sách quá dài, khó tìm. | Recent, ghim, ẩn, lọc mờ, giới hạn số dòng mỗi nhóm. |

## 7. Câu hỏi cần owner chốt

| # | Câu hỏi | Đề xuất |
|---|---|---|
| Q1 | Lệnh chỉ-tương-tác của CLI: hiện đủ và chạy qua terminal, hay ẩn đi? | Hiện đủ, chạy qua `terminal` hoặc `mapped`. Đúng với yêu cầu "hiển thị full lệnh". |
| Q2 | Tên nào BoxFox giữ riêng khi gõ tay? | `btw`, `stop`, `plan`, `research`, `design`, và tên các lệnh tầng trên khi chúng ra đời. Mọi tên khác về CLI. |
| Q3 | Lệnh tùy biến lưu ở đâu? | Trong DB của BoxFox, có phạm vi toàn cục hoặc project. Chưa ghi file vào repo. |
| Q4 | Lệnh `mapped` như `/clear`: tạo task mới của BoxFox, hay chuyển cho CLI xóa ngữ cảnh? | Tạo task mới, vì bản ghi task của BoxFox là nguồn sự thật. |
| Q5 | Có cần menu `/` hoạt động ở giữa câu (không chỉ đầu tin nhắn) không? | Không. Cả Claude Code lẫn ACP đều chỉ nhận lệnh ở đầu. |

## 8. Nguồn

- Tài liệu Claude Agent SDK về lệnh và skill: <https://code.claude.com/docs/en/agent-sdk/slash-commands.md> (đã đọc toàn văn trong phiên này).
- Đặc tả ACP về lệnh: <https://agentclientprotocol.com/protocol/v2/slash-commands.md> (đã đọc qua bản tóm tắt của công cụ).
- Codex và OpenCode: chỉ có nguồn thứ cấp, liệt kê trong phần Sources của phiên chat. Mọi nhận định về hai CLI này phải qua S0.
- Cờ `--fork-session`, `--add-dir`, `--input-format` của Claude Code 2.1.310 và `--json`, `--add-dir` của codex-cli 0.160.0: đã kiểm bằng `--help` trên máy owner.
