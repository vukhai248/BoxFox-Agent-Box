"""Route group: research (jobs, mode, prompts) and design (runs, mode, prompts, canvas).

Moved verbatim out of `server.create_app`; `server.py` still owns the route table.
"""
import time
from types import SimpleNamespace

from aiohttp import web

from ..agent_core import design_runtime, plan_workflow, research_runtime
from .route_context import ApiError, _action_error, missing_session, system_log

#: Mã khoá lạc quan của lượt chủ nhà → status HTTP: một chỗ khai cho CẢ nhánh `scope`/`deepen`
#: lẫn phần còn lại của handler (cùng một luật "khoá cũ ⇒ 409, đích không có ⇒ 404").
_RESEARCH_CONFLICT_STATUS = {'RESEARCH_SCOPE_REVISION_STALE': 409,
                             'RESEARCH_JOB_REVISION_CONFLICT': 409,
                             'RESEARCH_FACET_UNKNOWN': 404,
                             'RESEARCH_QUESTION_UNKNOWN': 404,
                             # P5 (§5.8): bốn cửa từ chối của `action='refresh'` — công tắc tắt, chưa
                             # có hồ sơ, run gốc đang chạy, đã có run làm mới đang chạy.
                             'RESEARCH_REFRESH_DISABLED': 409,
                             'RESEARCH_REFRESH_NO_DOSSIER': 409,
                             'RESEARCH_REFRESH_SOURCE_ACTIVE': 409,
                             'RESEARCH_REFRESH_RUN_ACTIVE': 409}

#: Mã khoá lạc quan của các tuyến design → status HTTP: khoá cũ ⇒ 409. Cùng luật với research.
_DESIGN_CONFLICT_STATUS = {'DESIGN_TOUCH_LIST_REVISION_STALE': 409,
                           'DESIGN_TOUCH_LIST_REQUIRED': 409,
                           'DESIGN_JOB_REVISION_CONFLICT': 409}


