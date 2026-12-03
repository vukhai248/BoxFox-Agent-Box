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
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time

try:
    from .at_mentions import prompt_resource_blocks
except ImportError:
    from at_mentions import prompt_resource_blocks

READ_KINDS = {'read', 'search', 'think', 'fetch'}



def capability_of(kind):
    """ACP tool kind → BoxFox capability (permission_table). Anything unknown counts as a shell command."""
    if kind == 'fetch':
        return 'network'
    if kind in READ_KINDS:
        return 'read'
    if kind in EDIT_KINDS or kind in ('delete', 'move'):
        return 'edit_project'
    return 'shell'


def command_of(call):
    """The shell command an ACP execute request carries (rawInput), or ''."""
    raw = call.get('rawInput') if isinstance(call.get('rawInput'), dict) else {}
    command = raw.get('command') or raw.get('cmd') or ''
    if isinstance(command, list):
        command = ' '.join(str(c) for c in command)
    return str(command)


def _table():
    try:
        from agentbox import permission_table
    except ImportError:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from agentbox import permission_table
    return permission_table


def _shell_allows(command, mode):
    """From Auto up the safe commands (tests, builds, read-only git) run; others only in Full."""
    table = _table()
    return table.shell_decision(command, mode) == table.ALLOW


def _table_allows(capability, mode):
    try:
        from agentbox import permission_table
    except ImportError:
        # The shim runs as a script: put the backend's src folder on the path.
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from agentbox import permission_table
    return permission_table.decide(capability, mode) == permission_table.ALLOW
