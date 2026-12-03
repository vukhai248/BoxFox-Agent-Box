from agentbox.cli_agents.runner import DIAG_LINE_MAX, _classify_cli_failure, _is_secret_line


def test_classify_cli_failure_uses_event_error_when_stderr_empty():
    err = _classify_cli_failure(
        'opencode',
        1,
        True,
        [],
        ['session/prompt failed: Authentication required: provider authentication required'],
    )
    assert err is not None
    assert err.code == 'CLI_AGENT_EXIT'
    assert err.message == (
        'CLI exited with code 1: session/prompt failed: Authentication required: '
        'provider authentication required'
    )
    assert 'Authentication required' in err.message


def test_classify_cli_failure_prefers_stderr_over_event_error():
    err = _classify_cli_failure(
        'opencode',
        1,
        True,
        ['fatal: permission denied on workspace'],
        ['session/prompt failed: Authentication required: provider authentication required'],
    )
    assert err is not None
    assert err.code == 'CLI_AGENT_EXIT'
    assert err.message == 'CLI exited with code 1: fatal: permission denied on workspace'


def test_classify_cli_failure_redacts_secret_event_error():
    secret_line = 'provider rejected bearer token sk-live-secret123'
    assert _is_secret_line(secret_line)
    err = _classify_cli_failure('opencode', 1, True, [], [secret_line])
    assert err is not None
    assert err.code == 'CLI_AGENT_EXIT'
    assert err.message == 'CLI exited with code 1.'
    assert 'sk-live-secret123' not in err.message


def test_classify_cli_failure_keeps_quota_classification_for_event_lines():
    err = _classify_cli_failure(
        'opencode',
        1,
        True,
        ['some stderr line'],
        ['HTTP 429: rate limit exceeded for model'],
    )
    assert err is not None
    assert err.code == 'CLI_AGENT_QUOTA'
    assert err.message == 'OpenCode is out of quota: HTTP 429: rate limit exceeded for model'


def test_classify_cli_failure_event_error_uses_last_safe_line_truncated():
    long_line = 'E' * (DIAG_LINE_MAX + 50)
    err = _classify_cli_failure(
        'opencode',
        2,
        True,
        [],
        ['earlier failure', long_line, 'Authorization: Bearer top-secret-token'],
    )
    assert err is not None
    assert err.code == 'CLI_AGENT_EXIT'
    assert err.message == f'CLI exited with code 2: {"E" * DIAG_LINE_MAX}'
