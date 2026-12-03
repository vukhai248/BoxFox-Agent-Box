"""Loopback harness API; UI uses the Vite /api/agent proxy."""
import asyncio
import json
import logging
import os
import sys
import time
from pathlib import Path
from aiohttp import web
from ..agent_core import design_runtime, research_runtime
from ..agent_core import permissions as permissions_module
from ..agent_core import plan_workflow
from ..agent_core.peer_watchdog import PeerWatchdog
from ..agent_core.runtime import HarnessRuntime
from ..memory.session_store import SessionStore
# `MAX_READ_LINES` is re-exported: tests import it from here.
from ..observability.system_log import MAX_READ_LINES, system_log  # noqa: F401
from ..sandbox.executor import SandboxExecutor
from ..agent_core.desktop_control import DesktopControl
from ..sandbox.host_executor import (HostExecutor, approval_options, approval_reason,
                                     approval_verdict)
from . import app_surface
from . import project_workspace
from . import routes_providers
from . import routes_cli_agents
from . import (route_context, routes_decisions, routes_desktop, routes_history, routes_permissions,
               routes_plans, routes_research_design, routes_sessions, routes_settings)
# `ApiError` is what the boundary middleware maps to JSON; `HARNESS_VERSION` is re-exported
# because tests and callers read it from this module.
from .route_context import HARNESS_VERSION, ApiError  # noqa: F401
from .stream import EventHub


logger = logging.getLogger('boxfox.harness.api')
RESEARCH_PUMP_KEY = web.AppKey('research_pump', asyncio.Task)
IDLE_WATCH_KEY = web.AppKey('idle_watch', asyncio.Task)

#: Nhịp lấy mẫu của bộ theo dõi "người thật chạm máy" trên nền tảng không có hook (X11).
#: Mỗi mẫu là hai tiến trình con ngắn (~20 ms), chạy trong luồng riêng nên không chặn vòng lặp.
IDLE_WATCH_INTERVAL_SEC = 1.0


def idle_watch_supported(control) -> bool:
    """Nền tảng của bộ điều khiển có TỰ theo dõi được người can thiệp mà không cần hook hệ điều hành?

    Windows không cần: hook `WH_MOUSE_LL`/`WH_KEYBOARD_LL` đã lo việc đó (và đường `poll_idle` của
    nó chưa được kiểm trên máy Windows thật). X11 thì cần — ở đó chỉ có mẫu con trỏ + tiêu điểm.
    Cờ này nằm trên chính đối tượng nền tảng để chỗ gọi không phải rẽ nhánh theo `sys.platform`.
    """
    return bool(getattr(getattr(control, 'platform', None), 'supports_idle_watch', False))


def research_job_pumpable(runtime, job, session):
    """P1 (§5.2, cửa 4): bơm chỉ chạy job thuộc MODE, và chỉ theo hai đường (M-08).

    (a) mode đang bật và `researchMode.activeRunId` = job đó;
    (b) `state.background = true` (người dùng chọn "Tiếp tục chạy nền", #6078) dù mode đã tắt.

    Job `origin='main'` (việc nhẹ main tự mở) KHÔNG bao giờ được bơm: nó xong trong lượt hoặc
    thành `partial`. Job đang `clarifying` cũng không: lượt của nó là lượt đang chờ người dùng.
    """
    from ..agent_core import runtime as runtime_module
    state = job.get('state') if isinstance(job.get('state'), dict) else {}
    origin = str(state.get('origin') or '')
    if origin not in {runtime_module.RESEARCH_JOB_ORIGIN, runtime_module.RESEARCH_JOB_ORIGIN_MAIN}:
        # Job cũ (ghi trước P1) không có `origin`: giữ nguyên đường bơm cũ.
        return True
    if origin != runtime_module.RESEARCH_JOB_ORIGIN:
        return False
    if str(state.get('phase') or '') == 'clarifying':
        return False
    if bool(state.get('background')):
        return True
    if not runtime_module.research_mode_available():
        return False
    mode = runtime_module.research_mode(session)
    return bool(mode['on']) and str(mode.get('activeRunId') or '') == str(job['research_id'])


def design_job_pumpable(runtime, job, session):
    """P1 (design-interfaces §5): bơm chỉ chạy job thuộc MODE, theo hai đường như research.

    (a) mode đang bật và `designMode.activeRunId` = job đó;
    (b) `state.background = true` (chủ nhà chọn "Tiếp tục chạy nền") dù mode đã tắt.

    Run `origin='delegate'` KHÔNG bao giờ được bơm: lượt của nó là lượt của nhánh được giao.
    Run đang `needs_user`/`paused` cũng không — nó đang chờ người dùng.
    """
    from ..agent_core import runtime as runtime_module
    state = job.get('state') if isinstance(job.get('state'), dict) else {}
    origin = str(state.get('origin') or '')
    if origin != design_runtime.DESIGN_JOB_ORIGIN:
        return False
    if job['status'] in {'needs_user', 'paused'}:
        return False
    if bool(state.get('background')):
        return True
    if not runtime_module.design_mode_available():
        return False
    mode = runtime_module.design_mode(session)
    return bool(mode['on']) and str(mode.get('activeRunId') or '') == str(job['design_id'])


async def design_continuation_step(runtime):
    """Bơm lại một lần cho mỗi run design đủ điều kiện: phải đang ở pha `scaffolding`/`reviewing`
    và qua được `design_job_pumpable` (mode đang bật với `activeRunId`, hoặc cờ chạy nền).
    """
    for job in runtime.store.design_jobs_active():
        try:
            sid = job['session_id']
            session = runtime.store.get(sid)
            if session['status'] in {'running', 'awaiting_decision'}:
                continue
            state = job.get('state') if isinstance(job.get('state'), dict) else {}
            if str(state.get('phase') or '') not in {'scaffolding', 'reviewing'}:
                continue
            if not design_job_pumpable(runtime, job, session):
                continue
            attempt = int(state.get('continuationAttempt') or 0) + 1
            state['continuationAttempt'] = attempt
            runtime.store.design_job_save(job['design_id'], sid, state, revision=job['revision'])
            await runtime.submit(
                sid,
                f'Continue design job {job["design_id"]} from design_status. Keep the touch list '
                'authoritative, write only approved paths, and stop with a qualified partial result '
                'if a path is blocked.',
                invocation_id=f'design-resume-{job["design_id"]}-{attempt}')
        except Exception:
            logger.exception('design continuation could not start for %s', job['design_id'])


