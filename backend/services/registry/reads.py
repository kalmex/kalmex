"""The ONE read of each thing several screens and the chat show: what a screen and the chat say of it is one answer.

Every read takes the caller's own client (the person's token in a request, the job's bound client in work) and nothing else reads the
same tables for them. No server key here.

    costs_charges(client, ws, 'one', request=<id>)                          the cost and models of one request
    costs_charges(client, ws, 'total', period=..., own_request=...)         what a day or a month cost (the chat's `cost`, the deck)
    costs_charges(client, ws, 'chat', chat=..., own_request=...)            what one chat cost so far
    costs_charges(client, ws, 'summary')                                    GET /usage (this month)
    costs_charges(client, ws, 'period', period=..., start=..., end=...)     GET /usage/period
    costs_charges(client, ws, 'rows', period=..., offset=..., limit=...)    GET /usage/ledger
    charge(client, ws, request_id)                                          the price mark of one reply
    costs_cap(client, ws)                                                   the month's limit and this month's spend
    open_items(client, ws)                                                  what waits for the person
    work_items(client, ws, person)                                          the person's background jobs
    actions_done(client, ws, 'list' | 'screen', ...)                        what Kalmex did
    service_details, business_profile, settings_region                      the business's profile and its Region
    connections_accounts, connections_keys                                  the connected accounts and the saved keys
    settings_answer_rules, settings_security, settings_permissions          the person's rules, two-step sign-in, What Kalmex may do

Settled and open, one rule for every read: a charge reserved and not settled yet has no amount. A figure is summed from settled
charges only, and is there only when at least one of them is settled; `count` is the number of those settled charges; the open ones
are counted beside it as `open`. The open charge of the very request being answered (`own_request`) is neither counted nor reported
as open: an answer never names its own question as an unexplained open call. Charges that are all open answer `recorded: false,
why: open`: no figure, never 0.

Rights: a total comes from the database's period function, which gives owners and admins the business's figures and a member their
readable sum: the Usage window's own rule.
"""
from __future__ import annotations

from datetime import datetime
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


# ------------------------------------------------------------------ costs.charges

def _named(model) -> dict:
    """The name people read for a model, beside its code (catalog.label): an answer says "Claude Haiku 5.5"."""
    from services.ai import catalog
    name = catalog.label(str(model or ''))
    return {'label': name} if name else {}


def _one(client, workspace_id: str, request: str | None) -> dict:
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
    return {'recorded': True, 'row': row}


def _total(client, workspace_id: str, period: str, tag: str = '') -> dict:
    figures = _period_figures(client, workspace_id, period)
    groups = figures.get('by_feature') or []
    count = sum(int(g.get('calls') or 0) for g in groups)
    if not count:
        return _none()
    opened, own = _open_by_feature(client, workspace_id, period, figures), _own_open(client, workspace_id, period, tag)
    n_open = sum(opened.get(_key(g.get('feature')), 0) for g in groups)
    shown = n_open - min(sum(own.get(_key(g.get('feature')), 0) for g in groups), n_open)
    if n_open >= count:
        return _open(shown)
    return {'recorded': True, 'scope': 'business' if figures.get('scope') == 'business' else 'readable', 'period': period,
            'timezone': figures.get('timezone'), 'value_usd': float(_usd(figures.get('spent_usd'))), 'count': count - n_open,
            **({'open': shown} if shown else {})}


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


def costs_charges(client, workspace_id: str, op: str, *, request: str | None = None,
                  period: str | None = None, start=None, end=None, offset: int = 0, limit: int = 30,
                  own_request: str | None = None, chat: str | None = None):
    """The ONE read of the usage ledger's charges (costs.charges): the reply's price mark (op `one`: `request.charged`, GET
    /brain/v2/requests/{rid}/charge), the Usage window's routes, and the chat's own `cost` tool (op `total` of a period, op `chat`:
    what one chat cost so far, its messages and the background jobs asked for in it)."""
    from services.usage import ledger
    ws = str(workspace_id)
    if op == 'one':
        return _one(client, ws, request)
    if op == 'chat':
        return _of_chat(client, ws, str(chat), _tag(own_request))
    if op == 'total':
        return _total(client, ws, period or 'this_month', _tag(own_request))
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


