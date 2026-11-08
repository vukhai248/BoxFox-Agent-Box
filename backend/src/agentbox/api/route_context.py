"""Shared pieces of the harness HTTP layer used by `server.py` and the `routes_*` groups.

Module level: the coded `ApiError` the boundary middleware maps to JSON, its helpers, the
harness version, and a `system_log` handle that always resolves `server.system_log` (tests
monkeypatch that attribute and expect the route handlers to write through it).

`build(runtime, hub)` returns the per-app closures that several route groups share
(`known_session`, desktop lease helpers, owner directives, the durable-surface helpers). The
bodies are moved verbatim from `server.create_app`.
"""
import json
import logging
import re
from types import SimpleNamespace

from aiohttp import web

from ..agent_core import usage_surface
from .owner_settings import OwnerSettings

logger = logging.getLogger('boxfox.harness.api')

HARNESS_VERSION = '0.1.0'


class _ServerSystemLog:
    """`agentbox.api.server.system_log`, looked up on every use.

    Before the route groups were split out, handlers read the module global of `server.py`
    at call time, so `monkeypatch.setattr(server, 'system_log', fake)` reached them. This
    handle keeps that contract for the handlers that now live in `routes_*.py`.
    """

    def __getattr__(self, name):
        from . import server
        return getattr(server.system_log, name)


system_log = _ServerSystemLog()