async def research_continuation_step(runtime):
    """Resume eligible research jobs once; persisted turns keep retries idempotent."""
    for job in runtime.store.research_jobs_active():
        sid = job['session_id']
        try:
            session = runtime.store.get(sid)
            if session['status'] in {'running', 'awaiting_decision'}:
                continue
            if not research_job_pumpable(runtime, job, session):
                continue
            state = dict(job['state'])
            used = runtime.store.research_job_used_seconds(sid, job['research_id'])
            remaining = int(state.get('budgetSeconds') or 0) - used
            if remaining < 60:
                # F6 (§5.3/§5.10): bơm cạn ngân sách cũng là một đường KẾT THÚC, và đi qua CÙNG cửa
                # với `research_update` (`close_run`): run TIỀN CẢNH cũng nhận pha `done` + thẻ báo
                # cáo, không chỉ run nền — `finish_background_run` tự bỏ qua khi cờ nền tắt, nên
                # trước đây một run tiền cảnh biến mất im lặng (đợt soát `3dc745f`, finding 2).
                research_runtime.close_run(runtime, session, job, state, 'partial',
                                           f'hết ngân sách: còn {remaining} s trên '
                                           f'{int(state.get("budgetSeconds") or 0)} s')
                continue
            turn = int(session.get('turn_count') or 0)
            if turn <= int(state.get('lastContinuationTurn') or 0) and \
                    time.time() - float(state.get('lastContinuationAt') or 0) < 90:
                continue
            progress = (sum(q.get('status') in ('answered', 'evidenced')
                            for q in state.get('questions', [])),
                        len(state.get('findings', [])), runtime.store.source_count(sid),
                        len(runtime.store.dossier_versions(job['research_id'])))
            old = tuple(state.get('lastProgress') or ())
            stalled = (int(state.get('stalledTurns') or 0) + 1 if old == progress else 0)
            state.update(lastProgress=list(progress), stalledTurns=stalled,
                         lastContinuationTurn=turn, lastContinuationAt=time.time(),
                         continuationAttempt=int(state.get('continuationAttempt') or 0) + 1)
            if stalled >= 2:
                # F6: hai lượt bơm không tiến được ⇒ kết thúc y như cạn ngân sách, qua cùng cửa
                # (`close_run`), nên run tiền cảnh cũng có pha `done`, lý do, và thẻ báo cáo.
                research_runtime.close_run(runtime, session, job, state, 'partial',
                                           'bơm hai lượt liền không tiến được: câu trả lời, hàng '
                                           'nguồn và bản hồ sơ đều đứng yên')
                continue
            runtime.store.research_job_save(job['research_id'], sid, state,
                                            revision=job['revision'])
            # Clamp the next autonomous turn to the remaining aggregate budget.
            session['config']['deadlineSeconds'] = max(
                60, min(int(session['config'].get('deadlineSeconds') or 600), int(remaining)))
            runtime.store.update_config(sid, session['config'])
            await runtime.submit(sid,
                f'Continue research job {job["research_id"]} from research_status. '
                'Prioritize unanswered decision-critical questions, verify important claims, '
                'record findings with research_update, and stop with a qualified partial '
                'result if evidence is blocked. Do not exceed the remaining job budget.',
                invocation_id=f'research-resume-{job["research_id"]}-{state["continuationAttempt"]}')
        except Exception:
            # One malformed or temporarily unavailable job must not kill the pump.
            logger.exception('research continuation could not start for %s', job['research_id'])

DEFAULT_HARNESS_PORT = 3102


def repo_commit() -> str | None:
    """Commit of this checkout, read from `.git` directly (no subprocess), or None.

    The diagnostics line a dev copies out of the system-log panel has to name the build
    it came from; when there is no `.git` (a packaged run) the answer is honestly `None`
    and the panel prints `unknown` instead of inventing a hash.
    """
    git = Path(__file__).resolve().parents[4] / '.git'
    try:
        head = git / 'HEAD'
        text = head.read_text(encoding='utf-8').strip()
        if text.startswith('ref:'):
            ref = text[4:].strip()
            return (git / ref).read_text(encoding='utf-8').strip()[:40] or None
        return text[:40] or None
    except OSError:
        return None


def harness_port() -> int:
    """Port the harness binds. Read per call, not at import: a wrapper or a test that sets
    `BOXFOX_HARNESS_PORT` after this module is imported must still get a matching allow-list,
    and a non-numeric value must not kill the process with a bare `ValueError`."""
    raw = (os.environ.get('BOXFOX_HARNESS_PORT') or '').strip()
    if not raw:
        return DEFAULT_HARNESS_PORT
    try:
        port = int(raw)
    except ValueError:
        raise ValueError(f'BOXFOX_HARNESS_PORT must be a number, got {raw!r}') from None
    if not 1 <= port <= 65535:
        raise ValueError(f'BOXFOX_HARNESS_PORT must be 1-65535, got {port}')
    return port


def allowed_hosts() -> set[str]:
    """The UI and the Vite proxy use 3100/3102; the override adds an isolated instance's
    own port without dropping the defaults."""
    port = harness_port()
    return {
        '127.0.0.1:3102', 'localhost:3102', '127.0.0.1:3100', 'localhost:3100',
        f'127.0.0.1:{port}', f'localhost:{port}',
    }


def allowed_origins() -> set[str]:
    """Origin của UI. Mặc định chỉ hai origin loopback của bản chạy chuẩn;

    `BOXFOX_UI_ORIGINS` (phân tách bằng dấu phẩy) thêm origin của MỘT bản chạy
    tách riêng — cùng tinh thần với `BOXFOX_HARNESS_PORT`: bản tách riêng khai cổng của nó,
    mặc định không bị nới.
    """
    origins = {'http://localhost:3100', 'http://127.0.0.1:3100'}
    for item in (os.environ.get('BOXFOX_UI_ORIGINS') or '').split(','):
        item = item.strip().rstrip('/')
        if item:
            origins.add(item)
    return origins


