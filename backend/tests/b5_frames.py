"""The B5 chat stream contract, read from its one source: docs/evidence/b5/frames.schema.json.

A tiny validator for the schema's own small language (see its `language` key); the screen's twin is
frontend/src/hud/chat2/frameContract.mjs. Tests only: nothing here is imported by the app.

    kind_of(frame)                   -> the kind name ('text.conversation', 'drop', 'request.outcome', ...) or None
    problems(frame, mode='sender')   -> a list of plain problems; [] means the frame is in the contract
    message_kind(method, path, body) -> the screen message a call is, or None
"""
from __future__ import annotations

import json
import re
from pathlib import Path

SCHEMA_PATH = Path(__file__).resolve().parents[2] / 'docs' / 'evidence' / 'b5' / 'frames.schema.json'
SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding='utf-8'))
SERVER = SCHEMA['server_frames']
DURABLE = SCHEMA['durable_events']
MESSAGES = SCHEMA['screen_messages']


def language_problems(node, where: str = 'schema') -> list[str]:
    """Misuses of the schema's language: a `receiver_enum` on a field with no `enum` (the reader refuses to load)."""
    if isinstance(node, list):
        return [p for i, item in enumerate(node) for p in language_problems(item, f'{where}[{i}]')]
    if not isinstance(node, dict):
        return []
    misused = 'receiver_enum' in node and not isinstance(node.get('enum'), list)
    own = [f'{where}: receiver_enum without an enum'] if misused else []
    return own + [p for key, value in node.items() for p in language_problems(value, f'{where}.{key}')]


_MISUSED = language_problems({k: v for k, v in SCHEMA.items() if k != 'language'})  # `language` only describes
if _MISUSED:
    raise ValueError('frames.schema.json: ' + '; '.join(_MISUSED))

_TYPES = {
    'string': lambda v: isinstance(v, str),
    'integer': lambda v: isinstance(v, int) and not isinstance(v, bool),
    'number': lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    'boolean': lambda v: isinstance(v, bool),
    'object': lambda v: isinstance(v, dict),
    'array': lambda v: isinstance(v, list),
}


def _field(where: str, spec: dict, value, mode: str, out: list) -> None:
    if value is None:
        if not spec.get('nullable'):
            out.append(f'{where}: null not allowed')
        return
    kind = spec.get('type')
    if kind and not _TYPES[kind](value):
        out.append(f'{where}: not a {kind}')
        return
    if 'const' in spec and value != spec['const']:
        out.append(f'{where}: must be {spec["const"]!r}')
    if 'enum' in spec:
        # receiver_enum: values only the screen accepts (a live writer stores them; no sender may send them)
        allowed = spec['enum'] + (spec.get('receiver_enum', []) if mode == 'receiver' else [])
        if value not in allowed:
            out.append(f'{where}: {value!r} not one of {allowed}')
    if kind in ('integer', 'number'):
        if 'min' in spec and value < spec['min']:
            out.append(f'{where}: below {spec["min"]}')
        if 'max' in spec and value > spec['max']:
            out.append(f'{where}: above {spec["max"]}')
    if kind == 'string':  # len() counts code points, as the database's char_length (the schema's `length`)
        if len(value) < spec.get('minLength', 0):
            out.append(f'{where}: shorter than {spec["minLength"]}')
        if 'maxLength' in spec and len(value) > spec['maxLength']:
            out.append(f'{where}: longer than {spec["maxLength"]}')
    if kind == 'object' and 'fields' in spec:
        _object(where, spec['fields'], spec.get('extra', 'forbidden'), value, mode, out)
    if kind == 'array' and 'items' in spec:
        for i, item in enumerate(value):
            _field(f'{where}[{i}]', spec['items'], item, mode, out)


def _object(where: str, fields: dict, extra: str, value: dict, mode: str, out: list) -> None:
    for name, spec in fields.items():
        need = spec.get('required', False)
        if name not in value:
            if need is True or (need == 'sender' and mode == 'sender'):
                out.append(f'{where}.{name}: missing')
            continue
        _field(f'{where}.{name}', spec, value[name], mode, out)
    if extra == 'forbidden':
        for name in value:
            if name not in fields:
                out.append(f'{where}.{name}: not in the contract')


def kind_of(frame) -> str | None:
    if not isinstance(frame, dict):
        return None
    if isinstance(frame.get('seq'), int) and not isinstance(frame.get('seq'), bool):
        return frame.get('type') if frame.get('type') in DURABLE else None
    for name, spec in SERVER.items():
        ok = True
        for key, want in spec['match'].items():
            got = frame.get(key)
            if isinstance(want, list):
                ok = ok and got in want
            else:
                ok = ok and got == want
        if ok:
            return name
    return None