def charge(client, workspace_id: str, request_id: str) -> dict | None:
    """The price mark of one request (`request.charged`, the reply dot, GET /brain/v2/requests/{rid}/charge): `recorded` with the
    figures of its settled charges (`cost_usd` only when the reply's own part has one), or `recorded: false, why: open` while every
    charge is open (the dot's "not settled yet", never a 0). None: nothing recorded (or not this caller's to read)."""
    got = costs_charges(client, str(workspace_id), 'one', request=str(request_id))
    if got.get('recorded'):
        row = got['row']
        return {'recorded': True, **{k: row[k] for k in ('cost_usd', 'total_usd', 'basis') if k in row},
                'open': int(row['open']), 'charges': int(row['charges']), 'parts': row['parts'],
                'models': row['models']}
    if got.get('why') == 'open':
        return {'recorded': False, 'why': 'open', 'open': int(got['open'])}
    return None


# ------------------------------------------------------------------ costs.cap

def costs_cap(client, workspace_id: str) -> dict:
    """The month cap of the business (kalmex_spend_caps through the summary function: every member reads the cap and
    whether it is reached), with this month's spend linked from its home item, costs.charges (one home)."""
    from services.usage import ledger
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

def _work_unavailable(exc):
    # PostgREST can carry the outage as a database code instead of an HTTP timeout.
    return db_retry.is_away(exc) or getattr(exc, 'code', None) in (
        '57014', 'PGRST000', 'PGRST001', 'PGRST002', 'PGRST003')


def open_items(client, workspace_id: str) -> dict:
    """What waits for the person. Each waiting card counts, also several asked in one message; the Action log groups its history by
    request."""
    rows = client.rpc('kalmex_open_items', {'p_user': workspace_id}).execute().data
    return {'recorded': True, 'count': len(rows), 'rows': rows[:200], 'cut': len(rows) > 200}


def work_items(client, workspace_id: str, person: str | None) -> dict:
    """The person's background jobs, for the Work window and the lines under an answer."""
    from services.mind import jobs
    try:
        got = jobs.on_screen(client, str(workspace_id), person, limit=ROWS_MAX)
    except Exception as exc:
        if _work_unavailable(exc):
            return {'unavailable': ['items']}
        raise
    counts, rows = got['counts'], got['rows']
    waiting = counts.get('waiting_approval', 0)
    return {'items': rows, 'running': counts.get('running', 0) + waiting, 'waiting_approval': waiting,
            'cut': sum(counts.values()) > len(rows), 'scope': 'person'}


# ------------------------------------------------------------------ actions.done
#
# What Kalmex did for the business, in one read: the chat's `look`, the Action log window and the home screen's three
# lines all call actions_done, so their numbers are one number. The database function kalmex_actions_registry_v4 lists what
# changed something (a receipt of a kind that acts, a draft saved outside Kalmex, an approval refused or waiting, a piece
# of background work) once, with the one rule of who may read its words (a member: the chats they may read; an owner or
# admin: the business, the others' private rows blind: time, outcome and cost, never words). The outcome of a row is never
# decided there: a receipt or a card is read by services/agent/receipts.py `told`, the one reader of outcomes; a piece of
# work by its state. Reads, answers and drafts kept inside Kalmex are no actions.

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
    """(outcome, state) of one row: a receipt or a card by `told`."""
    from services.agent import receipts as rc
    src = r.get('src')
    if src in ('event', 'output'):
        return ('failed', 'rejected') if r['status'] == 'rejected' else ('done', 'done')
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
    if not row['readable']:
        return row
    mine = person is not None and str(r.get('author_id') or '') == str(person)
    src = r.get('src')
    if src == 'event':
        from services.brain.words import words
        title, action, kind, allowed = words('work.event.' + r['kind']), None, r['kind'], None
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
    from services.chat_text import cut
    from services.registry.action_doors import TITLE_MAX
    row.update({'kind': kind, 'title': cut(str(title or ''), TITLE_MAX),
                **({'action': str(action)} if action else {}), 'mine': mine,
                **({'allowed_by': allowed} if allowed and row['group'] == 'done' else {}),
                'needs_you': bool(mine and r.get('attention', state in NEEDS_YOU))})
    tool = (r.get('detail') or {}).get('tool')
    row.update({'id': f"{src}:{r.get('id')}", 'key': str(r.get('key') or ''), 'chat': str(r.get('conversation_id') or ''),
                'request': str(r.get('request_id') or ''), 'asked_by': str(r.get('author_id') or ''),
                **({'tool': str(tool)} if tool else {})})
    return row


# what only a screen's buttons need: never in what the model reads
ROW_IDS = ('id', 'key', 'chat', 'request', 'asked_by', 'tool')


def _without_ids(row: dict) -> dict:
    return {k: [_without_ids(a) for a in v] if k == 'actions' else v for k, v in row.items() if k not in ROW_IDS}


