"""S18 - REGISTRY-SLICE-1 on a database built with every migration in the real order (checks/design-registry DESIGN.md
Part 4, Slice 1), through the real backend and PostgREST. Fakes only: no provider, no model, no network.

    case 2   ledger parity: `costs.charges one` of a request with two paid calls equals the sum of its ledger rows to
             the cent, lists both models, and equals what Usage and spending shows for those rows (GET /usage/ledger);
             a request that delegated splits the conversation's part from the work's
    case 4   rights: a member's read of the owner's private reply answers exactly as nothing recorded (the lookup
             and GET /brain/v2/requests/{rid}/charge); `total this_month` gives the owner the business's total and the
             member their readable sum, each equal to their own Usage window (GET /usage/period)
    line 5   the Usage window's figures do not change: GET /usage, /usage/period and /usage/ledger give, for an owner and
             a member, exactly what the routes gave before the registry (their bodies before this change are kept
             below, verbatim, as the reference)
    note     kalmex_request_note: only the request's writer, with its current lease, writes a note; never a person
             with a made-up lease, never another business, never another type
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import psycopg
import pytest

from db.tests.test_b5_p3a_db import _as, trip  # noqa: F401
from db.tests.test_b5_p5_merge_db import role_request
from db.tests.test_request_record import begin, db, team  # noqa: F401

LEDGER_FIELDS = ('id,provider,model,feature,specialist,build,optional,status,basis,estimate_usd,cost_usd,units,'
                 'attempt,reason,reserved_at,settled_at,request_ref')


def new_chat(s, person, ws) -> str:
    r = s.call('POST', '/brain/v2/chats', person.token, ws)
    assert r.status_code == 201, r.text
    return r.json()['conversation_id']


def put(c, ws, tag, cost, *, model='claude-sonnet-5-5', part='conversation', feature='conversation', status='settled',
        at=None, basis='measured') -> str:
    rid = str(uuid.uuid4())
    at = at or datetime.now(timezone.utc) - timedelta(minutes=1)
    c.execute('insert into public.kalmex_usage_ledger (id, user_id, provider, model, feature, specialist, build, '
              'status, basis, estimate_usd, cost_usd, reserved_at, settled_at) values '
              "(%s, %s, 'anthropic', %s, %s, %s, %s, %s, %s, 0.05, %s, %s, %s)",
              (rid, ws, model, feature, part, tag, status, '' if status == 'reserved' else basis,
               None if status == 'reserved' else Decimal(str(cost)), at, None if status == 'reserved' else at))
    return rid


def client_of(t, person):
    from services.supabase_client import RequestAccess
    return RequestAccess(person.token, t['ws'], '/test').client()


@pytest.fixture(scope='module')
def costs(team):
    """The owner's private chat with two replies (the second with a lookup round: two paid calls; the first delegated:
    a conversation call and a work call), a member's own chat with one reply, and a charge of business work."""
    t = team
    s = t['s']
    owner_chat, member_chat = new_chat(s, t['owner'], t['ws']), new_chat(s, t['member'], t['ws'])
    with db(s) as c:
        first, _ = begin(c, t['owner'], t['ws'], owner_chat, 'Find solar tenders')
        second, _ = begin(c, t['owner'], t['ws'], owner_chat, 'What did that cost?')
        mine, _ = begin(c, t['member'], t['ws'], member_chat, 'Hello')
        # each charge at its own time, in call order (L5 of the check: two rows written a moment apart can get the
        # same time on this clock, and the models of a reply are listed in call order)
        at = [datetime.now(timezone.utc) - timedelta(minutes=2) + timedelta(seconds=n) for n in range(6)]
        put(c, t['ws'], f'turn:{first}', '0.00412', at=at[0])
        put(c, t['ws'], f'turn:{first}', '0.25', model='claude-opus-5-5', part='work', feature='think', at=at[1])
        put(c, t['ws'], f'turn:{second}', '0.00312', at=at[2])
        put(c, t['ws'], f'turn:{second}', '0.00087', model='claude-haiku-5-5', at=at[3])
        put(c, t['ws'], f'turn:{mine}', '0.002', at=at[4])
        put(c, t['ws'], '', '0.5', part='work', feature='weekly_report', at=at[5])  # the business's own work
    return {**t, 'first': first, 'second': second, 'mine': mine, 'owner_chat': owner_chat, 'member_chat': member_chat}


