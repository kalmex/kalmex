"""The one lookup over the registry (S18 - SYSTEM-DATA-LOOKUPS-DESIGN 3.5 to 3.8): the `look` tool's schema and
words, the slip check, the dispatch to the item's ONE read function, the result shape and the slip record.

    look.TOOL_SCHEMA, look.description()       the tool as the conversation role offers it (outcome.py)
    look.check(slip) -> None | {'refused': <field>, 'allowed': [...]}      pure: no database, nothing read
    look.run(slip, Context(...)) -> Looked      checked, then read with the caller's own client
    look.charge(client, ws, request_id)         the price mark of one request (`request.charged`), the same read
    look.shape(slip, body)                      the content and slip record of a read's body (run's own last step)
    look.basis(source)                          what an answer after a lookup stands on (outcome.basis_of)

A slip names one item (department.item), one operation (one, list, total, group) and only the details the item
allows (`of`, `period`, `filter`, `by`, `top`). A slip that fails the check is refused before anything is read
(`refused` names the field, `allowed` what that field may hold), so the model can correct it in its second round;
nothing is guessed. Nothing recorded is `recorded: false` with `why` (none, unavailable, open), never a row and never
0; a member asking about the owner's private chat gets the same `none` (DESIGN 3.6). `open`: the charges exist and
none is settled yet (services/registry/reads.py, the one rule of settled and open).

Figures by reference: with the turn's figure table in its Context, a result's money values are
written as references by code (services/agent/figures.py mark_look, by the kinds stores.json declares) before the
model reads them; every result is written by figures.dumps, so no text of a row can write a reference. The slip
record keeps the plain figures.
An item whose rows carry words its own writer did not check (`outside` in stores.json: work.items, whose title and
answer the work wrote) is outside content: its result is the same JSON as every result (so the truth check reads it by
its own `look:<item>` table, guard G11) with <, > and & escaped as the outside wrapper escapes them (a planted tag
closes nothing), its words say what it is (en.json), and the turn that reads it is tainted (`Looked.outside`, CONTRACT
18.18 K3, O1): the rule of the old board-item lookup, now the item's.

Language-neutral: keys and data (stores.json); the model's words are en.json; nothing here reads the person's words.
"""
from __future__ import annotations

import functools
import importlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping, Sequence
from zoneinfo import ZoneInfo

from services.agent import figures

HERE = Path(__file__).parent
SLIP_KEYS = ('item', 'op', 'of', 'period', 'filter', 'by', 'top')
TOP_MAX = 10
TEXT_MAX = 120


@lru_cache(maxsize=1)
def registry() -> dict:
    return json.loads((HERE / 'stores.json').read_text(encoding='utf-8'))


@lru_cache(maxsize=1)
def words() -> dict:
    return json.loads((HERE / 'en.json').read_text(encoding='utf-8'))


def items() -> dict:
    return registry()['items']


def askable() -> dict:
    """The items a slip may name: every item but those shown, not asked (`look` false: settings.region, carried in
    every message by the business context, registry design 2.6)."""
    return {k: v for k, v in items().items() if v.get('look', True) is not False}


def periods_of(item: Mapping) -> list[str]:
    name = item.get('periods')
    return list(registry()['periods'].get(name) or []) if name else []


def all_periods() -> list[str]:
    seen: list[str] = []
    for values in registry()['periods'].values():
        seen += [p for p in values if p not in seen]
    return seen


def schema() -> dict:
    """The tool's flat, closed input schema (DESIGN 3.5): the enums the provider validates; the per-item rules are
    `check`'s."""
    return {'type': 'object', 'properties': {
        'item': {'type': 'string', 'enum': list(askable())},
        'op': {'type': 'string', 'enum': list(registry()['ops'])},
        'of': {'type': 'string', 'description': 'one only: last, previous, a request number shown in this chat, '
                                                 "or a place in that item's own list (results.results)"},
        'period': {'type': 'string', 'enum': all_periods()},
        'filter': {'type': 'object', 'additionalProperties': {'type': 'string'},
                   # search words (results.results, chats.chats): their own closed kind (argument_kinds.json)
                   'properties': {'words': {'type': 'string'}}},
        'by': {'type': 'string'},
        'top': {'type': 'integer'}},
        'required': ['item', 'op'], 'additionalProperties': False}


