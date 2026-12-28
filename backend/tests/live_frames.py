"""The live line's frame contract, read from its one source: docs/evidence/live/frames.schema.json.
Tests only: nothing here is imported by the app.

    problems(frame)   -> plain problems; [] means the frame is in the contract (a keepalive comment is not a frame)
    parse(text)       -> (frames, keepalive comments) of a server-sent event text
"""
from __future__ import annotations

import json
import re
from pathlib import Path

SCHEMA_PATH = Path(__file__).resolve().parents[2] / 'docs' / 'evidence' / 'live' / 'frames.schema.json'
SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding='utf-8'))
FRAMES = SCHEMA['frames']
UUID = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')


def _field(name: str, spec: dict, value) -> list[str]:
    if value is None:
        return [] if spec.get('nullable') else [f'{name}: null not allowed']
    kind = spec.get('type')
    if kind == 'integer' and (not isinstance(value, int) or isinstance(value, bool)):
        return [f'{name}: not an integer']
    if kind == 'string' and not isinstance(value, str):
        return [f'{name}: not a string']
    out = []
    if 'const' in spec and value != spec['const']:
        out.append(f'{name}: must be {spec["const"]!r}')
    if 'enum' in spec and value not in spec['enum']:
        out.append(f'{name}: {value!r} not one of {spec["enum"]}')
    if 'min' in spec and value < spec['min']:
        out.append(f'{name}: below {spec["min"]}')
    if spec.get('format') == 'uuid' and not UUID.match(value):
        out.append(f'{name}: not a uuid')
    return out


def problems(frame) -> list[str]:
    if not isinstance(frame, dict):
        return ['not an object']
    spec = FRAMES.get(frame.get('type'))
    if spec is None:
        return [f'type {frame.get("type")!r} is not a live frame']
    fields = spec['fields']
    out = [f'{k}: not in the contract (extra fields are forbidden)' for k in frame if k not in fields]
    for name, field in fields.items():
        if name not in frame:
            out.append(f'{name}: missing')
        else:
            out += _field(name, field, frame[name])
    return out


def parse(text: str) -> tuple[list[dict], int]:
    frames, comments = [], 0
    for block in text.split('\n\n'):
        lines = [x for x in block.split('\n') if x]
        if not lines:
            continue
        if all(x.startswith(':') for x in lines):
            comments += 1
            continue
        data = '\n'.join(x[5:].lstrip() for x in lines if x.startswith('data:'))
        if data:
            frames.append(json.loads(data))
    return frames, comments