# ------------------------------------------------------------------ case 2: ledger parity

def test_case2_one_reply_equals_its_ledger_rows_and_the_usage_window(costs):
    from services.registry import look
    t = costs
    owner = client_of(t, t['owner'])
    ctx = look.Context(client=owner, workspace_id=t['ws'], earlier=((t['first'], 1), (t['second'], 2)))
    import json
    got = json.loads(look.run({'item': 'costs.charges', 'op': 'one', 'of': 'last'}, ctx).content)
    row = got['row']
    assert got['recorded'] and row['request'] == 2 and row['charges'] == 2 and row['open'] == 0
    assert Decimal(str(row['cost_usd'])) == Decimal('0.00399') == Decimal(str(row['total_usd']))
    assert [m['model'] for m in row['models']] == ['claude-sonnet-5-5', 'claude-haiku-5-5']
    with db(t['s']) as c:
        sql = c.execute('select sum(cost_usd), count(*) from public.kalmex_usage_ledger where build = %s',
                        (f"turn:{t['second']}",)).fetchone()
    assert Decimal(str(row['total_usd'])) == sql[0] and row['charges'] == sql[1]
    # what Usage and spending shows for those rows (every charge, the tag shown to whoever can read it)
    shown = []
    offset = 0
    while offset is not None:
        page = t['s'].call('GET', f'/usage/ledger?period=this_month&limit=100&offset={offset}', t['owner'].token, t['ws'])
        assert page.status_code == 200, page.text
        shown += page.json()['charges']
        offset = page.json()['next_offset']
    on_screen = sum(Decimal(str(r['cost_usd'])) for r in shown if r['build'] == f"turn:{t['second']}")
    assert on_screen == Decimal(str(row['total_usd']))
    # the request that delegated: the reply's cost is the conversation's part
    prev = json.loads(look.run({'item': 'costs.charges', 'op': 'one', 'of': 'previous'}, ctx).content)['row']
    assert {p['part']: Decimal(str(p['cost_usd'])) for p in prev['parts']} == {
        'conversation': Decimal('0.00412'), 'work': Decimal('0.25')}
    assert Decimal(str(prev['cost_usd'])) == Decimal('0.00412')
    # the price mark and its route read the same function
    mark = t['s'].call('GET', f"/brain/v2/requests/{t['second']}/charge", t['owner'].token, t['ws'])
    assert mark.status_code == 200, mark.text
    assert mark.json()['recorded'] and mark.json()['cost_usd'] == row['cost_usd'] and mark.json()['models'] == row['models']


# ------------------------------------------------------------------ case 4: rights

def test_case4_a_member_reads_the_owners_private_reply_as_nothing_recorded(costs):
    import json

    from services.registry import look
    t = costs
    member = client_of(t, t['member'])
    ctx = look.Context(client=member, workspace_id=t['ws'], earlier=((t['first'], 1), (t['second'], 2)))
    theirs = json.loads(look.run({'item': 'costs.charges', 'op': 'one', 'of': 'last'}, ctx).content)
    empty = look.Context(client=member, workspace_id=t['ws'], earlier=((str(uuid.uuid4()), 2),))
    nothing = json.loads(look.run({'item': 'costs.charges', 'op': 'one', 'of': 'last'}, empty).content)
    drop = ('as_of',)
    assert theirs['recorded'] is False and theirs['why'] == 'none'
    assert {k: v for k, v in theirs.items() if k not in drop} == {k: v for k, v in nothing.items() if k not in drop}
    assert look.charge(member, t['ws'], t['second']) is None
    # the route: the request of a private chat is not the member's to name (the same answer as no such request)
    for rid in (t['second'], str(uuid.uuid4())):
        r = t['s'].call('GET', f'/brain/v2/requests/{rid}/charge', t['member'].token, t['ws'])
        assert r.status_code == 404, r.text
    # their own reply they read
    own = look.Context(client=member, workspace_id=t['ws'], earlier=((t['mine'], 1),))
    mine = json.loads(look.run({'item': 'costs.charges', 'op': 'one', 'of': 'last'}, own).content)
    assert mine['recorded'] and Decimal(str(mine['row']['cost_usd'])) == Decimal('0.002')
    # another business reads nothing of this one
    other = client_of({**t, 'ws': t['other_ws']}, t['other'])
    try:
        got = look.charge(other, t['ws'], t['second'])
    except Exception:  # noqa: BLE001 - refused outright: another business's header
        got = None
    assert got is None