def _requests(items, person):
    from services.agent.receipts import request_end
    grouped = {}
    for index, item in enumerate(items):
        # Unlinked legacy records stand alone.
        grouped.setdefault(item.get('ordinal', ('single', index)), []).append(item)
    for batch in grouped.values():
        children = [_action_row(item, person) for item in batch]
        if len(children) == 1:
            yield children[0]
            continue
        row = dict(children[0])
        end = request_end(children)
        row.update({k: end[k] for k in ('state', 'group', 'outcome')})
        row['at'] = batch[0]['at']
        if row['readable']:
            row['needs_you'] = any(a.get('needs_you') for a in children)
            row.pop('allowed_by', None)
            row['actions'] = children
        costs = [a['cost_usd'] for a in children if 'cost_usd' in a]
        if costs:
            row['cost_usd'] = float(sum(_usd(v) for v in costs))
        if opened := sum(a.get('open', 0) for a in children):
            row['open'] = opened
        yield row


def _actions_read(client, workspace_id: str, bounds: dict, for_model: bool, *, limit=ACTIONS_CAP, keys=None) -> dict:
    from services.chat_approvals import ACTION_ERRORS
    return client.rpc('kalmex_actions_registry_v4', {
        'p_user': workspace_id, 'p_from': bounds.get('starts_at'), 'p_to': bounds.get('ends_at'),
        'p_keys': keys, 'p_limit': limit, 'p_error_codes': ACTION_ERRORS, 'p_for_model': bool(for_model),
    }).execute().data or {'scope': 'readable', 'count': 0, 'cut': False, 'items': []}


