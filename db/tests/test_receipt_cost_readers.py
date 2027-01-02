"""Receipt truth on a migration-built database,
PostgREST, the backend's real routes and a stand-in of the provider for every answer. No real AI call, no real
provider.

  1  what a turn, a receipt or a job cost is read only by a person who can read it. Straight from the data API (the
      publishable key and the person's own token, as the web app holds them), a member reads the charges of their
      own chat and of the business's shared work, never one of the owner's private chat; the owner never one of the
      member's private chat. Owners and admins read the business's totals (the AI cost and calls of today), every
      charge counted; a member cannot ask for them. Every page of GET /usage/ledger, and one charge by its id, follow
      the same rule.
  2  an automatic chat action is claimed in the database before the provider is asked: with two real connections,
      in both orders, a second opening of exactly the same action waits for the first and is refused, and a reply
      released as stopped cannot open one.
"""
from __future__ import annotations

import json
import os
import threading
import uuid
from decimal import Decimal

import httpx
import psycopg
import pytest

from db.tests import chat_fakes
from db.tests.chat_stream_fakes import business_with_a_key
from db.tests.job_worker_fakes import FakeProvider


def _stream(w, headers, cid, message, tid=None):
    from db.tests.test_conversation_db import ConversationModel
    from db.tests.chat_stream_helpers import ended

    tid = tid or str(uuid.uuid4())
    with ConversationModel().installed():
        sent = w['api'].post(f'/brain/v2/chats/{cid}/requests', headers=headers, json={'id': tid, 'message': message})
        assert sent.status_code == 202, sent.text
        with w['api'].stream('GET', f'/brain/v2/chats/{cid}/stream', headers=headers, timeout=60) as response:
            assert response.status_code == 200, response.read()
            for line in response.iter_lines():
                if line.startswith('data:'):
                    frame = json.loads(line.removeprefix('data:'))
                    if ended(tid)([frame]):
                        assert frame['data']['state'] in ('done', 'answered'), frame
                        return tid
    raise AssertionError('the request stream closed before its answer')


@pytest.fixture(scope='module')
def team(app_stack, request):
    from db.tests.test_browser_role_rights import table_rights
    from services.usage.meter import install
    s = app_stack
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        rights = table_rights(c)
    assert rights['kalmex_usage_ledger']['authenticated'] == ['SELECT']
    assert 'SELECT' not in rights['workspace_members']['authenticated']
    provider = FakeProvider()
    request.addfinalizer(provider.stop)
    before = os.environ.get('KALMEX_USAGE_PROVIDER_HOSTS')
    os.environ['KALMEX_USAGE_PROVIDER_HOSTS'] = json.dumps({provider.url.replace('http://', ''): 'anthropic'})
    request.addfinalizer(lambda: os.environ.pop('KALMEX_USAGE_PROVIDER_HOSTS', None) if before is None
                         else os.environ.__setitem__('KALMEX_USAGE_PROVIDER_HOSTS', before))
    install()
    owner, ws = business_with_a_key(s, 'Round three business')
    member = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')",
                  (ws, member.user_id))
    server = chat_fakes.serve(s.main.app)
    request.addfinalizer(server.stop)
    api = httpx.Client(base_url=server.url, timeout=120)
    ho = {'Authorization': f'Bearer {owner.token}', 'X-Kalmex-Workspace': ws}
    hm = {'Authorization': f'Bearer {member.token}', 'X-Kalmex-Workspace': ws}
    w = {'s': s, 'api': api, 'ws': ws, 'owner': owner, 'member': member, 'ho': ho, 'hm': hm}
    w['c_owner'] = api.post('/brain/v2/chats', headers=ho).json()['conversation_id']
    w['c_member'] = api.post('/brain/v2/chats', headers=hm).json()['conversation_id']
    w['t_owner'] = _stream(w, ho, w['c_owner'], 'opening hours for Friday')
    w['t_member'] = _stream(w, hm, w['c_member'], 'supplier list please')
    # the business's shared work (no turn, receipt or job of anyone's chat), a job of the business, and a charge whose
    # tag is not a well-formed id
    w['job'] = str(uuid.uuid4())
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into kalmex_jobs (id, user_id, kind, request, status) values (%s, %s, 'weekly_report', "
                  "'Weekly report', 'completed')", (w['job'], ws))
        for build, cost in (('', '0.0100'), (f"job:{w['job']}", '0.0200'), ('turn:not-an-id', '0.0400')):
            c.execute("insert into kalmex_usage_ledger (id, user_id, provider, feature, specialist, build, status, "
                      "basis, estimate_usd, cost_usd, settled_at) values (%s, %s, 'anthropic', 'receipts', 'analyst', %s, "
                      "'settled', 'measured', 1, %s, now())", (uuid.uuid4(), ws, build, cost))
    return w


