"""Route group: sessions — create/list/read, turns, stop, deletion, long tasks, task list,
execution policy and usage allocation.

Moved verbatim out of `server.create_app`; `server.py` still owns the route table.
"""
import json
import uuid
from types import SimpleNamespace

from aiohttp import web

from ..agent_core import execution_kernel, usage_surface
from . import app_surface
from .route_context import ApiError, _action_error
from .routes_cli_agents import runner_for
from ..delegation.service import service_for as delegation_for
from ..cli_agents.runner import cli_route, validate_route


def build(ctx):
    """Handlers for sessions: create/list/read, turns, stop, deletion, long tasks, tasks, run policy."""
    runtime = ctx.runtime
    hub = ctx.hub
    owner_directives = ctx.owner_directives
    known_session = ctx.known_session
    surface_error = ctx.surface_error
    surface = ctx.surface
    query_int = ctx.query_int
    durable_session_view = ctx.durable_session_view

    async def create(request):
        value = await request.json()
        if not isinstance(value, dict):
            raise ValueError('JSON object required')
        agent = value.pop('agent', None)
        if agent is not None:
            if not isinstance(agent, dict) or agent.get('kind') != 'cli':
                raise ApiError('CLI_AGENT_ROUTE_INVALID', 'agent must have kind cli and a supported cli.')
            route = validate_route({k: v for k, v in agent.items() if k != 'kind'})
            agent = {'kind': 'cli', **route}
        worktree = value.pop('worktree', None)
        if worktree is not None:
            from .routes_git_branches import task_worktree_option
            worktree = task_worktree_option(worktree)
        # The router owns provider metadata (context window AND its source label). Read it once per
        # session and hand the whole record to the harness: `runtime.resolve_context_window` reads the
        # number and the label together, so nothing here may overwrite the request's own value — a copy
        # guarded by a falsy check used to drop an explicit 0 or an inherited number silently.
        if value.get('connectionId') and value.get('modelId'):
            metadata = await runtime.client.model_metadata(value.get('connectionId'), value.get('modelId'))
            if metadata:
                value['modelMetadata'] = metadata
        elif value.get('providerId') and value.get('modelId'):
            # Route provider: phiên không nói trước connection nào sẽ phục vụ lượt (router tự
            # chọn trong nhóm và failover khi hết hạn mức), nên record phải là bản GỘP của mọi
            # connection dùng được — cùng luật `aggregate_model_metadata` của harness.
            metadata = await runtime.client.provider_model_metadata(value.get('providerId'), value.get('modelId'))
            if metadata:
                value['modelMetadata'] = metadata
        # Tab Instructions nói tài liệu áp cho phiên MỚI, nhưng chỉ đường giao diện gửi
        # chỉ dẫn kèm yêu cầu; một phiên tạo không qua giao diện (script, lịch chạy) trước
        # đây không nhận được gì dù tài liệu đã lưu. Thiếu hẳn `instructions` trong yêu cầu
        # thì đọc tài liệu đang lưu, cắt bằng cùng trần với runtime. Engine không đổi luật:
        # nó vẫn chỉ đọc `values['instructions']`, và chỉ dẫn client gửi kèm luôn thắng.
        if not str(value.get('instructions') or '').strip():
            value['instructions'] = owner_directives.for_engine()
        # Local/Box per session (additive): shorthand `executionMode`/`projectId`, and `host` as the
        # default for token-authenticated (new app) clients. The old UI path is untouched.
        title = value.pop('title', None)
        title_fields = app_surface.validate_meta({'title': title}) if title is not None else None
        selected_mode = app_surface.apply_machine_selection(request, value, runtime)
        if agent and selected_mode == 'docker':
            raise ApiError('CLI_AGENT_UNSUPPORTED_IN_BOX', 'CLI agents currently require a Local (host) session.', 409)
        app_client = request.get('boxfox_auth') == 'token'
        # "Box starts when needed": a Docker session starts the Box (when Docker is there) before it
        # is created; the new app gets BOX_UNAVAILABLE when that cannot happen.
        if selected_mode == 'docker' and app_client:
            blocked = await app_surface.ensure_box(request, runtime)
            if blocked:
                raise ApiError(*blocked)
        from ..sandbox.machine_router import MachineError
        try:
            created = runtime.create(value)
        except MachineError as exc:
            raise ApiError(exc.code, str(exc), exc.status) from None
        if agent or worktree:
            config = created['config']
            if agent:
                config['agent'] = agent
                config['route'] = {k: v for k, v in agent.items() if k != 'kind'}
            if worktree:
                config['worktree'] = worktree
            runtime.store.update_config(created['id'], config)
        # The old UI (saved machine mode `docker`, or an explicit selection) still always gets its
        # session, exactly as before; the Box is started for it now, and its first turn reports
        # BOX_UNAVAILABLE if that did not work.
        if not app_client and app_surface.binding_of(runtime, created['id'], created.get('config')).get('mode') == 'docker':
            await app_surface.ensure_box(request, runtime, created['id'])
        if title_fields:
            runtime.store.set_session_meta(created['id'], title_fields)
        return web.json_response(app_surface.decorate(runtime, created), status=201)

    async def list_sessions(request):
        limit = min(100, max(1, int(request.query.get('limit', '50'))))
        return web.json_response({'sessions': [app_surface.decorate(runtime, item)
                                               for item in runtime.store.list(limit)]})

    async def session(request):
        sid = request.match_info['sid']
        value = known_session(sid)
        # Do not resend large multimodal transcripts on every polling request.
        # N10 (đợt 20): kèm `sessionMetrics` — trước đây không có cách nào biết một phiên đã dài
        # bao nhiêu, đã nén mấy lần, hay `deadlineSeconds` đã bị hạ trần lúc tạo, mà không tải cả
        # transcript. Bốn khoá này đọc từ chính hàng đã lưu nên rẻ.
        journal_tail = runtime.journal_records(sid, limit=50)
        # W7.1: a session can hold far more than one 500-event page. `hasMore`/`nextAfter` let a
        # client walk the whole log; older clients that ignore them keep today's behaviour.
        page = runtime.store.events_page(sid, int(request.query.get('after', '0')))
        return web.json_response(app_surface.decorate(runtime, {k: v for k, v in value.items() if k != 'messages'}) |
                                 {'events': page['events'], 'hasMore': page['hasMore'],
                                  'nextAfter': page['nextAfter'],
                                  'sessionMetrics': runtime.session_metrics(sid),
                                  **durable_session_view(sid),
                                  # A9 (đợt 20): khối `journal` cộng thêm — chỗ đọc cũ không phải biết
                                  # tới nó, còn UI sau này có sẵn `records`/`lastSeq`/`degraded`.
                                  'journal': {'records': journal_tail['records'],
                                              'lastSeq': journal_tail['nextSeq'],
                                              'degraded': journal_tail['degraded']}})

    async def turn(request):
        body = await request.json()
        if not isinstance(body, dict):
            raise ApiError('REQUEST_INVALID', 'JSON object required')
        sid = request.match_info['sid']
        # Check before submitting: `runtime.submit` would raise the same KeyError and the user
        # would get `INTERNAL_ERROR` for what is really a stale session id.
        current = known_session(sid)
        if current['config'].get('readOnly'):
            raise ApiError('SESSION_READ_ONLY', 'This session is read-only.', 409)
        if cli_route(body, current['config']) is not None:
            result = await runner_for(runtime).submit(sid, body)
            return web.json_response(result, status=202 if result['status'] == 'running' else 200)
        from ..cli_agents.runner import lock_error, locked_cli
        locked = locked_cli(current['config'])
        if locked:
            # The task's main agent is a CLI: the native agent cannot take over its memory.
            error = lock_error(locked)
            raise ApiError(error.code, error.message, 409)
        # A Docker session starts the Box when it is down (old UI and new app alike); when Docker is
        # missing or not running the turn is refused with a clear BOX_UNAVAILABLE.
        if app_surface.binding_of(runtime, sid, current.get('config')).get('mode') == 'docker':
            blocked = await app_surface.ensure_box(request, runtime, sid)
            if blocked:
                raise ApiError(*blocked)
        runner_for(runtime).wakes.owner_message(sid)
        result = await runtime.submit(sid, body.get('prompt'), body.get('image'), body.get('route'),
                                      body.get('invocationId'), images=body.get('images'),
                                      attachments=body.get('attachments'))
        return web.json_response(result, status=202 if result['status'] in ('running', 'steered') else 200)

    async def cli_terminal(request):
        """POST: launch details to continue the task's CLI session in the app's terminal.
        DELETE: the terminal closed (chat turns continue the same session)."""
        from .app_surface import error
        from ..cli_agents.runner import CliAgentError
        sid = request.match_info['sid']
        known_session(sid)
        runner = runner_for(runtime)
        try:
            if request.method == 'DELETE':
                await runner.close_terminal(sid)
                return web.json_response({'open': False})
            raw = await request.read() if request.can_read_body else b''
            body = json.loads(raw) if raw.strip() else {}
            route = body.get('route') if isinstance(body, dict) else None
            return web.json_response(await runner.open_terminal(sid, route))
        except CliAgentError as exc:
            return error(exc.code, exc.message, exc.status)

    async def stop(request):
        sid = request.match_info['sid']
        known_session(sid)
        await delegation_for(runtime).stop_children(sid)
        if not await runner_for(runtime).stop(sid):
            await runtime.stop(sid)
        return web.json_response({'status': known_session(sid)['status']})

    async def session_deletion_preview(request):
        sid = request.match_info['sid']
        try:
            known_session(sid)
            body = await request.json() if request.can_read_body else {}
            if not isinstance(body, dict):
                raise ValueError('DELETE_MODE_UNSUPPORTED')
            result = surface().deletion_preview(runtime, sid, body)
        except Exception as exc:
            return surface_error(exc)
        return web.json_response(result)

    async def session_deletion_confirm(request):
        sid = request.match_info['sid']
        try:
            known_session(sid)
            body = await request.json() if request.can_read_body else {}
            if not isinstance(body, dict):
                raise ValueError('DELETE_REQUIRES_CARRY_FORWARD')
            # KHÔNG dừng phiên ở đây: `runtime.stop` đẩy `revision`/`stop_epoch`/`lease_epoch` của
            # run lên và huỷ decision/work_graph, mà đó chính là những trường vào bản ghim critical —
            # nên nó làm bản ghim lệch ngay trước bước kiểm. Lượt chạy còn sống đã có cổng yên tĩnh
            # trả `DELETE_NOT_QUIESCENT` (trung thực, chủ dừng tay rồi xoá), và run chưa kết thúc thì
            # `run_closer` đóng trong chính giao dịch xoá.
            result = surface().deletion_confirm(runtime, sid, body)
            runner_for(runtime).wakes.cancel_deleted()
        except Exception as exc:
            return surface_error(exc)
        hub.session_changed(sid)
        return web.json_response(result)

    async def session_longtask(request):
        sid = request.match_info['sid']
        try:
            known_session(sid)
            body = await request.json() if request.can_read_body else {}
            if not isinstance(body, dict):
                raise ValueError('LONGTASK_INVALID')
            result = runtime.configure_longtask(sid, body)
        except Exception as exc:
            return surface_error(exc)
        return web.json_response(result)

    async def session_longtask_actions(request):
        sid = request.match_info['sid']
        try:
            known_session(sid)
            body = await request.json() if request.can_read_body else {}
            if not isinstance(body, dict):
                raise ValueError('LONGTASK_INVALID')
            result = await runtime.longtask_action(sid, body)
        except Exception as exc:
            return surface_error(exc)
        return web.json_response(result)

    async def session_tasks(request):
        """`GET /sessions/{sid}/tasks` — task của cả cây, bản tóm tắt, phân trang theo `taskKey`.

        Con trỏ khoá phải trùng cột sắp xếp (`task_key`), nếu không trang sau sẽ bỏ sót task
        vừa được cập nhật hoặc lặp lại task đã trả.
        """
        sid = request.match_info['sid']
        try:
            known_session(sid)
            limit = query_int(request, 'limit', 20, 50)
            state = request.query.get('state') or 'active'
            after = request.query.get('after') or None
            if 'harness_tasks' not in surface()._tables(runtime.store.db):
                return web.json_response({'tasks': [], 'hasMore': False, 'nextAfter': None})
            ids = surface().tree_ids(runtime, sid)
            marks = ','.join('?' for _ in ids)
            clauses, args = [f'a.session_id IN ({marks})'], list(ids)
            if state == 'active':
                clauses.append("t.state NOT IN ('completed','cancelled','failed')")
            elif state != 'all':
                clauses.append('t.state=?')
                args.append(state)
            rows = runtime.store.db.execute(
                'SELECT t.task_key,t.run_id,t.owner_id,t.task_alias,t.revision,t.state,t.acceptance_state,'
                't.control_state,t.updated_at,MAX(a.session_id) session_id,COUNT(a.attempt_id) attempts '
                'FROM harness_tasks t JOIN harness_task_attempts a ON a.task_key=t.task_key WHERE '
                + ' AND '.join(clauses) + ' AND (? IS NULL OR t.task_key>?) GROUP BY t.task_key '
                'ORDER BY t.task_key ASC LIMIT ?', (*args, after, after, limit + 1)).fetchall()
            items = [{'taskKey': r['task_key'], 'runId': r['run_id'], 'ownerId': r['owner_id'],
                      'alias': r['task_alias'], 'revision': r['revision'], 'state': r['state'],
                      'acceptanceState': r['acceptance_state'], 'controlState': r['control_state'],
                      'sessionId': r['session_id'], 'attempts': r['attempts'],
                      'updatedAt': r['updated_at']} for r in rows[:limit]]
        except Exception as exc:
            return surface_error(exc)
        return web.json_response({'tasks': items, 'hasMore': len(rows) > limit,
                                  'nextAfter': items[-1]['taskKey'] if items and len(rows) > limit else None})

    async def delete_session(request):
        """Xoá phiên: bản cũ nhận 409 kèm bản xem trước; chỉ xoá khi chủ xác nhận có capsule."""
        sid = request.match_info['sid']
        try:
            known_session(sid)
            body = await request.json() if request.can_read_body else {}
        except Exception:
            body = {}
        if isinstance(body, dict) and body.get('confirm') is True and body.get('operationId'):
            return await session_deletion_confirm(request)
        await delegation_for(runtime).stop_children(sid)
        if sid in runtime.tasks:
            try:
                if not await runner_for(runtime).stop(sid):
                    await runtime.stop(sid)
            except Exception:
                pass
        try:
            preview = surface().deletion_preview(runtime, sid, {'mode': 'history_only'})
        except Exception as exc:
            return surface_error(exc)
        return web.json_response({'error': 'DELETE_REQUIRES_CARRY_FORWARD: xoá phiên cần xác nhận '
                                          'với capsule mang theo', 'code': 'DELETE_REQUIRES_CARRY_FORWARD',
                                  'preview': preview}, status=409)

    async def execution_policy(request):
        """`GET|PUT /api/agent/sessions/{sid}/execution-policy` — mode của run (H8).

        Người vận hành là bên DUY NHẤT ghi được policy; model không có tool nào chạm tới nó.
        Mode lạ ⇒ 400 kèm mã, không đặt nửa vời.
        """
        sid = request.match_info['sid']
        known_session(sid)
        if request.method == 'GET':
            return web.json_response(execution_kernel.status(runtime, sid))
        body = await request.json()
        if not isinstance(body, dict):
            raise ApiError('EXECUTION_POLICY_BODY_INVALID', 'body needs `mode` (adaptive/legacy)')
        try:
            return web.json_response(execution_kernel.set_policy(runtime, sid, body.get('mode')))
        except ValueError as exc:
            raise _action_error(exc, {'POLICY_MODE_INVALID': 400}) from None

    async def usage_allocation(request):
        """`GET|PUT|DELETE /api/agent/sessions/{sid}/usage-allocation` — trần chi của run (H10.2).

        Người vận hành là bên DUY NHẤT mở được trần; model không có tool nào chạm tới nó.
        PUT mở một reservation trong sổ rồi ghim `harnessAllocationId` vào ĐÚNG root mà
        `usage_surface.complete()` đọc (kể cả khi gọi từ phiên con hay research-root).
        Không auto-grant: thiếu `ceiling`/`consentRef` là lỗi, không có giá trị mặc định;
        đã ghim rồi thì 409 — gỡ bằng DELETE trước, để không có đường ghi đè ngầm.
        """
        sid = request.match_info['sid']
        known_session(sid)
        ledger = usage_surface.service(runtime)
        root = usage_surface.root_session(runtime, sid)
        attached = (root['config'] or {}).get('harnessAllocationId')
        if request.method == 'GET':
            return web.json_response({'sessionId': root['id'], 'attached': bool(attached),
                                      'allocation': ledger.get_allocation(attached) if attached else None})
        if request.method == 'DELETE':
            if not attached:
                return web.json_response({'sessionId': root['id'], 'detached': False,
                                          'released': None, 'reason': 'no allocation attached'})
            view = ledger.get_allocation(attached)
            released = view['remaining']
            # `remaining == 0.0` là trạng thái HỢP LỆ (con đang giữ trọn trần), không phải
            # "không còn gì để trả": vẫn phải gọi release để luật đóng `remaining == 0` chốt
            # hàng lại, nếu không con trỏ đi rồi mà hàng `reserved` ở lại vĩnh viễn.
            if released is not None:
                ledger.release(attached, released, 'operator detached',
                               invocation_id='detach-' + attached)
            config = dict(root['config'] or {})
            config.pop('harnessAllocationId', None)
            runtime.store.update_config(root['id'], config)
            return web.json_response({'sessionId': root['id'], 'detached': True, 'released': released})
        body = await request.json()
        if not isinstance(body, dict):
            raise ApiError('USAGE_ALLOCATION_BODY_INVALID', 'body needs `ceiling` and `consentRef`')
        # `attached` ở trên đọc TRƯỚC `await request.json()`, nên hai PUT song song cùng thấy
        # `None`: cả hai reserve, cái sau ghi đè con trỏ và bỏ rơi reservation của cái trước
        # (không còn đường DELETE — hàng mồ côi vĩnh viễn). Chốt lại SAU await; từ đây tới
        # `update_config` không còn await nào nên vòng lặp sự kiện giữ lát cắt này nguyên tử.
        root = usage_surface.root_session(runtime, sid)
        attached = (root['config'] or {}).get('harnessAllocationId')
        if attached:
            raise ApiError('ALLOCATION_ALREADY_ATTACHED',
                           'detach the current allocation before attaching another', 409)
        ceiling, consent = body.get('ceiling'), body.get('consentRef')
        if consent is None or not str(consent).strip():
            raise ApiError('USAGE_NO_CONSENT', 'consentRef is required to attach a ceiling')
        if not isinstance(ceiling, (int, float)) or isinstance(ceiling, bool) or not ceiling > 0:
            raise ApiError('USAGE_FIELD_INVALID', 'ceiling must be a positive number')
        try:
            # `int` khổng lồ (10**400) qua được `isinstance` nhưng `float()` ném
            # OverflowError: đó vẫn là ceiling sai, không được rơi ra 500.
            amount = float(ceiling)
        except OverflowError:
            raise ApiError('USAGE_FIELD_INVALID', 'ceiling must be a positive number') from None
        allocation_id = 'alloc-' + uuid.uuid4().hex
        try:
            view = ledger.reserve(allocation_id, root['id'],
                                  execution_kernel.capability_epoch(runtime, root), str(consent),
                                  # `ceiling` là bắt buộc với root: `None` không phải vô hạn,
                                  # nên trần phải khai đúng bằng số tiền người vận hành chốt.
                                  {'amount': amount, 'ceiling': amount,
                                   'currency': 'USD', 'purpose': body.get('purpose') or 'session'},
                                  'attach-' + allocation_id)
        except ValueError as exc:
            raise _action_error(exc, {'USAGE_ALLOCATION_CONFLICT': 409,
                                      'USAGE_ALLOCATION_UNKNOWN': 409}) from None
        config = dict(root['config'] or {})
        config['harnessAllocationId'] = allocation_id
        runtime.store.update_config(root['id'], config)
        return web.json_response({'sessionId': root['id'], 'attached': True, 'allocation': view})

    return SimpleNamespace(
        create=create,
        list_sessions=list_sessions,
        session=session,
        turn=turn,
        stop=stop,
        cli_terminal=cli_terminal,
        session_deletion_preview=session_deletion_preview,
        session_deletion_confirm=session_deletion_confirm,
        session_longtask=session_longtask,
        session_longtask_actions=session_longtask_actions,
        session_tasks=session_tasks,
        delete_session=delete_session,
        execution_policy=execution_policy,
        usage_allocation=usage_allocation,
    )
