"""The registry's read functions: ONE read per item, and it is the read the
item's screen route uses, so a screen and the conversation cannot disagree.

Every read takes the caller's own client (`Record.client` in a request: the person's token; the job's bound client
in work) and nothing else reads the item's tables. No server key here: the guard (services/registry/guard.py G6)
refuses an import of `service_client`, `service_scope` or `bound_job` and a call of `get_supabase()` in this file.

    costs_charges(client, ws, 'one', request=<id>)             the cost and models of one request (turn:<id>)
    costs_charges(client, ws, 'list' | 'total' | 'group', period=..., filter=..., by=..., top=...)
    costs_charges(client, ws, 'summary')                       GET /usage (this month, as the Usage window shows it)
    costs_charges(client, ws, 'period', period=..., start=..., end=...)   GET /usage/period
    costs_charges(client, ws, 'rows', period=..., offset=..., limit=...)  GET /usage/ledger
    costs_cap(client, ws, 'one')                               the month cap, this month's spend (linked), reached
    work_items(client, ws, 'list' | 'total' | 'screen', ...)   work (see work_items)
    actions_done(client, ws, 'one' | 'list' | 'total' | 'screen', ...)   what Kalmex did (see actions_done)
    settings_region(client, ws)                                the business's Region and basics (the business context)
    settings_permissions(client, ws, 'one')                    What Kalmex may do: the pause and a mode per kind of action

A slip's result (`one`, `list`, `total`, `group`) is the registry's result shape (DESIGN 3.6) without its envelope
(services/registry/look.py adds item, op, asked, as_of and limits): `recorded` false with `why` (none, unavailable,
open) is never a figure, never 0.

Settled and open, one rule for every read (S18 - REGISTRY-SLICE-1-FIX, M1): a charge reserved and not settled yet
has no amount. A figure (`value_usd`, `cost_usd`, `total_usd`) is summed from settled charges only, and is there only
when at least one charge under it is settled; `count` is the number of those settled charges (S18.326: a figure and the
count beside it describe the same charges, so the Usage page's count and an answer's agree); the open ones are counted
beside it as `open` (per group and per part too). The open charge of the very request being answered (`own_request`,
known by the turn's request id, never by "the newest one") is neither counted nor reported as open: an answer never
names its own question as an unexplained open call. A request, period or selection whose charges are all open answers `recorded: false, why: open` with `open: n`:
no figure, never 0. The lookup, the price mark of a reply, its route and the truth check all get that from here. The screen views (`summary`, `period`, `rows`) return what their routes returned before
the registry existed, byte for byte (db/tests/test_registry_costs_rights.py, the before and after test).

Rights (DESIGN 3.7, Part 6 item 7): a total without a filter, or by feature, comes from the database's period
function, which gives owners and admins the business's figures and a member their readable sum: the Usage window's
own rule. Any other filter or group is summed from the rows the caller can read (`scope` readable).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from services import db_retry

PARTS = ('conversation', 'work')
LEDGER_FIELDS = ('id,provider,model,feature,specialist,build,optional,status,basis,estimate_usd,cost_usd,units,'
                 'attempt,reason,reserved_at,settled_at,request_ref')
ROW_FIELDS = 'id,provider,model,feature,specialist,status,basis,cost_usd,reserved_at,build'
PAGE = 1000
ROWS_MAX = 50


def _part(specialist) -> str:
    s = str(specialist or '')
    return s if s in PARTS else 'other'


def _bounds(client, workspace_id: str, period: str, start=None, end=None) -> dict:
    return (client.rpc('kalmex_usage_bounds', {'p_user': workspace_id, 'p_period': period,
                                               'p_start': start, 'p_end': end}).execute().data or [{}])[0]


def period_days(client, workspace_id: str, period: str) -> dict:
    """The first and the last moment of a period on the business's clock: an answer says "from 1 November",
    so the read says which days it covers, also when it found nothing."""
    from zoneinfo import ZoneInfo
    bounds = _bounds(client, workspace_id, period)
    if not bounds.get('starts_at') or not bounds.get('ends_at'):
        return {}
    try:
        zone = ZoneInfo(bounds.get('timezone') or 'UTC')
    except Exception:  # noqa: BLE001 - an unknown zone name: the business's clock is UTC (business_zone's rule)
        zone = timezone.utc
    start, end = (_when(bounds[k]).astimezone(zone) for k in ('starts_at', 'ends_at'))
    return {'starts_at': start.isoformat(), 'ends_at': (end - timedelta(seconds=1)).isoformat(),
            'timezone': bounds.get('timezone')}


def _period_figures(client, workspace_id: str, period: str, start=None, end=None) -> dict:
    return client.rpc('kalmex_usage_figures_v2', {'p_user': workspace_id, 'p_period': period, 'p_start': start,
                                               'p_end': end}).execute().data or {}


def _rows(client, workspace_id: str, bounds: dict, fields: str = ROW_FIELDS, *, open_only: bool = False) -> list[dict]:
    """Every ledger row of the window the caller can read (the ledger's own row rules), newest first; `open_only`:
    only the charges reserved and not settled yet."""
    rows: list[dict] = []
    while True:
        query = (client.table('kalmex_usage_ledger').select(fields).eq('user_id', str(workspace_id))
                 .gte('reserved_at', bounds['starts_at']).lt('reserved_at', bounds['ends_at']))
        if open_only:
            query = query.eq('status', 'reserved')
        page = (query.order('reserved_at', desc=True).order('id', desc=True)
                .range(len(rows), len(rows) + PAGE - 1).execute().data or [])
        rows += page
        if not page:
            return rows


def _matches(row: dict, flt: dict) -> bool:
    for key, want in (flt or {}).items():
        if key == 'part':
            if _part(row.get('specialist')) != want:
                return False
        elif ' '.join(str(row.get(key) or '').casefold().split()) != ' '.join(str(want).casefold().split()):
            return False
    return True


def _usd(value) -> Decimal:
    return Decimal(str(value)) if value is not None else Decimal(0)


def _zone_day(at: str, zone: str) -> str:
    from zoneinfo import ZoneInfo
    when = datetime.fromisoformat(str(at).replace('Z', '+00:00'))
    try:
        return when.astimezone(ZoneInfo(zone or 'UTC')).date().isoformat()
    except Exception:  # noqa: BLE001 - an unknown zone name: the business's clock is UTC (business_zone's rule)
        return when.date().isoformat()


def _none(why: str = 'none') -> dict:
    return {'recorded': False, 'why': why}


def _open(n: int) -> dict:
    """Charges that exist and are all reserved, none settled: no figure (never 0); `open` says how many."""
    return {'recorded': False, 'why': 'open', 'open': int(n)}


def _settled(row: dict) -> bool:
    """A charge with an amount (settled, or expired at its estimate); a reserved one has none (the ledger's own rule:
    reserved exactly when cost_usd is null)."""
    return row.get('cost_usd') is not None


def _tag(request) -> str:
    return f'turn:{request}' if request else ''


def _is_own(row: dict, tag: str) -> bool:
    """An open charge of the request being answered (its `build` tag): not settled, not another one's."""
    return bool(tag) and not _settled(row) and row.get('build') == tag


def _foreign_open(rows: list[dict], tag: str) -> int:
    """The open charges of a selection other than the answered request's own."""
    return sum(1 for r in rows if not _settled(r) and not _is_own(r, tag))


def _sum(rows: list[dict], tag: str = '') -> dict:
    """The figure of a selection of rows: the settled amounts summed (`value_usd`, only when one is settled), the
    settled charges counted (`count`) and the open ones beside them (`open`, only when there is one; not the
    answered request's own)."""
    settled = [r for r in rows if _settled(r)]
    n_open = _foreign_open(rows, tag)
    return {**({'value_usd': float(sum((_usd(r['cost_usd']) for r in settled), Decimal(0)))} if settled else {}),
            'count': len(settled), **({'open': n_open} if n_open else {})}


def _own_open(client, workspace_id: str, period: str, tag: str) -> dict[str, int]:
    """The open charges of the answered request per feature, inside the period (the period figures count them in
    `calls`; the database's own function cannot tell them apart, and the Usage page is not touched)."""
    if not tag:
        return {}
    bounds = _bounds(client, workspace_id, period)
    out: dict[str, int] = {}
    for r in _rows(client, workspace_id, bounds, ROW_FIELDS, open_only=True):
        if r.get('build') == tag:
            out[_key(r.get('feature'))] = out.get(_key(r.get('feature')), 0) + 1
    return out


def _key(value) -> str:
    return str(value or '')


def _open_by_feature(client, workspace_id: str, period: str, figures: dict) -> dict[str, int]:
    """The open charges per feature over the same rows the period figures count: the business's for owners and
    admins (kalmex_usage_open_charges, as kalmex_usage_business_figures_v2), the caller's readable rows for a member
    (as kalmex_usage_figures_v2)."""
    if figures.get('scope') == 'business':
        got = client.rpc('kalmex_usage_open_charges', {'p_user': workspace_id, 'p_period': period, 'p_start': None,
                                                       'p_end': None}).execute().data or {}
        return {_key(g.get('feature')): int(g.get('open') or 0) for g in got.get('by_feature') or []}
    out: dict[str, int] = {}
    for r in _rows(client, workspace_id, _bounds(client, workspace_id, period), open_only=True):
        out[_key(r.get('feature'))] = out.get(_key(r.get('feature')), 0) + 1
    return out


def _feature_figure(g: dict, opened: dict[str, int], own: dict[str, int] | None = None) -> dict:
    """One feature of the period figures (they sum settled amounts and count every charge): its sum only when one of
    its charges is settled, its settled charges counted, its open charges beside it (not the answered request's)."""
    key = _key(g.get('feature'))
    calls, n_open = int(g.get('calls') or 0), opened.get(key, 0)
    shown = n_open - min((own or {}).get(key, 0), n_open)
    return {**({'value_usd': float(_usd(g.get('cost_usd')))} if calls > n_open else {}), 'count': calls - n_open,
            **({'open': shown} if shown else {})}


# ------------------------------------------------------------------ costs.charges

def _named(model) -> dict:
    """The name people read for a model, beside its code (catalog.label): an answer says "Claude Haiku 5.5"."""
    from services.ai import catalog
    name = catalog.label(str(model or ''))
    return {'label': name} if name else {}


def _one(client, workspace_id: str, request: str | None, request_seq=None) -> dict:
    from services.usage import ledger
    if not request:
        return _none()
    got = ledger.request_cost(client, workspace_id, str(request))
    if not got.get('recorded'):
        return _none()                    # nothing under the tag, or a tag this caller may not read: the same answer
    if got['open'] >= got['charges']:
        return _open(got['open'])         # every charge reserved, none settled: no cost yet, never 0
    parts = {p['part']: p for p in got.get('parts') or []}
    own = parts.get('conversation')
    cost = own.get('cost_usd') if own else got['total_usd']      # the reply's own part; none while it is all open

    def amount(x: dict) -> dict:
        return {'cost_usd': x['cost_usd']} if 'cost_usd' in x else {}
    row = {**({'cost_usd': cost} if cost is not None else {}), 'total_usd': got['total_usd'],
           'basis': got['basis'], 'open': got['open'], 'charges': got['charges'],
           'parts': [{'part': _part(p['part']), **amount(p), 'open': p['open']} for p in got.get('parts') or []],
           'models': [{'part': _part(m['part']), 'provider': m['provider'], 'model': m['model'],
                       **_named(m['model']), **amount(m),
                       **({'open': m['open']} if m.get('open') else {})} for m in got.get('models') or []]}
    if request_seq is not None:
        row = {'request': int(request_seq), **row}
    return {'recorded': True, 'row': row}


def _total(client, workspace_id: str, period: str, flt: dict, tag: str = '') -> dict:
    flt = dict(flt or {})
    if set(flt) <= {'feature'}:
        figures = _period_figures(client, workspace_id, period)
        scope = 'business' if figures.get('scope') == 'business' else 'readable'
        groups = figures.get('by_feature') or []
        if flt:
            want = ' '.join(str(flt['feature']).casefold().split())
            groups = [g for g in groups if ' '.join(str(g.get('feature') or '').casefold().split()) == want]
        count = sum(int(g.get('calls') or 0) for g in groups)
        if not count:
            return _none()
        opened = _open_by_feature(client, workspace_id, period, figures)
        n_open = sum(opened.get(_key(g.get('feature')), 0) for g in groups)
        own = _own_open(client, workspace_id, period, tag)
        shown = n_open - min(sum(own.get(_key(g.get('feature')), 0) for g in groups), n_open)
        if n_open >= count:
            return _open(shown)
        value = sum((_usd(g.get('cost_usd')) for g in groups), Decimal(0)) if flt else _usd(figures.get('spent_usd'))
        return {'recorded': True, 'scope': scope, 'period': period, 'timezone': figures.get('timezone'),
                'value_usd': float(value), 'count': count - n_open, **({'open': shown} if shown else {})}
    bounds = _bounds(client, workspace_id, period)
    rows = [r for r in _rows(client, workspace_id, bounds) if _matches(r, flt)]
    if not rows:
        return _none()
    if not any(_settled(r) for r in rows):
        return _open(_foreign_open(rows, tag))
    return {'recorded': True, 'scope': 'readable', 'period': period, 'timezone': bounds.get('timezone'),
            **_sum(rows, tag)}


def _group(client, workspace_id: str, period: str, flt: dict, by: str, top: int, tag: str = '') -> dict:
    flt = dict(flt or {})
    if by == 'feature' and not flt:
        figures = _period_figures(client, workspace_id, period)
        found = [g for g in figures.get('by_feature') or [] if g.get('calls')]
        if not found:
            return _none()
        opened = _open_by_feature(client, workspace_id, period, figures)
        own = _own_open(client, workspace_id, period, tag)
        return _grouped([{'key': _key(g.get('feature')), **_feature_figure(g, opened, own)} for g in found], top, by,
                        scope='business' if figures.get('scope') == 'business' else 'readable', period=period,
                        timezone=figures.get('timezone'))
    bounds = _bounds(client, workspace_id, period)
    zone = bounds.get('timezone') or 'UTC'
    rows = [r for r in _rows(client, workspace_id, bounds) if _matches(r, flt)]
    if not rows:
        return _none()

    def key(r: dict) -> str:
        if by == 'day':
            return _zone_day(r['reserved_at'], zone)
        if by == 'month':
            return _zone_day(r['reserved_at'], zone)[:7]
        if by == 'part':
            return _part(r.get('specialist'))
        return str(r.get(by) or '')
    out: dict[str, list] = {}
    for r in rows:
        out.setdefault(key(r), []).append(r)
    return _grouped([{'key': k, **_sum(v, tag)} for k, v in out.items()], top, by, scope='readable', period=period,
                    timezone=zone)


def _grouped(groups: list[dict], top: int, by: str, **head) -> dict:
    """Groups as a result: by day or month in time order, else the largest settled figure first and the groups whose
    charges are all open after them; `open` counts the open charges of every group. Every group open: no figure."""
    n_open = sum(g.get('open', 0) for g in groups)
    if not any('value_usd' in g for g in groups):
        return _open(n_open)
    groups.sort(key=(lambda g: g['key']) if by in ('day', 'month')
                else (lambda g: ('value_usd' not in g, -g.get('value_usd', 0), g['key'])))
    if by == 'model':
        groups = [{**g, **_named(g['key'])} for g in groups]
    return {'recorded': True, **head, 'groups': groups[:top], 'cut': len(groups) > top, 'omitted': max(0, len(groups) - top),
            **({'open': n_open} if n_open else {})}


def _list(client, workspace_id: str, period: str, flt: dict, limit: int = ROWS_MAX, tag: str = '') -> dict:
    bounds = _bounds(client, workspace_id, period)
    rows = [r for r in _rows(client, workspace_id, bounds) if _matches(r, flt) and not _is_own(r, tag)]
    if not rows:
        return _none()
    shown = [{'at': r.get('reserved_at'), 'provider': r.get('provider'), 'model': r.get('model'),
              **_named(r.get('model')), 'part': _part(r.get('specialist')), 'feature': r.get('feature'), 'basis': r.get('basis') or None,
              **({'cost_usd': float(_usd(r['cost_usd']))} if r.get('cost_usd') is not None else {'open': 1})}
             for r in rows[:limit]]
    return {'recorded': True, 'scope': 'readable', 'period': period, 'timezone': bounds.get('timezone'),
            'rows': shown, 'omitted': max(0, len(rows) - limit), 'count': sum(1 for r in rows if _settled(r)),
            **({'open': _foreign_open(rows, tag)} if _foreign_open(rows, tag) else {}), 'cut': len(rows) > limit}


def _of_chat(client, workspace_id: str, chat: str, tag: str = '') -> dict:
    """What one chat cost so far: every charge of its messages and of its background jobs that the caller can read."""
    tags: list[str] = []
    for table, kind in (('kalmex_requests', 'turn'), ('kalmex_mind_jobs', 'mind')):
        at = 0
        while True:
            page = (client.table(table).select('id').eq('user_id', workspace_id).eq('conversation_id', chat).order('id')
                    .range(at, at + PAGE - 1).execute().data or [])
            if not page:
                break
            tags += [f"{kind}:{r['id']}" for r in page]
            at += len(page)
    rows: list[dict] = []
    for start in range(0, len(tags), 100):
        at = 0
        while True:
            page = (client.table('kalmex_usage_ledger').select('id,build,cost_usd').eq('user_id', workspace_id)
                    .in_('build', tags[start:start + 100]).order('id').range(at, at + PAGE - 1).execute().data or [])
            if not page:
                break
            rows += page
            at += len(page)
    if not rows:
        return _none()
    if not any(_settled(r) for r in rows):
        return _open(_foreign_open(rows, tag))
    return {'recorded': True, 'scope': 'readable', **_sum(rows, tag)}


def costs_charges(client, workspace_id: str, op: str, *, request: str | None = None, request_seq=None,
                  period: str | None = None, start=None, end=None, filter: dict | None = None, by: str | None = None,
                  top: int | None = None, offset: int = 0, limit: int = 30,
                  own_request: str | None = None, chat: str | None = None):
    """The ONE read of the usage ledger's charges (costs.charges): the conversation's `look`, the reply's price mark
    (`request.charged`, GET /brain/v2/requests/{rid}/charge), the Usage window's routes and what one chat cost so far
    (op `chat`: its messages and the background jobs asked for in it) all call it."""
    from services.usage import ledger
    ws = str(workspace_id)
    if op == 'one':
        return _one(client, ws, request, request_seq)
    if op == 'chat':
        return _of_chat(client, ws, str(chat), _tag(own_request))
    if op == 'total':
        return _total(client, ws, period or 'this_month', filter or {}, _tag(own_request))
    if op == 'group':
        return _group(client, ws, period or 'this_month', filter or {}, str(by), int(top or 10), _tag(own_request))
    if op == 'list':
        return _list(client, ws, period or 'this_month', filter or {}, tag=_tag(own_request))
    if op == 'summary':
        # GET /usage: this month; a member gets only the charges they can read, never a figure that adds up a
        # colleague's private work
        got = ledger.summary(ws, client=client)
        if isinstance(got, dict) and not ledger.business_figures(got):
            got = {**got, **ledger.readable_summary(client, ws, str(got.get('period')))}
        return got
    if op == 'period':
        # GET /usage/period: the window's figures (the business's for owners and admins) and this month's summary
        figures = _period_figures(client, ws, period or 'this_month', start, end)
        return {**figures, 'current_month': ledger.summary(ws, client=client)}
    if op == 'rows':
        # GET /usage/ledger: every charge of the window the caller can read, newest first, each tag shown only to a
        # caller who can read what it names
        query = client.table('kalmex_usage_ledger').select(LEDGER_FIELDS).eq('user_id', ws)
        if period:
            dates = _bounds(client, ws, period, start, end)
            query = query.gte('reserved_at', dates['starts_at']).lt('reserved_at', dates['ends_at'])
        rows = (query.order('reserved_at', desc=True).order('id', desc=True)
                .range(offset, offset + limit).execute().data or [])
        shown = ledger.shown(client, ws, rows[:limit])
        # a charge leads to the message it was made for, where the caller may read that chat
        from services.registry.action_doors import messages_of
        asked = {r['id']: r['build'].partition(':')[2] for r in shown if str(r.get('build') or '').startswith('turn:')}
        places = messages_of(client, ws, asked.values())
        return [{**r, 'message': places[asked[r['id']]]} if asked.get(r['id']) in places else r for r in shown], len(rows) > limit
    raise ValueError(f'costs.charges has no operation {op}')


# ------------------------------------------------------------------ costs.cap

def costs_cap(client, workspace_id: str, op: str = 'one') -> dict:
    """The month cap of the business (kalmex_spend_caps through the summary function: every member reads the cap and
    whether it is reached), with this month's spend linked from its home item, costs.charges (one home, DESIGN 2.3)."""
    from services.usage import ledger
    if op != 'one':
        raise ValueError(f'costs.cap has no operation {op}')
    got = ledger.summary(str(workspace_id), client=client)
    if not isinstance(got, dict) or got.get('cap_usd') is None:
        return _none()
    row = {'budget_usd': float(got['cap_usd']), 'cap_is_default': bool(got.get('cap_is_default')),
           'reached': bool(got.get('cap_reached')), 'month': got.get('period')}
    spent = costs_charges(client, workspace_id, 'total', period='this_month')
    if spent.get('recorded'):
        row['spent_usd'] = spent['value_usd']
    return {'recorded': True, 'row': row}


# ------------------------------------------------------------------ work.items

def _work_states(group: str) -> tuple:
    """The item states of one group of the slip's `state` filter (stores.json work.items `states`: data, not code)."""
    from services.registry.look import items
    return tuple((items()['work.items'].get('states') or {}).get(group) or ())


def _work_unavailable(exc):
    # PostgREST can carry the outage as a database code instead of an HTTP timeout.
    return db_retry.is_away(exc) or getattr(exc, 'code', None) in (
        '57014', 'PGRST000', 'PGRST001', 'PGRST002', 'PGRST003')


def open_items(client, workspace_id: str, op: str, *, own_request=None, **_):
    """The same live items the reminder sees, without its delivery rules or current-chat exclusion."""
    if own_request:
        rows = client.rpc('kalmex_open_item_lookup', {
            'p_user': workspace_id, 'p_request': own_request,
        }).execute().data
    elif op == 'screen':
        # Count each waiting card, including several asked in one message. The
        # Action log and model still group their history by request.
        rows = client.rpc('kalmex_open_items', {'p_user': workspace_id}).execute().data
    else:
        rows = _actions_read(client, workspace_id, {}, True, limit=0)['attention']
    return {'recorded': True, 'count': len(rows), 'rows': rows[:200], 'cut': len(rows) > 200,
            **({'keys': [r.get('request_id') or r['id'] for r in rows[:200]]} if own_request else {})}


def work_items(client, workspace_id: str, op: str, *, filter: dict | None = None, person: str | None = None, for_model=False, **_):
    from services.auth import principal
    from services.mind import jobs
    who = principal()
    viewer = person if op == 'screen' else (who.person_id if who else None)
    states = _work_states((filter or {}).get('state'))
    try:
        got = jobs.on_screen(client, str(workspace_id), viewer, states=states or None,
                             limit=0 if op == 'total' else ROWS_MAX)
    except Exception as exc:
        if op == 'screen' and _work_unavailable(exc):
            return {'unavailable': ['items']}
        raise
    counts, rows = got['counts'], got['rows']
    count = sum(n for state, n in counts.items() if not states or state in states)
    if op == 'screen':
        waiting = counts.get('waiting_approval', 0)
        return {'items': rows, 'running': counts.get('running', 0) + waiting,
                'waiting_approval': waiting, 'cut': count > len(rows), 'scope': 'person'}
    if op == 'total':
        return {'recorded': True, 'scope': 'person', 'count': count}
    if op == 'list':
        fields = ('title', 'state', 'kind', 'cost_usd')
        return {'recorded': True, 'scope': 'person', 'count': count, 'cut': count > len(rows),
                'rows': [{k: r[k] for k in fields if k in r} for r in rows]}
    raise ValueError(f'work.items has no operation {op}')


# ------------------------------------------------------------------ actions.done
#
# What Kalmex did for the business, in one read: the chat's `look`, the Action log window and the home screen's three
# lines all call actions_done, so their numbers are one number. The database function kalmex_actions_registry_v4 lists what
# changed something (a receipt of a kind that acts, a draft saved outside Kalmex, an approval refused or waiting, a piece
# of background work) once, with the one rule of who may read its words (a member: the chats they may read; an owner or
# admin: the business, the others' private rows blind: time, outcome and cost, never words). The outcome of a row is never
# decided there: a receipt or a card is read by services/agent/receipts.py `told`, the one reader of outcomes; a piece of
# work by its state (stores.json work.items `states`). Reads, answers and drafts kept inside Kalmex are no actions.

ACTION_GROUPS = ('done', 'waiting', 'failed', 'not_confirmed', 'rejected', 'expired', 'stopped', 'blocked', 'mixed')
ACTIONS_CAP = 5000          # rows one read looks at; past it the answer says `cut`, never "nothing recorded"
ACTION_PAGE = 30            # rows of one page of the Action log window
NEEDS_YOU = ('pending', 'waiting_approval', 'waiting_info')       # states that wait for the person who asked


def _card_of(a: dict | None) -> dict | None:
    """The approval card of a row as `told` reads it, from the database's projection (never its words)."""
    if not a:
        return None
    from services.chat_approvals import card_state
    return {'kind': a.get('kind'), 'state': card_state(a.get('status'), a.get('expires_at'), a.get('decided_at')),
            **({'result': {'outcome': a['said']}} if a.get('said') else {}),
            **({'error_code': a['code']} if a.get('code') else {})}


def _action_says(r: dict) -> tuple[str, str]:
    """(outcome, state) of one row: a receipt or a card by `told`, a piece of work by its state."""
    from services.agent import receipts as rc
    src = r.get('src')
    if src in ('event', 'output'):
        return ('failed', 'rejected') if r['status'] == 'rejected' else ('done', 'done')
    if src == 'work':
        state = str(r.get('state') or '')
        if state == 'done':
            return 'done', 'done'
        if state in _work_states('finished'):
            return 'failed', state                  # failed, or stopped before it finished
        return 'waiting', ('running' if state in _work_states('working') else state)
    if src == 'approval':
        said = rc.told(approval=_card_of(r))
        return said.outcome, said.state
    turn = None
    if r.get('turn'):
        from services.chat_history import turn_state
        turn = turn_state(r['turn'])
    said = rc.told({'kind': r.get('kind'), 'status': r.get('status'), 'detail': r.get('detail') or {},
                    'approval_id': True if r.get('has_approval') else None,
                    'job_id': True if r.get('has_job') else None}, _card_of(r.get('approval')), turn)
    return said.outcome, said.state


def _action_row(r: dict, person: str | None) -> dict:
    """One action as every reader gets it. A row the caller may not read the words of (`words` false: another
    person's private chat seen by an owner or admin, or a forgotten line read for the model) carries its time, outcome
    and cost only: no title, kind, person, chat or id."""
    from services.agent.receipts import display_end
    outcome, state = _action_says(r)
    if r.get('src') == 'receipt' and not r.get('status') and not r.get('approval'):
        outcome, state = 'unknown', 'unknown'
    outcome, group = display_end(outcome, state)
    cost = r.get('cost') or {}
    row = {'at': r.get('at'), 'outcome': outcome, 'state': state, 'group': group,
           'readable': bool(r.get('words')),
           **({'cost_usd': float(_usd(cost['cost_usd']))} if cost.get('cost_usd') is not None else {}),
           **({'open': int(cost['open'])} if cost.get('open') else {})}
    if r.get('src') == 'work' and r.get('finished_at'):
        row['finished'] = r['finished_at']
    if not row['readable']:
        return row
    mine = person is not None and str(r.get('author_id') or '') == str(person)
    src = r.get('src')
    if src == 'event':
        from services.brain.words import words
        title, action, kind, allowed = words('work.event.' + r['kind']), None, r['kind'], None
    elif src == 'work':
        title, action, kind, allowed = r.get('title'), None, 'work', None
    elif src == 'approval':
        # the card is titled by its kind of action; what it was about stands in its content
        title, action, kind = ': '.join(str(r[k]) for k in ('title', 'what') if r.get(k)), None, 'approval'
        allowed = None
    elif src == 'output':
        title, action, kind, allowed = r.get('summary'), None, r.get('kind'), None      # a result needs no permission
    else:
        from services.agent.saved import what_only
        title, action, kind = what_only(r.get('summary')) or r.get('action'), r.get('action'), r.get('kind')
        by = (r.get('allowed_by') or {}).get('by') if isinstance(r.get('allowed_by'), dict) else None
        allowed = str(by) if by else 'not recorded'
    from services.agent import figures
    from services.registry.action_doors import TITLE_MAX
    row.update({'kind': kind, 'title': figures.cut(str(title or ''), TITLE_MAX),
                **({'action': str(action)} if action else {}), 'mine': mine,
                **({'allowed_by': allowed} if allowed and row['group'] == 'done' else {}),
                'needs_you': bool(mine and r.get('attention', state in NEEDS_YOU))})
    tool = (r.get('detail') or {}).get('tool')
    row.update({'id': f"{src}:{r.get('id')}", 'key': str(r.get('key') or ''), 'chat': str(r.get('conversation_id') or ''),
                'request': str(r.get('request_id') or ''), 'asked_by': str(r.get('author_id') or ''),
                **({'tool': str(tool)} if tool else {}),
                **({'work': str(work)} if (work := r.get('id') if src == 'work' else r.get('work_item_id')) else {})})
    return row


# what only a screen's buttons need: never in what the model reads
ROW_IDS = ('id', 'key', 'chat', 'request', 'asked_by', 'tool', 'work')


def _without_ids(row: dict) -> dict:
    return {k: [_without_ids(a) for a in v] if k == 'actions' else v for k, v in row.items() if k not in ROW_IDS}


def _requests(items, person, *, keep_work_id=False, work_links=None):
    from services.agent.receipts import request_end
    grouped = {}
    for index, item in enumerate(items):
        # Unlinked legacy records stand alone. A parked worker is represented
        # by its card until the worker wakes up.
        grouped.setdefault(item.get('ordinal', ('single', index)), []).append(item)
    for batch in grouped.values():
        work = next((item for item in batch if item['src'] == 'work'), None)
        children = [_action_row(item, person) for item in batch if item['src'] != 'work']
        if not children:
            if work and not (work.get('waiting_for') == 'action' and work.get('state') == 'waiting_approval'):
                yield _action_row(work, person)
            continue
        parent = _action_row(work, person) if work else None
        if not parent and len(children) == 1:
            yield children[0]
            continue
        row = dict(parent or children[0])
        end = request_end(children)
        # Stopping work also closes its pending card as expired. Keep the
        # person's stop as the request end, with that card in its detail.
        if (not parent or parent['state'] == 'done' or end['group'] == 'not_confirmed'
                or (parent['state'] == 'waiting_approval' and work.get('waiting_for') == 'action')
                or (parent['state'] == 'failed' and end['group'] != 'done')):
            row.update({k: end[k] for k in ('state', 'group', 'outcome')})
        row['at'] = batch[0]['at']
        if row['readable']:
            parent_wait = work and work.get('waiting_for') != 'action' and row.get('needs_you')
            row['needs_you'] = bool(parent_wait or any(a.get('needs_you') for a in children))
            if messages := [item['mail_result'] for item in reversed(batch) if item.get('mail_result')]:
                row['mail_results'] = messages
            row.pop('allowed_by', None)
            if len(children) == 1 and children[0]['readable'] and row['state'] == children[0]['state']:
                child = children[0]
                if not keep_work_id:
                    if work_links is not None and parent:
                        work_links[child['id']] = parent['id']
                    row['id'] = child['id']
                row.update({k: child[k] for k in ('title', 'kind', 'action', 'allowed_by', 'mine', 'tool') if k in child})
            else:
                row['actions'] = children
        charges = ([parent] if parent else []) + children
        costs = [a['cost_usd'] for a in charges if 'cost_usd' in a]
        if costs:
            row['cost_usd'] = float(sum(_usd(v) for v in costs))
        if opened := sum(a.get('open', 0) for a in charges):
            row['open'] = opened
        yield row


def _actions_read(client, workspace_id: str, bounds: dict, for_model: bool, work_ids=None, *, limit=ACTIONS_CAP,
                  keys=None) -> dict:
    from services.chat_approvals import ACTION_ERRORS
    return client.rpc('kalmex_actions_registry_v4', {
        'p_user': workspace_id, 'p_from': bounds.get('starts_at'), 'p_to': bounds.get('ends_at'),
        'p_work_ids': work_ids, 'p_keys': keys, 'p_limit': limit, 'p_error_codes': ACTION_ERRORS, 'p_for_model': bool(for_model),
    }).execute().data or {'scope': 'readable', 'count': 0, 'cut': False, 'items': []}


def actions_done(client, workspace_id: str, op: str, *, who=None, person: str | None = None, period: str | None = None,
                 filter: dict | None = None, for_model=False, limit: int | None = None, offset: int = 0,
                 since: str | None = None, result_visits=None, keys=None, folded: bool = True, **_):
    """The ONE read of what Kalmex did (actions.done): the conversation's `look`, the Action log window
    (GET /background/actions) and the home screen's lines all call it, with the caller's own client.

        actions_done(client, ws, 'one')                      the newest action
        actions_done(client, ws, 'list' | 'total', period=..., filter={'outcome': done|waiting|failed|not_confirmed})
        actions_done(client, ws, 'screen', who=..., limit=30, offset=..., filter=..., since=<iso>)
            the window's page of lines (action_doors.fold: rows of one kind and end on one day are one line), each row
            with what it leads to and what this person may do with it now, the counts of every outcome (the filter
            buttons) and the home lines' three numbers (`needs_you`, `finished_since`, `failed_since`)
        actions_done(client, ws, 'screen', who=..., keys=[...], folded=False)
            these rows as they are now: an opened line, the list under an answer, a row after a press. A key the person
            may not read, or whose row is gone, gives nothing

    `list`, `one` and `total` also give `keys`: which rows were meant, for the record beside the answer (look.shape takes
    them out before the model reads the result).

    A period is the business's own day or month (usage's periods, kalmex_usage_bounds), as costs counts it. A count is
    a count over a read that succeeded: 0 is a count, not a missing record. `counts` always hold every outcome of the
    period, whatever the filter, so the buttons of the window and the answer of the chat give the same numbers."""
    ws = str(workspace_id)
    person = person or (str(who.person_id) if who is not None else None)
    bounds = _bounds(client, ws, period) if period else {}
    from services.registry import action_doors
    from services.registry.action_doors import words_of_rows
    got = _actions_read(client, ws, bounds, for_model, keys=keys)
    work_links = {}
    rows = list(_requests(got.get('items') or [], person, work_links=work_links))
    counts = {g: 0 for g in ACTION_GROUPS[:4]}
    for row in rows:
        counts[row['group']] = counts.get(row['group'], 0) + 1
    want = (filter or {}).get('outcome')
    chosen = ([r for r in rows if r.get('needs_you')] if want == 'attention'
              else [r for r in rows if not want or r['group'] == want])
    head = {'recorded': True, 'scope': got.get('scope'), 'count': len(chosen), 'counts': counts,
            'needs_you': sum(1 for r in rows if r.get('needs_you')),
            'cut': bool(got.get('cut'))}
    if got.get('attention') is not None:
        head['needs_you'] = len(got['attention'])
    if op in ('one', 'list', 'total'):
        shown = chosen[:1 if op == 'one' else limit or ROWS_MAX]
        meant = {'keys': [r['key'] for r in shown if r.get('key')]}
        if op == 'total':
            return {**head, **meant}
        if not shown:
            return {'recorded': False, 'why': 'cut', 'cut': True} if op == 'list' and head['cut'] else _none()
        words_of_rows(client, ws, shown)
        action_doors.name_facts(client, ws, shown)
        shown = [_without_ids(r) for r in shown]
        if op == 'one':
            return {'recorded': True, 'row': shown[0], **meant}
        return {**head, **meant, 'rows': shown, 'omitted': None if head['cut'] else len(chosen) - len(shown),
                'cut': head['cut'] or len(chosen) > len(shown)}
    if op == 'screen':
        if folded and limit != 0:
            zone = _bounds(client, ws, 'today').get('timezone') if len(chosen) > 1 else None
            chosen = action_doors.fold(chosen, lambda at: _zone_day(at, zone))
        size = len(chosen) if keys is not None else max(0, min(int(ACTION_PAGE if limit is None else limit), 100))
        start = max(0, int(offset or 0))
        page = chosen[start:start + size]
        single = [r for r in page if 'fold' not in r]
        words_of_rows(client, ws, single)
        action_doors.open_doors(client, ws, single, person)
        seen = _when(since)
        # the home lines: only the person's own, read from these rows (no count of their own): what waits for their
        # answer now, their work that finished since they last looked, their work that failed since
        # Match the parent work before grouping can substitute a child receipt id.
        # Keep all the log rows and totals, including their actual finish times.
        mine = [r for r in rows if r.get('mine')]
        after = [r for r in mine if r.get('finished') and seen is not None and (_when(r['finished']) or seen) > seen]

        def unread(row):
            work = work_links.get(row['id'], row['id'])
            stamp = (result_visits or {}).get(work.removeprefix('work:'))
            return type(stamp) not in (int, float) or stamp != _when(row['finished']).timestamp()

        from services.mind import jobs
        ended, failed = jobs.news(client, ws, person, seen) if keys is None else (0, 0)
        return {**head, 'rows': page, 'next_offset': start + size if start + size < len(chosen) else None,
                'finished_since': ended + sum(1 for r in after if r['group'] == 'done' and unread(r)),
                'failed_since': failed + sum(1 for r in after if r['state'] == 'failed')}
    raise ValueError(f'actions.done has no operation {op}')


# ------------------------------------------------------------------ results.results and chats.chats (2.20 part 2)
#
# Private data (each person's chats are private, S13): both reads are the History screen's own functions
# (services/chat_history.py: list_results, result, list_threads), called with the caller's own client, so the row
# rules of kalmex_result_list (a security-invoker view over kalmex_chat_results) and of kalmex_chat_page decide what
# exists for the asker. A place (`of`) counts only rows the asker may read, so a gap never shows that a private row
# exists. Nothing here names the asker: no "mine", and no read for anyone but the client's own person.

PAGE_ROWS = 50          # one page of the History screen's own read (its largest page)
SCAN_MAX = 2000         # the most rows one slip reads through; past it the answer is `cut`, never "nothing recorded"


def _when(value) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')) if value else None
    except ValueError:
        return None


def _within(value, bounds: dict | None) -> bool:
    if bounds is None:
        return True
    at, lo, hi = _when(value), _when(bounds.get('starts_at')), _when(bounds.get('ends_at'))
    return at is not None and lo is not None and hi is not None and lo <= at < hi


def _older(value, bounds: dict | None) -> bool:
    """A row older than the period's start: every row after it (newest first) is older too."""
    if bounds is None:
        return False
    at, lo = _when(value), _when(bounds.get('starts_at'))
    return at is not None and lo is not None and at < lo


def _words_in(text: str, words) -> bool:
    """Every word of the slip's `words` filter is in the text (case folded; any language)."""
    hay = str(text or '').casefold()
    return all(w in hay for w in str(words or '').casefold().split())


SCAN_MARGIN = 0.25      # seconds a paged read keeps for its last page in flight and the result's shaping


def _scan(page, *, when: str, texts=(), bounds=None, words=None, place: int | None = None,
          deadline: float | None = None) -> dict:
    """Every row the asker may read, newest first, read page by page through the screen's own read (`page(offset)` ->
    (rows, next offset or None)), each with its `place` (1 = newest) among ALL of them: the filter runs here over the
    whole store, never over a window (CHECK-P2 M-1). It stops at the end, at the period's start (rows are newest
    first), at the `place` asked for, or after SCAN_MAX rows; `all` says whether every row was looked at, so a miss
    in a cut search is said as cut, never as nothing recorded."""
    import time
    kept, offset, n, slowest = [], 0, 0, 0.0
    while offset is not None and n < SCAN_MAX:
        # out of the lookup's time (CHECK-P2-FIX M-2): what was read is the answer; the next page must fit in what is
        # left with room for the shaping, judged by the slowest page so far
        if deadline is not None and n and time.monotonic() + max(SCAN_MARGIN, 1.5 * slowest) > deadline:
            break
        t = time.monotonic()
        rows, offset = page(offset)
        slowest = max(slowest, time.monotonic() - t)
        for row in rows:
            n += 1
            row = {'place': n, **row}
            if place is not None:
                if n == place:
                    return {'kept': [row], 'all': True, 'n': n}
                continue
            if _older(row.get(when), bounds):
                return {'kept': kept, 'all': True, 'n': n}
            if _within(row.get(when), bounds) and (
                    not words or _words_in(' '.join(str(row.get(k) or '') for k in texts), words)):
                kept.append(row)
    return {'kept': kept, 'all': offset is None, 'n': n}


def _cut(scan: dict) -> dict:
    """A miss in a read that did not reach every row: how many of the newest it read, never "nothing recorded"."""
    return {'recorded': False, 'why': 'cut', 'cut': True, 'searched': scan['n']}


def _listed(scan: dict, shown) -> dict:
    kept = scan['kept']
    if not kept:
        return _none() if scan['all'] else _cut(scan)
    return {'recorded': True, 'count': len(kept), 'cut': len(kept) > ROWS_MAX or not scan['all'],
            **({} if scan['all'] else {'searched': scan['n']}),
            'rows': [shown(r) for r in kept[:ROWS_MAX]]}


def _results_page(client, ws: str, *, for_model=False):
    from services import chat_history as history

    def page(offset: int):
        got = history.list_results(client, ws, None, offset=offset, limit=PAGE_ROWS)
        rows = got['results']
        if for_model:
            from services.brain.model_feed import visible_ids
            results = visible_ids(client, ws, 'result', (r['id'] for r in rows))
            chats = visible_ids(client, ws, 'chat', (r.get('conversation_id') for r in rows))
            rows = [dict(r, conversation_title=r.get('conversation_title') if r.get('conversation_id') in chats else None)
                    for r in rows
                    if r['id'] in results]
        return rows, got.get('next_offset')
    return page


def _result_row(r: dict) -> dict:
    return {'place': r['place'], 'title': r.get('report_title') or r.get('title'), 'kind': r.get('kind'),
            'made': r.get('completed_at'), 'chat': r.get('conversation_title'), 'shared': bool(r.get('shared')),
            'preview': r.get('preview')}


def results_results(client, workspace_id: str, op: str, *, place: int | None = None, period: str | None = None,
                    filter: dict | None = None, deadline: float | None = None, for_model=False, **_) -> dict:
    """The ONE read of what Kalmex made (results.results): the saved results the asker may read, newest first, as the
    History screen's Results list shows them (GET /history/results), and one of them reopened as the screen reopens it
    (GET /history/results/{rid}: its whole answer, model and cost).

        results_results(client, ws, 'list', period=..., filter={'words': ...})   rows with their `place` (1 = newest)
        results_results(client, ws, 'one', place=<n>)                           the result at that place, its answer

    A result's title and answer were written by the work that made it: the item is outside content (stores.json)."""
    from services import chat_history as history
    ws = str(workspace_id)
    if op == 'list':
        bounds = _bounds(client, ws, period) if period else None
        scan = _scan(_results_page(client, ws, for_model=for_model), when='completed_at', texts=('title', 'report_title', 'preview'),
                     bounds=bounds, words=(filter or {}).get('words'), deadline=deadline)
        return _listed(scan, _result_row)
    if op != 'one':
        raise ValueError(f'results.results has no operation {op}')
    if int(place or 0) < 1:
        return _none()
    scan = _scan(_results_page(client, ws, for_model=for_model), when='completed_at', place=int(place), deadline=deadline)
    if not scan['kept']:
        return _none() if scan['all'] else _cut(scan)
    hit = scan['kept'][0]
    try:
        full = history.result(client, ws, None, str(hit['id']))
    except history.NotFound:
        return _none()
    if for_model:
        from services.brain.model_feed import visible_ids
        if hit['id'] not in visible_ids(client, ws, 'result', [hit['id']]):
            return _none()
    return {'recorded': True, 'row': {**_result_row(hit), 'model': full.get('model'),
                                      'answer_text': full.get('answer') or '', 'cost_usd': full.get('cost_usd')}}


def chats_chats(client, workspace_id: str, op: str, *, period: str | None = None, filter: dict | None = None,
                deadline: float | None = None, for_model=False, chat: str | None = None, **_) -> dict:
    """The ONE read of the chats (chats.chats): the chats the asker may read (their own, and those shared with them),
    most recent first, as the Chats window and the History screen list them (GET /history/threads).

        chats_chats(client, ws, 'list', period=..., filter={'words': ...})   title, summary, when, shared

    `words` matches the chat's title and summary (the History list shows both); `period` its last message. A chat's
    title may be another person's words (a chat shared with the asker) and its summary the model's: outside content."""
    from services import chat_history as history
    if op == 'one':
        if not chat:
            return _none()
        from services.brain.chat_context import read
        context = read(client, workspace_id, chat)
        if not context.get('used_tokens'):
            return _none()
        keys = ('used_tokens', 'budget_tokens', 'percent', 'summarized_upto_seq', 'summarized_at', 'summarizing')
        return {'recorded': True, 'row': {key: context[key] for key in keys if key in context}}
    if op != 'list':
        raise ValueError(f'chats.chats has no operation {op}')
    ws = str(workspace_id)

    def page(offset: int):
        got = history.list_threads(client, ws, None, offset=offset, limit=PAGE_ROWS)
        rows = got['threads']
        if for_model:
            from services.brain.model_feed import visible_ids
            readable_titles = visible_ids(client, ws, 'chat', (r.get('id') for r in rows))
            rows = [r if r.get('id') in readable_titles else dict(r, title=None, summary=None) for r in rows]
        return rows, got.get('next_offset')
    bounds = _bounds(client, ws, period) if period else None
    scan = _scan(page, when='last_message_at', texts=('title', 'summary'), bounds=bounds,
                 words=(filter or {}).get('words'), deadline=deadline)
    return _listed(scan, lambda r: {'title': r.get('title'), 'summary': r.get('summary') or None,
                                    'started': r.get('started_at'), 'last': r.get('last_message_at'),
                                    'shared': bool(r.get('shared'))})


# ------------------------------------------------------------------ team.members

def _invites(client, workspace_id: str) -> list:
    """The invitations not yet accepted, by the database's own function (kalmex_workspace_invites: owners and admins
    only). A member is refused there (42501): a member is shown the members and no invitations, as the Team window
    showed them. Any other failure is raised: an unreadable list is never answered as "no invitations"."""
    from postgrest.exceptions import APIError
    try:
        return client.rpc('kalmex_workspace_invites', {'p_workspace': str(workspace_id)}).execute().data or []
    except APIError as exc:
        if str(getattr(exc, 'code', '')) == '42501':
            return []
        raise


def team_members(client, workspace_id: str, op: str, *, filter: dict | None = None, **_) -> dict:
    """The ONE read of the team (team.members): the business's members and their roles, by the database's own
    function (kalmex_workspace_members: it checks that the caller is a member with the caller's own token, and lists
    owners first, then by when they joined), and for an owner or admin the people invited who have not joined yet
    (kalmex_workspace_invites, the same rights). Exactly what the Team window showed that person, nothing more.

        team_members(client, ws, 'list', filter={'role': 'owner' | 'admin' | 'member'})   the people, `count` of members

    One operation, `list`, answers both "who" and "how many" (a team is at most a few dozen people): a count alone
    let the model name people from the chat's earlier words, which the truth check rightly holds. `count` is
    the members who joined; an invitation is a row with status `invited` and is never counted as a member.
        team_members(client, ws, 'screen')     the rows as the database returns them (user_id, email, role, joined_at)

    A business always has its owner, so an empty answer is a read that saw nothing (`recorded: false`), never 0."""
    rows = client.rpc('kalmex_workspace_members', {'p_workspace': str(workspace_id)}).execute().data or []
    if op == 'screen':
        return {'members': rows}
    if op != 'list':
        raise ValueError(f'team.members has no operation {op}')
    if not rows:
        return _none()
    role = (filter or {}).get('role')
    kept = [r for r in rows if role is None or r.get('role') == role]
    invited = [r for r in _invites(client, workspace_id) if role is None or r.get('role') == role]
    shown = kept[:ROWS_MAX]
    out = [{'email': r.get('email'), 'role': r.get('role'), 'status': 'member', 'joined': r.get('joined_at')}
           for r in shown]
    left = ROWS_MAX - len(out)
    out += [{'email': r.get('email'), 'role': r.get('role'), 'status': 'invited', 'invited': r.get('created_at')}
            for r in invited[:max(left, 0)]]
    return {'recorded': True, 'count': len(kept), 'cut': len(kept) > len(shown) or len(invited) > max(left, 0),
            'rows': out, 'omitted': len(kept) + len(invited) - len(out)}


# ------------------------------------------------------------------ business.profile (2.20 part 1)

PROFILE_GROUPS = ('services', 'customers', 'tone')
SERVICE_FIELDS = ('name', 'description', 'duration_minutes', 'job_time', 'job_unit')


def _price_currency(client, workspace_id: str):
    """The business's currency (its currency and language, from its own Region read), or None when the
    business never set a currency."""
    region = settings_region(client, workspace_id)
    if not region['saved'] or not region['raw'].get('currency'):
        return None
    settings = region['settings']
    return settings.currency if settings.currency == str(region['raw']['currency']).upper() else None


def service_details(service: dict, currency) -> dict:
    """A service's price as the window shows it (`price`, with its `price_unit`), or `priced: true` when it has one
    that cannot be shown: neither the service nor the business has a currency. A service's own currency comes before
    the business's."""
    currency = service.get('currency') or currency
    out = {k: service[k] for k in SERVICE_FIELDS if service.get(k) not in (None, '')}
    unit = service.get('price_unit')
    if unit:
        out['price_unit'] = unit        # also without a price: how it is charged gives the service's time its meaning
    price = service.get('price')
    if isinstance(price, bool) or not isinstance(price, (int, float)):
        return out
    if service.get('starting_price') is not None or unit == 'from':
        out['starting_price'] = service.get('starting_price') or 'yes'
    if currency:
        from services import locale_format
        out.update(price=locale_format.fmt_money(price, code=currency, language='en', compact=True),
                   currency=currency)
    else:
        out.update(priced=True)
    return out


def business_profile(client, workspace_id: str, op: str = 'one') -> dict:
    """The ONE read of the business profile (business.profile): its row of kalmex_business_profile, read with the
    caller's own client (every member reads their business's row by its row rules). The Business profile window
    (GET /business/profile, op 'screen': the row as stored, every group over the empty defaults) and a
    `look business.profile one` read the same row.

    A service's price (2.20 part 1b) is given as the Business profile shows it, formatted in the service's own
    currency, else the business's, by the one money formatter (locale_format.fmt_money), with its unit; the field is declared `words`, so its
    amount reaches the model only as a reference written by code (figures.mark_look: the one rule for every amount from
    stored data). A business whose currency was never set gets no price (`priced: true` says one exists; the window
    shows it), never an amount in a currency it did not choose.
    A business that never filled its profile answers `recorded: false` (nothing recorded), never an empty profile."""
    from services import business_profile as profile
    if op not in ('one', 'screen'):
        raise ValueError(f'business.profile has no operation {op}')
    rows = (client.table('kalmex_business_profile').select(','.join((*profile.GROUPS, 'sources', 'updated_at')))
            .eq('user_id', str(workspace_id)).limit(1).execute().data or [])
    row = rows[0] if rows else {}
    if op == 'screen':
        return {**profile.EMPTY, 'sources': {}, 'updated_at': None, **row}
    got = {g: row.get(g) for g in PROFILE_GROUPS if profile.filled(row.get(g))}
    if not got:
        return _none()
    if isinstance(got.get('customers'), dict):
        # Keep free text private. Customer counts come from search_crm.
        got['customers'] = {k: v for k, v in got['customers'].items() if k == 'area'} or None
        got = {g: v for g, v in got.items() if v}
        if not got:
            return _none()
    if 'services' in got:
        currency = _price_currency(client, str(workspace_id)) if any(
            isinstance(s, dict) and s.get('price') is not None for s in got['services']) else None
        got['services'] = [service_details(s, currency) for s in got['services'] if isinstance(s, dict)]
    return {'recorded': True, 'row': {**got, 'updated_at': row.get('updated_at')}}


# ------------------------------------------------------------------ business.facts (2.20 part 4)

FACT_STATUSES = ('active', 'unconfirmed')
PERSON_SOURCES = ('chat', 'screen')      # source_kind: what the person said or typed (not pasted, not reported)


def _fact_words(r: dict) -> dict:
    """Whose words a fact holds (CHECK-P4 L3): the label and value of a fact kept from chat were written by the model
    (only the quote is the person's), so they are `model`; `said` is the person's own words: the quote of a fact they
    stated, or the value they typed themselves in the Facts window; `quoted` is text they pasted or a detail told
    second-hand (outside)."""
    kind = r.get('source_kind')
    reported = r.get('unconfirmed_reason') in ('pasted', 'reported')
    if kind == 'screen' and not reported:
        return {'said': r.get('value')}
    if kind in PERSON_SOURCES and not reported:
        return {'said': r.get('source_quote')} if r.get('source_quote') else {}
    return {'quoted': r.get('source_quote')} if r.get('source_quote') else {}


def business_facts(client, workspace_id: str, op: str, *, filter: dict | None = None, **_) -> dict:
    """The ONE read of what Kalmex keeps about the business and its people (business.facts): the stated facts the
    asker may see, as the Facts window lists them (GET /facts, view all), by the same read
    (services/stated_facts/store.read: the database's fact reader with the caller's own client, its row rules, then
    the same visibility rule in code, may_see, for the asker as the request names them).

        business_facts(client, ws, 'list', filter={'scope': 'business' | 'personal'})

    Private data: business facts are the business's; a person's own facts are theirs; another member's personal fact
    only to owners and admins when that member shared it; a second-hand one only to its teller and the managers. The
    asker is the request's own signed-in person (services.auth.principal); no request person, no read."""
    from services.auth import principal
    from services.stated_facts import provider, store
    from services.stated_facts.trail import lookup_words as _fact_words
    if op != 'list':
        raise ValueError(f'business.facts has no operation {op}')
    ws = str(workspace_id)
    who = principal()
    if who is None or str(who.workspace_id) != ws or not who.person_id:
        return _none('unavailable')
    viewer = provider._viewer(client, ws, str(who.person_id))
    from services import business_context
    today = business_context.read(client, ws).today()       # the business's own day, as the Facts window's
    scope = (filter or {}).get('scope')
    facts = store.read(client, viewer, statuses=FACT_STATUSES)
    rows = [r for r in facts if (scope is None or r.get('scope') == scope) and store.timing(r, today) != 'ended']
    if not rows:
        return {**_none(), 'count': 0, 'cut': True} if facts.cut else _none()
    rows.sort(key=lambda r: (r['scope'], str(r.get('label') or '').lower(), str(r.get('stated_at') or '')))
    shown = rows[:ROWS_MAX]
    return {'recorded': True, 'count': len(rows), 'omitted': None if facts.cut else len(rows) - len(shown),
            'cut': facts.cut or len(rows) > len(shown), 'rows': [{
        'label': r.get('label'), 'value': r.get('value'), **_fact_words(r), 'scope': r.get('scope'),
        'shared': bool(r.get('shared')),
        'whose': (None if r.get('scope') == 'business' else
                  'yours' if str(r.get('person_id')) == str(viewer.person_id) else r.get('stated_by_name') or 'a member'),
        'waiting': r.get('status') == 'unconfirmed', 'from': r.get('valid_from'), 'until': r.get('valid_until'),
        'later': store.timing(r, today) == 'later'} for r in shown]}


# ------------------------------------------------------------------ settings.region

REGION_COLUMNS = ('timezone', 'currency', 'language', 'country', 'week_start')


def settings_region(client, workspace_id: str, op: str = 'one') -> dict:
    """The ONE read of the business's Region and basics (settings.region, S18 - BUSINESS-READ-DESIGN 3.1): the row of
    workspace_settings, read with the caller's own client (the person's token in a request: every member reads their
    business's row by its row rules; the job's bound client in work), parsed by workspace_settings.from_row (the one
    parser). `saved`: a row exists; `raw`: the Region columns as stored (an empty column is a fact never set, which the
    business context says, never its default). Shown, not asked (registry design 2.6): no `look` slip reads it; the
    business context (services/business_context.py) is its live reader."""
    from services import workspace_settings
    if op != 'one':
        raise ValueError(f'settings.region has no operation {op}')
    ws = str(workspace_id)
    rows = client.table('workspace_settings').select('*').eq('user_id', ws).limit(1).execute().data or []
    row = rows[0] if rows else None
    return {'settings': workspace_settings.from_row(ws, row), 'saved': row is not None,
            'raw': {k: (row or {}).get(k) for k in REGION_COLUMNS}}


# ------------------------------------------------------------------ connections and personal settings

def connections_accounts(client, workspace_id: str, op: str, *, who=None, role=None, person_id=None, **_) -> dict | list[dict]:
    """The one visibility answer for connected accounts (the window, the chat's look, the abilities block, the system
    check, the dashboard figure): an owner sees all of them, an admin the ones they connected themselves, anyone else
    none; the reason a person sees less is always the same, `owner_only`, whether or not an account exists
    (private_account_access.hidden_reason). `screen` returns the visible rows; `list` the model's envelope."""
    from services import private_account_access
    from services.connectors import store

    if who is not None:
        role, person_id = who.role, who.person_id
    stored = store.rows(workspace_id) if client is None else store.rows(workspace_id, client=client)
    rows = [store.public(row) for row in stored if store.visible(row, role, person_id)]
    if op == 'screen':
        return rows
    reason = private_account_access.hidden_reason(role)
    limit = _item_limits('connections.accounts')['rows']
    shown = [{'provider': row['provider'], 'label': store.called(row),
              'services': row['services'], 'status': row['status'], 'connected_at': row['created_at'],
              'service_states': {key: state['status'] for key, state in row['service_states'].items()}}
             for row in rows[:limit]]
    if not shown:
        return _none(reason or 'none')
    return {'recorded': True, 'rows': shown, 'omitted': len(rows) - len(shown),
            'cut': len(rows) > limit, **({'only': 'yours'} if reason else {})}


def connections_keys(client, workspace_id: str, op: str, *, who, **_) -> dict:
    from services import connections, vault

    items = connections.listing(workspace_id, client=client, keys_only=op != 'screen')
    can_change = who.has_role('admin')
    if op == 'screen':
        return {'connections': items, 'can_change': can_change, 'vault': vault.status()}
    saved = [item for item in items if item['set']]
    vault_ready = vault.configured()
    limit = _item_limits('connections.keys')['rows']
    from services.registry.look import words as _words

    names, window = _words()['key_names'], _words()['keys_window']
    shown = [{'name': names.get(item['name']) or item['name'].removesuffix('_API_KEY').replace('_', ' ').title(),
              'window': item['name'] in window,
              'last_characters': item['value_hint'][-4:] if item['status'] == 'ok' else '',
              'saved_at': item['updated_at'], 'can_change': can_change and vault_ready, 'change_roles': ['owner', 'admin']}
             for item in saved[:limit]]
    return {'recorded': True, 'rows': shown, 'omitted': max(0, len(saved) - limit), 'cut': len(saved) > limit} if shown else _none()


def settings_answer_rules(client, workspace_id: str, op: str, *, who, rows=None, today=None, **_) -> dict:
    from services import business_context
    from services.brain import answer_rules
    from services.stated_facts import mode, store

    viewer = store.Viewer(workspace_id, who.person_id, who.role or 'member')
    if rows is None:
        rows = store.read(client, viewer)
    if today is None:
        today = business_context.read(client, workspace_id).today()
    rules = answer_rules.of(viewer, rows, today)
    limit = _item_limits('settings.answer_rules')['rows']
    shown = [rule.as_context() for rule in rules[:limit]]
    partial = getattr(rows, 'cut', False)
    if not shown:
        return {'recorded': False, 'why': 'cut', 'cut': True} if partial else _none()
    return {'recorded': True, 'rows': shown, 'omitted': None if partial else len(rules) - len(shown),
            'cut': len(rules) > limit or partial}


def settings_check(client, workspace_id, op, *, who):
    """Run the entrance check under the same authenticated principal as this lookup."""
    import asyncio
    from services import system_check
    lines = asyncio.run(system_check.run(workspace_id, role=who.role, person_id=who.person_id))
    if not lines or any(line['state'] not in ('ok', 'failed', 'not_tested') for line in lines):
        return {'recorded': False, 'why': 'unavailable'}
    return {'recorded': True, 'lines': [{k: line[k] for k in ('key', 'state', 'words', 'action')}
                                        for line in lines]}


def settings_features(client, workspace_id, op, *, abilities, **kwargs):
    from services.brain.abilities import features
    return {'recorded': True, 'rows': list(features(abilities))}


def settings_security(client, workspace_id: str, op: str, *, who) -> dict:
    from services.auth import TWO_STEP_ROLES, two_step_required_for, two_step_state

    row = {'two_step_on': bool(who.factors), 'required_here': bool(
        who.role in TWO_STEP_ROLES and two_step_required_for(who))}
    if op == 'screen':
        return {**row, 'state': two_step_state(who), 'aal': who.aal, 'factors': list(who.factors),
                'recovery_codes_left': who.recovery_codes_left, 'role': who.role}
    return {'recorded': True, 'row': row}


# ------------------------------------------------------------------ settings.permissions

PERMISSION_COLUMNS = 'modes,paused,paused_at,updated_at'


def settings_models(client, workspace_id: str, op: str = 'one', *, chat: str | None = None) -> dict:
    """The ONE read of the model setting (settings.models, S10 - MODEL-SELECTOR-M2, design 5.4 "Asked in chat"): for
    each kind of work whose setting a runtime reader honours now (its `models.<kind>` key is live in the registry's
    `settings`), the model a request of the caller in this chat runs on, resolved by the one reader the request itself
    uses (services/ai/selection.resolve) with the caller's own client, so "which model answers this chat?" is answered
    with the model the request runs on. Nothing recorded is never a model: a kind with no model that can run says so
    (model null, and what was skipped)."""
    from services.ai import selection
    if op != 'one':
        raise ValueError(f'settings.models has no operation {op}')
    out = [selection.describe(selection.resolve(kind, client=client, workspace=str(workspace_id), chat=chat))
           for kind in honoured_model_kinds()]
    # S10 - MODEL-SELECTOR-M5: the mover's notices the caller has not closed (their own; the business default's for
    # the managers, the row rules of kalmex_model_moves): which retired model was moved off, of which kind and level
    from services.ai import catalog, model_view
    moved = [{'kind': n.get('kind'), 'level': n.get('level'), 'model': n.get('model'),
              'label': (catalog.entry(n.get('model')) or {}).get('label'), 'provider': n.get('provider'),
              'moved_at': n.get('moved_at')} for n in model_view.moved_notices(client, str(workspace_id))]
    return {'recorded': True, 'row': {'models': out, 'moved': moved}}


def honoured_model_kinds() -> list[str]:
    """The kinds of work whose model setting a runtime reader honours now: their `models.<kind>` key is live in the
    registry's `settings`. The one rule for the conversation's answer (settings_models) and for the screens (GET
    /models offers a choice only for these, S10 - MODEL-SELECTOR-M4)."""
    from services.registry import look
    keys = (look.registry().get('settings') or {}).get('keys') or {}
    return [k.removeprefix('models.') for k, v in keys.items() if k.startswith('models.') and v.get('status') == 'live']


def settings_permissions(client, workspace_id: str, op: str = 'one') -> dict:
    """The ONE read of What Kalmex may do (settings.permissions, registry design 3.4): the business's row of
    kalmex_agent_settings, read with the caller's own client (every member reads their business's row by its row
    rules), its modes over the defaults of each kind of action (services/agent/kinds.py, the one rule of what a kind
    may be set to). The window's route (GET /agent/settings, through services/agent/autonomy.py `settings`) and a
    `look settings.permissions one` read the same, so "is Kalmex paused?" is answered with the state the window shows.
    A business that never changed a setting has no row: it runs with the defaults, not paused (recorded, never "no
    record": the defaults are what the work engine reads). The work engine reads the same pause through
    autonomy.is_paused, which also counts the older background switch and fails closed (DESIGN Part 4 slice 3)."""
    from services.agent import kinds
    if op != 'one':
        raise ValueError(f'settings.permissions has no operation {op}')
    rows = (client.table('kalmex_agent_settings').select(PERMISSION_COLUMNS).eq('user_id', str(workspace_id))
            .limit(1).execute().data or [])
    row = rows[0] if rows else {}
    return {'recorded': True, 'row': {'paused': bool(row.get('paused')), 'paused_at': row.get('paused_at'),
                                      'modes': kinds.effective_modes(row.get('modes')),
                                      'changed_at': row.get('updated_at'), 'set': bool(rows)}}


# ------------------------------------------------------------------ prices.outside

PRICE_WHAT = ('ai_model', 'service')


def _price_leaves(node, path: tuple, skip: tuple):
    """Every numeric price of a prices.json branch: (key path, value). A price is a number whose key path names a
    `per_` unit and holds no key of `not_prices` (Kalmex's own fallback and estimate are not a provider's price)."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _price_leaves(value, path + (str(key),), skip)
    elif isinstance(node, (int, float)) and not isinstance(node, bool):
        if any('per_' in p for p in path) and not any(p in skip for p in path):
            yield path, float(node)


def _service_rows(table: dict) -> list[dict]:
    """One row per price of the services and tools table (services/usage/prices.py `table`), with its date and
    page; a provider that publishes no rate (`uses_response_cost`, no price) is one row with `priced` false."""
    from services.usage import prices
    skip = prices.not_prices()
    checked, sources = table['checked_on'], table.get('sources') or {}
    rows: list[dict] = []
    for provider, spec in (table.get('providers') or {}).items():
        found = list(_price_leaves(spec, (), skip))
        for path, value in found:
            rows.append({'what': path[0], 'name': path[1] if len(path) > 1 else path[0], 'provider': provider,
                         'price_usd': value, 'unit': '.'.join(path), 'source': sources.get(provider),
                         'checked_on': spec.get('images_checked_on') if path[0] == 'images_per_million' else checked})
        if not found and spec.get('uses_response_cost'):
            rows.append({'what': 'response_cost', 'name': provider, 'provider': provider, 'priced': False,
                         'unit': spec.get('unit'), 'checked_on': checked, 'source': sources.get(provider)})
    for name, spec in (table.get('tools') or {}).items():
        provider = spec.get('source') or name.partition(':')[0]
        for path, value in _price_leaves({k: v for k, v in spec.items() if k not in ('source', 'text')}, (), skip):
            rows.append({'what': path[0], 'name': name, 'provider': provider, 'price_usd': value,
                         'unit': '.'.join(path), 'checked_on': checked, 'source': sources.get(provider)})
    return sorted(rows, key=lambda r: r['provider'])


def _model_rows(on, example: dict, sources: dict) -> tuple[list[dict], int]:
    """One row per AI model of the catalogue (services/ai/catalog.py, the one reader of models.json): its prices in
    force on `on`, its class, the cost of the example request worked by the catalogue's own cost, the date its prices
    were verified and its provider's page. A model with no price is skipped and counted (never shown as 0)."""
    from services.ai import catalog
    from services.ai.types import Usage
    cat = catalog.default()
    rows, unpriced = [], 0
    for model in cat.models:
        entry = cat.entry(model) or {}
        price = cat.prices_on(model, on)
        if not price:
            unpriced += 1
            continue
        rows.append({'what': 'ai_model', 'name': entry.get('label') or model, 'model': model,
                     'provider': entry.get('provider'), 'class': cat.class_of(model, on), 'status': entry.get('status'),
                     'input_usd': float(price['input']), 'output_usd': float(price['output']),
                     'example_usd': catalog.cost(model, Usage(input_tokens=example['input_tokens'],
                                                              output_tokens=example['output_tokens']), on=on),
                     'checked_on': entry.get('verified'), 'source': sources.get(entry.get('provider'))})
    rows.sort(key=lambda r: (r['output_usd'], r['input_usd'], r['name']))
    return rows, unpriced


def _price_day(client, workspace_id: str):
    """Today on the business's own calendar (the Facts read's rule); the business context never raises, and a
    business with no Region is on UTC."""
    from services import business_context
    return business_context.read(client, str(workspace_id)).today()


def _name_tokens(text) -> tuple:
    """A name as its words: lower case, split at spaces, hyphens, underscores, colons and slashes (an id
    "gpt-6-sol" and a label "GPT 6 Sol" are the same words). Empty pieces are no words, so a lone separator is no
    name."""
    import re
    return tuple(w for w in re.split(r'[\s\-_:/]+', str(text or '').strip().lower()) if w)


def name_form(text) -> str:
    """A name as people write it, folded: lower case, with no space, hyphen or underscore, so "GPT-6.1 Sol",
    "GPT 6.1 Sol", "GPT6.1 Sol" and "gpt-6.1-sol" are one form. The one comparison of a written name with a name of
    the price tables (the read below and the argument check of its filter words)."""
    import re
    return re.sub(r'[\s\-_]+', '', str(text or '').casefold())


def is_price_name(text) -> bool:
    """Is `text` a name of the price tables (`price_names`) in a form people write it (`name_form`)?"""
    form = name_form(text)
    return bool(form) and any(name_form(n) == form for n in price_names())


def _row_names(r: dict) -> tuple:
    """The names a row answers to: its label, its id, its provider, and the provider with the label ("OpenAI GPT 6
    Sol")."""
    got = [r.get('name'), r.get('model'), r.get('provider')]
    if r.get('provider') and r.get('name'):
        got.append(f"{r['provider']} {r['name']}")
    return tuple(n for n in got if n)


def _names_match(asked: tuple, r: dict) -> bool:
    """Does a row answer to the name asked: every asked word starts a word of one of the row's names, in order
    ("GPT 6 Sol" matches GPT 6 Sol and GPT 6.1 Sol, not GPT 5.6 Sol; "elevenlabs" every ElevenLabs price)."""
    for name in _row_names(r):
        words, at = _name_tokens(name), 0
        for w in asked:
            while at < len(words) and not words[at].startswith(w):
                at += 1
            if at == len(words):
                break
            at += 1
        else:
            return True
    return False


def prices_outside(client, workspace_id: str, op: str = 'list', *, filter: dict | None = None, **_) -> dict:
    """The ONE read of what AI models and outside services cost in general (prices.outside): Kalmex's own dated price
    tables, which a release changes and nothing else writes: AI models through the catalogue (services/ai/catalog.py,
    the same `prices_on` the Models window shows) and every other paid service and tool through
    services/usage/prices.py `table`. It reads no table of the business (the client only keeps the read's signature
    and gives the business's day: the price in force on it). Never this business's own spending (costs.charges).

        prices_outside(client, ws, 'list', filter={'what': 'ai_model' | 'service', 'class': 'light' | 'heavy',
                                                   'provider': ..., 'status': 'current' | 'legacy' | 'preview',
                                                   'words': <a model's or a service's name>})

    Every price comes with its date (`checked_on`) and its page (`source`); `example` is the size the example request
    of each model (`example_usd`) is worked for. AI models first, cheapest output first; models of status current
    unless `status` asks another, and `other_status` counts per status the models the other filters keep and the
    status leaves out ({'legacy': 7}); a filter on a model's own property (class, status) lists models only. A name
    (`words`) finds every model and service that answers to it whatever its status, the exact name first; a name
    nothing answers to gives the table's names (`names`, no price). A table that
    cannot be read raises, so the lookup answers `unavailable` and never a part of the table as the whole."""
    from services.usage import prices
    if op != 'list':
        raise ValueError(f'prices.outside has no operation {op}')
    flt = dict(filter or {})
    table = prices.table()
    example = prices.example_request()
    models, unpriced = _model_rows(_price_day(client, workspace_id), example, table.get('sources') or {})
    # a lookup that names an item finds it whatever its status (each row says its status and date): the status
    # filter applies only to a list with no name, so a legacy model asked by name is never "not listed" and never
    # swapped for a current one of a like name; every match is given, so nothing is guessed
    named = _name_tokens(flt.get('words'))
    form = name_form(flt.get('words')) if named else ''
    status = None if named else flt.get('status') or 'current'
    services = [] if flt.get('class') or (flt.get('status') and not named) else _service_rows(table)

    def kept(r: dict) -> bool:          # every filter but the status
        return (flt.get('class') in (None, r.get('class'))
                and flt.get('what') in (None, 'ai_model' if r['what'] == 'ai_model' else 'service')
                and flt.get('provider') in (None, r['provider'])
                and (not named or _names_match(named, r) or any(name_form(n) == form for n in _row_names(r))))
    # a list that filters by status says what it left out: the models every other filter keeps and the status leaves
    # out, counted per status by code, so a model that is not in the rows is never said to be not in the table
    other: dict = {}
    for r in models:
        if status is not None and r['status'] != status and kept(r):
            other[r['status']] = other.get(r['status'], 0) + 1
    rows = [r for r in models if status in (None, r['status']) and kept(r)] + [r for r in services if kept(r)]
    if named:       # the exact name first, then the other matches in price order
        rows.sort(key=lambda r: not any(_name_tokens(n) == named or name_form(n) == form for n in _row_names(r)))
    if not rows and named:
        # a name nothing answers to: the table's names (no price), so the next look can use the one the person meant;
        # never only "nothing", which reads as "the table does not list it"
        names = list(dict.fromkeys(n for r in models + _service_rows(table) for n in (r['name'], r['provider'])))
        return {**_none(), 'names': names}
    if not rows:
        return {**_none(), **({'other_status': other} if other else {})}
    cap = int((_item_limits('prices.outside') or {}).get('rows') or ROWS_MAX)
    shown = rows[:cap]
    # what one example request costs in general: from the cheapest to the dearest model listed, worked by code, so a
    # general answer gives a reference, never its own words for a small amount ("a fraction of a cent")
    costs = [r['example_usd'] for r in rows if r['what'] == 'ai_model']
    if costs:
        example = {**example, 'from_usd': min(costs), 'to_usd': max(costs)}
    return {'recorded': True, 'count': len(rows), 'cut': len(rows) > len(shown), 'rows': shown, 'example': example,
            **({'other_status': other} if other else {}),
            **({'unpriced': unpriced} if unpriced and flt.get('what') != 'service' else {})}


def price_names() -> frozenset:
    """Every name the price tables hold: each AI model of the catalogue (its id and its label, priced or not) and each
    service, tool and provider of the price table, as `prices.outside` names them. The money reader reads them as
    names, never as amounts (figures.names_in: "GPT 6.1 Sol" is a model, not 6.1 soles). A table that cannot be
    read gives no names, and the reader reads as it did."""
    from services.ai import catalog
    from services.usage import prices
    try:
        cat = catalog.default()
        names = {n for m in cat.models for n in (m, (cat.entry(m) or {}).get('label'))}
        table = prices.table()
        names |= {n for r in _service_rows(table) for n in (r['name'], r['provider'])}
        names |= set(table.get('providers') or ())
    except Exception:       # noqa: BLE001 - an unreadable table: no names, the reader holds as before
        return frozenset()
    return frozenset(str(n) for n in names if n)


def _item_limits(item: str) -> dict:
    """An item's `limits` in the registry (stores.json), the one home of its row cap."""
    from services.registry import look
    return dict((look.items().get(item) or {}).get('limits') or {})