def data_api(w, person, path):
    """The data API as the web app's own client: the publishable key and the person's own token."""
    return httpx.get(f"{w['s'].stack.url}/rest/v1/{path}", timeout=30, headers={
        'apikey': w['s'].stack.anon_key, 'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': w['ws']})


def today(w, headers) -> dict:
    """The figures of the business's day, as the Usage window reads them."""
    r = w['api'].get('/usage/period', params={'period': 'today'}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def spent_of_today(w, figures, more='', *args) -> Decimal:
    """The same sum from the ledger's own rows: the charges made since the business's midnight."""
    zone = figures['timezone']
    ((total,),) = stored(w, "select coalesce(sum(cost_usd), 0) from kalmex_usage_ledger where user_id = %s "
                            f"and reserved_at >= date_trunc('day', now() at time zone %s) at time zone %s {more}",
                         w['ws'], zone, zone, *args)
    return total


def by_tag(rows):
    out: dict[str, Decimal] = {}
    for r in rows:
        out[r.get('build') or ''] = out.get(r.get('build') or '', Decimal(0)) + Decimal(str(r.get('cost_usd') or 0))
    return out


def stored(w, sql, *args):
    with psycopg.connect(w['s'].stack.dsn()) as c:
        return c.execute(sql, args).fetchall()


# ------------------------------------------------------------------ 1: who reads a charge

def test_a_member_reads_no_charge_of_the_owners_private_chat_straight_from_the_data_api(team):
    w = team
    assert w['api'].get(f"/history/threads/{w['c_owner']}", headers=w['hm']).status_code in (403, 404)
    r = data_api(w, w['member'], f"kalmex_usage_ledger?select=id,build,cost_usd&user_id=eq.{w['ws']}")
    assert r.status_code == 200, r.text
    tags = by_tag(r.json())
    owner_turn = f"turn:{w['t_owner']}"
    ((owner_cost,),) = stored(w, 'select coalesce(sum(cost_usd), 0) from kalmex_usage_ledger where build = %s', owner_turn)
    assert owner_cost > 0, 'the owner\'s private turn has its charges'
    assert owner_turn not in tags, f'the member reads the cost of the owner\'s private turn: {sorted(tags)}'
    assert f"turn:{w['t_member']}" in tags and '' in tags and f"job:{w['job']}" in tags, 'their own, and shared work'
    assert 'turn:not-an-id' not in tags, 'a tag that names nothing is nobody\'s to read'
    # asked by its tag, by the id of one of its charges, or by an id-like filter: nothing
    one = data_api(w, w['member'], f'kalmex_usage_ledger?select=cost_usd&build=eq.{owner_turn}')
    assert one.status_code == 200 and one.json() == []
    (rid,), *_ = stored(w, 'select id::text from kalmex_usage_ledger where build = %s', owner_turn)
    assert data_api(w, w['member'], f'kalmex_usage_ledger?select=cost_usd&id=eq.{rid}').json() == []


def test_the_owner_reads_no_charge_of_a_members_private_chat_but_reads_the_business_totals(team):
    w = team
    r = data_api(w, w['owner'], f"kalmex_usage_ledger?select=build,cost_usd&user_id=eq.{w['ws']}")
    assert r.status_code == 200, r.text
    tags = by_tag(r.json())
    assert f"turn:{w['t_owner']}" in tags and f"turn:{w['t_member']}" not in tags
    # the figures of today: every charge of the business, the member's private chat included
    figures = today(w, w['ho'])
    total = spent_of_today(w, figures)
    assert figures['scope'] == 'business' and Decimal(str(figures['spent_usd'])) == total
    assert sum(f['calls'] for f in figures['by_feature']) >= len(r.json())
    assert total > sum(tags.values()), 'more than the rows the owner reads one by one'


def test_a_members_figures_of_the_day_count_only_what_they_may_read_and_the_totals_are_not_theirs(team):
    w = team
    figures = today(w, w['hm'])
    # what the member may read: their own turn, the business's shared work and its job (nothing else is in this
    # business), on the same day
    # (and the charges of their own requests outside a turn: person:<their id>)
    theirs = spent_of_today(w, figures, "and (build !~ '^(turn|receipt|job|person):' or build in (%s, %s, %s))",
                            f"turn:{w['t_member']}", f"job:{w['job']}", f"person:{w['member'].user_id}")
    all_cost = spent_of_today(w, figures)
    assert figures['scope'] == 'member' and Decimal(str(figures['spent_usd'])) == theirs
    assert 0 < theirs < all_cost, "the owner's private chat is not in it"
    asked = httpx.post(f"{w['s'].stack.url}/rest/v1/rpc/kalmex_usage_business_figures_v2", timeout=30, headers={
        'apikey': w['s'].stack.anon_key, 'Authorization': f"Bearer {w['member'].token}",
        'X-Kalmex-Workspace': w['ws']}, json={'p_user': w['ws'], 'p_period': 'today', 'p_start': None, 'p_end': None})
    assert asked.status_code in (401, 403) and '42501' in asked.text, asked.text
    # this month's summary - only what the member can read, never the business's
    summary = w['api'].get('/usage', headers=w['hm']).json()
    assert summary['scope'] == 'member' and Decimal(str(summary['spent_usd'])) < all_cost


def test_every_page_of_the_ledger_route_and_one_charge_by_its_id_follow_the_same_rule(team):
    w = team
    owner_turn, member_turn = f"turn:{w['t_owner']}", f"turn:{w['t_member']}"

    def pages(headers):
        seen, offset = [], 0
        while offset is not None:
            r = w['api'].get('/usage/ledger', params={'limit': 1, 'offset': offset}, headers=headers)
            assert r.status_code == 200, r.text
            seen += r.json()['charges']
            offset = r.json()['next_offset']
        return seen
    theirs, mine = pages(w['hm']), pages(w['ho'])
    assert len(theirs) > 2 and len(mine) > 2
    assert owner_turn not in {r['build'] for r in theirs} and member_turn in {r['build'] for r in theirs}
    assert member_turn not in {r['build'] for r in mine} and owner_turn in {r['build'] for r in mine}
    ids = {r['id'] for r in theirs}
    assert not ids & {r['id'] for r in mine if r['build'] == owner_turn}
    (rid,), *_ = stored(w, 'select id::text from kalmex_usage_ledger where build = %s', owner_turn)
    assert data_api(w, w['member'], f'kalmex_usage_ledger?select=build&id=eq.{rid}').json() == []
    assert data_api(w, w['owner'], f'kalmex_usage_ledger?select=build&id=eq.{rid}').json() == [{'build': owner_turn}]


def test_once_the_owner_shares_the_chat_its_charges_are_the_members_to_read(team):
    w = team
    owner_turn = f"turn:{w['t_owner']}"
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as c:
        c.execute('update kalmex_chat_directory set shared_at = now() where id = %s', (w['c_owner'],))
    try:
        r = data_api(w, w['member'], f'kalmex_usage_ledger?select=build,cost_usd&build=eq.{owner_turn}')
        assert r.status_code == 200 and r.json(), 'a shared chat\'s turn is the member\'s to read'
    finally:
        with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as c:
            c.execute('update kalmex_chat_directory set shared_at = null where id = %s', (w['c_owner'],))


# ------------------------------------------------------------------ The claim, with two real connections

def opening(tool, content, allowed=None):
    from tests.older_rows import by_rule
    from services.agent import receipts
    return receipts.seal({'kind': 'delete', 'status': 'running', 'action': 'Delete an e-mail', 'summary': 'Old mail',
                          'detail': {'tool': tool, 'content': content, 'claim': True,     # as the gate writes it
                                     'allowed_by': allowed or by_rule('delete')}}, turn_id='x')


def new_turn(c, ws, author, status='working'):
    cid, tid = uuid.uuid4(), uuid.uuid4()
    c.execute('insert into kalmex_chat_sessions (id, user_id, author_id) values (%s, %s, %s)', (cid, ws, author))
    c.execute("insert into kalmex_chat_turns (id, user_id, conversation_id, author_id, message, reply, status) "
              "values (%s, %s, %s, %s, 'Tell Ruth', '', %s)", (tid, ws, cid, author, status))
    return str(cid), str(tid)


def record(c, ws, cid, tid, key, entry):
    from psycopg.types.json import Jsonb
    return c.execute('select kalmex_private.kalmex_agent_receipt_record(%s, %s, %s, null, null, %s, %s)',
                     (ws, cid, tid, key, Jsonb(entry))).fetchone()[0]


def in_thread(fn):
    out = {}

    def run():
        try:
            out['value'] = fn()
        except Exception as exc:  # noqa: BLE001 - read by the test
            out['error'] = exc
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t, out


@pytest.mark.parametrize('first', ['a', 'b'])
def test_two_replies_opening_exactly_the_same_action_one_waits_for_the_other_and_is_refused(team, first):
    w = team
    dsn = w['s'].stack.dsn()
    content = {'id': f'mail-{first}', 'subject': f'Claim {first}'}
    entry = opening('delete_email', content)
    with psycopg.connect(dsn, autocommit=True) as c:
        turns = {k: new_turn(c, w['ws'], w['owner'].user_id) for k in 'ab'}
    second = 'b' if first == 'a' else 'a'
    with psycopg.connect(dsn) as one, psycopg.connect(dsn, autocommit=True) as two:
        cid, tid = turns[first]
        record(one, w['ws'], cid, tid, f'turn:{tid}:c1', entry)          # open, not committed yet
        cid2, tid2 = turns[second]
        t, out = in_thread(lambda: record(two, w['ws'], cid2, tid2, f'turn:{tid2}:c1', entry))
        t.join(1.5)
        assert t.is_alive(), 'the second opening waits for the first'
        one.commit()
        t.join(30)
        assert not t.is_alive()
        assert isinstance(out.get('error'), psycopg.errors.UniqueViolation), out
        assert 'kalmex_agent_receipts_one_action_started' in str(out['error'])
    with psycopg.connect(dsn, autocommit=True) as c:
        rows = c.execute("select turn_id::text, status from kalmex_agent_receipts where user_id = %s and "
                         "detail ->> 'content_hash' = %s", (w['ws'], entry['detail']['content_hash'])).fetchall()
        assert rows == [(turns[first][1], 'running')]
        # once the first has its answer, the claim is over: exactly this may be opened again (the repeat guard decides)
        record(c, w['ws'], *turns[first], f'turn:{turns[first][1]}:c1',
               {**entry, 'detail': {**entry['detail'], 'outcome': 'done', 'receipt': {'id': 'm1', 'status': 'done'}}})
        got = record(c, w['ws'], *turns[second], f'turn:{turns[second][1]}:c1', entry)
        assert got['status'] == 'running'


@pytest.mark.parametrize('first', ['release', 'claim'])
def test_a_reply_released_as_stopped_cannot_open_an_action_whichever_comes_first(team, first):
    w = team
    dsn = w['s'].stack.dsn()
    entry = opening('add_calendar_block', {'title': f'Visit {first}', 'start': '2026-11-25T10:00:00',
                                           'end': '2026-11-25T11:00:00'}, allowed=None)
    entry = {**entry, 'kind': 'record'}
    with psycopg.connect(dsn, autocommit=True) as c:
        cid, tid = new_turn(c, w['ws'], w['owner'].user_id)
    release = "update kalmex_chat_turns set status = 'failed' where id = %s and status = 'working'"
    with psycopg.connect(dsn) as one, psycopg.connect(dsn) as two:
        if first == 'release':
            one.execute(release, (tid,))                                   # the release, not committed yet
            t, out = in_thread(lambda: record(two, w['ws'], cid, tid, f'turn:{tid}:c1', entry))
            t.join(1.5)
            assert t.is_alive(), 'the opening waits for the release'
            one.commit()
            t.join(30)
            assert isinstance(out.get('error'), psycopg.errors.ObjectNotInPrerequisiteState), out
            assert 'no longer the working one' in str(out['error'])
            two.rollback()
        else:
            record(two, w['ws'], cid, tid, f'turn:{tid}:c1', entry)       # the claim, not committed yet
            t, out = in_thread(lambda: one.execute(release, (tid,)).rowcount)
            t.join(1.5)
            assert t.is_alive(), 'the release waits for the claim'
            two.commit()
            t.join(30)
            assert out.get('value') == 1, out
            one.commit()
    with psycopg.connect(dsn, autocommit=True) as c:
        rows = c.execute('select status from kalmex_agent_receipts where turn_id = %s', (tid,)).fetchall()
        # a release after the claim closes it as unknown in the same statement
        assert rows == ([] if first == 'release' else [('failed',)])
        # whatever came first, the released reply cannot open its next action now
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
            record(c, w['ws'], cid, tid, f'turn:{tid}:c2',
                   {**entry, 'detail': {**entry['detail'], 'content': {'title': 'Next', 'start': '2026-11-26T10:00:00',
                                                                       'end': '2026-11-26T11:00:00'}}})
