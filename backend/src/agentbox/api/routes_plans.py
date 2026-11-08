"""Route group: plans (review, status, verify, runs, execute), plan mode, Work Graph, autopilot.

Moved verbatim out of `server.create_app`; `server.py` still owns the route table.
"""
import hashlib
import logging
import re
from types import SimpleNamespace

from aiohttp import web

from ..agent_core import plan_registry, plan_workflow, work_graph
from ..agent_core.limits import (PLAN_APPROVAL_UNVERIFIED_CODE, PLAN_VERIFY_REVISE_MAX,
                                 PLAN_WAKE_FAILED_CODE, PLAN_WAKE_NO_OWNER_CODE)
from ..agent_core.plan_header import IDENTITY_PATTERN
from ..memory.session_store import SessionStore
from .route_context import ApiError, system_log

logger = logging.getLogger('boxfox.harness.api')

# Grammar của identity plan, neo vào cùng hằng số với khối header/`plan_registry` nên không có bản
# sao thứ ba của `_SLUG`. Ghi chú người dùng khi duyệt plan bị cắt ở đây: sổ duyệt là chỗ ghi lại
# lý do, không phải chỗ dán cả một tài liệu.
_PLAN_IDENTITY_RE = re.compile(rf'^{IDENTITY_PATTERN}$')
_PLAN_NOTE_MAX_CHARS = 4096


def _plan_review_json(row):
    """Một hàng `plan_reviews` → camelCase cho UI; `None` khi chưa có quyết định nào."""
    if not row:
        return {'review': None}
    return {'review': {
        'identity': row.get('identity'), 'version': row.get('version'),
        'decision': row.get('decision'), 'note': row.get('note') or '',
        'source': row.get('source') or 'plan-tab', 'sessionId': row.get('session_id'),
        'decidedAt': row.get('decided_at'), 'contentSize': row.get('content_size'),
        'contentModifiedAt': row.get('content_modified_at'),
    }}