def description() -> str:
    """The tree as the model reads it: the tool line, each department and its items with what a slip may name, and
    the rules. Static (the same for every business), so it stays in the cached prefix (DESIGN 2.4)."""
    w = words()
    lines = [w['tool']]
    for dept in registry()['departments']:
        lines.append(f"{dept}: {w['departments'][dept]}")
        for key, item in askable().items():
            if item['department'] != dept:
                continue
            spec = [f"ops {','.join(item['ops'])}"]
            if item.get('of'):
                spec.append(f"of {','.join(item['of'])}")
            if periods_of(item):
                spec.append(f"period {','.join(periods_of(item))}")
            if item.get('filter'):
                spec.append('filter ' + ','.join(f"{k}={'|'.join(v) if isinstance(v, list) else v}"
                                                 for k, v in item['filter'].items()))
            if item.get('by'):
                spec.append(f"by {','.join(item['by'])}")
            lines.append(f"- {key}: {w['items'][key]} ({'; '.join(spec)})")
    lines += [f'Rule: {r}' for r in w['rules']]
    return '\n'.join(lines)


# ------------------------------------------------------------------ the check (pure)

def _refuse(field_: str, allowed: Sequence) -> dict:
    return {'refused': field_, 'allowed': list(allowed)}


def _of_ok(value, item: Mapping) -> bool:
    allowed = item.get('of') or []
    if not isinstance(value, str):
        return False
    if value in ('last', 'previous'):
        return value in allowed
    numbered = 'request_number' in allowed or 'place' in allowed
    return numbered and value.isdigit() and 0 < int(value) < 10 ** 9


def _filter_ok(key: str, value, spec) -> bool:
    """A filter value by the form its item declares for that key (a list of values, or a form of
    services/ai/arguments.py FILTER_FORMS): the same rule the argument check of a look call applies."""
    from services.ai import arguments
    return isinstance(value, str) and len(value) <= TEXT_MAX and arguments.filter_value(spec, value) is not None


def check(slip) -> dict | None:
    """Every rule of a slip, before anything is read (DESIGN 3.5). None: the slip may be read; else the refusal."""
    if not isinstance(slip, Mapping):
        return _refuse('slip', SLIP_KEYS)
    for key in slip:
        if key not in SLIP_KEYS:
            # a key the item's own filter names, written beside the slip instead of inside `filter` (S18.311: `what`
            # for prices.outside): the refusal says where it goes, so the next round is right, not a second guess
            home = askable().get(slip.get('item')) if isinstance(slip.get('item'), str) else None
            if home is not None and key in (home.get('filter') or {}):
                return {**_refuse(str(key), SLIP_KEYS), 'put_inside': 'filter'}
            return _refuse(str(key), SLIP_KEYS)
    item = askable().get(slip.get('item')) if isinstance(slip.get('item'), str) else None
    if item is None:
        return _refuse('item', list(askable()))
    op = slip.get('op')
    if op not in item['ops']:
        return _refuse('op', item['ops'])
    if 'of' in slip:
        if op != 'one':
            return _refuse('of', [])
        if not _of_ok(slip['of'], item):
            return _refuse('of', item.get('of') or [])
    elif op == 'one' and item.get('of'):
        return _refuse('of', item['of'])
    if 'period' in slip:
        if op == 'one' or slip['period'] not in periods_of(item):
            return _refuse('period', [] if op == 'one' else periods_of(item))
    if 'filter' in slip:
        flt = slip['filter']
        allowed = item.get('filter') or {}
        if op == 'one' or not isinstance(flt, Mapping):
            return _refuse('filter', [] if op == 'one' else list(allowed))
        for key, value in flt.items():
            if key not in allowed:
                return _refuse('filter', list(allowed))
            if not _filter_ok(key, value, allowed[key]):
                return _refuse(f'filter.{key}', allowed[key] if isinstance(allowed[key], list) else [allowed[key]])
    if op == 'group':
        if slip.get('by') not in (item.get('by') or []):
            return _refuse('by', item.get('by') or [])
    elif 'by' in slip:
        return _refuse('by', [])
    if 'top' in slip:
        top = slip['top']
        if op != 'group':
            return _refuse('top', [])
        if isinstance(top, bool) or not isinstance(top, int) or not 1 <= top <= TOP_MAX:
            return _refuse('top', [1, TOP_MAX])
    return None