def build(ctx):
    """Handlers for research jobs/mode/prompts and design runs/mode/prompts/canvas."""
    runtime = ctx.runtime
    known_session = ctx.known_session
    research_job_pumpable = ctx.research_job_pumpable
    design_job_pumpable = ctx.design_job_pumpable

    async def research_jobs(request):
        sid = request.query.get('sessionId', '').strip()
        if not sid:
            raise ApiError('RESEARCH_SESSION_REQUIRED', 'sessionId is required')
        try:
            runtime.store.get(sid)
        except KeyError:
            raise missing_session(sid) from None
        jobs = runtime.store.research_jobs_for(sid)
        return web.json_response({'jobs': [{**job,
            # P2/P4 (§5.5, §5.12): giao diện đọc bản bao phủ và bản đồ hướng của run. Đo lại khi
            # ĐỌC (`write=False`) nên không ghi gì; tắt `BOXFOX_RESEARCH_COVERAGE` thì trả `{}`.
            'coverage': research_runtime.coverage_refresh(runtime, job['research_id'],
                                                          write=False),
            'facets': runtime.store.facet_list(job['research_id']),
            # P1 (§5.12): bơm/API/giao diện đọc `phase`, `origin` và `scope.revision` ngoài `status`.
            'phase': (job['state'] or {}).get('phase'),
            'origin': (job['state'] or {}).get('origin'),
            'background': bool((job['state'] or {}).get('background')),
            'scopeRevision': int(((job['state'] or {}).get('scope') or {}).get('revision') or 0),
            'usedSeconds': runtime.store.research_job_used_seconds(sid, job['research_id']),
            'remainingSeconds': max(0, job['state'].get('budgetSeconds', 0)
                                    - runtime.store.research_job_used_seconds(sid, job['research_id'])),
            # Bằng chứng của CHÍNH run (cặp nhận định/đoạn trích/nguồn + mức truy cập + quan hệ đã
            # soát), không phải cả sổ của phiên: thẻ báo cáo đếm nguồn theo run, dòng thời gian đếm
            # nguồn theo mức truy cập (bảng 4.8).
            'evidence': research_runtime.evidence_rows(runtime, sid, job['research_id'], limit=20),
            'evidenceGraph': runtime.store.evidence_graph(sid, limit=50),
            'dependentPlans': runtime.store.research_dependent_plans(job['research_id']),
            'branches': [{**branch, 'questionId':
                          (runtime.store.get(branch['session_id'])['config'] or {}).get('researchQuestionId')}
                         for branch in runtime.store.children_of(sid)],
            'dossier': runtime.store.dossier_latest(job['research_id']),
            'reviews': runtime.store.research_verifications(job['research_id'], limit=10),
            } for job in jobs]})

    async def research_job_update(request):
        research_id = request.match_info['research_id']
        job = runtime.store.research_job(research_id)
        if job is None:
            raise ApiError('RESEARCH_JOB_UNKNOWN', research_id, 404)
        body = await request.json()
        action = str(body.get('action') or '')
        if action not in {'pause', 'resume', 'cancel', 'prioritize', 'skip', 'budget', 'scope',
                          'deepen', 'refresh'}:
            raise ApiError('RESEARCH_ACTION_INVALID', action)
        if action == 'scope':
            # §5.12: chủ nhà sửa thẻ phạm vi trên giao diện. Khoá lạc quan là `revision` của THẺ.
            try:
                return web.json_response(research_runtime.scope_update(runtime, job['session_id'],
                                                                       job, body))
            except ValueError as exc:
                raise _action_error(exc, _RESEARCH_CONFLICT_STATUS) from None
        if action == 'deepen':
            # §5.12: xin đào sâu một câu hỏi/hướng — xếp vào hàng đợi của run, nâng ưu tiên facet.
            try:
                return web.json_response(research_runtime.deepen(runtime, job['session_id'],
                                                                 job, body))
            except ValueError as exc:
                raise _action_error(exc, _RESEARCH_CONFLICT_STATUS) from None
        if action == 'refresh':
            # P5 (§5.8, use case H): mở RUN LÀM MỚI kế thừa sổ nguồn của một run đã có hồ sơ. Công
            # tắc `BOXFOX_RESEARCH_REFRESH=off` do chính `refresh_run` chặn (một chỗ đọc công tắc).
            try:
                return web.json_response(await research_runtime.refresh_run(
                    runtime, runtime.store.get(job['session_id']), job, body))
            except ValueError as exc:
                raise _action_error(exc, _RESEARCH_CONFLICT_STATUS) from None
        if action in {'pause', 'cancel'}:
            # P1 (§5.3/M-09): dừng theo JOB — KHÔNG `runtime.stop(session)`. Huỷ con của job, và chỉ
            # dừng lượt đang chạy khi nó đúng là lượt tiếp tục của job này.
            halted = await runtime.research_halt(job, 'pause' if action == 'pause' else 'cancel')
            return web.json_response({'job': halted})
        state = dict(job['state'])
        status = job['status']
        if action == 'resume':
            status = 'researching'
            if job['status'] not in {'paused', 'partial', 'needs_user'}:
                raise ApiError('RESEARCH_RESUME_INVALID', 'Job is not paused or partial')
            # A paused job may have stopped in the same turn the pump last saw.
            # Explicit resume must wake it even without a new user turn.
            state['lastContinuationTurn'] = -1
            state['stalledTurns'] = 0
        elif action == 'budget':
            seconds = body.get('budgetSeconds')
            if isinstance(seconds, bool) or not isinstance(seconds, int) or not 60 <= seconds <= 86400:
                raise ApiError('RESEARCH_BUDGET_INVALID', 'budgetSeconds must be 60..86400')
            state['budgetSeconds'] = seconds
        else:
            qid = str(body.get('questionId') or '')
            question = next((item for item in state.get('questions', []) if item['id'] == qid), None)
            if question is None:
                raise ApiError('RESEARCH_QUESTION_UNKNOWN', qid, 404)
            if action == 'skip':
                question['status'] = 'blocked'
                question['note'] = str(body.get('reason') or 'Skipped by user')[:1000]
            else:
                question['importance'] = str(body.get('importance') or 'high')
        try:
            updated = runtime.store.research_job_save(research_id, job['session_id'], state,
                                                      status=status, revision=body.get('revision'))
        except ValueError as exc:
            raise _action_error(exc, _RESEARCH_CONFLICT_STATUS) from None
        if action == 'resume' and (job['state'] or {}).get('phase') == research_runtime.PHASE_DONE:
            # B1/C1 (§5.3): `completed`/`partial` là pha ĐÓNG, mà `resume` mở LẠI run — một run đang
            # chạy lại không được mang pha `done`, nếu không luật "done là cuối" chặn mọi bước tiến pha
            # sau đó và thanh tiến trình nói "xong" cho một run vừa được hồi sức. Chỉ run ĐÃ ĐÓNG mới
            # cần rời `done`; một run `paused` giữ nguyên pha thật của nó lúc bị tạm dừng. `set_phase`
            # trả về hàng job vừa ghi, nên không cần đọc lại lần nữa.
            updated = research_runtime.set_phase(runtime, job['session_id'], updated, 'searching',
                                                'owner-resume', force=True) or updated
        if action == 'skip':
            owner = runtime.store.get(job['session_id'])
            for branch in runtime.store.children_of(job['session_id']):
                if branch.get('role') != 'research' or branch.get('status') != 'started':
                    continue
                child = runtime.store.get(branch['session_id'])
                if child['config'].get('researchQuestionId') == qid:
                    await research_runtime.cancel_child(runtime, owner, {
                        'sessionId': branch['session_id'], 'reason': 'Question skipped by user'})
        return web.json_response({'job': updated})

    async def research_mode_set(request):
        """P1 (§5.12): `PUT /api/agent/sessions/{sid}/research-mode` — bật/tắt mode.

        Tắt khi có run đang hoạt động mà thiếu lựa chọn ⇒ 409 `RESEARCH_EXIT_CHOICE_REQUIRED` kèm
        một lời hỏi `exit-choice`; mode KHÔNG đổi (M-10c).
        """
        sid = request.match_info['sid']
        session = known_session(sid)
        body = await request.json()
        if 'on' not in body:
            raise ApiError('RESEARCH_MODE_BODY_INVALID', 'body needs `on` (true/false)')
        # F4: công tắc `BOXFOX_RESEARCH_MODE=off` giết cả tính năng (lệnh `/research` là lệnh vai
        # cũ, hai cổng brief tắt, bơm từ chối job của mode). API phải nói THẲNG điều đó thay vì bật
        # lên một chế độ nửa vời mà phần còn lại của hệ thống không phục vụ.
        from ..agent_core import runtime as runtime_module
        from ..agent_core.limits import RESEARCH_MODE_UNAVAILABLE_CODE
        if not runtime_module.research_mode_available():
            raise ApiError(RESEARCH_MODE_UNAVAILABLE_CODE,
                           'Research mode is switched off in this build (BOXFOX_RESEARCH_MODE=off) — '
                           'turn the switch on before using it', 409)
        try:
            if body.get('on') is True and plan_workflow.mode(session)['on']:
                await runtime.stop(sid)
                plan_workflow.service(runtime).set_mode(runtime, sid, False, by='research')
                session = known_session(sid)
            result = research_runtime.apply_research_mode(runtime, session, body)
        except ValueError as exc:
            payload = getattr(exc, 'payload', None)
            if isinstance(payload, dict) and payload.get('prompt'):
                raise ApiError(payload.get('code') or 'RESEARCH_EXIT_CHOICE_REQUIRED', str(exc),
                               int(payload.get('status') or 409), extra={'prompt': payload['prompt']}) from None
            raise
        return web.json_response(result)

    async def research_prompt_answer(request):
        """P1 (§5.12): trả lời MỘT lời hỏi nhiều câu trong MỘT lần gọi (M-17).

        `start=true` (nút "Bắt đầu") ⇒ run rời `needs_user` và mở lượt tiếp tục; nhận cả khi mode
        đã tắt nếu run đang chạy nền.
        """
        prompt_id = request.match_info['prompt_id']
        body = await request.json()
        job = runtime.store.research_job_by_prompt(prompt_id)
        if job is None:
            raise ApiError('RESEARCH_PROMPT_UNKNOWN', prompt_id, 404)
        try:
            result = research_runtime.answer_prompt(runtime, job['session_id'], job,
                                                    {**body, 'promptId': prompt_id})
        except ValueError as exc:
            # D-7 (vòng kiểm thử P2–P5): đi qua `_action_error` như các handler anh em. Truyền nguyên
            # `text` (đã chứa mã) vào `message` khiến middleware ghép mã LẦN HAI:
            # `error = "CODE: CODE: chi tiết"` — người dùng đọc thấy mã lặp.
            raise _action_error(exc, {'RESEARCH_SCOPE_REVISION_STALE': 409}) from None
        if result.get('resume'):
            session = runtime.store.get(job['session_id'])
            if session['status'] not in {'running', 'awaiting_decision'}:
                updated = runtime.store.research_job(job['research_id'])
                if research_job_pumpable(runtime, updated, session):
                    await runtime.submit(job['session_id'],
                        f'Continue research job {job["research_id"]} from research_status after the owner '
                        'answered the scope prompt. Apply the confirmed answers, then continue the plan.',
                        invocation_id=f'research-resume-{job["research_id"]}-prompt')
        return web.json_response(result)

    async def research_prompt_dismiss(request):
        """P1 (§4.6, M-15): đóng lời hỏi thoát mà KHÔNG chọn ⇒ không đổi gì."""
        prompt_id = request.match_info['prompt_id']
        job = runtime.store.research_job_by_prompt(prompt_id)
        if job is None:
            raise ApiError('RESEARCH_PROMPT_UNKNOWN', prompt_id, 404)
        try:
            return web.json_response(research_runtime.dismiss_prompt(runtime, job['session_id'], job, prompt_id))
        except ValueError as exc:
            raise ApiError('RESEARCH_PROMPT_UNKNOWN', str(exc), 404) from None

    async def research_job_detail(request):
        """P1 (§5.12): `GET /api/agent/research/jobs/{id}` — chi tiết một run cho tab Research."""
        research_id = request.match_info['research_id']
        job = runtime.store.research_job(research_id)
        if job is None:
            raise ApiError('RESEARCH_JOB_UNKNOWN', research_id, 404)
        sid = job['session_id']
        state = job['state'] if isinstance(job.get('state'), dict) else {}
        return web.json_response({
            'job': {**job, 'phase': state.get('phase'), 'origin': state.get('origin'),
                    'background': bool(state.get('background')),
                    'scopeRevision': int((state.get('scope') or {}).get('revision') or 0),
                    'usedSeconds': runtime.store.research_job_used_seconds(sid, research_id),
                    'coverage': research_runtime.coverage_refresh(runtime, research_id,
                                                                  write=False),
                    'facets': runtime.store.facet_list(research_id)},
            'scope': state.get('scope') or {},
            'prompts': state.get('prompts') or [],
            'questions': state.get('questions') or [],
            'findings': state.get('findings') or [],
            'blockedSources': state.get('blockedSources') or [],
            'evidence': research_runtime.evidence_rows(runtime, sid, research_id, limit=50),
            'dossier': runtime.store.dossier_latest(research_id),
            'reviews': runtime.store.research_verifications(research_id, limit=10)})

    def design_job_known(design_id):
        job = runtime.store.design_job(design_id)
        if job is None:
            raise ApiError('DESIGN_JOB_UNKNOWN', design_id, 404)
        return job

    async def design_mode_set(request):
        """P1 (design-interfaces §5): `PUT /api/agent/sessions/{sid}/design-mode` — bật/tắt mode.

        Tắt khi có run đang hoạt động mà thiếu lựa chọn ⇒ 409 `DESIGN_EXIT_CHOICE_REQUIRED` kèm một
        lời hỏi `exit-choice`; mode KHÔNG đổi.
        """
        sid = request.match_info['sid']
        known_session(sid)
        body = await request.json()
        if 'on' not in body:
            raise ApiError('DESIGN_MODE_BODY_INVALID', 'body needs `on` (true/false)')
        from ..agent_core import runtime as runtime_module
        from ..agent_core.limits import DESIGN_MODE_UNAVAILABLE_CODE
        if not runtime_module.design_mode_available():
            raise ApiError(DESIGN_MODE_UNAVAILABLE_CODE,
                           'Design mode is switched off in this build (BOXFOX_DESIGN_MODE=off) — '
                           'turn the switch on before using it', 409)
        try:
            if body.get('on') is True and plan_workflow.mode(known_session(sid))['on']:
                await runtime.stop(sid)
                plan_workflow.service(runtime).set_mode(runtime, sid, False, by='design')
            result = design_runtime.apply_design_mode(runtime, sid, body.get('on'),
                                                      str(body.get('by') or 'toggle'),
                                                      body.get('activeRun'))
        except ValueError as exc:
            payload = getattr(exc, 'payload', None)
            if isinstance(payload, dict) and payload.get('prompt'):
                raise ApiError(payload.get('code') or 'DESIGN_EXIT_CHOICE_REQUIRED', str(exc),
                               int(payload.get('status') or 409),
                               extra={'prompt': payload['prompt']}) from None
            raise
        return web.json_response(result)

    async def design_runs(request):
        """P1 (§5): `GET /api/agent/design/runs?sessionId=` — danh sách run của một phiên."""
        sid = request.query.get('sessionId', '').strip()
        if not sid:
            raise ApiError('DESIGN_SESSION_REQUIRED', 'sessionId is required')
        known_session(sid)
        return web.json_response({'runs': [design_runtime.design_run_payload(job)
                                           for job in runtime.store.design_jobs_for(sid)]})

    async def design_run_detail(request):
        """P1 (§5): `GET /api/agent/design/runs/{id}` — chi tiết một run cho tab Design."""
        job = design_job_known(request.match_info['design_id'])
        state = job['state'] if isinstance(job.get('state'), dict) else {}
        # `with_canvas=True`: chỉ tuyến chi tiết mang cảnh canvas (xem `design_run_payload`).
        payload = design_runtime.design_run_payload(job, with_canvas=True)
        # P4 (§5, §6): `batch`/`review` đi CẢ trong `job` (payload chuẩn) LẪN ở tầng vỏ — giao diện
        # đọc `job.batch ?? envelope.batch` (`designStore.refreshDetail`), nên hai đường đều phải có.
        return web.json_response({'job': payload, 'batch': payload['batch'],
                                  'review': payload['review'],
                                  'prompts': state.get('prompts') or [],
                                  'touchList': state.get('touchList'),
                                  'brief': state.get('brief') or {},
                                  'phaseHistory': state.get('phaseHistory') or []})

    async def design_run_update(request):
        """P1 (§5): `PATCH /api/agent/design/runs/{id}` — tạm dừng/chạy tiếp/huỷ/sửa brief."""
        job = design_job_known(request.match_info['design_id'])
        sid, body = job['session_id'], await request.json()
        action = str(body.get('action') or '')
        if action not in {'pause', 'resume', 'cancel', 'scope', 'touch-list', 'approve-batch',
                          'revert-batch'}:
            raise ApiError('DESIGN_ACTION_INVALID', action)
        if action == 'scope':
            try:
                return web.json_response(design_runtime.design_scope(runtime, sid, job, 'update',
                                                                     body.get('patch')))
            except ValueError as exc:
                raise _action_error(exc, _DESIGN_CONFLICT_STATUS) from None
        if action == 'touch-list':
            # §5: sửa từng dòng của danh sách chạm đi qua CÙNG tuyến với đề xuất — mỗi lần ghi tăng
            # `touchList.revision`, nên một thẻ cũ không thể ghi đè một thẻ mới.
            try:
                return web.json_response(design_runtime.design_touch_list_store(
                    runtime, sid, job, body.get('items') or [], body.get('forbidden'),
                    body.get('revision')))
            except ValueError as exc:
                raise _action_error(exc, _DESIGN_CONFLICT_STATUS) from None
        if action == 'approve-batch':
            # P3 (§6.5): duyệt CẢ LÔ — ghim dấu đã duyệt cho thẻ so sánh; không còn gì phải ghi thêm.
            state = dict(job['state'] or {})
            state['batchApprovedAt'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
            updated = runtime.store.design_job_save(job['design_id'], sid, state,
                                                    revision=body.get('revision'))
            return web.json_response({'job': design_runtime.design_run_payload(updated)})
        if action == 'revert-batch':
            # P3 (§6.5): hoàn tác cả lô đã ghi — gọi op `design_revert` của worker qua harness.
            try:
                result = await design_runtime.design_revert(runtime, sid, job, None, 'batch')
            except ValueError as exc:
                raise _action_error(exc, _DESIGN_CONFLICT_STATUS) from None
            updated = runtime.store.design_job(job['design_id'])
            return web.json_response({'job': design_runtime.design_run_payload(updated),
                                      'result': result})
        if action == 'cancel':
            updated = design_runtime.close_run(runtime, sid, job, 'cancelled',
                                               str(body.get('reason') or 'owner-cancel'),
                                               revision=body.get('revision'))
            return web.json_response({'job': design_runtime.design_run_payload(updated)})
        if action == 'resume' and job['status'] not in {'paused', 'partial', 'needs_user'}:
            raise ApiError('DESIGN_RESUME_INVALID', 'Run is not paused or partial')
        state = dict(job['state'] or {})
        try:
            updated = runtime.store.design_job_save(job['design_id'], sid, state,
                                                    status='paused' if action == 'pause'
                                                    else 'designing',
                                                    revision=body.get('revision'))
        except ValueError as exc:
            raise _action_error(exc, _DESIGN_CONFLICT_STATUS) from None
        if action == 'pause':
            # P4 (§7.2): run vừa rơi vào `paused` ⇒ đúng MỘT `design_notice` loại `blocked`.
            updated = design_runtime.notify_run(runtime, sid, updated) or updated
        phase_moved = False
        if action == 'resume' and (job['state'] or {}).get('phase') == design_runtime.PHASE_DONE:
            # Pha `done` là pha ĐÓNG; một run vừa được hồi sức không được mang pha ấy.
            updated = design_runtime.set_phase(runtime, sid, updated, 'briefing', 'owner-resume',
                                               force=True) or updated
            phase_moved = True  # `set_phase` đã phát `design_run` cho lần nhích pha này.
        if not phase_moved:
            # §9: pause/resume đổi `status` ⇒ phải có đúng một `design_run`, nếu không giao diện
            # không biết run vừa tạm dừng hay chạy lại.
            runtime.store.emit(sid, 'design_run', design_runtime.design_job_event(updated))
        return web.json_response({'job': design_runtime.design_run_payload(updated)})

    async def design_touch_list_approve(request):
        """P1 (§5): `POST /api/agent/design/runs/{id}/touch-list/approve` — duyệt cả danh sách."""
        job = design_job_known(request.match_info['design_id'])
        body = await request.json()
        try:
            result = design_runtime.design_touch_list_approve(runtime, job['session_id'], job,
                                                              body.get('revision'),
                                                              body.get('answers'))
        except ValueError as exc:
            raise _action_error(exc, _DESIGN_CONFLICT_STATUS) from None
        live = runtime.store.design_job(job['design_id'])
        if result.get('canvasOps') or design_runtime.canvas_scene_has_nodes(live):
            # Cảnh gieo (P1) đi cùng đường với mọi lần vẽ khác: ảnh chụp bền ghi qua box, cùng chỗ
            # với `canvas_draw` của agent — không có đường vẽ tắt nào.
            # Điều kiện là "cảnh CÓ nội dung", không phải "lượt này có op": một lần ghi hỏng trước
            # đó làm lượt duyệt lại không sinh op nào, và ảnh chụp sẽ mất hẳn nếu chỉ hỏi `canvasOps`.
            await design_runtime.persist_design_canvas(runtime, job['session_id'], live)
        return web.json_response(result)

    async def design_prompt_answer(request):
        """P1 (§5): `POST /api/agent/design/prompts/{promptId}/answer` — trả lời MỘT lời hỏi.

        `start=true` phải MỞ LƯỢT TIẾP TỤC (hợp đồng §7.3). `design_runtime.design_prompt_answer` chỉ
        ghi sổ (`resume: true`); lượt do tuyến này mở, đúng khuôn `research_prompt_answer`. Thiếu nó
        thì run đứng nguyên ở pha `briefing` với `status='designing'`: không lượt nào chạy tiếp, và
        `design_continuation_step` không phủ pha ấy (nó chỉ nhận `scaffolding`/`reviewing`) — chủ nhà
        đã trả lời mà không có gì nhúc nhích (đo sống 2026-09-27, phiên `23d1ee8a…`, lời hỏi
        `dp-be5d1e19e28c`).
        """
        prompt_id = request.match_info['prompt_id']
        body = await request.json()
        job = runtime.store.design_job_by_prompt(prompt_id)
        if job is None:
            raise ApiError('DESIGN_PROMPT_UNKNOWN', prompt_id, 404)
        try:
            result = design_runtime.design_prompt_answer(runtime, job['session_id'], prompt_id,
                                                         body.get('answers'),
                                                         start=bool(body.get('start')))
        except ValueError as exc:
            raise _action_error(exc, _DESIGN_CONFLICT_STATUS) from None
        if result.get('resume'):
            # Hai điều là hợp đồng của đường này:
            # - `promptId` nằm trong `invocationId` vì một run có thể có NHIỀU lời hỏi: dùng chung mã
            #   thì lời hỏi thứ hai trả lại kết quả đã ghi của lời hỏi thứ nhất và lượt KHÔNG mở;
            # - KHÔNG bỏ qua khi phiên đang chạy: `submit` biến lời dặn thành CHỈ THỊ GIỮA LƯỢT (mặc
            #   định), còn bỏ qua hẳn thì run ở lại pha `briefing` mà không bơm nào phủ (F1).
            sid = job['session_id']
            updated = runtime.store.design_job(job['design_id'])
            if design_job_pumpable(runtime, updated, runtime.store.get(sid)):
                try:
                    await runtime.submit(
                        sid,
                        f'Continue design job {job["design_id"]} from design_status after the owner '
                        'answered the prompt. Apply the confirmed answers, keep the touch list '
                        'authoritative, write only approved paths, and stop with a qualified partial '
                        'result if a path is blocked.',
                        invocation_id=f'design-resume-{job["design_id"]}-{prompt_id}')
                except ValueError as exc:
                    # Chỉ tới đây khi phiên ĐANG CHẠY mà chủ nhà đã tắt chỉ thị giữa lượt
                    # (`BOXFOX_STEER=off`). Câu trả lời đã ghi sổ: ghi nhật ký hệ thống rồi trả kết
                    # quả bình thường — run có thể đứng ở `briefing` tới lượt sau, và điều đó phải
                    # đọc được thay vì biến thành lỗi cho giao diện.
                    if 'SESSION_BUSY' not in str(exc):
                        raise
                    system_log.write('design.prompt.resume_busy', level='warn',
                                     code='DESIGN_RESUME_BUSY',
                                     message='phiên đang chạy và chế độ chỉ thị giữa lượt đang tắt — '
                                             'câu trả lời đã ghi sổ, lượt tiếp tục chưa mở',
                                     session_id=sid, designId=job['design_id'], promptId=prompt_id)
        return web.json_response(result)

    async def session_canvas(request):
        """P2 (§6.4, hợp đồng §5): `POST /api/agent/sessions/{sid}/canvas` — giao thức boxfox.canvas.v1.

        `type:'scene'` lưu cảnh chủ nhà vào run (và ảnh chụp `.design/<slug>/canvas.v1.json`) rồi phát
        một `design_canvas {actor:'user'}` — KHÔNG mở lượt. `type:'directive'` xếp chỉ thị cho lượt
        Design Lead kế tiếp và trả `{accepted:true}`. Gói sai giao thức ⇒ `DESIGN_CANVAS_PROTOCOL_INVALID`.
        """
        sid = request.match_info['sid']
        session = known_session(sid)
        from ..agent_core import runtime as runtime_module
        mode = runtime_module.design_mode(session)
        if not mode['on']:
            raise ApiError('DESIGN_MODE_REQUIRED', 'Design mode is off for this session', 409)
        run_id = str(mode.get('activeRunId') or '')
        job = runtime.store.design_job(run_id) if run_id else None
        if job is None or job['session_id'] != sid:
            raise ApiError('DESIGN_JOB_UNKNOWN', run_id or 'no active run', 404)
        body = await request.json()
        if str(body.get('protocol') or '') != design_runtime.CANVAS_PROTOCOL:
            raise ApiError('DESIGN_CANVAS_PROTOCOL_INVALID', 'body needs protocol boxfox.canvas.v1')
        kind = str(body.get('type') or '')
        if kind == 'scene':
            scene = body.get('scene')
            if not isinstance(scene, dict):
                raise ApiError('DESIGN_CANVAS_PROTOCOL_INVALID', 'body needs a `scene` object')
            updated = design_runtime.canvas_store_scene(runtime, sid, job, scene)
            await design_runtime.persist_design_canvas(
                runtime, sid, runtime.store.design_job(job['design_id']))
            state = updated['state'] if isinstance(updated.get('state'), dict) else {}
            seq = int(state.get('canvasSeq') or 0)
            return web.json_response({'ok': True, 'seq': seq, 'sceneVersion': seq})
        if kind == 'directive':
            instruction = str(body.get('instruction') or '').strip()
            target = str(body.get('targetNodeId') or '').strip()
            # `target` rỗng là HỢP LỆ: nghĩa "cả canvas" — dùng cho canvas đang trống, khi chủ nhà
            # chưa có node nào để bấm vào. Chỉ thiếu CHỮ mới là gói sai.
            if not instruction:
                raise ApiError('DESIGN_CANVAS_PROTOCOL_INVALID',
                               'a directive needs instruction (targetNodeId may be empty)')
            design_runtime.canvas_queue_directive(runtime, sid, job, target,
                                                  body.get('targetNodeTitle'), instruction)
            return web.json_response({'accepted': True})
        raise ApiError('DESIGN_CANVAS_PROTOCOL_INVALID', 'type must be scene or directive')

    return SimpleNamespace(
        research_jobs=research_jobs,
        research_job_update=research_job_update,
        research_mode_set=research_mode_set,
        research_prompt_answer=research_prompt_answer,
        research_prompt_dismiss=research_prompt_dismiss,
        research_job_detail=research_job_detail,
        design_mode_set=design_mode_set,
        design_runs=design_runs,
        design_run_detail=design_run_detail,
        design_run_update=design_run_update,
        design_touch_list_approve=design_touch_list_approve,
        design_prompt_answer=design_prompt_answer,
        session_canvas=session_canvas,
    )
