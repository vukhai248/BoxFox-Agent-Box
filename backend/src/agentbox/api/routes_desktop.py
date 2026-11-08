"""Route group: CUA surface (`/api/agent/desktop/*`: lease and element inspection).

Moved verbatim out of `server.create_app`; `server.py` still owns the route table.
"""
from types import SimpleNamespace

from aiohttp import web

from .route_context import ApiError, system_log


def build(ctx):
    """Handlers for the CUA surface: desktop lease and element inspection."""
    desktop_control = ctx.desktop_control
    desktop_lease_snapshot = ctx.desktop_lease_snapshot

    # -- H7: bề mặt CUA (lease + soi phần tử) -------------------------------

    async def desktop_lease(request):
        """`GET` đọc lease; `POST` đổi người giữ quyền.

        `claim` là nút "Trả quyền cho agent" của NGƯỜI DÙNG — đường duy nhất được phép `force`; agent
        không có cách nào tự gọi nó. `release` là nút "Dừng/Trả quyền" (đưa về người). `stop` là nút
        Dừng khẩn: tăng epoch + generation, nhả phím/chuột đang giữ, đưa lease về người.
        """
        control = desktop_control()
        if request.method == 'GET':
            return web.json_response(desktop_lease_snapshot() or {})
        payload = await request.json()
        action = str(payload.get('action') or '').strip().lower()
        reason = str(payload.get('reason') or '').strip()
        viewer_id = payload.get('viewerId') or None
        if action == 'claim':
            ok, state, error = control.agent_lease(reason or 'người dùng trả quyền cho agent',
                                                   viewer_id=viewer_id, force=True)
            code = '' if ok else state
            if not ok:
                raise ApiError('DESKTOP_LEASE_FAILED', str(error or code), 409)
        elif action == 'release':
            control.release_to_human(reason or 'người dùng lấy lại quyền', viewer_id=viewer_id)
        elif action == 'stop':
            control.emergency_stop(reason or 'nút Dừng khẩn')
        else:
            raise ApiError('DESKTOP_LEASE_ACTION_UNKNOWN',
                           'hành động `%s` không có (nhận: claim, release, stop)' % action, 400)
        system_log.write('desktop.lease', level='info', message='lease đổi từ UI',
                         data={'action': action, 'reason': reason})
        return web.json_response(desktop_lease_snapshot() or {})

    async def desktop_inspect_element(request):
        """Soi phần tử tại một điểm framebuffer — đường của khung Element Selector ở host mode.

        Cùng hình dạng phản hồi với `/__box/inspect-element` của box, nên giao diện không phải biết
        mình đang ở chế độ nào. Lỗi nền tảng giữ NGUYÊN mã (`ELEMENT_STALE`, `DESKTOP_LOCKED`, …).
        """
        from ..agent_core import inspect_host
        control = desktop_control()
        granted, state, _error = control.agent_lease('người dùng soi phần tử')
        if not granted:
            snapshot = control.snapshot() or {}
            raise ApiError('HUMAN_HAS_CONTROL', 'người dùng đang điều khiển máy — chưa soi được',
                           409, {'holder': snapshot.get('holder')})
        payload = await request.json()
        try:
            x, y = int(payload.get('x')), int(payload.get('y'))
        except (TypeError, ValueError):
            raise ApiError('INSPECT_POINT_INVALID', 'cần toạ độ nguyên (x, y)', 400)
        try:
            result = inspect_host.inspect_element(x, y)
        except Exception as exc:
            code = getattr(exc, 'code', None) or 'INSPECT_FAILED'
            raise ApiError(code, str(exc), 409)
        return web.json_response(result)

    return SimpleNamespace(
        desktop_lease=desktop_lease,
        desktop_inspect_element=desktop_inspect_element,
    )