# --- Chọn chế độ thi hành (H4) ---------------------------------------------------------------
# `BOXFOX_EXECUTION_MODE=host|docker` — mặc định `docker` để hành vi cũ không đổi một byte khi
# người dùng chỉ cài bản cập nhật. `cloud` được chừa chỗ nhưng CHƯA cài: báo lỗi rõ thay vì im
# lặng rơi về docker (im lặng thì người dùng tưởng đã bật cloud).
EXECUTION_MODE_ENV = 'BOXFOX_EXECUTION_MODE'
EXECUTION_MODES = ('docker', 'host')
# Chỗ chừa cho chế độ cloud. Giá trị này KHÔNG im lặng rơi về docker: người dùng gõ nó ra nghĩa là
# họ muốn cloud, và im lặng chạy docker sẽ khiến họ tin nhầm là đã bật.
EXECUTION_MODES_RESERVED = ('cloud',)
EXECUTION_MODE_DEFAULT = 'docker'


def execution_mode(env=None):
    """`'docker'` | `'host'` (hoặc `'cloud'` chưa cài). Giá trị lạ ⇒ mặc định, không bao giờ ném."""
    source = os.environ if env is None else env
    raw = str(source.get(EXECUTION_MODE_ENV) or '').strip().lower()
    if raw in EXECUTION_MODES or raw in EXECUTION_MODES_RESERVED:
        return raw
    return EXECUTION_MODE_DEFAULT


def host_workspace(env=None):
    """Thư mục làm việc của host mode — nơi mọi đường dẫn tương đối neo vào."""
    source = os.environ if env is None else env
    explicit = str(source.get('BOXFOX_HOST_WORKSPACE') or '').strip()
    if explicit:
        return Path(explicit).expanduser()
    return Path.home() / 'BoxFox' / 'workspace'


def attach_host_approver(runtime):
    """Nối thẻ duyệt vào executor host MỨC TIẾN TRÌNH (DA2 của bản bàn giao).

    Phiên IDE đi qua `SessionMachineExecutor.host()` — đường đó đã có thẻ duyệt riêng. Nhưng khi
    tiến trình chạy host mode mà phiên lại do executor mức tiến trình phục vụ (`build_executor`),
    trước đây không có `approver` nên MỌI lời gọi cần hỏi bị từ chối im lặng. Không có `approver`
    vẫn phải là fail-closed, nên chỉ nối khi executor thật sự là host và chưa có thẻ duyệt.
    """
    executor = getattr(runtime, 'executor', None)
    if not isinstance(executor, HostExecutor) or executor.approver is not None:
        return False

    async def approve(name, args, decision, session_id=None):
        # `SessionStore.get` ném `KeyError` khi thiếu phiên: thiếu phiên là TỪ CHỐI, không phải lỗi 500.
        try:
            session = runtime.store.get(session_id) if session_id else None
        except KeyError:
            session = None
        # Phiên con chạy trong lượt của cha và không có chat riêng: `runtime.decision` sẽ ném.
        if not session or session.get('parent_id'):
            return 'deny'
        outcome = await runtime.decision(session, 'request_approval', {
            'action': f'{name} {json.dumps(args, ensure_ascii=False)[:1500]}',
            'reason': approval_reason(decision, name, args),
            'options': approval_options(decision, name, args)})
        return approval_verdict(outcome, decision, name)

    executor.approver = approve
    return True


def build_executor(data, env=None):
    """Executor theo chế độ đang chọn. `data` là thư mục hồ sơ (audit, luật, DB)."""
    source = os.environ if env is None else env
    mode = execution_mode(source)
    if mode == 'cloud':
        raise RuntimeError('EXECUTION_MODE_UNIMPLEMENTED: `%s=cloud` chưa được cài đặt trong bản '
                           'alpha này — chọn `docker` (mặc định) hoặc `host`.' % EXECUTION_MODE_ENV)
    if mode == 'host':
        workspace = host_workspace(source)
        profile_dir = Path(data)
        policy = permissions_module.PermissionPolicy(str(workspace), profile_dir=profile_dir, env=source)
        desktop = build_desktop_control(profile_dir, source)
        executor = HostExecutor(str(workspace), policy=policy, env=source, desktop=desktop,
                                overlay=build_cua_overlay(source, desktop))
        return executor
    return SandboxExecutor(api_key=source.get('BOXFOX_API_KEY', 'boxfox-local-dev-token'))


def build_cua_overlay(env=None, desktop=None):
    """Viền báo vùng đang bị điều khiển trên màn hình thật, hoặc `None`.

    Chỉ có nghĩa khi có `DesktopControl` (Windows hoặc X11 thật). Biến `BOXFOX_CUA_OVERLAY=0` tắt hẳn
    viền — một số môi trường (chụp màn hình tự động, VM không compositor) không muốn thêm cửa sổ
    luôn-trên-cùng.

    Trên Linux, máy **thiếu `python-xlib`** vẫn trả về một `CuaOverlay` **đang tắt** kèm câu nói rõ
    thiếu gói gì (`snapshot()['reason']`) — CUA chạy bình thường, chỉ mất tín hiệu thị giác, nhưng
    người dùng đọc được vì sao (quyết định J0.8).
    """
    source = os.environ if env is None else env
    if str(source.get('BOXFOX_CUA_OVERLAY') or '').strip().lower() in ('0', 'off', 'false'):
        return None
    if desktop is None:
        return None
    try:
        from ..agent_core.cua_overlay import CuaOverlay
    except Exception:
        return None
    if sys.platform == 'win32':
        try:
            from ..sandbox.win.windows_platform import CuaOverlayWindow
        except Exception:
            return None
        try:
            return CuaOverlay(CuaOverlayWindow(getattr(desktop, 'platform', None)))
        except Exception:
            return None
    if sys.platform.startswith('linux'):
        try:
            from ..sandbox.x11 import overlay as x11_overlay
        except Exception:
            return None
        reason = x11_overlay.unavailable_reason()
        if reason:
            return CuaOverlay(None, reason=reason)
        try:
            return CuaOverlay(x11_overlay.X11OverlayWindow(getattr(desktop, 'platform', None)))
        except Exception:
            return None
    return None


def build_desktop_control(profile_dir, env=None):
    """`DesktopControl` cho host mode, hoặc `None` khi máy này không điều khiển desktop được.

    Không ném: máy không có nền tảng desktop (không phải Windows, không có X11, thiếu công cụ) vẫn
    phải khởi động harness — các công cụ tệp/lệnh chạy bình thường, còn công cụ CUA trả
    `CUA_UNAVAILABLE`.
    """
    source = os.environ if env is None else env
    if str(source.get('BOXFOX_DESKTOP_CONTROL') or '').strip().lower() in ('0', 'off', 'false'):
        return None
    try:
        if sys.platform == 'win32':
            from ..sandbox.win import windows_platform

            platform = windows_platform.get_platform()
        elif sys.platform.startswith('linux'):
            from ..sandbox.x11 import platform as x11_platform

            platform = x11_platform.get_platform()
        else:
            return None
    except Exception:
        return None
    if platform is None or getattr(platform, 'name', '') in ('', 'unavailable'):
        return None
    try:
        return DesktopControl(profile_dir=Path(profile_dir), platform=platform)
    except Exception:
        return None


