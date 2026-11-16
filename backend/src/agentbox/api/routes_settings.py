"""Route group: health, catalog, runtime-info, skill/owner settings, commands, executors, skills.

Moved verbatim out of `server.create_app`; `server.py` still owns the route table.
"""
import asyncio
from types import SimpleNamespace

from aiohttp import web

from ..agent_core.failures import (BACKOFF_JITTER, BACKOFF_SECONDS, DEFAULT_MAX_RETRIES,
                                   RATE_LIMIT_MAX_SECONDS, RETRY_BUDGET_SECONDS)
from ..agent_core.limits import (CHILD_DEADLINE_SECONDS, CHILD_MAX_STEPS, DEADLINE_DEFAULT_SECONDS,
                                 DEADLINE_MAX_SECONDS, INSTRUCTIONS_MAX_CHARS, MAX_STEPS_DEFAULT,
                                 MAX_STEPS_MAX)
from ..agent_core.limits import parallel_read_tools_enabled, peer_mesh_enabled, peer_wait_max
from ..agent_core.limits import (READ_STORE_MAX_ENTRIES, WEB_READER_DEFAULT_MODE, WEB_READER_MODES,
                                 WEB_READ_STORE_DEFAULT_MODE, WEB_READ_STORE_MODES)
from ..agent_core.limits import (SEARCH_CACHE_TTL_SECONDS, SEARCH_ENGINE_ROTATION_N, SEARCH_PIPELINE_TOP_K,
                                 SEARXNG_TIMEOUT_SECONDS)
from ..agent_core.web import MAX_TEXT_HARD
from ..agent_core.limits import (EVIDENCE_DEFAULT_MODE, EVIDENCE_MAX_ARTIFACTS, EVIDENCE_MODES,
                                 EVIDENCE_PROBE_MAX_FILES, EVIDENCE_PROBE_TIMEOUT_SECONDS,
                                 EVIDENCE_REPAIR_MAX_TOKENS, EVIDENCE_REPAIR_MIN_REMAINING_SECONDS,
                                 EVIDENCE_REPAIR_TIMEOUT_SECONDS)
# Vòng 25 (D-33..D-35) — cổng phản biện/cổng nguồn và hạn chót của lượt lập kế hoạch. Route đọc
# cùng hằng với runtime, nên `runtime_info` và hành vi thật không thể lệch nhau.
from ..agent_core.limits import (PLAN_REVIEW_MIN_ANSWER_CHARS,
                                 PLAN_SOURCES_DEFAULT_MODE, PLAN_SOURCES_MODES,
                                 PLAN_TURN_EXTENSION_SECONDS, PLAN_VERIFY_DEFAULT_MODE,
                                 PLAN_VERIFY_MODES, PLAN_VERIFY_REVISE_MAX)
from ..agent_core.roles import ORCHESTRATOR_TOOLS, ROLES
from ..agent_core.limits import (CHILD_WALL_MAX_SECONDS, FANOUT_GLOBAL_CEILING, FANOUT_PER_PARENT_DEFAULT,
                                 FANOUT_PER_PARENT_MAX, PEER_DELIVER_MAX, PEER_WAIT_MAX_SECONDS,
                                 PEER_WAIT_SAFETY_SECONDS, WATCHDOG_TICK_SECONDS)
# Vòng 27 (đợt 5–8) — khối `research` của `runtime_info` đọc CÙNG hằng và CÙNG hàm với runtime:
# bảng công tắc, hạn mức theo mức, danh mục hồ sơ và thang nguồn không thể lệch khỏi hành vi thật.
from ..agent_core import research_profiles, research_quality, research_runtime, search_pipeline, source_tiers
from ..agent_core.limits import (DOSSIER_MAX_BYTES, RESEARCH_BRIEF_DEFAULT_MODE, RESEARCH_BRIEF_MODES,
                                 RESEARCH_GATE_DEFAULT_MODE, RESEARCH_GATE_MODES,
                                 RESEARCH_MAX_ROWS_PER_DOSSIER, RESEARCH_PROGRESS_DEFAULT_MODE,
                                 RESEARCH_PROGRESS_MODES, RESEARCH_PROGRESS_NUDGE_SECONDS,
                                 RESEARCH_REVIEW_MIN_ANSWER_CHARS, RESEARCH_TIERS,
                                 RESEARCH_TIER_CHILD_SECONDS, RESEARCH_TIER_CHILD_STEPS,
                                 RESEARCH_TIER_DEFAULT, RESEARCH_TIER_HARD_CEILING_SECONDS,
                                 RESEARCH_VERIFY_REVISE_MAX, STEER_DEFAULT_MODE, STEER_MAX_PENDING,
                                 STEER_MODES, STEER_TEXT_MAX_CHARS)
