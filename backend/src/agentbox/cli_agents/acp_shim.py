"""Runs one BoxFox turn through an Agent Client Protocol (ACP) agent and prints JSON lines.

    python acp_shim.py -- <agent command> acp [agent flags]

The prompt comes on stdin. The turn's settings come in the environment:

    BOXFOX_ACP      {"cwd", "model", "effort", "resume", "mode", "allowTools": [...]}
    BOXFOX_ACP_MCP  [{"name", "command", "args", "env": [{"name", "value"}]}]   (optional)

ACP lets a client hand MCP servers to each session, so BoxFox's tools reach agents (Antigravity,
OpenCode 2) whose print modes take none, without touching their global configuration. The shim
answers the agent's permission requests by BoxFox's mode: "ask" allows reading only, "auto" also
file edits, "full-machine" everything; BoxFox's own tools are always allowed (BoxFox checks them
against the mode itself). A model the agent does not offer fails the turn instead of silently
running another model.

Output, one JSON object per line:

    {"type": "session", "sessionId"}
    {"type": "update", "update": <ACP session update>}
    {"type": "permission", "title", "kind", "allowed"}
    {"type": "done", "stopReason", "usage"?}
    {"type": "error", "message"}
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading

READ_KINDS = {'read', 'search', 'think', 'fetch'}
EDIT_KINDS = {'edit'}
REQUEST_TIMEOUT = 120
MODE_IDS = {'ask': ('plan',), 'auto': ('accept-edits', 'acceptEdits', 'build'), 'advance': ('accept-edits', 'acceptEdits', 'build'),
            'full-machine': ('auto', 'build', 'accept-edits')}

_out_lock = threading.Lock()


def emit(value):
    with _out_lock:
        sys.stdout.write(json.dumps(value, ensure_ascii=False) + '\n')
        sys.stdout.flush()


class Agent:
    def __init__(self, command, cwd, config):
        self.config = config
        self.proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd)
        self.next_id = 0
        self.waiting = {}
        self.replies = {}
        self.lock = threading.Lock()
        self.replaying = False
        self.closed = threading.Event()
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._drain_stderr, daemon=True).start()

    def _drain_stderr(self):
        # Agents log to stderr; pass a little through for diagnosis (the runner does not parse it).
        for line in self.proc.stderr:
            sys.stderr.write(line.decode('utf-8', errors='replace')[:500])

    def _send(self, message):
        data = (json.dumps(message) + '\n').encode('utf-8')
        try:
            self.proc.stdin.write(data)
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError):
            self.closed.set()

    def request(self, method, params, timeout=REQUEST_TIMEOUT):
        with self.lock:
            self.next_id += 1
            rid = self.next_id
            done = threading.Event()
            self.waiting[rid] = done
        self._send({'jsonrpc': '2.0', 'id': rid, 'method': method, 'params': params})
        while not done.wait(0.2):
            if self.closed.is_set() or self.proc.poll() is not None:
                raise RuntimeError(f'the agent stopped during {method}')
            if timeout is not None:
                timeout -= 0.2
                if timeout <= 0:
                    raise RuntimeError(f'the agent did not answer {method}')
        reply = self.replies.pop(rid)
        if 'error' in reply:
            error = reply['error'] if isinstance(reply['error'], dict) else {}
            raise RequestError(method, error.get('code'), str(error.get('message', ''))[:200])
        return reply.get('result') or {}

    def _read(self):
        for raw in self.proc.stdout:
            try:
                message = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(message, dict):
                continue
            if 'id' in message and ('result' in message or 'error' in message) and 'method' not in message:
                with self.lock:
                    done = self.waiting.pop(message['id'], None)
                if done is not None:
                    self.replies[message['id']] = message
                    done.set()
                continue
            method = message.get('method')
            params = message.get('params') if isinstance(message.get('params'), dict) else {}
            if method == 'session/update':
                if not self.replaying and isinstance(params.get('update'), dict):
                    emit({'type': 'update', 'update': params['update']})
            elif method == 'session/request_permission' and 'id' in message:
                self._send({'jsonrpc': '2.0', 'id': message['id'], 'result': {'outcome': self.decide(params)}})
            elif 'id' in message:
                # No client file system or terminal: the agent uses its own tools.
                self._send({'jsonrpc': '2.0', 'id': message['id'], 'error': {'code': -32601, 'message': 'Not supported by BoxFox'}})
        self.closed.set()

    def decide(self, params):
        call = params.get('toolCall') if isinstance(params.get('toolCall'), dict) else {}
        kind = str(call.get('kind') or 'other')
        title = str(call.get('title') or '')
        mode = self.config.get('mode', 'ask')
        allowed_tools = self.config.get('allowTools') or []
        own = any(name in title for name in allowed_tools)
        allow = (mode == 'full-machine' or own or kind in READ_KINDS
                 or (mode in ('auto', 'advance') and kind in EDIT_KINDS))
        emit({'type': 'permission', 'title': title[:200], 'kind': kind, 'allowed': allow})
        options = [o for o in params.get('options') or [] if isinstance(o, dict)]
        wanted = ('allow_once', 'allow_always') if allow else ('reject_once', 'reject_always')
        for want in wanted:
            for option in options:
                if option.get('kind') == want and option.get('optionId'):
                    return {'outcome': 'selected', 'optionId': option['optionId']}
        return {'outcome': 'cancelled'}

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.terminate()
            self.proc.wait(5)
        except Exception:
            try:
                self.proc.kill()
            except OSError:
                pass


class RequestError(RuntimeError):
    def __init__(self, method, code, message):
        super().__init__(f'{method} failed: {message}')
        self.method = method
        self.code = code


def _options(session, category):
    for option in session.get('configOptions') or []:
        if isinstance(option, dict) and option.get('category') == category:
            return option
    return None


def choose_model(agent, sid, session, model, effort):
    """Selects the model (and effort). False when the agent does not offer it."""
    available = [m.get('modelId') for m in (session.get('models') or {}).get('availableModels') or [] if isinstance(m, dict)]
    for candidate in ([f'{model}-{effort}'] if effort else []) + [model]:
        if candidate in available:
            agent.request('session/set_model', {'sessionId': sid, 'modelId': candidate})
            return True
    option = _options(session, 'model')
    values = [o.get('value') for o in (option or {}).get('options') or [] if isinstance(o, dict)]
    if option and model in values:
        agent.request('session/set_config_option', {'sessionId': sid, 'configId': option['id'], 'value': model})
        level = _options(session, 'thought_level')
        levels = [o.get('value') for o in (level or {}).get('options') or [] if isinstance(o, dict)]
        if effort and level and effort in levels:
            agent.request('session/set_config_option', {'sessionId': sid, 'configId': level['id'], 'value': effort})
        return True
    return False


def choose_mode(agent, sid, session, mode):
    modes = [m.get('id') for m in (session.get('modes') or {}).get('availableModes') or [] if isinstance(m, dict)]
    for wanted in MODE_IDS.get(mode, ()):
        if wanted in modes:
            try:
                agent.request('session/set_mode', {'sessionId': sid, 'modeId': wanted})
            except RequestError:
                pass
            return


def main(argv):
    if '--' not in argv:
        emit({'type': 'error', 'message': 'usage: acp_shim.py -- <agent command>'})
        return 2
    command = argv[argv.index('--') + 1:]
    config = json.loads(os.environ.get('BOXFOX_ACP') or '{}')
    servers = json.loads(os.environ.get('BOXFOX_ACP_MCP') or '[]')
    cwd = config.get('cwd') or os.getcwd()
    prompt = sys.stdin.read()
    agent = Agent(command, cwd, config)
    try:
        init = agent.request('initialize', {
            'protocolVersion': 1,
            'clientCapabilities': {'fs': {'readTextFile': False, 'writeTextFile': False}, 'terminal': False},
            'clientInfo': {'name': 'boxfox', 'version': '1'},
        })
        capabilities = init.get('agentCapabilities') or {}
        session, sid = None, None
        resume = config.get('resume')
        if resume and capabilities.get('loadSession'):
            # Loading replays the conversation as updates: they are not this turn's output.
            agent.replaying = True
            try:
                session = agent.request('session/load', {'sessionId': resume, 'cwd': cwd, 'mcpServers': servers})
                sid = resume
            except RequestError:
                session = None
            finally:
                agent.replaying = False
        if sid is None:
            session = agent.request('session/new', {'cwd': cwd, 'mcpServers': servers})
            sid = session.get('sessionId')
        if not isinstance(sid, str) or not sid:
            emit({'type': 'error', 'message': 'The agent did not start a session.'})
            return 1
        emit({'type': 'session', 'sessionId': sid})
        if config.get('model') and not choose_model(agent, sid, session or {}, config['model'], config.get('effort')):
            emit({'type': 'error', 'message': f"The agent does not offer the model {config['model']}."})
            return 1
        choose_mode(agent, sid, session or {}, config.get('mode', 'ask'))
        reply = agent.request('session/prompt', {'sessionId': sid, 'prompt': [{'type': 'text', 'text': prompt}]}, timeout=None)
        usage = reply.get('usage') or (reply.get('_meta') or {}).get('usage')
        emit({'type': 'done', 'stopReason': reply.get('stopReason'), **({'usage': usage} if isinstance(usage, dict) else {})})
        return 0
    except RequestError as error:
        emit({'type': 'error', 'message': str(error)})
        return 1
    except RuntimeError as error:
        emit({'type': 'error', 'message': str(error)})
        return 1
    finally:
        agent.close()


if __name__ == '__main__':
    sys.exit(main(sys.argv))
