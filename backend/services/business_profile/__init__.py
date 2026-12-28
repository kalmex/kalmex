"""Scoped readers for the structured profile of the active workspace."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

from services.locale_defaults import KNOWN_CURRENCIES
from services.supabase_client import get_supabase
from services.usage.estimate import tokens_of


def _data(name):
    return json.loads(Path(__file__).with_name(name).read_text(encoding='utf-8'))


SCHEMA = _data('schema.json')
# a service may have a currency of its own; none: the business's currency
SCHEMA['services']['item']['fields']['currency']['options'] = sorted(KNOWN_CURRENCIES)
GROUPS = tuple(SCHEMA)
FIELDS = {
    path: group
    for group, spec in SCHEMA.items()
    for path in (group, *(f'{group}.{field}' for field in spec.get('fields', {})))
}
EMPTY = {group: [] if SCHEMA[group]['type'] == 'array' else {} for group in GROUPS}
TABLE = 'kalmex_business_profile'
SUGGESTIONS = 'kalmex_profile_suggestions'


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


def _fetch(workspace_id: str, columns: Iterable[str]) -> dict:
    return (get_supabase().table(TABLE).select(','.join(columns)).eq('user_id', workspace_id)
            .limit(1).execute().data or [{}])[0]


IDENTITY = ('services', 'customers', 'tone')     # what the business block carries of the profile


def identity(client, workspace_id: str) -> dict:
    """The profile groups of the business's identity (IDENTITY), read with the caller's own client (the person's token
    in a request, the job's bound client in work), for the one business context (services/business_context.py). No
    row: every group empty."""
    rows = (client.table(TABLE).select(','.join(IDENTITY)).eq('user_id', str(workspace_id)).limit(1)
            .execute().data or [])
    row = rows[0] if rows else {}
    return {group: row.get(group) or EMPTY[group] for group in IDENTITY}


def read(workspace_id: str, fields: Iterable[str]) -> dict:
    """Return precisely the requested groups or dotted field paths, in caller order."""
    names = tuple(dict.fromkeys(fields))
    unknown = set(names) - FIELDS.keys()
    if unknown:
        raise ValueError(f'Unknown profile fields: {", ".join(sorted(unknown))}')
    if not names:
        return {}
    row = _fetch(workspace_id, dict.fromkeys(FIELDS[name] for name in names))
    values = {}
    for name in names:
        group, _, field = name.partition('.')
        value = row.get(group, list() if isinstance(EMPTY[group], list) else {})
        values[name] = value.get(field) if field else value
    return values


def filled(value) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, dict):
        return any(map(filled, value.values()))
    if isinstance(value, list):
        return any(map(filled, value))
    return value is not None


def missing(workspace_id: str, fields: Iterable[str]) -> list[str]:
    return [name for name, value in read(workspace_id, fields).items() if not filled(value)]


def _money_for(workspace_id):
    from services import locale_format, workspace_settings

    settings = workspace_settings.load(workspace_id)
    return lambda amount, code=None: locale_format.format_money('rate', amount, code, settings=settings)


def _clean(value: str) -> str:
    return ' '.join(value.split())


def _named(name: str, value) -> str:
    label = name.replace('_', ' ').capitalize()
    if isinstance(value, list):
        return f'{label}: {", ".join(_clean(item) for item in value)}'
    if name in ('style', 'address'):
        value = value.capitalize()
    return f'{label}: {_clean(value)}'


def _lines(values: dict, workspace_id: str):
    money = None
    for path, value in values.items():
        if not filled(value):
            continue
        if path == 'services':
            for service in value:
                parts = [_clean(service['name'])]
                if filled(service.get('description')):
                    parts.append(_clean(service['description']))
                if service.get('price') is not None:
                    if money is None:
                        money = _money_for(workspace_id)
                    price = money(service['price'], service.get('currency'))
                    prefix = 'from ' if service.get('starting_price') == 'yes' else ''
                    parts.append(' '.join(filter(None, (prefix + price, service.get('price_unit')))))
                if service.get('price_unit') == 'per job' and service.get('job_time') is not None:
                    parts.append(f"usually {service['job_time']} {service.get('job_unit') or 'hours'}")
                if service.get('price_unit') == 'per session' and service.get('duration_minutes') is not None:
                    parts.append(f"{service['duration_minutes']} min")
                yield f'Service: {" | ".join(parts)}'
        elif isinstance(value, dict):
            for field, item in value.items():
                if field in SCHEMA[path]["fields"] and filled(item):
                    yield f'{path.capitalize()}: {_named(field, item)}'
        else:
            group, field = path.split('.')
            yield f'{group.capitalize()}: {_named(field, value)}'


def text_for(workspace_id: str, fields: Iterable[str], max_tokens: int = 800) -> str:
    """Take whole lines in caller order, keeping the estimate strictly below the budget."""
    lines = []
    for line in _lines(read(workspace_id, fields), workspace_id):
        if tokens_of('\n'.join([*lines, line])) >= max_tokens:
            break
        lines.append(line)
    return '\n'.join(lines)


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