from ..agent_core.tool_groups import tool_groups
from .route_context import HARNESS_VERSION, ApiError, _open_allocations


def build(ctx):
    """Handlers for health, catalog, runtime-info, skill/owner settings, commands, executors and skills."""
    runtime = ctx.runtime
    owner_directives = ctx.owner_directives
    execution_status = ctx.execution_status

    def _search_status():
        """Khối `search` của health: lỗi ở đây KHÔNG được kéo cả route xuống (chỉ đọc, không mạng)."""
        try:
            from ..agent_core import web as web_module
            return web_module.search_status()
        except Exception as exc:
            return {'error': type(exc).__name__, 'reason': str(exc)[:200]}

    async def health(request):
        # Desktop readiness is local API availability, not external search/provider
        # diagnostics. Never hold opening the window behind those network reads.
        if request.query.get('readiness') == '1':
            return web.json_response({'status': 'ok', 'service': 'boxfox-harness', 'version': HARNESS_VERSION})
        # W6.1.3: `?probe=verify` chạy probe bwrap trong box; mặc định chỉ trả lần quan sát gần nhất
        # (health phải rẻ, không docker exec mỗi lần gọi).
        if request.query.get('probe') == 'search':
            # Dò SearXNG CHỈ khi được hỏi: `probe_searxng` là lời gọi mạng thật (2 s), không được
            # chạy trong đường health thường.
            try:
                search_pipeline.probe_now()
            except Exception:
                pass
        if request.query.get('probe') == 'verify':
            from ..agent_core import verify_exec
            try:
                answer = await runtime.executor.execute('verify_exec_probe', {'refresh': True}, 'health')
            except Exception as exc:  # box không chạy: báo thật, không giả là có isolation
                answer = {'available': False, 'reason': str(exc)[:300]}
            runtime.verify_exec_status = verify_exec.observed(answer, getattr(runtime, 'verify_exec_status', None))
        search = await asyncio.to_thread(_search_status)
        return web.json_response({'status': 'ok', 'service': 'boxfox-harness', 'version': HARNESS_VERSION,
                                  'verifyExec': getattr(runtime, 'verify_exec_status', None)
                                  or {'available': None, 'reason': 'not probed yet'},
                                  'search': search,
                                  'execution': execution_status()})

    async def catalog(request):
        return web.json_response({'roles': [{'id': r.id, 'name': r.name, 'instructions': r.instructions, 'tools': sorted(r.tools)} for r in ROLES.values()], 'skills': runtime.catalog.list(runtime.commands.settings()['enabled'])})

    async def runtime_info(request):
        """Nút vặn của runtime, chỉ đọc và không tham số — cho tab Harness của Settings.

        Bảng này là nguồn duy nhất cho mọi con số giao diện hiển thị (tám nhóm công cụ,
        bộ của từng vai trò, chính sách retry, trần bước/thời gian/ký tự): không chỗ nào
        ở phía UI được chép tay lại một con số, nếu không hai bên sẽ lệch nhau và khối
        "Tool access" sẽ hứa điều engine từ chối.
        """
        from ..agent_core import work_budget
        return web.json_response({
            'toolGroups': tool_groups(),
            # H10.2 — khối `usage`: trần chi đang mở, chỉ đọc, trần cứng 20 hàng; bảng chưa
            # có thì `[]` để tab Harness không đỏ vì tính năng chưa dùng.
            'usage': {'allocations': _open_allocations(runtime)},
            'tools': sorted(ORCHESTRATOR_TOOLS),
            'roles': [{'id': r.id, 'name': r.name, 'tools': sorted(r.tools), 'skills': list(r.skills)}
                      for r in ROLES.values()],
            'retry': {'maxRetries': DEFAULT_MAX_RETRIES,
                      'backoffSeconds': list(BACKOFF_SECONDS),
                      'rateLimitMaxSeconds': RATE_LIMIT_MAX_SECONDS,
                      'budgetSeconds': RETRY_BUDGET_SECONDS,
                      'jitter': BACKOFF_JITTER},
            'workGraphBudgets': work_budget.profiles(),
            'limits': {'instructionsChars': INSTRUCTIONS_MAX_CHARS,
                       'maxStepsDefault': MAX_STEPS_DEFAULT,
                       'maxStepsMax': MAX_STEPS_MAX,
                       'deadlineDefaultSeconds': DEADLINE_DEFAULT_SECONDS,
                       'deadlineMaxSeconds': DEADLINE_MAX_SECONDS,
                       'childMaxSteps': CHILD_MAX_STEPS,
                       'childDeadlineSeconds': CHILD_DEADLINE_SECONDS,
                       # T13 — khối `peer`: giao diện đọc trần từ ĐÂY, không chép tay con số. Bốn giá
                       # trị `*Now` là giá trị ĐANG có hiệu lực (env đọc ở thời điểm gọi), khác với
                       # hằng số mặc định: một máy đang chạy `BOXFOX_PEER_FANOUT=1` phải thấy 1.
                       'peer': {'enabled': peer_mesh_enabled(),
                                'fanoutPerParentDefault': FANOUT_PER_PARENT_DEFAULT,
                                'fanoutPerParentMax': FANOUT_PER_PARENT_MAX,
                                'fanoutPerParentNow': runtime.fanout_limit({}),
                                'fanoutGlobalCeiling': FANOUT_GLOBAL_CEILING,
                                'deliverMax': PEER_DELIVER_MAX,
                                'waitSafetySeconds': PEER_WAIT_SAFETY_SECONDS,
                                'waitMaxSeconds': PEER_WAIT_MAX_SECONDS,
                                'waitMaxNow': peer_wait_max(),
                                'parallelReadTools': parallel_read_tools_enabled(),
                                'watchdogTickSeconds': WATCHDOG_TICK_SECONDS,
                                'childWallMaxSeconds': CHILD_WALL_MAX_SECONDS},
                       # Đợt 3 (P3.5) — nhóm `gate`: giao diện và DEV đọc trạng thái THẬT của cổng
                       # bằng chứng từ đây, không chép tay con số nào.
                       'gate': {'evidenceMode': runtime.evidence_mode()[0],
                                'modes': list(EVIDENCE_MODES),
                                'default': EVIDENCE_DEFAULT_MODE,
                                'repairMaxTokens': EVIDENCE_REPAIR_MAX_TOKENS,
                                'repairTimeoutSeconds': EVIDENCE_REPAIR_TIMEOUT_SECONDS,
                                'repairMinRemainingSeconds': EVIDENCE_REPAIR_MIN_REMAINING_SECONDS,
                                'probeTimeoutSeconds': EVIDENCE_PROBE_TIMEOUT_SECONDS,
                                'probeMaxFiles': EVIDENCE_PROBE_MAX_FILES,
                                'maxArtifacts': EVIDENCE_MAX_ARTIFACTS,
                                # Vòng 25 (D-33..D-35) — cùng nhóm `gate` nói luôn trạng thái THẬT
                                # của hai cổng vòng lặp kế hoạch: giao diện không chép tay con số nào,
                                # và DEV thấy được mức đang áp của cổng phản biện/nguồn.
                                'planVerifyMode': runtime.plan_verify_mode()[0],
                                'planVerifyModes': list(PLAN_VERIFY_MODES),
                                'planVerifyDefault': PLAN_VERIFY_DEFAULT_MODE,
                                'planSourcesMode': runtime.plan_sources_mode()[0],
                                'planSourcesModes': list(PLAN_SOURCES_MODES),
                                'planSourcesDefault': PLAN_SOURCES_DEFAULT_MODE,
                                'planReviewMinAnswerChars': PLAN_REVIEW_MIN_ANSWER_CHARS,
                                'planVerifyReviseMax': PLAN_VERIFY_REVISE_MAX,
                                'planTurnExtensionSeconds': PLAN_TURN_EXTENSION_SECONDS,
                                # Vòng 27 (đợt 4, A5) — cùng nhóm `gate`: mức ĐANG ÁP của cổng chất
                                # lượng research và giá trị thô khi env đặt sai (khuôn `evidenceMode`),
                                # kèm tóm tắt ghi đè thang nguồn. Bản đầy đủ nằm ở khối `research`.
                                'researchGate': {'mode': research_quality.gate_mode()[0],
                                                 'modes': list(RESEARCH_GATE_MODES),
                                                 'default': RESEARCH_GATE_DEFAULT_MODE,
                                                 # `gate_mode()` đã trả `None` khi giá trị hợp lệ.
                                                 'unknown': research_quality.gate_mode()[1]},
                                'researchTiers': {'overrides': source_tiers.overrides_summary(),
                                                  'tiers': {str(key): value
                                                            for key, value in source_tiers.TIERS.items()}}},
                       # Vòng 27 (đợt 1, A-9) — khối `web`: giao diện và DEV đọc mức ĐANG ÁP của
                       # lớp đọc nguồn từ đây, không chép tay con số nào. `textHardChars` là trần
                       # một lời gọi; `storeMaxEntries` là trần bộ đệm đọc (A-4).
                       # Vòng 27 (đợt 5–8) — khối `research`: mức ĐANG ÁP của bốn công tắc mới
                       # (`brief`/`gate`/`progress`/`steer`) và hạn mức theo mức. `*Now` là giá trị
                       # đọc ở thời điểm gọi, đúng khuôn khối `peer`.
                       'research': {'briefMode': research_runtime.brief_mode()[0],
                                    'briefModes': list(RESEARCH_BRIEF_MODES),
                                    'briefDefault': RESEARCH_BRIEF_DEFAULT_MODE,
                                    'gateMode': research_runtime.research_quality.gate_mode()[0],
                                    'gateModes': list(RESEARCH_GATE_MODES),
                                    'gateDefault': RESEARCH_GATE_DEFAULT_MODE,
                                    'progressMode': research_runtime.research_progress_mode()[0],
                                    'progressModes': list(RESEARCH_PROGRESS_MODES),
                                    'progressDefault': RESEARCH_PROGRESS_DEFAULT_MODE,
                                    'progressNudgeSeconds': RESEARCH_PROGRESS_NUDGE_SECONDS,
                                    'steerMode': research_runtime.steer_mode()[0],
                                    'steerModes': list(STEER_MODES),
                                    'steerDefault': STEER_DEFAULT_MODE,
                                    'steerMaxPending': STEER_MAX_PENDING,
                                    'steerTextMaxChars': STEER_TEXT_MAX_CHARS,
                                    'tiers': list(RESEARCH_TIERS),
                                    'tierDefault': RESEARCH_TIER_DEFAULT,
                                    'tierLimits': {str(tier): research_runtime.research_tier_limits(tier)
                                                   for tier in RESEARCH_TIERS},
                                    'profiles': research_profiles.describe(),
                                    # Thang nguồn: bốn tầng + tầng 0 (host-doc), nhãn loại,
                                    # và tóm tắt ghi đè từ env (`source`, `hosts`, `officialSocial`,
                                    # `unknown`) — DEV đọc ở đây, không chép tay con số nào.
                                    'sourceTiers': {'tiers': {str(key): value
                                                              for key, value in source_tiers.TIERS.items()},
                                                    'tierLabels': {str(key): value
                                                                   for key, value in source_tiers.TIER_LABELS.items()},
                                                    'typeLabels': dict(source_tiers.TYPE_LABELS),
                                                    'overrides': source_tiers.overrides_summary()},
                                    'reviewMinAnswerChars': RESEARCH_REVIEW_MIN_ANSWER_CHARS,
                                    'verifyReviseMax': RESEARCH_VERIFY_REVISE_MAX,
                                    'maxRowsPerDossier': RESEARCH_MAX_ROWS_PER_DOSSIER,
                                    'maxDossierBytes': DOSSIER_MAX_BYTES,
                                    'childStepsByTier': dict(RESEARCH_TIER_CHILD_STEPS),
                                    'childSecondsByTier': dict(RESEARCH_TIER_CHILD_SECONDS),
                                    'hardCeilingSecondsByTier': dict(RESEARCH_TIER_HARD_CEILING_SECONDS)},
                       'web': {'readerMode': runtime.web_reader_mode()[0],
                               'readerModes': list(WEB_READER_MODES),
                               'readerDefault': WEB_READER_DEFAULT_MODE,
                               'readStoreMode': runtime.web_read_store_mode()[0],
                               'readStoreModes': list(WEB_READ_STORE_MODES),
                               'readStoreDefault': WEB_READ_STORE_DEFAULT_MODE,
                               'textHardChars': MAX_TEXT_HARD,
                               'storeMaxEntries': READ_STORE_MAX_ENTRIES},
                       'search': {'pipelineMode': search_pipeline.pipeline_mode(),
                                  'pipelineModes': ['off', 'on', 'auto'],
                                  'pipelineDefault': 'auto',
                                  'autodetect': search_pipeline.autodetect_enabled(),
                                  'autodetectUrl': search_pipeline.autodetect_url(),
                                  'autodetectEnv': search_pipeline.SEARXNG_AUTODETECT_ENV,
                                  'engineRotation': SEARCH_ENGINE_ROTATION_N,
                                  'topK': SEARCH_PIPELINE_TOP_K,
                                  'cacheTtlSeconds': SEARCH_CACHE_TTL_SECONDS,
                                  'searxngTimeoutSeconds': SEARXNG_TIMEOUT_SECONDS}},
        })

    async def skill_settings(request):
        return web.json_response(runtime.commands.settings() if request.method == 'GET' else runtime.commands.configure(await request.json()))

    async def owner_settings(request):
        return web.json_response(owner_directives.settings() if request.method == 'GET'
                                 else owner_directives.configure(await request.json()))

    async def commands(request):
        if request.method == 'GET':
            sid = request.query.get('session')
            if sid:
                known = getattr(ctx, 'known_session', None)
                if known is not None:
                    known(sid)
                else:
                    try:
                        runtime.store.get(sid)
                    except KeyError:
                        raise ApiError('SESSION_NOT_FOUND', 'session not found', 404) from None
                from ..cli_agents.commands import commands_for_session
                cli_override = request.query.get('cli') or None
                return web.json_response({
                    'commands': commands_for_session(runtime, sid, cli_override=cli_override),
                    'custom': runtime.commands.custom(),
                })
            return web.json_response({'commands': runtime.commands.list(), 'custom': runtime.commands.custom()})
        return web.json_response(runtime.commands.save(await request.json()), status=201)

    async def command(request):
        value = await request.json()
        if request.method == 'DELETE':
            runtime.commands.delete(request.match_info['slug'], value.get('revision'))
            return web.json_response({'status': 'deleted'})
        return web.json_response(runtime.commands.save(value, request.match_info['slug']))

    async def resolve(request):
        return web.json_response(runtime.commands.preview((await request.json()).get('prompt')))

    async def executor_status(request):
        from ..sandbox.claude_executor import ClaudeExecutor
        container = getattr(runtime.executor, 'container', None)
        if container is None:
            # Host mode không có container: trả lời được câu hỏi thay vì ném AttributeError.
            return web.json_response({'status': 'unavailable', 'reason': 'executor has no container (host mode)'})
        return web.json_response(await ClaudeExecutor(container).probe())

    async def skill(request):
        return web.json_response(runtime.catalog.read(request.match_info['skill']))

    async def readiness(request):
        sid = request.match_info['skill']
        # `catalog.items[sid]` raises KeyError for an unknown skill; the middleware now reports
        # that as a 500, which is the right answer for a bug and the wrong one for a typo in a
        # URL. Validate here so an unknown skill is the 404 the client can act on.
        if sid not in runtime.catalog.items:
            raise ApiError('SKILL_NOT_FOUND', f'skill {sid} is not in this harness catalog', 404)
        item = runtime.catalog.items[sid]
        if sid == 'claude-code':
            return await executor_status(request)
        if sid in {'codex', 'opencode'}:
            return web.json_response({'status': 'adapter_unavailable'})
        payload = runtime.catalog.read(sid)
        result = await runtime.executor.execute('__skill_readiness', {'basePath': payload['basePath'],
            'requirements': item['requirements'], 'platforms': item['platforms']}, 'skill-readiness')
        return web.json_response(result)

    return SimpleNamespace(
        health=health,
        catalog=catalog,
        runtime_info=runtime_info,
        skill_settings=skill_settings,
        owner_settings=owner_settings,
        commands=commands,
        command=command,
        resolve=resolve,
        executor_status=executor_status,
        skill=skill,
        readiness=readiness,
    )