# ------------------------------------------------------------------ the dispatch

@dataclass
class Context:
    """Who reads and in which chat: the caller's own client and business, the chat's requests before this one (by
    their place, oldest first: (request id, number)), the reader (the conversation, or background work), and the
    turn's figure table the result's money is marked into (services/agent/figures.py; None: not marked); `work`: the
    chat's work items the board showed ((work item id, its stored number); `of` of work.items names one of them);
    `chat`: the asking chat (an item marked `chat` in stores.json reads about it: settings.models)."""
    client: Any
    workspace_id: str
    earlier: Sequence[tuple[str, int]] = ()
    reader: str = 'conversation'
    figures: Any = None
    work: Sequence[tuple[str, int]] = ()
    chat: str | None = None          # the asking chat, for an item whose read is about it (stores.json `chat`)
    deadline: float | None = None    # time.monotonic() when the lookup's wait ends: a paged read stops before it
    request: str | None = None       # the request being answered: its own open charge is not reported as open
    abilities: tuple = ()
    zone: str | None = None          # the business's clock: every time of the result is written in it


@dataclass
class Looked:
    """One slip's outcome: the content the model reads, whether it is a refusal (an error result), the slip record
    kept with the reply (`lookup.done`), whether the content is outside content (the turn that read it is tainted), and
    the keys of the actions it showed (the answer keeps them, never their words: the screen draws the list from them)."""
    content: str
    is_error: bool
    record: dict = field(default_factory=dict)
    outside: bool = False
    keys: tuple = ()
    unkept: int = 0          # how many more the read counted: in chats the person may not read, or past the list


def read_function(item: Mapping):
    module, _, name = str(item['read']).partition(':')
    path = 'services.' + module.removeprefix('services/').removesuffix('.py').replace('/', '.')
    return getattr(importlib.import_module(path), name)


def _request_of(of: str, earlier: Sequence[tuple[str, int]]):
    rows = sorted(earlier, key=lambda x: x[1])
    if of == 'last':
        return rows[-1] if rows else None
    if of == 'previous':
        return rows[-2] if len(rows) >= 2 else None
    return next((r for r in rows if int(r[1]) == int(of)), None)


def _args(slip: Mapping) -> dict:
    return {k: slip[k] for k in SLIP_KEYS[2:] if k in slip}


def read_seconds() -> float:
    """How long a paged read may take when its caller names no deadline: a share of the conversation's lookup time
    (services/brain/data/models.json conversation.deadlines.instant)."""
    conf = json.loads((HERE.parent / 'brain' / 'data' / 'models.json').read_text(encoding='utf-8'))
    return float(conf['conversation']['deadlines']['instant']) * READ_SHARE


READ_SHARE = 0.75        # of the lookup's time; the rest shapes the result and hands it back


def read(slip: Mapping, ctx: Context) -> dict:
    """The item's read for a checked slip, with the caller's own client: the body of the result (DESIGN 3.6)."""
    item = items()[slip['item']]
    if ctx.reader != 'conversation' and (item.get('privacy') != 'business' or not item.get('jobs')):
        return {'recorded': False, 'why': 'none'}          # DESIGN 3.7, ruling 5: no person item for work
    fn = read_function(item)
    if slip['item'] in ('work.items', 'results.results', 'chats.chats', 'actions.done'):
        fn = functools.partial(fn, for_model=True)
    if item.get('principal'):
        from services.auth import principal
        who = principal()
        if who is None or str(who.workspace_id) != ctx.workspace_id:
            return {'recorded': False, 'why': 'none'}
        fn = functools.partial(fn, who=who)
    if item.get('abilities'):
        fn = functools.partial(fn, abilities=ctx.abilities)
    if item.get('turn'):
        fn = functools.partial(fn, own_request=ctx.request)      # the answered request is known by id
    if item.get('paged'):
        # a read that pages through a store stops by the lookup's own time (CHECK-P2-FIX M-2), never after it
        import time
        until = ctx.deadline if ctx.deadline is not None else time.monotonic() + read_seconds()
        fn = functools.partial(fn, deadline=until)
    if slip['op'] == 'one' and 'place' in (item.get('of') or []):
        # a place in the item's own list, newest first (results.results: 1 is the newest the asker may read)
        return fn(ctx.client, ctx.workspace_id, 'one', place=1 if slip['of'] == 'last' else int(slip['of']))
    if slip['op'] == 'one' and item.get('of'):
        got = _request_of(slip['of'], ctx.earlier)
        if got is None:
            return {'recorded': False, 'why': 'none'}
        return fn(ctx.client, ctx.workspace_id, 'one', request=got[0], request_seq=got[1])
    if slip['op'] == 'one' and item.get('chat'):
        return fn(ctx.client, ctx.workspace_id, 'one', chat=ctx.chat)
    if slip['op'] == 'one':
        return fn(ctx.client, ctx.workspace_id, 'one')
    body = fn(ctx.client, ctx.workspace_id, slip['op'], period=slip.get('period'), filter=slip.get('filter'),
              by=slip.get('by'), top=slip.get('top'))
    if slip.get('period'):
        from services.registry.reads import period_days
        body = {**body, **period_days(ctx.client, ctx.workspace_id, slip['period'])}
    return body