class ApiError(Exception):
    """HTTP failure the client can act on: a stable code plus a readable message.

    The middleware used to turn any ``KeyError`` into ``{'error': 'Not found'}``. A missing
    session is exactly that shape, so the chat showed the word "Not found" for a stale id —
    with no code, no id and nothing for support to search. Codes here are the contract the UI
    reads (``SESSION_NOT_FOUND`` lets it start a fresh session instead of failing forever).
    """

    def __init__(self, code, message, status=400, extra=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        # P1 (§5.12): lời hỏi thoát đi KÈM lỗi 409 (`{prompt:{kind:'exit-choice'}}`), nên phản hồi
        # lỗi phải mang thêm dữ liệu, không chỉ code + message.
        self.extra = extra if isinstance(extra, dict) else {}


def missing_session(sid):
    """404 for an id this harness does not know (deleted, or a store from another run)."""
    return ApiError('SESSION_NOT_FOUND',
                    f'session {sid} is not known to this harness; it was deleted or the harness '
                    'started with an empty store', 404)


def _action_error(exc, statuses=None, default=400):
    """`ValueError` mang mã hợp đồng (`CODE: chi tiết`) → `ApiError`; status tra theo mã.

    Mã trần (không có dấu `:`) giữ nguyên mã và để thân lỗi RỖNG — `ApiError` tự ghép
    `error = code: message`, nên lặp lại mã ở thân lỗi là nói hai lần một chuyện.
    """
    text = str(exc)
    code, sep, detail = text.partition(':')
    return ApiError(code, detail.strip() if sep else '', (statuses or {}).get(code, default))


def _open_allocations(rt):
    """Trần chi đang mở cho khối `usage` của runtime-info — chỉ đọc, không cấp chi.

    Chỉ đọc THẬT: bảng của sổ chi chưa có thì trả `[]` ngay, không dựng sổ — dựng sổ là
    ghi schema, kể cả khi cả nhóm công tắc đang tắt. Một hàng hỏng hoặc bảng thiếu KHÔNG
    được làm đỏ cả tab Harness: tab này còn phục vụ việc chẩn đoán, nên chỗ này trả `[]`
    và ghi log thay vì ném ra ngoài.
    """
    try:
        tables = {row[0] for row in rt.store.db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name IN ('harness_allocations', 'harness_usage')")}
        if len(tables) < 2:  # thiếu một trong hai là schema dở dang: tuyệt đối không dựng sổ
            return []
        return usage_surface.service(rt).open_allocations()
    except Exception:
        logger.exception('usage allocations unavailable')
        return []


def build(runtime, hub):
    """Per-app helpers shared by more than one route group (bodies moved verbatim)."""
    def known_session(sid):
        """The session record, or an explicit 404 the UI can act on."""
        try:
            return runtime.store.get(sid)
        except KeyError:
            raise missing_session(sid) from None

    def desktop_control():
        """Bộ điều khiển desktop của executor đang chạy. Docker mode KHÔNG có ⇒ lỗi có mã."""
        control = getattr(runtime.executor, 'desktop', None)
        if control is None:
            raise ApiError('DESKTOP_CONTROL_UNAVAILABLE',
                           'chế độ đang chạy không điều khiển được desktop (chỉ host mode trên '
                           'Windows có)', 409)
        return control

    def desktop_lease_snapshot():
        """Snapshot lease cho health/UI — `None` khi không có hàng rào (docker mode)."""
        control = getattr(runtime.executor, 'desktop', None)
        if control is None:
            return None
        try:
            snapshot = control.snapshot()
        except Exception as exc:      # health không bao giờ được ném vì một tệp hỏng
            return {'holder': 'human', 'epoch': 0, 'error': '%s: %s' % (type(exc).__name__, exc)}
        return {'holder': snapshot.get('holder'), 'epoch': snapshot.get('epoch'),
                'generation': snapshot.get('generation'),
                'hooksInstalled': snapshot.get('hooksInstalled'),
                'mutexHeld': snapshot.get('mutexHeld'), 'mutexName': snapshot.get('mutexName'),
                'since': snapshot.get('since'), 'reason': snapshot.get('reason')}

    # Chỉ dẫn của chủ máy: một tài liệu + `revision` (bảng riêng, xem owner_settings.py).
    # Cùng khuôn với skill-settings: GET đọc, PUT ghi kèm `revision` và trả bản mới.
    owner_directives = OwnerSettings(runtime.store)

    # --------------------------------------------------- bề mặt bền: history / longtask
    #
    # Đây là đường DUY NHẤT để UI chạm vào history, ngân sách tác vụ dài và xoá có mang theo.
    # Không route nào nhận `projectId`, đường dẫn riêng hay id phiên khác từ client: phạm vi lấy
    # từ chính phiên gọi (`callerSessionId`), còn thiếu nguồn canonical thì từ chối thay vì đoán.

    # Mã lỗi hợp lệ của bề mặt này là CHỮ HOA có gạch dưới (`HISTORY_...`, `CAPSULE_...`,
    # `DELETE_...`, `LONGTASK_...`). Chuỗi khác (thông báo của sqlite, `Expecting value`,
    # tên khoá của `KeyError`) KHÔNG phải mã hợp đồng: trả 500 kèm `DURABLE_ERROR` thay vì
    # gán nhãn 4xx cho một lỗi nội bộ.
    _CODE = re.compile(r'[A-Z][A-Z0-9_]{2,}(?::|$)')

    def surface_error(exc):
        if isinstance(exc, json.JSONDecodeError):
            return web.json_response({'error': 'REQUEST_INVALID: body must be valid JSON',
                                      'code': 'REQUEST_INVALID'}, status=400)
        raw = str(exc)
        code = getattr(exc, 'code', None)
        if not code and _CODE.match(raw):
            code = raw.split(':', 1)[0].strip()
        code = code or 'DURABLE_ERROR'
        status = getattr(exc, 'status', None)
        if status is None:
            if code in ('HISTORY_SCOPE_DENIED', 'CAPSULE_EVIDENCE_SCOPE_DENIED'):
                status = 403
            elif code.endswith('_NOT_FOUND'):
                status = 404
            elif code.endswith(('_INVALID', '_REQUIRED', '_UNSUPPORTED', '_UNKNOWN')):
                status = 400
            elif code == 'DURABLE_ERROR':
                status = 500
            else:
                status = 409
        message = raw if raw.startswith(code) else f'{code}: {raw}'
        return web.json_response({'error': message, 'code': code}, status=status)

    def surface():
        from ..agent_core import history_surface
        return history_surface

    def query_int(request, name, default, maximum=None, minimum=1):
        raw = request.query.get(name)
        if raw in (None, ''):
            return default
        try:
            value = int(raw)
        except (TypeError, ValueError):
            raise ValueError('HISTORY_QUERY_INVALID')
        if value < minimum:
            raise ValueError('HISTORY_QUERY_INVALID')
        return min(value, maximum) if maximum else value

    def caller_session(request):
        sid = request.query.get('callerSessionId') or request.query.get('sessionId')
        if not sid:
            raise ValueError('HISTORY_CALLER_REQUIRED')
        known_session(sid)
        return sid

    def durable_session_view(sid):
        """Ba khoá cho UI: `longtask` (null = có tính năng, chưa bật), `goalRevision`, `contractRef`.

        Không có nguồn canonical thì trả `None` — UI sẽ giữ nút xác nhận ở trạng thái tắt thay vì
        bật một tác vụ dài với số hiệu phiên bản bịa.
        """
        try:
            from ..agent_core import history_surface
            contract = history_surface.service(runtime).contract(sid)
            return {'longtask': runtime.longtask_state(sid), 'goalRevision': contract['currentRevision'],
                    'contractRef': history_surface.contract_hash(contract)}
        except Exception as exc:
            # Suy giảm thì phải NÓI RA: ba khoá `null` là hợp lệ cho phiên chat, nên nếu im lặng
            # thì một bề mặt hỏng sẽ trông y hệt một phiên chưa bật tác vụ dài.
            logger.warning('durable session view unavailable for %s: %s', sid, exc)
            return {'longtask': None, 'goalRevision': None, 'contractRef': None}

    return SimpleNamespace(
        runtime=runtime, hub=hub, known_session=known_session,
        desktop_control=desktop_control, desktop_lease_snapshot=desktop_lease_snapshot,
        owner_directives=owner_directives, surface_error=surface_error, surface=surface,
        query_int=query_int, caller_session=caller_session,
        durable_session_view=durable_session_view,
    )