def actions_done(client, workspace_id: str, op: str, *, who=None, person: str | None = None, period: str | None = None,
                 filter: dict | None = None, for_model=False, limit: int | None = None, offset: int = 0,
                 since: str | None = None, keys=None, folded: bool = True):
    """The ONE read of what Kalmex did (actions.done): the chat's `action_log` tool, the Action log window (GET /background/actions)
    and the home screen's lines all call it, with the caller's own client.

        actions_done(client, ws, 'list', person=..., period=..., limit=..., for_model=True)       for the chat: no ids
        actions_done(client, ws, 'screen', who=..., limit=30, offset=..., filter=..., since=<iso>)
            the window's page of lines (action_doors.fold: rows of one kind and end on one day are one line), each row
            with what it leads to and what this person may do with it now, the counts of every outcome (the filter
            buttons) and the home lines' three numbers (`needs_you`, `finished_since`, `failed_since`)
        actions_done(client, ws, 'screen', who=..., keys=[...], folded=False)
            these rows as they are now: an opened line, the list under an answer, a row after a press. A key the person
            may not read, or whose row is gone, gives nothing

    `list` also gives `keys`: which rows were meant, for the record beside the answer.

    A period is the business's own day or month (usage's periods, kalmex_usage_bounds), as costs counts it. A count is
    a count over a read that succeeded: 0 is a count, not a missing record. `counts` always hold every outcome of the
    period, whatever the filter, so the buttons of the window and the answer of the chat give the same numbers."""
    ws = str(workspace_id)
    person = person or (str(who.person_id) if who is not None else None)
    bounds = _bounds(client, ws, period) if period else {}
    from services.registry import action_doors
    from services.registry.action_doors import words_of_rows
    got = _actions_read(client, ws, bounds, for_model, keys=keys)
    rows = list(_requests(got.get('items') or [], person))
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
    if op == 'list':
        shown = chosen[:limit or ROWS_MAX]
        if not shown:
            return {'recorded': False, 'why': 'cut', 'cut': True} if head['cut'] else _none()
        words_of_rows(client, ws, shown)
        action_doors.name_facts(client, ws, shown)
        return {**head, 'keys': [r['key'] for r in shown if r.get('key')], 'rows': [_without_ids(r) for r in shown],
                'omitted': None if head['cut'] else len(chosen) - len(shown),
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
        # the home lines: what waits for the person's answer now, their background jobs that finished since they last
        # looked, and those that failed since
        from services.mind import jobs
        ended, failed = jobs.news(client, ws, person, _when(since)) if keys is None else (0, 0)
        return {**head, 'rows': page, 'next_offset': start + size if start + size < len(chosen) else None,
                'finished_since': ended, 'failed_since': failed}
    raise ValueError(f'actions.done has no operation {op}')


def _when(value) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')) if value else None
    except ValueError:
        return None


# ------------------------------------------------------------------ business.profile

SERVICE_FIELDS = ('name', 'description', 'duration_minutes', 'job_time', 'job_unit')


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
        out.update(price=locale_format.fmt_money(price, code=currency, compact=True),
                   currency=currency)
    else:
        out.update(priced=True)
    return out


def business_profile(client, workspace_id: str) -> dict:
    """The ONE read of the business profile (business.profile), for the Business profile window (GET /business/profile): the row as
    stored, every group over the empty defaults, read with the caller's own client (every member reads their business's row by its
    row rules)."""
    from services import business_profile as profile
    rows = (client.table('kalmex_business_profile').select(','.join((*profile.GROUPS, 'sources', 'updated_at')))
            .eq('user_id', str(workspace_id)).limit(1).execute().data or [])
    return {**profile.EMPTY, 'sources': {}, 'updated_at': None, **(rows[0] if rows else {})}


# ------------------------------------------------------------------ settings.region

REGION_COLUMNS = ('timezone', 'currency', 'language', 'country', 'week_start')


def settings_region(client, workspace_id: str) -> dict:
    """The ONE read of the business's Region and basics (settings.region): the row of
    workspace_settings, read with the caller's own client (the person's token in a request: every member reads their
    business's row by its row rules; the job's bound client in work), parsed by workspace_settings.from_row (the one
    parser). `saved`: a row exists; `raw`: the Region columns as stored (an empty column is a fact never set, which the
    business context says, never its default). The business
    context (services/business_context.py) is its live reader."""
    from services import workspace_settings
    ws = str(workspace_id)
    rows = client.table('workspace_settings').select('*').eq('user_id', ws).limit(1).execute().data or []
    row = rows[0] if rows else None
    return {'settings': workspace_settings.from_row(ws, row), 'saved': row is not None,
            'raw': {k: (row or {}).get(k) for k in REGION_COLUMNS}}


# ------------------------------------------------------------------ connections and personal settings

def connections_accounts(client, workspace_id: str, *, who=None, role=None, person_id=None) -> list[dict]:
    """The one visibility answer for connected accounts (the window, the abilities block, the system check): an owner sees all of
    them, an admin the ones they connected themselves, anyone else none."""
    from services.connectors import store

    if who is not None:
        role, person_id = who.role, who.person_id
    stored = store.rows(workspace_id) if client is None else store.rows(workspace_id, client=client)
    return [store.public(row) for row in stored if store.visible(row, role, person_id)]


def connections_keys(client, workspace_id: str, *, who) -> dict:
    from services import connections, vault
    return {'connections': connections.listing(workspace_id, client=client), 'can_change': who.has_role('admin'), 'vault': vault.status()}


RULES_MAX = 50


def settings_answer_rules(workspace_id: str, *, who, rows, today) -> list[dict]:
    """The person's active answer rules out of the facts that were just read (`rows`)."""
    from services.brain import answer_rules
    from services.stated_facts import store

    rules = answer_rules.of(store.Viewer(workspace_id, who.person_id, who.role or 'member'), rows, today)
    return [rule.as_context() for rule in rules[:RULES_MAX]]


def settings_security(who) -> dict:
    from services.auth import TWO_STEP_ROLES, two_step_required_for, two_step_state

    return {'two_step_on': bool(who.factors), 'required_here': bool(who.role in TWO_STEP_ROLES and two_step_required_for(who)),
            'state': two_step_state(who), 'aal': who.aal, 'factors': list(who.factors),
            'recovery_codes_left': who.recovery_codes_left, 'role': who.role}


# ------------------------------------------------------------------ settings.permissions

PERMISSION_COLUMNS = 'modes,paused,paused_at,updated_at'


def settings_permissions(client, workspace_id: str) -> dict:
    """The ONE read of What Kalmex may do (settings.permissions): the business's row of
    kalmex_agent_settings, read with the caller's own client (every member reads their business's row by its row
    rules), its modes over the defaults of each kind of action (services/agent/kinds.py, the one rule of what a kind
    may be set to). The window's route (GET /agent/settings, through services/agent/autonomy.py `settings`) and a
    `look settings.permissions one` read the same, so "is Kalmex paused?" is answered with the state the window shows.
    A business that never changed a setting has no row: it runs with the defaults, not paused (recorded, never "no
    record": the defaults are what a job reads). A job reads the same pause through autonomy.is_paused,
    which fails closed."""
    from services.agent import kinds
    rows = (client.table('kalmex_agent_settings').select(PERMISSION_COLUMNS).eq('user_id', str(workspace_id))
            .limit(1).execute().data or [])
    row = rows[0] if rows else {}
    return {'recorded': True, 'row': {'paused': bool(row.get('paused')), 'paused_at': row.get('paused_at'),
                                      'modes': kinds.effective_modes(row.get('modes')),
                                      'changed_at': row.get('updated_at'), 'set': bool(rows)}}