def _figures(body: Mapping) -> dict:
    """The figures a result returned, for the slip record (what the screen and the truth check can name later)."""
    out: dict = {}
    row = body.get('row') or {}
    for k in ('request', 'number', 'place', 'state', 'cost_usd', 'total_usd', 'open', 'charges', 'budget_usd', 'spent_usd',
              'likely_usd', 'ceiling_usd', 'reached'):
        if k in row:
            out[k] = row[k]
    if row.get('models'):
        out['models'] = [m.get('model') for m in row['models']][:6]
    for k in ('value_usd', 'count', 'running', 'open', 'scope', 'cut'):
        if k in body:
            out[k] = body[k]
    if body.get('groups'):
        out['groups'] = [[g['key'], g['value_usd']] for g in body['groups'] if 'value_usd' in g][:TOP_MAX]
    if body.get('rows'):
        out['rows'] = len(body['rows'])
    return out


def run(slip, ctx: Context) -> Looked:
    """One slip: checked (a refusal reads nothing), read with the caller's own client, shaped, and recorded."""
    refused = check(slip)
    asked = _args(slip) if isinstance(slip, Mapping) else {}
    if refused is not None:
        record = {'item': str(slip.get('item') or '') if isinstance(slip, Mapping) else '',
                  'op': str(slip.get('op') or '') if isinstance(slip, Mapping) else '', 'asked': asked,
                  'recorded': False, 'refused': refused['refused']}
        return Looked(figures.dumps(refused, ensure_ascii=False), True, record)
    try:
        body = read(slip, ctx)
    except Exception:  # noqa: BLE001 - a failed read is never a figure (the deck's source_failing)
        body = {'recorded': False, 'why': 'unavailable'}
    return shape(slip, body, table=ctx.figures, zone=ctx.zone)


_INSTANT = re.compile(r'\d{4}-\d\d-\d\d[T ]\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d(?::?\d\d)?)')


