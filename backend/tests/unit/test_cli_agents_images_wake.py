import asyncio
import base64
import json
from pathlib import Path

import pytest

from agentbox.cli_agents.runner import CliAgentError
from test_cli_agents_runner import setup_runner


@pytest.mark.parametrize('mime,ext', [('png', 'png'), ('jpeg', 'jpg'), ('webp', 'webp'), ('gif', 'gif')])
def test_inline_image_saved_and_cli_prompt_contains_absolute_path(tmp_path, mime, ext):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, '''
import json,sys
prompt=sys.stdin.read()
print(json.dumps({'type':'result','subtype':'success','result':prompt}))
''')
        data = b'test image bytes'
        image = f'data:image/{mime};base64,' + base64.b64encode(data).decode()
        body = {'prompt': 'inspect screenshot', 'images': [image], 'route': {'cli': 'claude'}, 'invocationId': 'img'}
        try:
            await runner.submit(sid, body)
            await runtime.tasks[sid]
            files = list((tmp_path / 'attachments' / sid).glob('*'))
            assert len(files) == 1 and files[0].suffix == '.' + ext
            assert files[0].read_bytes() == data
            text = runtime.store.get(sid)['messages'][-1]['content']
            assert 'Attached images (open each with your image/file reading tool):\n- ' + str(files[0].resolve()) in text
            assert 'run_background' in text and 'wake_me' in text
            assert (await runner.submit(sid, body))['duplicate']
            assert len(list(files[0].parent.iterdir())) == 1
            with pytest.raises(CliAgentError, match='INVOCATION_CONFLICT'):
                await runner.submit(sid, {**body, 'images': [f'data:image/{mime};base64,eA==']})
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('images', [
    ['data:image/svg+xml;base64,PHN2Zz4='], ['data:image/png;base64,%%%'],
    'data:image/png;base64,eA==', [4], ['data:image/png;base64,' + 'A' * 700000],
    ['data:image/png;base64,eA=='] * 3,
    ['data:image/png;base64,' + 'A' * 410000] * 2,
])
def test_bad_images_refused_without_files_or_turn(tmp_path, images):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, 'raise AssertionError("no process")')
        try:
            with pytest.raises(CliAgentError, match='CLI_AGENT_ATTACHMENTS_UNSUPPORTED'):
                await runner.submit(sid, {'prompt': 'x', 'images': images, 'route': {'cli': 'claude'}})
            assert runtime.store.events(sid) == []
            assert not (tmp_path / 'attachments').exists()
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_other_attachment_types_still_refused(tmp_path):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, 'pass')
        try:
            for body in ({'image': 'x'}, {'attachments': [{'path': 'a.txt'}]}):
                with pytest.raises(CliAgentError, match='CLI_AGENT_ATTACHMENTS_UNSUPPORTED'):
                    await runner.submit(sid, {'prompt': 'x', 'route': {'cli': 'claude'}, **body})
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_missing_wake_event_at_turn_end(tmp_path):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, '''
import sys,json
sys.stdin.read()
print(json.dumps({'type':'result','subtype':'success','result':"I'll check back later"}))
''')
        try:
            await runner.submit(sid, {'prompt': 'build', 'route': {'cli': 'claude'}})
            await runtime.tasks[sid]
            missing = [e['data'] for e in runtime.store.events(sid) if e['type'] == 'wake_missing']
            assert len(missing) == 1 and missing[0]['text'] == "I'll check back later"
            assert missing[0]['turnId']
            await runner.submit(sid, {'prompt': 'try again'})
            runner.wakes.schedule(sid, 30, 'already scheduled')
            await runtime.tasks[sid]
            assert len([e for e in runtime.store.events(sid) if e['type'] == 'wake_missing']) == 1
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())


def test_stop_during_wake_discovery_cannot_start_turn(tmp_path):
    async def scenario():
        runner, runtime, sid = setup_runner(tmp_path, '''
import json,sys
sys.stdin.read()
print(json.dumps({'type':'result','subtype':'success','result':'done'}))
''')
        try:
            await runner.submit(sid, {'prompt': 'start', 'route': {'cli': 'claude'}})
            await runtime.tasks[sid]
            runner.wakes.schedule(sid, 30, 'race')
            command = runner.scanner.command
            async def discovery(cli):
                await runner.stop(sid)
                return await command(cli)
            runner.scanner.command = discovery
            await runner.wakes.deliver_due(now=10**12)
            assert len([e for e in runtime.store.events(sid) if e['type'] == 'user']) == 1
            assert not runner.wakes.pending(sid)
        finally:
            await runner.close()
            runtime.store.close()
    asyncio.run(scenario())
