"""Saved desktop workflows (CUA plan C5, "Save as workflow").

While an agent works, the bridge records each successful step of the message by WHAT it touched
(app, element role + name), never by coordinates. `desktop_save_workflow` stores those steps under a
name, with chosen values turned into `{{parameters}}`. `desktop_run_workflow` replays them without
a model; the first step that does not match stops the run and hands the rest back to the agent.

Stored as JSON in `<profile>/desktop-workflows/<name>.json`. Secrets are never stored: a
`fill_secret` step replays as "the owner types it again".
"""
from __future__ import annotations

import json
import re
from pathlib import Path

#: Step fields a workflow keeps (anything else from the turn is dropped).
STEP_FIELDS = ('do', 'app', 'role', 'name', 'value', 'keys', 'direction', 'args', 'label')
MAX_STEPS = 200
_NAME = re.compile(r'[^a-z0-9]+')
_PARAM = re.compile(r'\{\{([a-z][a-z0-9_]{0,39})\}\}')


class WorkflowError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def slug(name):
    value = _NAME.sub('-', str(name or '').strip().lower()).strip('-')[:60]
    if not value:
        raise WorkflowError('WORKFLOW_NAME', 'Give the workflow a name with letters or digits.')
    return value


def _folder(profile_dir):
    if not profile_dir:
        raise WorkflowError('WORKFLOW_UNAVAILABLE', 'Workflows need a BoxFox profile folder.')
    return Path(profile_dir) / 'desktop-workflows'


def record(turn, step):
    """Append one successful step to this message's recording."""
    steps = turn.setdefault('desktop_steps', [])
    if len(steps) < MAX_STEPS:
        steps.append({k: step[k] for k in STEP_FIELDS if step.get(k) not in (None, '', [])})


def save(profile_dir, name, steps, *, description='', params=None):
    """Store `steps`; every recorded value equal to a parameter's example becomes `{{param}}`."""
    if not steps:
        raise WorkflowError('WORKFLOW_EMPTY', 'Nothing to save yet: no desktop step succeeded in this message.')
    key = slug(name)
    examples = {}
    for param, example in (params or {}).items():
        pname = slug(param).replace('-', '_')
        if not re.match(r'^[a-z][a-z0-9_]{0,39}$', pname) or not isinstance(example, str) or not example:
            raise WorkflowError('WORKFLOW_PARAM', f'Parameter "{param}" needs a name and the example value used.')
        examples[pname] = example
    kept = []
    for step in steps:
        step = dict(step)
        for field in ('value', 'args'):
            if field == 'args' and isinstance(step.get('args'), list):
                step['args'] = [_parametrize(a, examples) for a in step['args']]
            elif isinstance(step.get(field), str):
                step[field] = _parametrize(step[field], examples)
        kept.append(step)
    data = {'name': key, 'description': str(description or '')[:300], 'params': sorted(examples), 'steps': kept}
    folder = _folder(profile_dir)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f'{key}.json').write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    return data


def _parametrize(text, examples):
    for pname, example in examples.items():
        text = text.replace(example, '{{' + pname + '}}')
    return text


def load(profile_dir, name):
    path = _folder(profile_dir) / f'{slug(name)}.json'
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        raise WorkflowError('WORKFLOW_NOT_FOUND', f'No saved workflow "{name}"; list them with desktop_workflows.')
    if not isinstance(data, dict) or not isinstance(data.get('steps'), list):
        raise WorkflowError('WORKFLOW_BROKEN', f'Workflow "{name}" cannot be read.')
    return data


def listing(profile_dir):
    folder = _folder(profile_dir)
    out = []
    for path in sorted(folder.glob('*.json')) if folder.is_dir() else []:
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            out.append({'name': data.get('name') or path.stem, 'description': data.get('description') or '',
                        'params': data.get('params') or [], 'steps': len(data.get('steps') or [])})
        except (OSError, ValueError):
            continue
    return out


def delete(profile_dir, name):
    path = _folder(profile_dir) / f'{slug(name)}.json'
    if not path.is_file():
        raise WorkflowError('WORKFLOW_NOT_FOUND', f'No saved workflow "{name}".')
    path.unlink()


def fill(step, values):
    """The step with `{{param}}` replaced; a missing value raises."""
    def sub(text):
        def one(match):
            if match.group(1) not in values:
                raise WorkflowError('WORKFLOW_PARAM_MISSING', f'Pass a value for "{match.group(1)}".')
            return str(values[match.group(1)])
        return _PARAM.sub(one, text)
    step = dict(step)
    if isinstance(step.get('value'), str):
        step['value'] = sub(step['value'])
    if isinstance(step.get('args'), list):
        step['args'] = [sub(a) if isinstance(a, str) else a for a in step['args']]
    return step
