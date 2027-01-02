"""Scoped readers for the structured profile of the active workspace."""

from __future__ import annotations

import json
from pathlib import Path

from services.locale_defaults import KNOWN_CURRENCIES


def _data(name):
    return json.loads(Path(__file__).with_name(name).read_text(encoding='utf-8'))


SCHEMA = _data('schema.json')
# a service may have a currency of its own; none: the business's currency
SCHEMA['services']['item']['fields']['currency']['options'] = sorted(KNOWN_CURRENCIES)
GROUPS = tuple(SCHEMA)
EMPTY = {group: [] if SCHEMA[group]['type'] == 'array' else {} for group in GROUPS}
TABLE = 'kalmex_business_profile'


def _valid(value, spec) -> bool:
    if value is None:
        return spec.get('nullable', False)
    kind = spec['type']
    if kind == 'string':
        return (isinstance(value, str) and '\0' not in value and spec['min'] <= len(value) <= spec['max']
                and (not spec['min'] or bool(value.strip())))
    if kind in ('number', 'integer'):
        if type(value) not in (int, float) or not spec['min'] <= value <= spec['max']:
            return False
        return kind == 'number' or value % spec['step'] == 0
    if kind == 'choice':
        return value in spec['options']
    if kind == 'object':
        fields = spec['fields']
        return (isinstance(value, dict) and all(key in value for key in spec.get('required', []))
                and all(key in fields and _valid(item, fields[key]) for key, item in value.items()))
    return (isinstance(value, list) and len(value) <= spec['max']
            and all(_valid(item, spec['item']) for item in value)
            and (not spec.get('unique') or len(set(value)) == len(value)))


def validate(patch: dict) -> None:
    for group, value in patch.items():
        if group not in SCHEMA or not _valid(value, SCHEMA[group]):
            raise ValueError(f'Invalid profile group: {group}')


IDENTITY = ('services', 'customers', 'tone')     # what the business block carries of the profile


def identity(client, workspace_id: str) -> dict:
    """The profile groups of the business's identity (IDENTITY), read with the caller's own client (the person's token
    in a request, the job's bound client in work), for the one business context (services/business_context.py). No
    row: every group empty."""
    rows = (client.table(TABLE).select(','.join(IDENTITY)).eq('user_id', str(workspace_id)).limit(1)
            .execute().data or [])
    row = rows[0] if rows else {}
    return {group: row.get(group) or EMPTY[group] for group in IDENTITY}


def _blank(value):
    if isinstance(value, dict):
        return all(_blank(v) for v in value.values())
    return value is None or isinstance(value, str) and not value.strip()


def prepare(patch, saved, origins):
    """Return a validated patch and positions of rejected rows in the compact draft.

    Lists are positional. A rejected edit retains its original stored row, even
    when an earlier sibling was removed. An invalid addition has no stored slot.
    """
    clean, issues = {}, []
    for group, values in patch.items():
        spec = SCHEMA.get(group)
        if not spec:
            raise ValueError
        if spec['type'] != 'array':
            if not isinstance(values, dict):
                raise ValueError
            clean[group] = {}
            for key, value in values.items():
                field = spec['fields'].get(key)
                if not field:
                    raise ValueError
                if field['type'] == 'array' and isinstance(value, list):
                    value = [v for v in value if not _blank(v)]
                if not _valid(value, field):
                    issues.append(dict(group=group, field=key))
                else:
                    clean[group][key] = value
            if not clean[group]:
                del clean[group]
            continue
        if not isinstance(values, list) or len(values) > spec['max']:
            raise ValueError
        previous = saved[group]
        positions = origins.get(group, list(range(len(values))))
        if not isinstance(positions, list) or len(positions) != len(values):
            raise ValueError
        rows = []
        compact = 0
        item = spec['item']
        for row, origin in zip(values, positions):
            if not isinstance(row, dict) or row.keys() - item['fields'].keys():
                raise ValueError
            if _blank(row):
                continue
            if _valid(row, item):
                rows.append(row)
            else:
                retained = type(origin) is int and 0 <= origin < len(previous)
                for field, rule in item['fields'].items():
                    if field in row or field in item['required']:
                        if not _valid(row.get(field), rule):
                            issues.append(dict(group=group, index=compact, field=field, retained=retained))
                if retained:
                    rows.append(previous[origin])
            compact += 1
        if rows != previous and (rows or not compact):
            clean[group] = rows
    validate(clean)
    return clean, issues