def build(ctx):
    """Handlers for plan review/status/verify, plan mode, work graph, autopilot and plan runs."""
    runtime = ctx.runtime
    known_session = ctx.known_session

    # ------------------------------------------------------------------ plan duyệt (vòng 20)
    #
    # Hai route này là ĐƯỜNG DUY NHẤT để tab Plan ghi/đọc trạng thái duyệt. Nguồn chân lý là bảng
    # SQLite của harness (`plan_reviews`, `plan_evaluations`), KHÔNG phải `.reviews/<identity>.json`
    # trong workspace: file đó agent ghi được nên nó chỉ là bản hiển thị, và không bao giờ là căn cứ
    # để cho hay không cho ghi một plan mới (§4.1 của plan vòng 20).
    #
    # Nối từ phía runtime (workstream A/C), giữ đúng chữ ký này:
    #
    #   * `request_approval` mang thêm hai tham số tuỳ chọn `planIdentity` (string) và `planVersion`
    #     (int ≥ 1) trong `args`; `runtime.decision()` chép chúng vào `record` đang chờ
    #     (`self.pending[decision_id]`) với **đúng hai tên khoá** `planIdentity`/`planVersion` —
    #     `plan_registry.pending_submissions()` đọc chính hai khoá đó để trả trạng thái `submitted`.
    #   * `settle()` gọi một lần, ngay trước khi phát `decision_resolved`:
    #         self.store.record_plan_review(identity=record.get('planIdentity'),
    #                                       version=record.get('planVersion'),
    #                                       decision='approved' if status == 'approved' else 'changes_requested',
    #                                       note=(note or ''), source='approval',
    #                                       session_id=record['sessionId'])
    #     Chỉ gọi khi cả hai khoá đều có (một `request_approval` cũ không mang chúng thì không ghi gì).
    #     "Chưa đồng ý" ở đây chính là điều kiện của luật v2 (R1) nên `rejected`/`expired`/`cancelled`
    #     đều thành `changes_requested`.

    def plan_identity_arg(value):
        """Identity hợp lệ (cùng grammar với khối header) hoặc `ApiError` 400."""
        text = str(value or '').strip().strip('/')
        if not text or not _PLAN_IDENTITY_RE.match(text):
            raise ApiError('PLAN_IDENTITY_INVALID',
                           'identity phải là chữ thường, các từ cách nhau một dấu gạch, có thể kèm '
                           'thư mục (ví dụ "clinical-patient-record-lookup-research")', 400)
        return text

    def plan_session_arg(value):
        """Mã phiên đi kèm lượt đọc/ghi plan; `None` khi chỗ gọi cũ không gửi.

        Chỉ host mode cần: chỉ mục `.plans` nằm trong folder của CHÍNH phiên đó. Docker bỏ qua.
        """
        text = str(value or '').strip()
        return text or None

    async def plan_index_or_none(session=None):
        """Chỉ mục box, hoặc `None` khi không đọc được (đã ghi nhật ký `PLAN_INDEX_UNAVAILABLE`).

        Không bao giờ raise: mất chỉ mục chỉ làm mất phần *số đo* (nhóm nào có những bản nào), còn
        quyết định của người dùng vẫn phải ghi được.
        """
        try:
            return await plan_registry.read_plan_index(runtime.executor, session=session)
        except Exception:
            return None

    def plan_wake_prompt(identity, version, relative_path, decision, note):
        """Prompt của lượt mở từ tab Plan — tiếng Việt, có tiền tố `[Tab Plan]` để transcript tự
        nói nguồn gốc của lượt (chủ nhà bấm ở tab, không phải gõ trong chat)."""
        where = relative_path or f'{identity} v{version}'
        if decision == 'changes_requested':
            lines = [f'[Tab Plan] chủ nhà yêu cầu sửa kế hoạch {identity}@v{version} ({where}).',
                     'Sửa ĐÚNG các điểm đã nêu, giữ nguyên phần đã đúng, rồi ghi bản kế tiếp bằng '
                     '`write_plan` (bản mới phải khai nó sửa bản nào).',
                     'Sau khi ghi: phản biện lại (`delegate_task role=\'plan-review\'` rồi `plan_verify`).',
                     f'Tối đa {PLAN_VERIFY_REVISE_MAX} vòng sửa trong lượt này; chạm trần thì báo chủ '
                     'nhà trung thực kèm danh sách lỗi chưa sửa.',
                     'KHÔNG mở một kế hoạch mới cho cùng chủ đề.']
        else:
            lines = [f'[Tab Plan] chủ nhà đã duyệt kế hoạch {identity}@v{version} ({where}).',
                     'Bắt đầu thi công theo đúng các milestone trong bản ĐÃ DUYỆT; bám tiêu chí '
                     'nghiệm thu của bản đó.']
        if (note or '').strip():
            lines.append(f'Điều kiện kèm theo của chủ nhà: {note.strip()}')
        else:
            lines.append('Không kèm ghi chú.')
        return '\n'.join(lines)

    async def plan_wake(owner, identity, version, relative_path, decision, note, prompt=None):
        """Mở MỘT lượt thật trong phiên gốc cho cú bấm ở tab Plan; không bao giờ im lặng.

        `invocationId` suy từ chính nội dung quyết định nên cú bấm trùng (double-click, hoặc
        người dùng bấm lại sau khi mạng chớp) trả lại kết quả đã lưu thay vì mở lượt thứ hai.
        Mọi kết cục không-mở-được đều trả về một `wake` có mã và câu giải thích: quyết định của
        chủ nhà đã vào sổ từ trước đó, nên đánh thức hỏng không được làm mất nó — nhưng cũng
        không được giả vờ là đã mở lượt.
        """
        invocation_id = 'plan-wake-' + hashlib.sha1(
            f'{identity}@{version}:{decision}:{note}'.encode('utf-8')).hexdigest()[:16]
        if prompt is None:
            prompt = plan_wake_prompt(identity, version, relative_path, decision, note)
        try:
            await runtime.submit(owner, prompt, invocation_id=invocation_id, allow_steer=False)
        except ValueError as exc:
            message = str(exc)
            if 'SESSION_BUSY' in message:
                system_log.write('plan.review.wake_busy', level='warn', code='PLAN_WAKE_BUSY',
                                 message=f'phiên {owner} đang chạy một lượt — quyết định đã ghi sổ, '
                                         f'lượt mới chưa mở', session_id=owner, identity=identity,
                                 version=version, decision=decision)
                return {'resumed': False, 'wake': {
                    'state': 'busy', 'code': 'PLAN_WAKE_BUSY',
                    'message': f'phiên {owner} đang chạy một lượt — quyết định đã ghi sổ, lượt mới '
                               f'chưa mở'}}
            if 'INVOCATION_CONFLICT' in message:
                system_log.write('plan.review.wake_duplicate', level='info', code='PLAN_WAKE_DUPLICATE',
                                 message='cú bấm trùng với một lượt đã mở trước đó',
                                 session_id=owner, identity=identity, version=version, decision=decision)
                return {'resumed': True, 'wake': {'state': 'duplicate', 'code': 'PLAN_WAKE_DUPLICATE',
                                                 'sessionId': owner}}
            system_log.write('plan.review.wake_failed', level='error', code=PLAN_WAKE_FAILED_CODE,
                             message=message, session_id=owner, identity=identity, version=version,
                             decision=decision)
            return {'resumed': False, 'wake': {'state': 'failed', 'code': PLAN_WAKE_FAILED_CODE,
                                               'message': message}}
        except Exception as exc:  # pragma: no cover - mọi lỗi khác của `submit`
            message = f'{type(exc).__name__}: {exc}'
            system_log.write('plan.review.wake_failed', level='error', code=PLAN_WAKE_FAILED_CODE,
                             message=message, session_id=owner, identity=identity, version=version,
                             decision=decision)
            return {'resumed': False, 'wake': {'state': 'failed', 'code': PLAN_WAKE_FAILED_CODE,
                                               'message': message}}
        system_log.write('plan.review.wake', level='info',
                         message=f'đã mở lượt mới trong phiên {owner} từ tab Plan',
                         session_id=owner, identity=identity, version=version, decision=decision,
                         invocationId=invocation_id)
        try:
            runtime.store.set_plan_review_resumed(identity, version)
        except Exception:  # pragma: no cover - hàng sổ đã ghi; cột `resumed` chỉ là dấu vết thêm
            pass
        turn_count = (runtime.store.get(owner) or {}).get('turn_count') or 0
        return {'resumed': True, 'turnId': f'{owner}#{turn_count}',
                'wake': {'state': 'opened', 'sessionId': owner}}

    def plan_wake_missing(identity, version, event, **log_fields):
        """Kết cục `missing` cho cả hai đường đánh thức: một câu, hai route, không lệch chữ.

        Quyết định của chủ nhà đã vào sổ từ trước đó — đánh thức hỏng không được làm mất nó, nhưng
        cũng không được giả vờ là đã mở lượt.
        """
        message = (f'harness chưa biết phiên nào sở hữu kế hoạch {identity} — hãy mở phiên và '
                   f'yêu cầu trực tiếp')
        system_log.write(event, level='warn', code=PLAN_WAKE_NO_OWNER_CODE,
                         message=f'harness chưa biết phiên nào sở hữu kế hoạch {identity}',
                         identity=identity, version=version, **log_fields)
        return {'resumed': False, 'wake': {'state': 'missing', 'code': PLAN_WAKE_NO_OWNER_CODE,
                                          'message': message}}

    async def plan_review(request):
        """`POST /api/agent/plans/review` — người dùng duyệt/yêu cầu sửa một bản plan (§4.1).

        Ghi vào sổ duyệt TRƯỚC, rồi mới chuyển tiếp sang box để badge của tab Plan chạy như cũ.
        Chuyển tiếp hỏng thì quyết định **vẫn** đã được ghi (`forwarded: false` + nhật ký
        `plan_review_forward_failed`): một cú bấm của người dùng không được biến mất vì box đang tắt.
        """
        try:
            body = await request.json()
        except Exception:
            body = None
        if not isinstance(body, dict):
            raise ApiError('PLAN_REVIEW_INVALID', 'a JSON body with identity, version, decision is required', 400)
        identity = plan_identity_arg(body.get('identity'))
        version = body.get('version')
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise ApiError('PLAN_REVIEW_INVALID', 'version phải là số nguyên dương (bản plan bị duyệt)', 400)
        decision = str(body.get('decision') or '')
        if decision not in SessionStore.PLAN_REVIEW_DECISIONS:
            raise ApiError('PLAN_REVIEW_INVALID',
                           'decision phải là "approved" hoặc "changes_requested"', 400)
        note = body.get('note')
        if note is not None and not isinstance(note, str):
            raise ApiError('PLAN_REVIEW_INVALID', 'note phải là chuỗi', 400)
        note = (note or '').strip()
        if len(note) > _PLAN_NOTE_MAX_CHARS:
            raise ApiError('PLAN_REVIEW_INVALID',
                           f'note dài quá {_PLAN_NOTE_MAX_CHARS} ký tự', 400)

        # Chốt số đo tại thời điểm duyệt, nếu đọc được: về sau box báo số khác thì bản duyệt này
        # đã cũ và không còn tính là "đã đồng ý" (§4.2). Không đọc được thì để `None` — thà không
        # có số đo còn hơn bịa một con số để rồi lặng lẽ coi là còn hiệu lực.
        session_arg = plan_session_arg(body.get('sessionId'))
        index = await plan_index_or_none(session_arg)
        entry = None
        relative_path = None
        if index is not None:
            group = index.group(identity)
            if group is not None:
                entry = next((item for item in group.versions if item.version == version), None)
                if entry is not None:
                    relative_path = entry.relative_path
        # Vòng 25 (D-34) — CỔNG PHẢN BIỆN, chặn TRƯỚC khi ghi sổ và trước khi chuyển tiếp box: một
        # cú Duyệt cho bản chưa có phán quyết `ok` không được tạo ra hàng duyệt nào (nếu không, tab
        # Plan sẽ nói "đã duyệt" cho một bản chưa ai phản biện). Cùng câu từ chối với đường chat.
        approval_warning = None
        if decision == 'approved':
            semantic_block = plan_workflow.service(runtime).approval_blocked(identity, version)
            if semantic_block:
                raise ApiError('PLAN_NOT_READY', semantic_block, 409)
            blocked = runtime.plan_approval_blocked(identity, version)
            if blocked:
                mode = runtime.plan_verify_mode()[0]
                if mode == 'enforce':
                    return web.json_response({'blocked': True, 'code': PLAN_APPROVAL_UNVERIFIED_CODE,
                                              'reason': blocked,
                                              'remedy': f"gọi plan-review rồi plan_verify với verdict=ok "
                                                        f"cho đúng bản v{version}"},
                                             status=409)
                if mode == 'warn':
                    approval_warning = blocked
                    system_log.write('plan.approval.unverified', level='warn',
                                     code=PLAN_APPROVAL_UNVERIFIED_CODE,
                                     message=f'{blocked} (đã ghi sổ vì cổng đang ở chế độ warn)',
                                     identity=identity, version=version, mode=mode)
        # Vòng 25 (D-36): hàng sổ ghi luôn PHIÊN SỞ HỮU nếu harness đã biết — trước đây cột này
        # toàn `NULL`, nên quyết định không nói được nó thuộc về phiên nào (BUG-2).
        owned = runtime.plan_ownership_view(identity)['sessionId']
        try:
            workflow = plan_workflow.service(runtime)
            planning_run = workflow.for_document(identity, version)
            if planning_run:
                workflow_result = workflow.action(planning_run['runId'], body | {
                    'action': 'approve' if decision == 'approved' else 'request_changes'})
                row = runtime.store.plan_review(identity, version)
            else:
                row = runtime.store.record_plan_review(
                    identity, version, decision, note=note, source='plan-tab', session_id=owned,
                    content_size=None if entry is None else entry.size_bytes,
                    content_modified_at=None if entry is None else entry.modified_at)
        except ValueError as exc:
            if planning_run:
                raise
            raise ApiError('PLAN_REVIEW_INVALID', str(exc), 400) from None

        forwarded = True
        try:
            await runtime.executor.request('/__box/plans/review',
                                           {'identity': identity, 'version': version,
                                            'decision': decision, 'note': note},
                                           session=session_arg or owned)
        except Exception as exc:
            forwarded = False
            system_log.write('plan.review.forward_failed', level='warn', code='PLAN_REVIEW_FORWARD_FAILED',
                             message='Đã ghi quyết định duyệt vào sổ của harness nhưng chưa chuyển được '
                                     'sang box; badge trong .reviews sẽ cập nhật ở lần duyệt sau.',
                             reason=f'{type(exc).__name__}: {exc}')
        # M6 (D-35/Q3/Q4) — quyết định đã vào sổ, giờ mở MỘT LƯỢT THẬT trong phiên gốc. Cú bấm cũ
        # chỉ ghi sổ rồi im lặng (đo vòng 25: 3/3 lần bấm, 55-60 s không có gì xảy ra).
        if decision == 'approved':
            wake = {'resumed': False, 'wake': {'state': 'accepted',
                    'message': f'Đã duyệt v{version}. Chọn Triển khai để bắt đầu thi công.'}}
        elif planning_run:
            await plan_workflow.pump(runtime)
            wake = {'resumed': workflow_result['queued'], 'wake': {'state': 'opened', 'sessionId': planning_run['sessionId']}}
        elif not owned:
            wake = plan_wake_missing(identity, version, 'plan.review.wake_failed', decision=decision)
        else:
            wake = await plan_wake(owned, identity, version, relative_path, decision, note)
        payload = {'identity': identity, 'version': version, 'decision': decision, 'note': note,
                   'forwarded': forwarded, 'recorded': True,
                   'review': _plan_review_json(row)['review'],
                   'resumed': bool(wake.get('resumed'))}
        if wake.get('turnId'):
            payload['turnId'] = wake['turnId']
        payload['wake'] = wake['wake']
        if approval_warning:
            payload['approvalWarning'] = approval_warning
        return web.json_response(payload)

    async def plan_status(request):
        """`GET /api/agent/plans/status?identity=&version=` — trạng thái duyệt cho tab Plan (§4.2).

        Không có `version` → trả trạng thái của bản **mới nhất** trong nhóm. Có `version` → trả đúng
        bản đó (duyệt một bản cũ ghi vào sổ đúng bản cũ và không áp cho bản mới hơn).
        Identity không có trong chỉ mục → 200 với `{state: "none"}`. Chỉ mục không đọc được →
        `{state: "unknown", indexAvailable: false}`: đó là sự thật, không phải một lần đoán.
        """
        identity = plan_identity_arg(request.query.get('identity'))
        wanted = request.query.get('version')
        version = None
        if wanted not in (None, ''):
            if not str(wanted).isdigit() or int(wanted) < 1:
                raise ApiError('PLAN_STATUS_INVALID', 'version phải là số nguyên dương', 400)
            version = int(wanted)

        # `sessionId` (tuỳ chọn) để host mode đọc đúng `.plans` của phiên đang mở tab.
        index = await plan_index_or_none(plan_session_arg(request.query.get('sessionId')))
        group = index.group(identity) if index is not None else None
        reviews = runtime.store.plan_reviews_for(identity)
        submitted = plan_registry.pending_submissions(getattr(runtime, 'pending', {}).values(), identity)
        if group is not None and version is None:
            state = plan_registry.group_state(group.versions, reviews=reviews, submitted=submitted)
        else:
            entries = () if group is None else tuple(item for item in group.versions
                                                     if version is None or item.version == version)
            state = plan_registry.group_state(entries, reviews=reviews, submitted=submitted,
                                             index_available=index is not None)
        payload = state.to_payload() | {'identity': identity}
        evaluation = runtime.store.plan_evaluation(identity, state.state_version or 0)
        if state.state_version is None and version is not None:
            # Bản được hỏi không có trên box (đã bị xoá, hoặc gõ sai số): không nhóm nào để đo, nên
            # `stateVersion` phải nói đúng bản đang được hỏi thay vì im lặng trả `null` bên cạnh
            # hàng sổ duyệt của chính bản đó.
            payload['stateVersion'] = version
            evaluation = runtime.store.plan_evaluation(identity, version)
        payload['version'] = version if version is not None else state.state_version
        payload['researchDependencies'] = runtime.store.plan_research_dependencies(
            identity, payload['version'] or 0)
        payload['researchStale'] = any(item['stale'] for item in payload['researchDependencies'])
        # Vòng 25 (D-33/D-36): HAI khoá này LUÔN có mặt — giao diện phân biệt được "harness cũ,
        # thiếu trường" với "harness mới, chưa có phê biện" (`state: 'none'`). Bản được hỏi dùng
        # ĐÚNG số đã phân giải ở trên, không đọc lại chỉ mục lần thứ hai.
        asked = payload['version']
        payload['verification'] = runtime.plan_verification_view(identity, asked or 0)
        payload['workflow'] = plan_workflow.service(runtime).for_document(identity, asked or 0)
        semantic_block = plan_workflow.service(runtime).approval_blocked(identity, asked or 0)
        payload['semanticBlocked'] = semantic_block
        if payload['workflow'] and semantic_block and payload.get('state') == 'approved':
            payload['reviewStale'] = True
        payload['ownership'] = runtime.plan_ownership_view(identity)
        # Vòng 25 (hậu kiểm soát mã, F1/F5): công tắc của cổng duyệt đi KÈM trạng thái để tab Plan
        # đọc được cùng một sự thật với harness. Không có khoá này, giao diện chỉ biết "bản này
        # chưa `ok`" rồi tự đoán là harness sẽ từ chối — mạnh hơn harness ở chế độ `warn`/`off`
        # (chặn một cú duyệt mà harness cho qua), yếu hơn ở chế độ `enforce` + `revise` (mời một cú
        # bấm mà harness chắc chắn trả 409). `*Unknown` là giá trị env lạ đã bị hạ về mặc định:
        # hạ cấp cổng trong im lặng là thứ kế hoạch cấm, nên nó đi ra tới mặt người dùng.
        verify_mode, verify_unknown = runtime.plan_verify_mode()
        sources_mode, sources_unknown = runtime.plan_sources_mode()
        payload['gate'] = {'verifyMode': verify_mode, 'verifyUnknown': verify_unknown,
                           'sourcesMode': sources_mode, 'sourcesUnknown': sources_unknown}
        payload['evaluation'] = None if evaluation is None else {
            'identity': evaluation.get('identity'), 'version': evaluation.get('version'),
            'total': evaluation.get('total'), 'verdict': evaluation.get('verdict'),
            'evaluatedAt': evaluation.get('evaluated_at'), 'payload': evaluation.get('payload'),
        }
        return web.json_response(payload)


    async def plan_verify_route(request):
        """`POST /api/agent/plans/verify` — CHẠY PHIÊN PHẢN BIỆN cho một bản đã ghi (D-33).

        Đường này **không ghi gì**: hàng `plan_verifications` chỉ ra đời từ tool `plan_verify` của
        orchestrator, sau khi cổng provenance kiểm bằng chứng thật. Ở đây chỉ mở một lượt trong
        phiên sở hữu và yêu cầu nó chạy phê bình — tab Plan cần nút này vì một bản kế hoạch ghi xong
        rồi lượt kết thúc thì không còn ai phản biện nó nữa.
        """
        try:
            body = await request.json()
        except Exception:
            body = None
        if not isinstance(body, dict):
            raise ApiError('PLAN_VERIFY_INVALID', 'a JSON body with identity and version is required', 400)
        identity = plan_identity_arg(body.get('identity'))
        version = body.get('version')
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise ApiError('PLAN_VERIFY_INVALID', 'version phải là số nguyên dương (bản plan cần phản biện)', 400)
        owned = runtime.plan_ownership_view(identity)['sessionId']
        if not owned:
            return web.json_response({'recorded': False,
                                      **plan_wake_missing(identity, version,
                                                          'plan.verify.wake_failed')})
        prompt = '\n'.join([
            f'[Tab Plan] kế hoạch {identity}@v{version} chưa có phản biện độc lập đạt.',
            "Chạy phiên phản biện: `delegate_task` với role='plan-review' trên ĐÚNG bản đó (nêu "
            "đường dẫn tệp và yêu cầu câu trả lời kết thúc bằng dòng `VERDICT: ok` hoặc "
            "`VERDICT: revise`).",
            'Sau đó ghi phán quyết bằng `plan_verify(identity, version, verdict, issues, summary)`.',
            'Nếu nó trả `revise`: sửa các điểm đã nêu, ghi bản kế tiếp rồi phản biện lại.',
        ])
        wake = await plan_wake(owned, identity, version, None, 'verify', '', prompt=prompt)
        payload = {'recorded': False, 'resumed': bool(wake.get('resumed')), 'wake': wake['wake']}
        if wake.get('turnId'):
            payload['turnId'] = wake['turnId']
        return web.json_response(payload)

    async def plan_mode_set(request):
        sid = request.match_info['sid']
        session = runtime.store.get(sid)
        body = await request.json()
        if not isinstance(body, dict) or not isinstance(body.get('on'), bool):
            raise ValueError('PLAN_MODE_INVALID: on phải boolean')
        if session['status'] in {'running', 'awaiting_decision'}:
            if body['on']:
                raise ValueError('SESSION_BUSY: chờ lượt hiện tại trước khi chuyển mode')
            await runtime.stop(sid)
        result = plan_workflow.service(runtime).set_mode(runtime, sid, body['on'], by='toggle')
        return web.json_response(result)

    async def work_runs(request):
        """`GET /api/agent/sessions/{sid}/work` — Work Graph runs of one session (newest first)."""
        sid = request.match_info['sid']
        session = known_session(sid)
        service = work_graph.service(runtime)
        return web.json_response({'enabled': work_graph.enabled(),
                                  'autopilot': work_graph.autopilot_on(session),
                                  'runs': [service.view(run) for run in service.runs(sid)]})

    async def work_artifact_get(request):
        sid = request.match_info['sid']
        session = known_session(sid)
        service = work_graph.service(runtime)
        result = service.artifacts.read(session, {'runId': request.match_info['runId'],
            'artifactId': request.match_info['artifactId'], 'offset': request.query.get('offset', 0),
            'limit': request.query.get('limit', 8000)})
        return web.json_response(result)

    async def autopilot_set(request):
        """`PUT /api/agent/sessions/{sid}/autopilot {on}` — skip the owner approval gate of the Work Graph."""
        sid = request.match_info['sid']
        known_session(sid)
        body = await request.json()
        if not isinstance(body, dict) or not isinstance(body.get('on'), bool):
            raise ValueError('AUTOPILOT_INVALID: on phải boolean')
        return web.json_response(work_graph.set_autopilot(runtime, sid, body['on']))

    async def plan_runs(request):
        workflow = plan_workflow.service(runtime)
        rid = request.match_info.get('runId')
        if rid:
            return web.json_response(workflow.get(rid))
        sid = request.query.get('sessionId')
        runtime.store.get(sid)
        return web.json_response({'runs': workflow.runs(sid)})

    async def plan_run_mutate(request):
        workflow = plan_workflow.service(runtime)
        rid = request.match_info['runId']
        run = workflow.get(rid)
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError('PLAN_BODY_INVALID')
        if request.path.endswith('/answers'):
            result = workflow.answers(rid, body)
        else:
            # Commit the owner action before cancellation. stop() checkpoints active work;
            # stopping first would increment the revision and reject this valid action.
            result = workflow.action(rid, body)
            if body.get('action') in {'pause', 'cancel'} and run['sessionId'] in runtime.tasks:
                await runtime.stop(run['sessionId'])
            if body.get('action') in {'resume', 'new', 'current'}:
                config = runtime.store.get(run['sessionId'])['config']
                config['planMode'] = dict(config.get('planMode') or {}) | {'activeRunId': result['run']['runId']}
                runtime.store.update_config(run['sessionId'], config)
                workflow.set_mode(runtime, run['sessionId'], True)
        # Answers and continuation are already committed; pump failure must not lose them.
        try:
            await plan_workflow.pump(runtime)
        except Exception:
            logger.exception('plan resume deferred')
        return web.json_response(result)

    async def plan_execute(request):
        workflow = plan_workflow.service(runtime)
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError('PLAN_BODY_INVALID')
        run = workflow.for_document(body.get('identity'), body.get('version'))
        if run is None:
            raise ValueError('PLAN_LEGACY_ADOPTION_REQUIRED: mở /plan với đường dẫn bản cũ để khảo sát, '
                             'xác nhận brief và phản biện theo chuẩn mới trước khi triển khai')
        session = runtime.store.get(run['sessionId'])
        if session['status'] in {'running', 'awaiting_decision'} and run['status'] != 'executing':
            raise ValueError('SESSION_BUSY')
        doc = run['document']
        if (doc['identity'], doc['version'], doc['contentHash']) != (body.get('identity'), body.get('version'), body.get('contentHash')):
            raise ValueError('PLAN_EXECUTE_STALE: bản/hash yêu cầu không phải bản hiện tại')
        # Read every slice and compare actual bytes, not filesystem size/mtime or a UI assertion.
        chunks, offset = [], 0
        for _ in range(60):
            result = await runtime.executor.execute('file_read', {'path': doc['relativePath'],
                                                   'offset': offset, 'limit': 30000}, session['id'])
            if result.get('is_error') or not isinstance(result.get('content'), str):
                raise ValueError('PLAN_EXECUTE_UNREADABLE: chưa đọc được bản đã duyệt')
            chunks.append(result['content'])
            next_offset = result.get('nextOffset')
            if next_offset is None:
                break
            if not isinstance(next_offset, int) or next_offset <= offset:
                raise ValueError('PLAN_EXECUTE_UNREADABLE')
            offset = next_offset
        else:
            raise ValueError('PLAN_EXECUTE_UNREADABLE')
        digest = hashlib.sha256(''.join(chunks).encode('utf-8')).hexdigest()
        if digest != doc['contentHash']:
            raise ValueError('PLAN_EXECUTE_STALE: nội dung trên đĩa đã đổi; phải phản biện và duyệt lại')
        result = workflow.execute(run, body)
        try:
            await plan_workflow.pump(runtime)
        except Exception:
            logger.exception('plan execution admitted durably but not started')
        return web.json_response(result)

    return SimpleNamespace(
        plan_review=plan_review,
        plan_status=plan_status,
        plan_verify_route=plan_verify_route,
        plan_mode_set=plan_mode_set,
        work_runs=work_runs,
        work_artifact_get=work_artifact_get,
        autopilot_set=autopilot_set,
        plan_runs=plan_runs,
        plan_run_mutate=plan_run_mutate,
        plan_execute=plan_execute,
    )
