# Nối app mới vào backend (2026-11-09)

Kế hoạch đầy đủ, hiện trạng và checklist nằm ở **`D:\create\BoxFox-App\docs\BACKEND-PLAN.md`**. Đọc file đó trước khi làm tiếp.

Tóm tắt cho repo này:
- Công việc backend làm trên nhánh `feat/app-backend`, chỉ thêm API mới (SSE `/api/agent/stream`, token, metadata session, Local/Box theo session) và harness giả `scripts/dev-harness-fake.py` cho test.
- Thay đổi dở của owner trong `backend/src/agentbox/agent_core/*` và `frontend/src/**` (design canvas) **không** thuộc nhánh này: không sửa, không commit giúp.
- UI cũ `frontend/` đang được thay bằng BoxFox-App; xoá khi checklist ngang bằng trong file kế hoạch đủ.
