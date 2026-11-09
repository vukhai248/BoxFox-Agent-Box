"""Exercise the fake harness CLI without importing the harness or starting any servers."""
from pathlib import Path
import subprocess
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / 'scripts' / 'dev-harness-fake.py'


def test_help_describes_direct_mode_and_fake_upstream():
    result = subprocess.run([sys.executable, str(SCRIPT), '--help'], capture_output=True, text=True,
                            timeout=20)
    assert result.returncode == 0
    assert '--model {scripted,direct}' in result.stdout
    assert '--fake-upstream PORT' in result.stdout


@pytest.mark.parametrize('flag', ['--port', '--fake-upstream'])
@pytest.mark.parametrize('port', [3100, 3101, 3102])
def test_real_stack_ports_are_rejected_before_startup(flag, port):
    result = subprocess.run([sys.executable, str(SCRIPT), flag, str(port)], capture_output=True,
                            text=True, timeout=20)
    assert result.returncode == 2
    assert 'refusing to bind a port of the real stack' in result.stderr
