"""Direct model providers for the harness (replaces the Node router; BACKEND-PLAN §2.4).

* ``types``     - provider types registry + reasoning parameter table;
* ``store``     - ``ProviderStore`` (``providers.json`` + encrypted key file in the harness data dir);
* ``protocols`` - OpenAI Chat Completions / Anthropic Messages request building and SSE assembly;
* ``client``    - ``ProviderClient``, drop-in for ``agent_core.runtime.RouterClient``.
"""
import os

GATEWAY_ENV = 'BOXFOX_MODEL_GATEWAY'
GATEWAYS = ('router', 'direct')


def model_gateway(env=None):
    """``'router'`` (default, old behaviour) or ``'direct'`` from ``BOXFOX_MODEL_GATEWAY``."""
    source = os.environ if env is None else env
    value = str(source.get(GATEWAY_ENV) or 'router').strip().lower()
    if value not in GATEWAYS:
        raise ValueError(f'{GATEWAY_ENV} must be "router" or "direct", not {value!r}')
    return value