def create_app(runtime):
    hub = EventHub(runtime.store)
    # Plug points for the new flows (host_ports): today adapters over the old runtime; a new agent
    # runtime replaces this one call (BoxFox-App docs/PLUG-A-NEW-AGENT.md).
    from .. import host_ports, legacy_ports
    legacy_ports.install_legacy(runtime)
    if os.name == 'nt' and os.environ.get('BOXFOX_HUMAN_INPUT_HOOKS', '1') != '0':
        from ..desktop.human_input import start_watcher
        watcher = start_watcher()
        if watcher is not None:
            host_ports.install(human_input=watcher.mark)
    # Desktop tools tell BoxFox-App when the agent drives the real mouse/keyboard (screen border).
    from ..desktop import bridge as desktop_bridge
    desktop_bridge.set_notifier(hub.broadcast)

    @web.middleware
    async def boundary(request, handler):
        if request.host not in allowed_hosts():
            return web.json_response({'error': 'Host not allowed'}, status=403)
        # Opt-in token auth for the new app (`BOXFOX_HARNESS_TOKEN`). Unset ⇒ the branch below is
        # skipped entirely and the Origin/X-BoxFox-Admin check runs exactly as before.
        token = app_surface.harness_token()
        token_ok = False
        if token:
            origin = request.headers.get('Origin')
            if origin and origin.rstrip('/') in app_surface.cors_origins():
                request['boxfox_cors'] = app_surface.cors_headers(origin)
                if request.method == 'OPTIONS' and request.headers.get('Access-Control-Request-Method'):
                    return web.Response(status=204)
            presented = app_surface.presented_token(request)
            if presented is not None:
                if not app_surface.token_matches(presented, token):
                    return web.json_response({'error': 'TOKEN_INVALID: harness token rejected',
                                              'code': 'TOKEN_INVALID'}, status=401)
                token_ok = True
                request['boxfox_auth'] = 'token'
            elif request.path != '/api/agent/health' and app_surface.token_only_origin(origin):
                # A page served from the new app's origin must authenticate with the token; the
                # local-admin header below would otherwise admit it (that origin is also allowed).
                return web.json_response({'error': 'TOKEN_REQUIRED: this origin must present the harness token',
                                          'code': 'TOKEN_REQUIRED'}, status=401)
        if request.path != '/api/agent/health' and not token_ok:
            if request.headers.get('X-BoxFox-Admin') != '1' or request.headers.get('Origin', 'http://localhost:3100') not in allowed_origins():
                return web.json_response({'error': 'Local administration required'}, status=403)
        try:
            return await handler(request)
        except ApiError as exc:
            # Thân lỗi RỖNG (mã trần, không kèm chi tiết) thì đừng ghép thêm ': ' — `error` phải
            # đọc ra đúng bằng `code`, không lặp mã hai lần.
            error = f'{exc.code}: {exc.message}' if exc.message else exc.code
            return web.json_response({'error': error, 'code': exc.code,
                                      **exc.extra}, status=exc.status)
        except KeyError as exc:
            # A KeyError inside a handler is an internal defect (a missing key in a payload or a
            # record) — never "the route does not exist". Reporting it as a bare `Not found` cost
            # a whole support round: the user sees one opaque word and nothing gets logged.
            logger.exception('internal error: missing key %r while handling %s %s',
                             exc.args[0] if exc.args else exc, request.method, request.path)
            return web.json_response({
                'error': f'INTERNAL_ERROR: the harness hit a missing key {exc} while handling '
                         f'{request.method} {request.path}', 'code': 'INTERNAL_ERROR'}, status=500)
        except PermissionError as exc:
            return web.json_response({'error': str(exc)}, status=403)
        except (ValueError, TypeError) as exc:
            # `LongtaskError`/`HistoryError` là `ValueError` mang mã hợp đồng. Bỏ mã ở đây thì
            # `LONGTASK_BLOCKED`/`LONGTASK_PENDING_DECISION` của route lượt về UI chỉ còn một câu
            # văn xuôi — không đọc được bằng máy.
            body = {'error': str(exc)}
            code = getattr(exc, 'code', None)
            if not code and isinstance(exc, json.JSONDecodeError):
                # Thân JSON hỏng là lỗi của YÊU CẦU, không phải lỗi nội bộ: phải đọc được bằng máy.
                # Trước đây nhánh này trả 400 với `code` rỗng, nên client chỉ thấy câu văn xuôi.
                body['error'] = 'REQUEST_INVALID: body must be valid JSON'
                code = 'REQUEST_INVALID'
            if code:
                body['code'] = code
            status = getattr(exc, 'status', None)
            if status is None:
                status = 409 if any(c in str(exc) for c in ('SESSION_BUSY', 'REVISION_CONFLICT', 'INVOCATION_CONFLICT')) else 400
            return web.json_response(body, status=status)

    app = web.Application(middlewares=[boundary], client_max_size=1048576)

    # Bề mặt bền (history/longtask) phải có hook TRƯỚC khi có phiên nào: binding thô được ghim
    # ngay lúc tạo phiên, còn hook completion/acceptance phải sẵn sàng khi lượt đầu kết thúc.
    try:
        from ..agent_core import history_surface
        history_surface.configure_runtime(runtime)
    except Exception:
        logger.exception('history surface unavailable; history/longtask routes stay closed')

    async def heal_stored_context_windows(_app):
        """Lượt sửa một lần lúc khởi động: phiên cũ còn giữ cửa sổ ngữ cảnh đoán theo tên.

        Không được phép làm sập khởi động: router chưa lên cũng chỉ là 0 phiên được
        sửa (`heal_context_windows` trả 0 và không ghi gì).
        """
        try:
            healed = await runtime.heal_context_windows()
        except Exception:
            logger.exception('context-window heal skipped')
            return
        if healed:
            logger.info('context window healed for %s stored sessions', healed)

    app.on_startup.append(heal_stored_context_windows)

    async def start_peer_watchdog(_app):
        """T10 — sổ con phải được quét kể cả khi mọi đường dọn con khác chết theo tiến trình.

        Nhịp quét đầu tiên đóng mọi hàng `started` còn sót từ lần chạy trước bằng lý do `RESTART`:
        thao tác tool không được chạy lại, nên một con của lần chạy trước không bao giờ có kết quả —
        để nó `started` thì giao diện hiển thị "đang chạy" cho một phiên đã chết.
        """
        watchdog = PeerWatchdog(runtime.store, runtime)
        runtime.watchdog = watchdog
        watchdog.start()
        # Không ghi gì lúc khởi động: file nhật ký phải rỗng cho tới khi có VIỆC xảy ra, và việc
        # watchdog làm thì chính nó ghi (`watchdog.child_closed` / `watchdog.wait_forced`).

    app.on_startup.append(start_peer_watchdog)

    async def research_continuations(_app):
        """Resume only new durable jobs, using stored progress and the original budget."""
        plan_workflow.service(runtime).recover()
        async def pump():
            while True:
                await asyncio.sleep(15)
                await research_continuation_step(runtime)
                await design_continuation_step(runtime)
                try:
                    await plan_workflow.pump(runtime)
                    from ..agent_core import work_feedback
                    await work_feedback.pump(runtime)
                except Exception:
                    logger.exception('plan continuation deferred; durable admission will retry')
                # Tác vụ dài dùng chung một nhịp với các controller khác: hàng chờ đã ghi bền,
                # nên một nhịp lỗi không mất việc, chỉ hoãn.
                try:
                    await runtime.pump_longtasks()
                except Exception:
                    logger.exception('long task continuation deferred; durable admission will retry')
        _app[RESEARCH_PUMP_KEY] = asyncio.create_task(pump())

    async def stop_research_continuations(_app):
        task = _app.get(RESEARCH_PUMP_KEY)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    app.on_startup.append(research_continuations)
    app.on_cleanup.append(stop_research_continuations)

    async def recover_longtasks(_app):
        """Khôi phục tác vụ dài SAU khi graph/plan/watchdog đã dọn hàng cũ.

        `recover()` chỉ mở lại việc đã ghi bền; nó không tự chạy nếu `BOXFOX_LONGTASK_CONTINUITY`
        chưa bật, và không có hàng nào thì trả `{'spawned': 0}`. Lỗi ở đây không được làm sập
        khởi động — nhịp `pump` phía trên sẽ không nhận việc cho tới khi lần khôi phục sau chạy xong.
        """
        try:
            await runtime.recover_longtasks()
        except Exception:
            logger.exception('long task recovery deferred')

    app.on_startup.append(recover_longtasks)

    async def idle_watch(_app):
        """Nhả quyền điều khiển về tay người khi họ chạm máy, trên nền tảng không có hook.

        Windows phát hiện người thật bằng hook ``WH_MOUSE_LL``/``WH_KEYBOARD_LL``; X11 không có
        tương đương, nên ở đó ``poll_idle()`` lấy mẫu con trỏ + cửa sổ đang có tiêu điểm
        (:meth:`X11Platform.last_input_tick`) và tự nhả quyền khi thấy thay đổi mà chính agent
        không gây ra. Chỉ chạy khi nền tảng khai báo ``supports_idle_watch`` — nhờ vậy hành vi
        Windows đang chạy thật không đổi cho tới khi đường hook của nó được kiểm trên máy Windows.
        """
        # `runtime` có thể là bản giả không có `executor` (bài kiểm dựng app với runtime tối thiểu),
        # nên hỏi hai lớp bằng `getattr` — thiếu executor nghĩa là chưa có gì để theo dõi.
        control = getattr(getattr(runtime, 'executor', None), 'desktop', None)
        if not idle_watch_supported(control) and not getattr(control, 'hooks_installed', False):
            return

        async def pump():
            while True:
                await asyncio.sleep(IDLE_WATCH_INTERVAL_SEC if idle_watch_supported(control) else 0.25)
                try:
                    if idle_watch_supported(control):
                        await asyncio.to_thread(control.poll_idle)
                    else:
                        await asyncio.to_thread(control.flush_hook_events)
                except Exception:
                    logger.exception('idle watch deferred')

        _app[IDLE_WATCH_KEY] = asyncio.create_task(pump())

    async def stop_idle_watch(_app):
        task = _app.get(IDLE_WATCH_KEY)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    app.on_startup.append(idle_watch)
    app.on_cleanup.append(stop_idle_watch)

    # Route handlers live in `routes_*.py`; this function only composes them. `ctx` carries the
    # per-app helpers more than one group needs, so every handler sees the same closures it did
    # when it was defined inline here.
    ctx = route_context.build(runtime, hub)
    desktop_lease_snapshot = ctx.desktop_lease_snapshot

    def machine_policy():
        """Policy của MÁY khi tiến trình chạy docker nhưng máy được cấu hình host, hoặc `None`.

        Bản desktop có thể chạy tiến trình ở chế độ docker (máy có Docker Desktop) trong khi người
        dùng chọn máy ở chế độ host: `runtime.executor.policy` khi đó là `None` nên health nói
        `policy:false`, và tab Settings → Machine & Permissions hiện "Máy này không có động cơ
        quyền" dù bốn route quyền trả 200 và phiên host vẫn chạy được (`permissions_policy()` đã
        có sẵn đúng đường đọc ấy cho các route).

        Trả `None` khi máy KHÔNG ở chế độ host hoặc chưa chọn folder: bản chỉ có Docker giữ nguyên
        trạng thái trống, không mời người dùng vào một bảng quyền không gác gì.
        """
        engine = getattr(runtime, 'machine_registry', None)
        # Đúng đối tượng mà các route quyền dùng: `SessionMachineExecutor.permissions_policy`.
        reader = getattr(getattr(runtime, 'executor', None), 'permissions_policy', None)
        if engine is None or reader is None:
            return None
        try:
            state = engine.state()
            if state.get('mode') != 'host' or not state.get('projectId'):
                return None
            if engine.active_project() is None:
                return None
            return reader()
        except Exception:                # health không bao giờ được vỡ vì một tầng phụ
            return None

    def execution_status():
        """Khối `execution` của health: đang chạy chế độ nào, quyền nào, sàn cứng chạm mấy lần.

        Đường thường rẻ như phần còn lại của health: chỉ đọc biến và bộ đếm trong bộ nhớ, KHÔNG
        chạm đĩa/mạng. Chỉ khi executor KHÔNG có policy (tiến trình docker) mới hỏi thêm sổ máy —
        một lần đọc SQLite, chỉ để nói thật trạng thái của `permissions_policy()`.
        """
        policy = getattr(runtime.executor, 'policy', None)
        if policy is None:
            policy = machine_policy()
        # `mode` là thứ ĐANG chạy (suy từ chính executor), không phải thứ được cấu hình: health phải
        # nói được sự thật kể cả khi executor được dựng tay trong test hay bởi một bản cài khác.
        # Tiến trình docker + máy cấu hình host ⇒ `policy` ở trên đến từ sổ máy, nên `mode` nói
        # `host` (máy đang phục vụ phiên host) còn `configured` vẫn nói chế độ của tiến trình.
        mode = 'host' if policy is not None else execution_mode()
        payload = {'mode': mode, 'modeDefault': EXECUTION_MODE_DEFAULT,
                   'modes': list(EXECUTION_MODES), 'configured': execution_mode()}
        if policy is None:
            payload.update({'scope': None, 'permissionMode': None, 'policy': False, 'network': None,
                            'cuaEnabled': None, 'lease': None, 'hardlineHits': 0, 'workspace': None})
            return payload
        permission_mode = policy.mode_value()
        payload.update({
            'scope': policy.scope_value(),
            'permissionMode': permission_mode,
            'network': policy.network_value(),
            'policy': True,
            'cuaEnabled': bool(permissions_module.MODE_CAPABILITIES[permission_mode]['cua']),
            # `lease` là hàng rào đồng thời thật (H7): `None` nghĩa là "máy này không có hàng rào",
            # khác hẳn `holder: human` nghĩa là "có hàng rào và người đang giữ".
            'lease': desktop_lease_snapshot(),
            'hardlineHits': policy.hardline_hits,
            'workspace': policy.workspace,
        })
        return payload

    ctx.machine_policy = machine_policy
    ctx.execution_status = execution_status
    ctx.repo_commit = repo_commit
    ctx.research_job_pumpable = research_job_pumpable
    ctx.design_job_pumpable = design_job_pumpable

    settings_routes = routes_settings.build(ctx)
    permission_routes = routes_permissions.build(ctx)
    desktop_routes = routes_desktop.build(ctx)
    session_routes = routes_sessions.build(ctx)
    decision_routes = routes_decisions.build(ctx)
    research_design_routes = routes_research_design.build(ctx)
    history_routes = routes_history.build(ctx)
    plan_routes = routes_plans.build(ctx)

    async def close(app):
        delegation = getattr(runtime, 'delegation_service', None)
        if delegation is not None:
            await delegation.close()
        await routes_cli_agents.runner_for(runtime).close()
        watchdog = getattr(runtime, 'watchdog', None)
        if watchdog is not None:
            await watchdog.stop()
        for sid in list(runtime.tasks):
            # Tắt máy là việc của NGƯỜI VẬN HÀNH, không phải lệnh dừng của chủ: hàng `longtask`
            # phải đi qua đúng đường khởi động lại (`recover()` đọc `running` thành `interrupted`/
            # `HARNESS_RESTART`, rồi `safe_auto` tự chạy tiếp còn `manual` park bằng
            # `LONGTASK_MANUAL_RESTART`). Rào của lượt dừng ở đây biến mọi run đang sống thành
            # `paused`/`OWNER_STOP`, đẩy `stopEpoch` lên, và làm `recover()` không còn gì để đọc —
            # lượt kế tiếp của chủ bị từ chối `409 OWNER_STOP` trong khi chủ không hề dừng gì
            # (đo sống 2026-10-09, phiên `72106f67490847a9be5b179a5cc92a6c`: khởi động lại harness
            # lúc 15:27:34Z rồi lượt 27 bị `LONGTASK_BLOCKED` cho tới khi chủ `resume` tay).
            await runtime.stop(sid, longtask_barrier=False)
        runtime.store.close()
        # Graceful shutdown is the owner's "reset on shutdown": mark the end of the run
        # in the file it happened in, then reset it to `harness.previous.jsonl` so the
        # next run opens a fresh, empty active file (plan §3.3). A hard kill never gets
        # here, so an abrupt death loses nothing — the file simply stays.
        try:
            port = harness_port()
        except ValueError:
            port = None
        system_log.write('harness.stop', port=port, pid=os.getpid())
        system_log.rotate_on_shutdown()

    app.router.add_get('/api/agent/health', settings_routes.health)
    app.router.add_get('/api/agent/catalog', settings_routes.catalog)
    app.router.add_get('/api/agent/runtime-info', settings_routes.runtime_info)
    app.router.add_get('/api/agent/skill-settings', settings_routes.skill_settings)
    app.router.add_put('/api/agent/skill-settings', settings_routes.skill_settings)
    app.router.add_get('/api/agent/owner-settings', settings_routes.owner_settings)
    app.router.add_put('/api/agent/owner-settings', settings_routes.owner_settings)
    app.router.add_get('/api/agent/commands', settings_routes.commands)
    app.router.add_post('/api/agent/commands', settings_routes.commands)
    app.router.add_post('/api/agent/commands/resolve', settings_routes.resolve)
    app.router.add_put('/api/agent/commands/{slug}', settings_routes.command)
    app.router.add_delete('/api/agent/commands/{slug}', settings_routes.command)
    app.router.add_get('/api/agent/executors/claude-code', settings_routes.executor_status)
    app.router.add_get('/api/agent/desktop/lease', desktop_routes.desktop_lease)
    app.router.add_post('/api/agent/desktop/lease', desktop_routes.desktop_lease)
    app.router.add_post('/api/agent/desktop/inspect-element', desktop_routes.desktop_inspect_element)
    async def desktop_grants(request):
        """Settings → Computer: apps the owner let agents drive with the real mouse/keyboard."""
        profile = Path(runtime.store.path).parent
        if request.method == 'DELETE':
            app_name = request.query.get('app', '')
            scope = request.query.get('scope', 'all')
            if not app_name or scope not in ('always', 'session', 'all'):
                return web.json_response({'error': 'Pass app and scope (always, session or all).'}, status=400)
            return web.json_response({'grants': desktop_bridge.revoke_grant(profile, app_name, scope)})
        return web.json_response({'grants': desktop_bridge.list_grants(profile)})

    app.router.add_get('/api/agent/desktop/grants', desktop_grants)
    app.router.add_delete('/api/agent/desktop/grants', desktop_grants)
    app.router.add_get('/api/agent/permissions', permission_routes.permissions)
    app.router.add_put('/api/agent/permissions', permission_routes.permissions)
    app.router.add_post('/api/agent/permissions/decide', permission_routes.permissions_decide)
    app.router.add_get('/api/agent/permissions/pending', permission_routes.permissions_pending)
    app.router.add_get('/api/agent/permissions/rules', permission_routes.permissions_rules)
    app.router.add_delete('/api/agent/permissions/rules', permission_routes.permissions_rules)
    app.router.add_get('/api/agent/skills/{skill}', settings_routes.skill)
    app.router.add_get('/api/agent/skills/{skill}/readiness', settings_routes.readiness)
    if getattr(runtime, 'machine_registry', None) is not None:
        from ..sandbox.machine_router import register_routes
        register_routes(app, runtime)
    app.router.add_get('/api/agent/sessions', session_routes.list_sessions)
    app.router.add_get('/api/agent/research/jobs', research_design_routes.research_jobs)
    app.router.add_get('/api/agent/research/jobs/{research_id}', research_design_routes.research_job_detail)
    app.router.add_patch('/api/agent/research/jobs/{research_id}', research_design_routes.research_job_update)
    app.router.add_put('/api/agent/sessions/{sid}/research-mode', research_design_routes.research_mode_set)
    app.router.add_get('/api/agent/sessions/{sid}/execution-policy', session_routes.execution_policy)
    app.router.add_put('/api/agent/sessions/{sid}/execution-policy', session_routes.execution_policy)
    app.router.add_get('/api/agent/sessions/{sid}/usage-allocation', session_routes.usage_allocation)
    app.router.add_put('/api/agent/sessions/{sid}/usage-allocation', session_routes.usage_allocation)
    app.router.add_delete('/api/agent/sessions/{sid}/usage-allocation', session_routes.usage_allocation)
    app.router.add_post('/api/agent/research/prompts/{prompt_id}/answer', research_design_routes.research_prompt_answer)
    app.router.add_post('/api/agent/research/prompts/{prompt_id}/dismiss', research_design_routes.research_prompt_dismiss)
    # P1 (design-interfaces §5) — bảy tuyến của chế độ Design.
    app.router.add_put('/api/agent/sessions/{sid}/design-mode', research_design_routes.design_mode_set)
    app.router.add_get('/api/agent/design/runs', research_design_routes.design_runs)
    app.router.add_get('/api/agent/design/runs/{design_id}', research_design_routes.design_run_detail)
    app.router.add_patch('/api/agent/design/runs/{design_id}', research_design_routes.design_run_update)
    app.router.add_post('/api/agent/design/runs/{design_id}/touch-list/approve', research_design_routes.design_touch_list_approve)
    app.router.add_post('/api/agent/design/prompts/{prompt_id}/answer', research_design_routes.design_prompt_answer)
    app.router.add_post('/api/agent/sessions/{sid}/canvas', research_design_routes.session_canvas)
    app.router.add_post('/api/agent/sessions', session_routes.create)
    app.router.add_get('/api/agent/sessions/{sid}', session_routes.session)
    app.router.add_delete('/api/agent/sessions/{sid}', session_routes.delete_session)
    app.router.add_post('/api/agent/sessions/{sid}/turns', session_routes.turn)
    app.router.add_post('/api/agent/sessions/{sid}/stop', session_routes.stop)
    app.router.add_post('/api/agent/sessions/{sid}/cli-terminal', session_routes.cli_terminal)
    app.router.add_delete('/api/agent/sessions/{sid}/cli-terminal', session_routes.cli_terminal)
    app.router.add_post('/api/agent/sessions/{sid}/decisions', decision_routes.decision)
    app.router.add_get('/api/agent/sessions/{sid}/decisions', decision_routes.session_decisions)
    app.router.add_put('/api/agent/sessions/{sid}/longtask', session_routes.session_longtask)
    app.router.add_post('/api/agent/sessions/{sid}/longtask/actions', session_routes.session_longtask_actions)
    app.router.add_get('/api/agent/sessions/{sid}/tasks', session_routes.session_tasks)
    app.router.add_post('/api/agent/sessions/{sid}/deletion-preview', session_routes.session_deletion_preview)
    app.router.add_post('/api/agent/sessions/{sid}/deletion-confirm', session_routes.session_deletion_confirm)
    app.router.add_get('/api/agent/history/sessions', history_routes.history_sessions)
    app.router.add_get('/api/agent/history/search', history_routes.history_search)
    app.router.add_get('/api/agent/history/storage', history_routes.history_storage)
    app.router.add_get('/api/agent/history/capsules', history_routes.history_capsules)
    app.router.add_get('/api/agent/history/capsules/{capsuleId}', history_routes.history_capsule)
    app.router.add_get('/api/agent/history/records/{recordId}', history_routes.history_record)
    app.router.add_get('/api/agent/sessions/{sid}/journal', history_routes.session_journal)
    app.router.add_get('/api/agent/journal/tasks', history_routes.journal_tasks)
    app.router.add_post('/api/agent/plans/review', plan_routes.plan_review)
    app.router.add_get('/api/agent/plans/status', plan_routes.plan_status)
    app.router.add_post('/api/agent/plans/verify', plan_routes.plan_verify_route)
    app.router.add_put('/api/agent/sessions/{sid}/plan-mode', plan_routes.plan_mode_set)
    app.router.add_get('/api/agent/sessions/{sid}/work', plan_routes.work_runs)
    app.router.add_get('/api/agent/sessions/{sid}/work/runs/{runId}/artifacts/{artifactId}', plan_routes.work_artifact_get)
    app.router.add_put('/api/agent/sessions/{sid}/autopilot', plan_routes.autopilot_set)
    app.router.add_get('/api/agent/plans/runs', plan_routes.plan_runs)
    app.router.add_get('/api/agent/plans/runs/{runId}', plan_routes.plan_runs)
    app.router.add_post('/api/agent/plans/runs/{runId}/answers', plan_routes.plan_run_mutate)
    app.router.add_post('/api/agent/plans/runs/{runId}/actions', plan_routes.plan_run_mutate)
    app.router.add_post('/api/agent/plans/execute', plan_routes.plan_execute)
    # DEV-only surface: the system log is host-only and read-only. There is deliberately
    # no write route and no route of the box that reaches it (plan §3.1 + §3.2).
    app.router.add_get('/api/agent/system-log', history_routes.system_log_view)
    # Additive surface for the new app: global SSE, session metadata PATCH, Box status.
    app_surface.register(app, runtime, hub)
    # Read-only project workspace for the new app's side pane: read, search, git status/diff.
    if getattr(runtime, 'machine_registry', None) is not None:
        project_workspace.register(app, runtime)
        from .routes_git_branches import register as register_branches
        register_branches(app, runtime)
    # Model providers the harness calls directly (BACKEND-PLAN §2.4; `BOXFOX_MODEL_GATEWAY=direct`).
    routes_providers.register(app, runtime)
    routes_cli_agents.register(app, runtime)
    from .routes_pull_requests import register as register_pr; register_pr(app, runtime)
    from .routes_delegation import register as register_delegation
    register_delegation(app, runtime)
    from .routes_design_mock import register as register_design_mock
    register_design_mock(app, runtime)
    from .routes_wake import register as register_wake
    register_wake(app, runtime)
    from .routes_context import register as register_context; register_context(app, runtime)
    from .routes_visuals import register as register_visuals; register_visuals(app, runtime, hub)
    from . import routes_storage
    routes_storage.register(app, runtime)
    from .routes_mentions import register as register_mentions; register_mentions(app, runtime)

    async def start_cli_jobs(app):
        await routes_cli_agents.runner_for(runtime).start()

    app.on_startup.append(start_cli_jobs)
    app.on_cleanup.append(close)
    return app



