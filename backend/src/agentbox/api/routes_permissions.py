"""Route group: machine permission policy (`/api/agent/permissions*`).

Moved verbatim out of `server.create_app`; `server.py` still owns the route table.
"""
from types import SimpleNamespace

from aiohttp import web

from ..agent_core import permissions as permissions_module
from .route_context import ApiError, system_log


def build(ctx):
    """Handlers for the machine permission policy (read/update, decide, pending, rules)."""
    runtime = ctx.runtime
    execution_status = ctx.execution_status

    def permission_policy():
        """Chính sách quyền của máy này. Docker mode KHÔNG có ⇒ lỗi có mã, không 500.

        Ở bản desktop, tiến trình có thể đang chạy chế độ docker trong khi máy được cấu hình host
        (phiên IDE chạy trên máy thật). Khi đó executor không có `policy` nhưng `SessionMachineExecutor`
        vẫn dựng được policy của folder dự án — nhờ vậy nút chọn quyền ở thanh chat và tab
        Settings → Machines đọc/ghi được thay vì trả 409.
        """
        provider = getattr(runtime.executor, 'permissions_policy', None)
        if callable(provider):
            try:
                policy = provider()
            except Exception:      # Do not fall back to a different project's policy.
                policy = None
        else:
            policy = getattr(runtime.executor, 'policy', None)
        if policy is None:
            raise ApiError('PERMISSIONS_UNAVAILABLE',
                           'chế độ đang chạy không có động cơ quyền (chỉ host mode có)', 409)
        return policy

    async def permissions(request):
        """`GET` đọc toàn bộ chính sách; `PUT` đổi `mode`/`scope` và ghi xuống tầng đã chọn.

        Ghi vào tầng nào là tham số (`layer`), mặc định tầng `user` (`~/.boxfox/settings.json`) —
        đó là chỗ "sở thích của người dùng" nằm, còn `managed` là của bản cài và không sửa từ UI.
        """
        policy = permission_policy()
        if request.method == 'PUT':
            payload = await request.json()
            layer = str(payload.get('layer') or permissions_module.LAYER_USER).strip().lower()
            if layer not in policy.paths:
                raise ApiError('PERMISSION_LAYER_UNKNOWN', 'tầng `%s` không tồn tại' % layer, 400)
            data = dict(policy.layers.get(layer) or {})
            changed = {}
            mode = str(payload.get('mode') or '').strip().lower()
            legacy_trusted = mode == permissions_module.MODE_TRUSTED
            if mode == permissions_module.MODE_PLAN:
                mode = permissions_module.MODE_ASK  # Older clients: never migrate to auto/full access.
            if mode == permissions_module.MODE_TRUSTED:
                mode = permissions_module.MODE_FULL_MACHINE
            if mode:
                if mode not in permissions_module.MODES:
                    raise ApiError('PERMISSION_MODE_UNKNOWN', 'chế độ `%s` không có' % mode, 400)
                if mode == permissions_module.MODE_FULL_MACHINE and not legacy_trusted and payload.get('confirmed') is not True:
                    raise ApiError('PERMISSION_CONFIRMATION_REQUIRED',
                                   'Full machine access requires explicit confirmation.', 428)
                data['mode'] = mode
                changed['mode'] = mode
            scope = str(payload.get('scope') or '').strip().lower()
            if scope:
                if scope not in permissions_module.SCOPES:
                    raise ApiError('PERMISSION_SCOPE_UNKNOWN', 'phạm vi `%s` không có' % scope, 400)
                raise ApiError('PERMISSION_SCOPE_DERIVED', 'Scope follows the approval level; choose mode instead.', 400)
            network = str(payload.get('network') or '').strip().lower()
            if network:
                if network not in permissions_module.NETWORKS:
                    raise ApiError('PERMISSION_NETWORK_UNKNOWN', 'mức mạng `%s` không có' % network, 400)
                data['network'] = network
                changed['network'] = network
            if not changed:
                raise ApiError('PERMISSION_UPDATE_EMPTY', 'cần `mode` hoặc `network`', 400)
            error = permissions_module._write_json(policy.paths[layer], data)
            if error:
                raise ApiError('PERMISSION_WRITE_FAILED', error, 409)
            policy.reload()
            system_log.write('permissions.updated', level='info', message='quyền đã đổi từ UI',
                             data={'layer': layer, **changed})
        snapshot = policy.snapshot()
        snapshot['execution'] = execution_status()
        return web.json_response(snapshot)

    async def permissions_decide(request):
        """Hỏi động cơ quyền, và (khi người dùng đã trả lời) ghi nhớ quyết định đó.

        Thẻ duyệt của giao diện gọi đúng route này hai lần: lần đầu để lấy `reason`/`rule` hiện
        lên thẻ, lần sau kèm `decision` để chốt. `allow_always` mới ghi luật xuống đĩa — và luật đó
        vẫn phải qua kiểm tra phạm vi của động cơ.
        """
        payload = await request.json()
        tool = str(payload.get('tool') or '').strip()
        if not tool:
            raise ApiError('PERMISSION_TOOL_REQUIRED', 'cần `tool`', 400)
        args = payload.get('args') if isinstance(payload.get('args'), dict) else {}
        session_id = payload.get('sessionId') or None
        actor = str(payload.get('actor') or 'user')
        policy = permission_policy()
        decision = policy.decide(tool, args, session_id=session_id, actor=actor)
        # Quyết định phải vào ĐÚNG policy mà phiên đọc lúc gọi tool. Phiên IDE có policy riêng
        # (`SessionMachineExecutor.session_policy`), nên ghi vào policy dùng chung của folder thì
        # "cho phép cả phiên" trên thẻ chỉ là lời hứa suông (vòng review đợt 1b).
        remember = policy
        provider = getattr(runtime.executor, 'policy_for_session', None)
        if session_id and callable(provider):
            try:
                remember = provider(session_id) or policy
            except Exception:
                remember = policy
        answer = str(payload.get('decision') or '').strip().lower()
        extra = {}
        if answer:
            if answer not in ('allow', 'allow_session', 'allow_always', 'deny'):
                raise ApiError('PERMISSION_DECISION_UNKNOWN', 'quyết định `%s` không có' % answer, 400)
            if answer == 'deny':
                remember.note_denial(session_id)
                extra['breaker'] = remember.denials.get(str(session_id or ''), 0) >= permissions_module.DENIAL_BREAKER_LIMIT
            else:
                remember.note_approval(session_id)
                # Cùng khoá với `decide()` — kể cả mã phiên và tài nguyên, nếu không thì lần hỏi sau
                # lại thấy `ask` dù người dùng đã chọn "cho phép cả phiên".
                key = remember.session_key(tool, args, cwd=remember.workspace, session_id=session_id)
                # Nhóm "luôn hỏi" là một lần cho một lần: ghi nhớ nó sẽ tạo một luật chết trong
                # `.boxfox/settings.local.json` mà `decide()` không bao giờ đọc (vòng review đợt 1b).
                guarded = str(decision.rule or '').startswith('guarded:')
                if answer in ('allow_session', 'allow_always') and not guarded:
                    remember.remember(key, permissions_module.allow('', 'user'), 'session')
                if answer == 'allow_always' and not guarded:
                    ok, code, message, rules = remember.save_rule(tool, args, actor=actor,
                                                                  session_id=session_id)
                    extra.update({'saved': ok, 'saveCode': code, 'saveMessage': message, 'rules': rules})
                elif answer == 'allow_always':
                    extra.update({'saved': False, 'saveCode': 'GUARDED_SINGLE_SHOT',
                                  'saveMessage': 'Lệnh thuộc nhóm luôn hỏi: chỉ cho phép một lần.'})
            extra['decision'] = answer
        return web.json_response({'tool': tool, 'sessionId': session_id,
                                  'outcome': decision.outcome, 'reason': decision.reason,
                                  'rule': decision.rule, 'layer': decision.layer, **extra})

    async def permissions_pending(request):
        policy = permission_policy()
        return web.json_response({'pending': policy.pending_items()})

    async def permissions_rules(request):
        """`GET` liệt kê luật kèm tệp nguồn; `DELETE` thu hồi một luật (màn Settings → Quyền)."""
        policy = permission_policy()
        if request.method == 'DELETE':
            payload = await request.json()
            rule = str(payload.get('rule') or '').strip()
            if not rule:
                raise ApiError('PERMISSION_RULE_REQUIRED', 'cần `rule`', 400)
            layer = str(payload.get('layer') or '').strip().lower() or None
            ok, code, message = policy.revoke_rule(rule, layer)
            if not ok:
                raise ApiError('PERMISSION_REVOKE_FAILED', message, 409)
            system_log.write('permissions.revoked', level='info', message='luật đã bị thu hồi',
                             data={'rule': rule})
            return web.json_response({'ok': True, 'message': message})
        snapshot = policy.snapshot()
        return web.json_response({'rules': snapshot['rules'], 'sources': snapshot['ruleSources'],
                                  'layers': snapshot['layers']})

    return SimpleNamespace(
        permissions=permissions,
        permissions_decide=permissions_decide,
        permissions_pending=permissions_pending,
        permissions_rules=permissions_rules,
    )