@pytest.mark.parametrize('who, scope', [('owner', 'business'), ('admin', 'business'), ('member', 'readable')])
def test_case4_total_this_month_is_each_persons_usage_window_figure(costs, who, scope):
    import json

    from services.registry import look
    t = costs
    person = t[who]
    got = json.loads(look.run({'item': 'costs.charges', 'op': 'total', 'period': 'this_month'},
                              look.Context(client=client_of(t, person), workspace_id=t['ws'])).content)
    window = t['s'].call('GET', '/usage/period?period=this_month', person.token, t['ws'])
    assert window.status_code == 200, window.text
    assert got['recorded'] and got['scope'] == scope
    assert Decimal(str(got['value_usd'])) == Decimal(str(window.json()['spent_usd']))
    if who == 'member':
        # their own reply and the business's work: never the owner's private replies
        assert Decimal(str(got['value_usd'])) == Decimal('0.502')
    else:
        # every charge of the business, the member's and the owner's private ones included, as a sum only
        assert Decimal(str(got['value_usd'])) == Decimal('0.76011')


# ------------------------------------------------------------------ line 5: the Usage window does not change

def _before_usage(client, user_id):
    """GET /usage as it was before the registry (routers/usage.py at f14c6f3f), with the caller's client."""
    from services.locale_defaults import PROVIDER_CURRENCY
    from services.usage.ledger import business_figures, default_cap, readable_summary
    got = client.rpc('kalmex_usage_summary', {'p_user': user_id, 'p_default_cap': str(default_cap())}).execute().data or {}
    if not business_figures(got):
        got = {**got, **readable_summary(client, user_id, str(got.get('period')))}
    return {**got, 'cost_currency': PROVIDER_CURRENCY}


def _before_period(client, user_id, period):
    from services.usage.ledger import default_cap
    args = {'p_user': user_id, 'p_period': period, 'p_start': None, 'p_end': None}
    figures = client.rpc('kalmex_usage_figures_v2', args).execute().data   # S121: the period answer keeps its basis
    month = client.rpc('kalmex_usage_summary', {'p_user': user_id, 'p_default_cap': str(default_cap())}).execute().data or {}
    return {**figures, 'current_month': month, 'cost_currency': 'USD'}


def _before_ledger(client, user_id, period, limit, offset):
    from services.usage.ledger import shown
    query = client.table('kalmex_usage_ledger').select(LEDGER_FIELDS).eq('user_id', user_id)
    if period:
        dates = client.rpc('kalmex_usage_bounds', {'p_user': user_id, 'p_period': period, 'p_start': None,
                                                   'p_end': None}).execute().data[0]
        query = query.gte('reserved_at', dates['starts_at']).lt('reserved_at', dates['ends_at'])
    rows = query.order('reserved_at', desc=True).order('id', desc=True).range(offset, offset + limit).execute().data or []
    return {'charges': shown(client, user_id, rows[:limit]), 'next_offset': offset + limit if len(rows) > limit else None}