def problems(frame, mode: str = 'sender') -> list[str]:
    """[] when the frame (a server frame or a durable event) is in the contract for `mode` ('sender' or 'receiver')."""
    assert mode in ('sender', 'receiver')
    kind = kind_of(frame)
    if kind is None:
        return [f'not a frame of the contract: {str(frame)[:120]}']
    out: list[str] = []
    if kind in DURABLE:
        env = SCHEMA['durable_envelope']
        _object('event', env['fields'], env['extra'], frame, mode, out)
        spec = DURABLE[kind]
        if isinstance(frame.get('data'), dict):
            _object(f'{kind}.data', spec['data'], spec['extra'], frame['data'], mode, out)
        return out
    spec = SERVER[kind]
    _object(kind, spec['fields'], spec['extra'], frame, mode, out)
    return out


def _path_re(pattern: str) -> re.Pattern:
    out = re.escape(pattern)
    out = out.replace(re.escape('{int}'), r'\d+')
    out = re.sub(r'\\\{[a-z]+\\\}', r'[^/?]+', out)
    return re.compile('^' + out + '$')


def message_kind(method: str, path: str, body) -> str | None:
    """The screen message one call is (by method, path and body), or None."""
    for name, spec in MESSAGES.items():
        if spec['method'] != method or not _path_re(spec['path']).match(path):
            continue
        if spec['body'] is None:
            if body in (None, {}, ''):
                return name
            continue
        out: list[str] = []
        if isinstance(body, dict):
            _object(name, spec['body'], spec.get('extra', 'forbidden'), body, 'sender', out)
            if not out:
                return name
    return None


# ------------------------------------------------------------------ the routes' answers (B5-OUT1, `screen_answers`)

ORDER_RULES = SCHEMA['order_rules']
_SHAPES = ('writer started', 'writer alive', 'writer null', 'object', 'other')


def answer_problems(section, messages=None) -> list[str]:
    """Plain problems of a `screen_answers` section; the reader refuses to load a schema with any."""
    messages = MESSAGES if messages is None else messages
    if not isinstance(section, dict):
        return ['screen_answers: missing']
    events, statuses = section.get('events', []), section.get('statuses', [])
    fields, routes = section.get('reason_field', {}), section.get('routes', {})
    out: list[str] = []
    for route, spec in routes.items():
        at = f'screen_answers.{route}'
        if route not in messages:
            out.append(f'{at}: not a screen message')
        if fields.get(route) not in ('detail', 'code'):
            out.append(f'{at}: no reason_field')
        if not isinstance(spec, list):
            if not isinstance(spec, dict) or not isinstance(routes.get(spec.get('same_as')), list):
                out.append(f'{at}: same_as names no route with rows')
            continue
        seen: set[str] = set()
        for i, row in enumerate(spec):
            where, status = f'{at}[{i}]', row.get('status')
            numeric = isinstance(status, int) and not isinstance(status, bool) and 100 <= status <= 599
            if not numeric and status not in statuses:
                out.append(f'{where}: status {status}')
            if not isinstance(row.get('reason'), str) or not row.get('reason'):
                out.append(f'{where}: no reason')
            if status == '2xx' and row.get('reason') not in _SHAPES:
                out.append(f'{where}: a 2xx reason is a body shape')
            if row.get('event') not in events:
                out.append(f'{where}: event {row.get("event")}')
            if 'adopted' in row and row['adopted'] not in events:
                out.append(f'{where}: adopted {row["adopted"]}')
            key = f'{status} {row.get("reason")}'
            if key in seen:
                out.append(f'{where}: {key} twice')
            seen.add(key)
        for must in ('none any', 'other any', '2xx other'):
            if must not in seen:
                out.append(f'{at}: no row {must}')
    return out


_ANSWERS_WRONG = answer_problems(SCHEMA.get('screen_answers'))
if _ANSWERS_WRONG:
    raise ValueError('frames.schema.json: ' + '; '.join(_ANSWERS_WRONG))
SCREEN_ANSWERS = SCHEMA['screen_answers']


def answers_of(route: str) -> list[dict]:
    """The rows of one route, `same_as` followed."""
    spec = SCREEN_ANSWERS['routes'][route]
    return spec if isinstance(spec, list) else SCREEN_ANSWERS['routes'][spec['same_as']]


def listed(route: str, status, reason: str) -> bool:
    """The route's rows name this status with this exact reason."""
    return any(row['status'] == status and row['reason'] == reason for row in answers_of(route))