def build_model_client(data, env=None):
    """`(ProviderStore, client)` for `main`: `client` is `None` (runtime builds its RouterClient)
    when `BOXFOX_MODEL_GATEWAY` is `router` (default), else a `ProviderClient` over the store."""
    from ..providers import model_gateway
    from ..providers.client import ProviderClient
    from ..providers.store import ProviderStore
    store = ProviderStore(Path(data))
    if model_gateway(env) == 'direct':
        return store, ProviderClient(store)
    return store, None


def main():
    startup_started = time.perf_counter()
    def startup_mark(phase):
        if os.environ.get('BOXFOX_DESKTOP_PROFILE'):
            print('[harness] startup %s: %dms at %.3f' % (phase, (time.perf_counter() - startup_started) * 1000, time.time()), flush=True)
    data = Path(os.environ.get('BOXFOX_AGENT_DATA_DIR', str(Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'BoxFox/harness')))
    port = harness_port()
    executor = build_executor(data)
    startup_mark('executor')
    # Single-writer: chỉ có nghĩa khi tác vụ dài được mở — đó là chế độ mà hai tiến trình trên
    # cùng một profile vừa cùng quét `interrupted` vừa cùng nhận continuation. Chế độ mặc định giữ
    # nguyên hành vi cũ (không khoá) nên không có hồi quy cho người dùng hiện tại; bật cờ thì
    # tiến trình thứ hai TỪ CHỐI chạy trước cả bước quét, thay vì ghi đè lên tiến trình đang chạy.
    from ..agent_core.longtask_runtime import ProfileWriterGuard, enabled as longtask_enabled
    writer_guard = None
    if longtask_enabled():
        try:
            writer_guard = ProfileWriterGuard(data / 'sessions.sqlite').acquire()
        except Exception as exc:
            system_log.write('harness.start.refused', level='error', dataDir=str(data),
                             code=getattr(exc, 'code', 'PROFILE_WRITER_BUSY'), message=str(exc)[:300])
            raise
    provider_store, model_client = build_model_client(data)
    runtime = HarnessRuntime(SessionStore(data / 'sessions.sqlite'), executor, model_client)
    runtime.provider_store = provider_store
    startup_mark('runtime')
    attach_host_approver(runtime)
    # Gắn ở CẢ HAI chế độ: host mode cũng cần `/api/agent/machines/*` (cấu hình folder, cây tệp,
    # `.plans`) — trước đây thiếu ở host nên giao diện rơi về Docker binding và tab Plan trắng số.
    # `default_mode`/`default_workspace` chỉ tạo cấu hình cho CSDL mới (bản desktop mở ra là host).
    from ..sandbox.machine_router import attach
    mode = execution_mode()
    # Bộ điều khiển desktop dùng CHUNG cho mọi phiên host: ở chế độ host nó đã có sẵn trên executor,
    # còn ở chế độ docker (mặc định của bản desktop, máy vẫn cấu hình host) phải dựng riêng — thiếu
    # nó thì mọi phiên host trả `CUA_UNAVAILABLE` và route lease trả 409.
    shared_desktop = getattr(executor, 'desktop', None) or build_desktop_control(data)
    shared_overlay = getattr(executor, 'overlay', None) or build_cua_overlay(None, shared_desktop)
    attach(runtime, data, default_mode=mode,
           default_workspace=host_workspace() if mode == 'host' else None,
           desktop=shared_desktop, overlay=shared_overlay)
    startup_mark('machine-binding')
    system_log.write('harness.start', dataDir=str(data), port=port, pid=os.getpid(),
                     python=sys.version.split()[0])
    # Host mode: bật DPI awareness + bảng phần tử (H5) và hook phát hiện người thật (H7) MỘT LẦN
    # cho cả tiến trình. Hook hỏng ⇒ fail-closed ở tầng lease, KHÔNG làm chết khởi động: agent vẫn
    # dùng được công cụ tệp/lệnh.
    if shared_desktop is not None:
        prepare = getattr(executor, 'prepare', None)
        prepared, prepare_code = prepare() if prepare is not None else (True, '')
        startup_mark('desktop-prepare')
        hooks_ok, hooks_code = shared_desktop.install_hooks()
        startup_mark('input-hooks')

        system_log.write('desktop.ready', level='info' if prepared else 'warn',
                         message='điều khiển desktop đã sẵn sàng' if prepared else 'chưa sẵn sàng',
                         data={'prepared': prepared, 'prepareCode': prepare_code,
                               'hooks': hooks_ok, 'hooksCode': hooks_code})
    try:
        app = create_app(runtime)
        startup_mark('api-created')
        web.run_app(app, host='127.0.0.1', port=port, print=None)
    finally:
        if shared_desktop is not None:
            shared_desktop.uninstall_hooks()
        # `close()` is the normal path (`harness.stop` + reset). This call covers a
        # startup that died before the aiohttp cleanup ran; it is a no-op when the file
        # was already reset, because then there is no active file left to rename.
        system_log.rotate_on_shutdown()
        if writer_guard is not None:
            writer_guard.close()


if __name__ == '__main__':
    main()