@pytest.mark.parametrize('who', ['owner', 'admin', 'member'])
def test_line5_the_usage_routes_give_what_they_gave_before(costs, who):
    t = costs
    person = t[who]
    client = client_of(t, person)
    s = t['s']
    now = s.call('GET', '/usage', person.token, t['ws'])
    assert now.status_code == 200 and now.json() == _before_usage(client, t['ws'])
    for period in ('today', 'yesterday', 'last_7_days', 'this_month', 'last_month', 'this_year'):
        now = s.call('GET', f'/usage/period?period={period}', person.token, t['ws'])
        assert now.status_code == 200 and now.json() == _before_period(client, t['ws'], period), period
    for period, limit, offset in ((None, 30, 0), ('this_month', 2, 0), ('this_month', 2, 2), ('today', 100, 0)):
        q = f'?limit={limit}&offset={offset}' + (f'&period={period}' if period else '')
        now = s.call('GET', f'/usage/ledger{q}', person.token, t['ws'])
        expected = _before_ledger(client, t['ws'], period, limit, offset)
        # Only a charge for this reader's own private chat links to its request.
        links = {'owner': ('first', 'second'), 'member': ('mine',), 'admin': ()}
        for charge in expected['charges']:
            for key in links[who]:
                if charge.get('build') == f'turn:{t[key]}':
                    charge['message'] = {'chat': str(t[who + '_chat']), 'request': str(t[key])}
        assert now.status_code == 200 and now.json() == expected, q
    bad = s.call('GET', '/usage/period?period=custom&start=2020-01-01&end=2021-01-01', person.token, t['ws'])
    assert (bad.status_code, bad.json()['detail']) == (422, 'usage_range_year')
    bad = s.call('GET', '/usage/ledger?period=custom&start=2024-03-01&end=2024-02-29', person.token, t['ws'])
    assert (bad.status_code, bad.json()['detail']) == (422, 'usage_range_dates')


# ------------------------------------------------------------------ the note's own rights

def test_only_the_writer_with_its_lease_writes_a_note(costs):
    t = costs
    with db(t['s']) as c:
        rid, lease, cid, _ = role_request(c, t, cid=t['owner_chat'])
        data = {'item': 'costs.charges', 'op': 'one', 'asked': {'of': 'last'}, 'recorded': False, 'figures': {}}
        got = _as(c, t, 'kalmex_request_note', t['ws'], rid, lease, 'lookup.done', data)
        assert got['seq'] > 0

        def refused(*args, person=None):
            try:
                _as(c, t, 'kalmex_request_note', *args, person=person)
            except psycopg.Error as exc:
                return exc.sqlstate
            return None
        assert refused(t['ws'], rid, str(uuid.uuid4()), 'lookup.done', data) == '55000', 'a made-up lease'
        assert refused(t['ws'], rid, lease, 'notice', data) == '22023', 'only the two note types'
        assert refused(t['ws'], rid, lease, 'answer.committed', data) == '22023'
        assert refused(t['ws'], rid, lease, 'lookup.done', {'x': 'y' * 9000}) == '22023', 'under 8 KB'
        assert refused(t['ws'], rid, lease, 'lookup.done', data, person=t['member']) == '42501', "the owner's chat"
        assert refused(t['ws'], str(uuid.uuid4()), lease, 'lookup.done', data) == '42501', 'no such request'
        with c.transaction():
            c.execute("update kalmex_private.front_leases set until = now() - interval '1 minute' where request_id = %s",
                      (rid,))
        assert refused(t['ws'], rid, lease, 'request.charged', data) == '55000', 'a lapsed lease'
        n = c.execute("select count(*) from public.kalmex_request_events where request_id = %s and type = 'lookup.done'",
                      (rid,)).fetchone()[0]
        assert n == 1
    # another business, naming this one, is refused before the body
    with db(t['s']) as c:
        other = {**t, 'owner': t['other']}
        try:
            _as(c, other, 'kalmex_request_note', t['ws'], rid, lease, 'lookup.done', data)
            assert False, 'another business wrote a note'
        except psycopg.Error as exc:
            assert exc.sqlstate == '42501'