EDIT_KINDS = {'edit'}
REQUEST_TIMEOUT = 120
MCP_READY_TIMEOUT = 20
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
        options = ({'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
                   if os.name == 'nt' else {'start_new_session': True})
        self.proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd, **options)
        self.next_id = 0
        self.waiting = {}
        self.replies = {}
        self.lock = threading.Lock()
        self.replaying = False
        self.suppress_all = False
        self.closed = threading.Event()
        try:
            threading.Thread(target=self._read, daemon=True).start()
            threading.Thread(target=self._drain_stderr, daemon=True).start()
        except BaseException:
            self.close()
            raise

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
                update = params.get('update')
                if isinstance(update, dict) and not self.suppress_all:
                    if not self.replaying or update.get('sessionUpdate') == 'available_commands_update':
                        emit({'type': 'update', 'update': update})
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
        # One table for every BoxFox feature (permission_table). The shim cannot show a card, so
        # anything the table would ask about is refused here.
        capability = capability_of(kind)
        if capability == 'shell' and kind == 'execute':
            allow = own or _shell_allows(command_of(call), mode)
        else:
            allow = own or _table_allows(capability, mode)
        emit({'type': 'permission', 'title': title[:200], 'kind': kind, 'allowed': allow})
        options = [o for o in params.get('options') or [] if isinstance(o, dict)]
        wanted = ('allow_once', 'allow_always') if allow else ('reject_once', 'reject_always')
        for want in wanted:
            for option in options:
                if option.get('kind') == want and option.get('optionId'):
                    return {'outcome': 'selected', 'optionId': option['optionId']}
        return {'outcome': 'cancelled'}

    def close(self):
        # Kill descendants before closing stdin: EOF can make the root exit
        # before Windows has enumerated the children still holding the cwd.
        if os.name == 'nt':
            taskkill = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'taskkill.exe'
            killed = False
            try:
                result = subprocess.run([str(taskkill), '/PID', str(self.proc.pid), '/T', '/F'],
                                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        creationflags=subprocess.CREATE_NO_WINDOW, timeout=3, check=False)
                killed = result.returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                pass
            if not killed:
                # The harness also runs where taskkill's system query is denied.
                if __package__:
                    from .process import _windows_kill_tree
                else:
                    from process import _windows_kill_tree
                _windows_kill_tree(self.proc.pid)
        else:
            try:
                # The group can outlive its leader; signal it even after exit.
                os.killpg(self.proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        try:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait(5)
        except (OSError, subprocess.TimeoutExpired):
            try:
                self.proc.kill()
                self.proc.wait(5)
            except (OSError, subprocess.TimeoutExpired):
                pass
        try:
            self.proc.stdin.close()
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
        reply = agent.request('session/set_config_option', {'sessionId': sid, 'configId': option['id'], 'value': model})
        # The levels belong to the chosen model: use the options the agent sent back after the
        # switch, not the default model's (OpenCode's free DeepSeek has no "medium").
        current = reply if isinstance(reply, dict) and reply.get('configOptions') else session
        level = _options(current, 'thought_level')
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


def utf8_stdio():
    """The runner writes and reads UTF-8; Windows pipes would default to the ANSI code page
    (cp1252 writes "—" as byte 0x97, which the runner cannot decode)."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')


def required_tools(servers):
    """Tools the BoxFox server must list before the turn is prompted. Canvas tools only when this turn has them."""
    required = {'todo_write', 'child_status'}
    for server in servers:
        if server.get('name') == 'boxfox' and any(
                e.get('name') == 'BOXFOX_CANVAS_TOOLS' and e.get('value') == '1' for e in server.get('env') or []):
            required.add('mock_edit')
    return required


def wait_for_mcp(agent, receipt, required=frozenset({'todo_write', 'child_status'})):
    """Only the server the agent actually asked for tools writes this per-attempt receipt."""
    deadline = time.monotonic() + MCP_READY_TIMEOUT
    while time.monotonic() < deadline:
        try:
            tools = json.loads(receipt.read_text(encoding='utf-8'))
            if isinstance(tools, list) and set(required) <= set(tools):
                return True
        except (OSError, ValueError, TypeError):
            pass
        if agent.closed.wait(.05) or agent.proc.poll() is not None:
            break
    return False


def list_levels(command, cwd):
    """`--levels`: the thought levels the agent offers for each model, read from its own config
    options (switching models sends no prompt, so this costs no tokens). One JSON line."""
    agent = Agent(command, cwd, {'mode': 'ask'})
    agent.replaying = True  # session updates are not output here
    agent.suppress_all = True
    try:
        agent.request('initialize', {
            'protocolVersion': 1,
            'clientCapabilities': {'fs': {'readTextFile': False, 'writeTextFile': False}, 'terminal': False},
            'clientInfo': {'name': 'boxfox', 'version': '1'},
        })
        session = agent.request('session/new', {'cwd': cwd, 'mcpServers': []})
        sid = session.get('sessionId')
        option = _options(session, 'model')
        models = [o.get('value') for o in (option or {}).get('options') or [] if isinstance(o, dict) and o.get('value')]
        levels = {}
        for model in models if option and sid else []:
            try:
                reply = agent.request('session/set_config_option', {'sessionId': sid, 'configId': option['id'], 'value': model})
            except RequestError:
                continue
            level = _options(reply if isinstance(reply, dict) and reply.get('configOptions') else {}, 'thought_level')
            levels[model] = [o.get('value') for o in (level or {}).get('options') or [] if isinstance(o, dict) and o.get('value')]
        emit({'type': 'levels', 'models': levels})
        return 0
    finally:
        agent.close()


def _prompt_blocks(prompt, cwd, embed=False):
    blocks = [{'type': 'text', 'text': prompt}]
    if isinstance(prompt, str) and not prompt.lstrip().startswith('/'):
        try:
            blocks.extend(prompt_resource_blocks(prompt, cwd, embed=embed))
        except Exception:
            pass
    return blocks


def main(argv):
    utf8_stdio()
    if '--levels' in argv and '--' in argv:
        return list_levels(argv[argv.index('--') + 1:], os.getcwd())
    if '--' not in argv:
        emit({'type': 'error', 'message': 'usage: acp_shim.py -- <agent command>'})
        return 2
    command = argv[argv.index('--') + 1:]
    config = json.loads(os.environ.get('BOXFOX_ACP') or '{}')
    servers = json.loads(os.environ.get('BOXFOX_ACP_MCP') or '[]')
    cwd = config.get('cwd') or os.getcwd()
    prompt = sys.stdin.read()
    agent = None
    stopping = False
    closing = False

    def stop(signum, frame):
        # Let finally close the agent's separate POSIX process group on Stop.
        nonlocal stopping
        stopping = True
        # Defer interruption until the constructor has published ownership;
        # a signal between Popen and assignment must not orphan the child.
        if agent is not None and not closing:
            raise SystemExit(1)

    previous_handler = signal.signal(signal.SIGTERM, stop)
    receipts = tempfile.TemporaryDirectory(prefix='boxfox-acp-')
    try:
        needs_mcp = any(s.get('name') == 'boxfox' for s in servers)
        capabilities = {}
        for attempt in range(2 if needs_mcp else 1):
            receipt = Path(receipts.name) / f'{attempt}.json'
            turn_servers = [dict(s) for s in servers]
            for server in turn_servers:
                if server.get('name') == 'boxfox':
                    server['env'] = [e for e in server.get('env', []) if e.get('name') != 'BOXFOX_ACP_MCP_READY'] + [
                        {'name': 'BOXFOX_ACP_MCP_READY', 'value': str(receipt)}]
            agent = Agent(command, cwd, config)
            if stopping:
                raise SystemExit(1)
            init = agent.request('initialize', {
                'protocolVersion': 1,
                'clientCapabilities': {'fs': {'readTextFile': False, 'writeTextFile': False}, 'terminal': False},
                'clientInfo': {'name': 'boxfox', 'version': '1'},
            })
            raw_capabilities = init.get('agentCapabilities') if isinstance(init, dict) else None
            capabilities = raw_capabilities if isinstance(raw_capabilities, dict) else {}
            session, sid = None, None
            resume = config.get('resume')
            if resume and capabilities.get('loadSession'):
                # Loading replays the conversation as updates: they are not this turn's output.
                agent.replaying = True
                try:
                    session = agent.request('session/load', {'sessionId': resume, 'cwd': cwd, 'mcpServers': turn_servers})
                    sid = resume
                except RequestError:
                    session = None
                finally:
                    agent.replaying = False
            if sid is None:
                session = agent.request('session/new', {'cwd': cwd, 'mcpServers': turn_servers})
                sid = session.get('sessionId')
            if not isinstance(sid, str) or not sid:
                raise RuntimeError('The agent did not start a session.')
            if config.get('model') and not choose_model(agent, sid, session or {}, config['model'], config.get('effort')):
                emit({'type': 'error', 'message': f"The agent does not offer the model {config['model']}."})
                return 1
            choose_mode(agent, sid, session or {}, config.get('mode', 'ask'))
            if not needs_mcp or wait_for_mcp(agent, receipt, required_tools(servers)):
                break
            if attempt == 1:
                raise RuntimeError('BoxFox MCP tools were not accepted after two session starts; the turn was not prompted.')
            agent.close()
            agent = None
        # Never persist a resume id from a session that did not accept its tools.
        emit({'type': 'session', 'sessionId': sid})
        if isinstance(session, dict) and isinstance(session.get('availableCommands'), list):
            emit({'type': 'update', 'update': {
                'sessionUpdate': 'available_commands_update',
                'availableCommands': session['availableCommands'],
            }})
        prompt_capabilities = capabilities.get('promptCapabilities')
        embed = bool(prompt_capabilities.get('embeddedContext')) if isinstance(prompt_capabilities, dict) else False
        reply = agent.request('session/prompt', {'sessionId': sid, 'prompt': _prompt_blocks(prompt, cwd, embed=embed)}, timeout=None)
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
        closing = True
        try:
            if agent is not None:
                agent.close()
        finally:
            receipts.cleanup()
            signal.signal(signal.SIGTERM, previous_handler)


if __name__ == '__main__':
    sys.exit(main(sys.argv))
