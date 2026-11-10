"""Restricted reviewer output-limit/timeout cleanup uses real offline Python processes."""
import asyncio
import sys

import pytest

from agentbox.cli_agents.adapters import get_adapter
from agentbox.cli_agents.review import reply
from agentbox.pull_requests import PrError


@pytest.mark.parametrize('stream', ['stdout', 'stderr'])
def test_review_output_limit_reaps_and_drains_child(tmp_path, monkeypatch, stream):
    script = tmp_path / 'flood-review.py'
    script.write_text('import sys,json\nsys.stdin.read()\n'
                      'line=json.dumps({"type":"result","subtype":"success","result":"x"*100})+"\\n"\n'
                      f'for _ in range(10000): sys.{stream}.write(line)\n')
    processes = []
    original = asyncio.create_subprocess_exec
    async def capture(*args, **kwargs):
        proc = await original(*args, **kwargs)
        if str(script) in args:
            processes.append(proc)
        return proc
    monkeypatch.setattr(asyncio, 'create_subprocess_exec', capture)
    async def scenario():
        with pytest.raises(PrError, match='REVIEW_OUTPUT_LIMIT'):
            await reply([sys.executable, str(script)], get_adapter('claude'), 'offline review', tmp_path,
                        route={'cli': 'claude'}, output_limit=1024)
        assert processes[0].returncode is not None
        assert processes[0].stdout.at_eof() and processes[0].stderr.at_eof()
    asyncio.run(scenario())