def on_clock(value, zone: str | None):
    """Every moment of a record on the business's clock, without a zone suffix: the model repeats the hour it
    reads (14 Dec: "since 16:05" at 18:05). One place for every item of the lookup; other text is not touched."""
    if not zone:
        return value
    if isinstance(value, datetime):
        return value.astimezone(ZoneInfo(zone)).replace(tzinfo=None).isoformat(timespec='seconds') if value.tzinfo else value
    if isinstance(value, str):
        if not _INSTANT.fullmatch(value):
            return value
        try:
            return datetime.fromisoformat(value).astimezone(ZoneInfo(zone)).replace(tzinfo=None).isoformat(timespec='seconds')
        except ValueError:
            return value
    if isinstance(value, Mapping):
        return {k: on_clock(v, zone) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [on_clock(v, zone) for v in value]
    return value


def basis(source: str) -> str | None:
    """What an answer after a lookup stands on (the record's basis, outcome.basis_of): by the item a `look` read
    (`look:<item>`, stores.json `basis`), else nothing."""
    name = str(source or '')
    item = items().get(name.removeprefix('look:')) if name.startswith('look:') else None
    return (item or {}).get('basis')


def shape(slip: Mapping, body, table=None, zone: str | None = None) -> Looked:
    """A checked slip's read body as the model reads it (the envelope of DESIGN 3.6; for an `outside` item, escaped
    as outside content is) and its slip record. The run scripts' stand-ins build their results with this same function.
    `table`: the turn's figure table its money is marked into (S18 - FIGURES-F1; None: not marked)."""
    item = items()[slip['item']]
    asked = _args(slip)
    body = dict(body or {'recorded': False, 'why': 'none'})
    keys = tuple(body.pop('keys', ()))
    unkept = max(0, int(body.get('count') or 0) - len(keys)) if keys else 0
    body = on_clock(body, zone)
    # A reader may count only its visible rows. A partial scan cannot name the total.
    remaining = None
    if not body.get('searched') and 'count' in body and 'rows' in body:
        remaining = max(0, body['count'] - len(body['rows']))
    omitted = body.pop('omitted', remaining)
    limits = dict(item.get('limits') or {})
    result = {'item': slip['item'], 'op': slip['op'], 'asked': asked,
              **body, 'as_of': on_clock(datetime.now(timezone.utc).isoformat(timespec='seconds'), zone),
              'limits': {'rows_max': limits.get('rows'), 'back_days': limits.get('back_days'),
                         'cut': bool(body.get('cut'))}}
    result.pop('cut', None)
    record = {'item': slip['item'], 'op': slip['op'], 'asked': asked, 'recorded': bool(body.get('recorded')),
              **({'why': body['why']} if not body.get('recorded') and body.get('why') else {}),
              **({'searched': int(body['searched'])} if 'searched' in body else {}),
              'figures': _figures(body) if body.get('recorded') else {}}
    if table is not None and body.get('recorded'):
        # every amount of the result written as a reference by code before the model reads it,
        # among them a work's settled-ledger cost: the value from the ledger, shown only by
        # reference
        result = figures.mark_look(result, table)
    if slip['item'] in ('actions.done', 'work.open_items'):
        from services.agent.evidence import actions
        actions.mark(result)
    if keys and slip['item'] == 'actions.done':
        result['on_screen'] = words()['on_screen']
    preview = item.get('preview', {}).get(slip['op'])
    if body.get('recorded') and (body.get('cut') or preview):
        result['view'] = {'more': omitted if body.get('cut') else 0,
                          'omits': preview or 'additional rows',
                          'read': slip['item'] + (' one' if preview else ' ' + slip['op'])}
    if (body.get('row') or {}).get('omitted_characters'):
        result['view'] = {'more': body['row']['omitted_characters'], 'omits': 'answer characters',
                          'read': 'Open the full answer in the chat'}
    content = figures.dumps(result, ensure_ascii=False, default=str)
    prose_rows = body.get('rows') or [body.get('row') or {}]
    outside_result = item.get('outside') and any(row.get('title') or row.get('actions') or row.get('answer_text') for row in prose_rows)
    if outside_result:
        content = content.replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
        return Looked(content, False, record, outside=True, keys=keys, unkept=unkept)
    return Looked(content, False, record, keys=keys, unkept=unkept)


def charge(client, workspace_id: str, request_id: str) -> dict | None:
    """The price mark of one request (`request.charged`, the reply dot, GET /brain/v2/requests/{rid}/charge):
    costs.charges `one` for it, through the same read function the lookup uses, so the screen and the conversation
    cannot disagree. The read's own answer: `recorded` with the figures of its settled charges (`cost_usd` only when
    the reply's own part has one), or `recorded: false, why: open` while every charge is open (the dot's "not settled
    yet", never a 0). None: nothing recorded (or not this caller's to read)."""
    fn = read_function(items()['costs.charges'])
    got = fn(client, str(workspace_id), 'one', request=str(request_id))
    if got.get('recorded'):
        row = got['row']
        return {'recorded': True, **{k: row[k] for k in ('cost_usd', 'total_usd', 'basis') if k in row},
                'open': int(row['open']), 'charges': int(row['charges']), 'parts': row['parts'],
                'models': row['models']}
    if got.get('why') == 'open':
        return {'recorded': False, 'why': 'open', 'open': int(got['open'])}
    return None
