"""What an approved action came to and what a message cost, as the stored rows and their readers tell it, on the real database
with fake providers."""
from __future__ import annotations

import asyncio
import json
import os
from collections import Counter, defaultdict
from decimal import Decimal

import httpx
import psycopg
import pytest

from db.tests import chat_fakes
from db.tests.chat_stream_fakes import business_with_a_key
from db.tests.job_worker_fakes import FakeProvider
from db.tests.test_mind_db import ask, decide

class Customers:
    """The one door of an approved customer (services/agent/connectors.py act): counts each run by its name; `answers` holds what
    the store says instead of saving it, `slow` how long the answer takes after it was saved."""

    def __init__(self, act):
        self.real, self.runs, self.answers, self.slow = act, Counter(), {}, 0.0

    async def act(self, tool, content, key, ctx):
        name = content['name']
        self.runs[name] += 1
        if name in self.answers:
            from services.agent import connectors
            real, connectors._save_customer = connectors._save_customer, lambda *_: self.answers[name]
            try:
                return await self.real(tool, content, key, ctx)
            finally:
                connectors._save_customer = real
        got = await self.real(tool, content, key, ctx)
        await asyncio.sleep(self.slow)
        return got


@pytest.fixture(scope='module')
def day(app_stack, request):
    from services.agent import connectors
    from services.usage.meter import install
    s = app_stack
    provider = FakeProvider()
    request.addfinalizer(provider.stop)
    before = os.environ.get('KALMEX_USAGE_PROVIDER_HOSTS')
    os.environ['KALMEX_USAGE_PROVIDER_HOSTS'] = json.dumps({provider.url.replace('http://', ''): 'anthropic'})
    request.addfinalizer(lambda: os.environ.pop('KALMEX_USAGE_PROVIDER_HOSTS', None) if before is None
                         else os.environ.__setitem__('KALMEX_USAGE_PROVIDER_HOSTS', before))
    install()
    owner, ws = business_with_a_key(s, 'Receipt truth day')
    book = Customers(connectors.act)
    connectors.act = book.act
    request.addfinalizer(lambda: setattr(connectors, 'act', book.real))
    server = chat_fakes.serve(s.main.app)
    request.addfinalizer(server.stop)
    api = httpx.Client(base_url=server.url, timeout=120)
    h = {'Authorization': f'Bearer {owner.token}', 'X-Kalmex-Workspace': ws}
    cid = api.post('/brain/v2/chats', headers=h).json()['conversation_id']
    w = {'s': s, 'api': api, 'h': h, 'ws': ws, 'owner': owner, 'cid': cid, 'book': book}

    from db.tests.test_receipt_cost_readers import _stream
    w['t_first'], w['a_first'], w['first'] = approve(w, 'Dana Stone')
    w['t_follow'] = _stream(w, h, cid, 'Please keep the address of Tom Baker.')
    w['a_open'] = ask(w, cid, w['t_follow'], 'save_customer', {'name': 'Tom Baker'})['action_id']
    book.answers['Ruth Gray'] = {'status': 'accepted'}
    w['t_ambiguous'], w['a_ambiguous'], w['ambiguous'] = approve(w, 'Ruth Gray')
    with psycopg.connect(s.stack.dsn()) as c:
        c.row_factory = psycopg.rows.dict_row
        w['ledger'] = c.execute('select build, feature, cost_usd, status from public.kalmex_usage_ledger '
                                'where user_id = %s', (ws,)).fetchall()
        w['rows'] = c.execute('select id, approval_id::text, outcome_key, kind, status, detail from public.kalmex_agent_receipts '
                              'where user_id = %s', (ws,)).fetchall()
    return w


def approve(w, name):
    """A message, the card it leads to and its yes: (the message, the card's id, the answer of the yes)."""
    from db.tests.test_receipt_cost_readers import _stream
    tid = _stream(w, w['h'], w['cid'], f'Please keep the address of {name}.')
    aid = ask(w, w['cid'], tid, 'save_customer', {'name': name})['action_id']
    return tid, aid, decide(w, aid, 'approve')


def card_of(w, aid):
    with psycopg.connect(w['s'].stack.dsn()) as c:
        c.row_factory = psycopg.rows.dict_row
        return c.execute('select * from public.kalmex_chat_approvals where id = %s', (aid,)).fetchone()


def line(w, aid):
    found = [r for r in w['rows'] if r['approval_id'] == aid]
    assert len(found) == 1, (aid, w['rows'])
    return found[0]


def test_every_stored_line_states_its_outcome_and_who_allowed_it(day):
    # the card nobody pressed has no line: nothing was done yet
    assert {r['approval_id'] for r in day['rows']} == {day['a_first'], day['a_ambiguous']}
    for row in day['rows']:
        assert row['detail']['outcome'] in ('done', 'unknown'), row
        assert row['detail']['allowed_by'] == {'by': 'approval', 'approval_id': row['approval_id'], 'state': 'approved',
                                               'approved_by': str(day['owner'].user_id)}, row


def test_an_approved_action_is_done_by_the_providers_word(day):
    assert day['first'].status_code == 200, day['first'].text
    assert card_of(day, day['a_first'])['status'] == 'done'
    assert (line(day, day['a_first'])['status'], line(day, day['a_first'])['detail']['outcome']) == ('done', 'done')


def test_an_action_the_provider_only_accepted_is_unknown_never_done(day):
    card = card_of(day, day['a_ambiguous'])
    from services import chat_approvals
    assert (card['status'], chat_approvals.error_code(card['error'])) == ('failed', 'not_confirmed'), card
    shown = chat_approvals.view(card, str(day['owner'].user_id))
    assert (shown['state'], shown['action_outcome']) == ('unknown', 'unknown'), 'the card says "Not confirmed", never "Failed"'
    stored = line(day, day['a_ambiguous'])
    assert stored['detail']['outcome'] == 'unknown'
    assert day['book'].runs == {'Dana Stone': 1, 'Ruth Gray': 1}, 'it ran once and is not repeated'


def test_the_cost_of_each_turn_sums_from_its_tag_in_the_one_ledger(day):
    from services.supabase_client import RequestAccess
    from services.usage.ledger import cost_by_tag
    ledger = day['ledger']
    assert ledger and all(r['status'] == 'settled' for r in ledger)

    def total(tag):
        return sum((r['cost_usd'] for r in ledger if r['build'] == tag), Decimal(0))
    client = RequestAccess(day['owner'].token, day['ws'], '/test').client()      # the person's own token
    for turn in ('t_first', 't_follow', 't_ambiguous'):
        tag = f'turn:{day[turn]}'
        calls = [r for r in ledger if r['build'] == tag]
        assert len(calls) == 1, (turn, 'every model call of the turn carries its tag')
        got = cost_by_tag(client, day['ws'], tag)
        assert got['recorded'] and got['charges'] == len(calls) and got['open'] == 0
        assert Decimal(str(got['total_usd'])).quantize(Decimal('0.00000001')) == total(tag) > 0
    # one ledger: every charge of the day is under exactly one of the day's tags
    assert {r['build'] for r in ledger} == {f'turn:{day[t]}' for t in ('t_first', 't_follow', 't_ambiguous')}
    assert cost_by_tag(client, day['ws'], 'turn:00000000-0000-0000-0000-000000000000')['recorded'] is False


# ------------------------------------------------------------------ one ledger and its tags

def test_the_time_limit_after_the_provider_took_it_is_unknown(day, monkeypatch):
    """chat_approvals.RUN_TIMEOUT ends the run after the provider took the action: not known, never failed."""
    from services import chat_approvals
    monkeypatch.setattr(chat_approvals, 'RUN_TIMEOUT', 1.5)
    monkeypatch.setattr(day['book'], 'slow', 4.0)
    _, aid, _ = approve(day, 'Hannah Cole')
    assert day['book'].runs['Hannah Cole'] == 1, 'it ran'
    with psycopg.connect(day['s'].stack.dsn()) as c:
        assert c.execute("select count(*) from public.kalmex_customers where user_id = %s and name = 'Hannah Cole'",
                         (day['ws'],)).fetchone()[0] == 1
    shown = chat_approvals.view(card_of(day, aid), str(day['owner'].user_id))
    assert (shown['state'], shown['action_outcome'], shown['error_code']) == ('unknown', 'unknown', 'action_timeout'), shown


def test_a_tags_cost_is_read_only_by_a_person_who_can_read_the_turn_itself(day):
    """The owner's chat is private: a member of the same business (an admin) reads nothing of the cost of its turns;
    another business reads nothing. Once the chat is shared the member reads both."""
    from services.supabase_client import RequestAccess
    from services.usage.ledger import cost_by_tag
    w, s = day, day['s']
    turn = f"turn:{w['t_first']}"
    owner = RequestAccess(w['owner'].token, w['ws'], '/test').client()
    assert cost_by_tag(owner, w['ws'], turn)['recorded']
    m = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into workspace_members (workspace_id, user_id, role) values (%s, %s, 'admin')",
                  (w['ws'], m.user_id))
    member = RequestAccess(m.token, w['ws'], '/test').client()
    hm = {'Authorization': f'Bearer {m.token}', 'X-Kalmex-Workspace': w['ws']}
    assert w['api'].get(f"/history/threads/{w['cid']}", headers=hm).status_code in (403, 404)
    for tag in (turn, f"turn:{w['t_follow']}"):
        got = cost_by_tag(member, w['ws'], tag)
        assert got == {'tag': tag, 'recorded': False, 'charges': 0, 'total_usd': 0.0, 'basis': 'estimated',
                       'open': 0, 'models': [], 'parts': []}, 'a member never sees the cost of the owner\'s private turns'
    other, wb = s.owner_with_workspace('Receipt truth other business')
    for client_ws in (wb, w['ws']):
        try:
            got = cost_by_tag(RequestAccess(other.token, client_ws, '/test').client(), w['ws'], turn)
        except Exception:  # noqa: BLE001 - refused outright with the other business's header
            continue
        assert got['recorded'] is False
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('update kalmex_chat_directory set shared_at = now() where id = %s', (w['cid'],))
    try:
        assert w['api'].get(f"/history/threads/{w['cid']}", headers=hm).status_code == 200
        assert cost_by_tag(member, w['ws'], turn)['recorded'], 'a shared chat: its turn and its cost are readable'
    finally:
        with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
            c.execute('update kalmex_chat_directory set shared_at = null where id = %s', (w['cid'],))


def test_a_member_reads_no_tag_of_the_owners_private_turns_from_the_ledger_route_and_the_owner_reads_them(day):
    """The member cannot open the owner's chat and `cost_by_tag` refuses them, but
    `GET /usage/ledger` gave them every row's tag, so the exact cost of each private turn."""
    from services.supabase_client import RequestAccess
    from services.usage.ledger import cost_by_tag

    from db.tests.test_receipt_cost_readers import data_api
    w, s = day, day['s']
    m = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')",
                  (w['ws'], m.user_id))
    hm = {'Authorization': f'Bearer {m.token}', 'X-Kalmex-Workspace': w['ws']}
    turn = f"turn:{w['t_first']}"
    owners = cost_by_tag(RequestAccess(w['owner'].token, w['ws'], '/test').client(), w['ws'], turn)
    assert owners['recorded'] and owners['total_usd'] > 0

    def ledger(headers):
        seen, offset = [], 0
        while offset is not None:
            r = w['api'].get('/usage/ledger', params={'limit': 100, 'offset': offset}, headers=headers)
            assert r.status_code == 200, r.text
            seen += r.json()['charges']
            offset = r.json()['next_offset']
        by_tag = defaultdict(Decimal)
        for row in seen:
            by_tag[row.get('build') or ''] += Decimal(str(row.get('cost_usd') or 0))
        return seen, by_tag
    assert w['api'].get(f"/history/threads/{w['cid']}", headers=hm).status_code in (403, 404)
    theirs, by_tag = ledger(hm)
    assert [t for t in by_tag if t] == [], f'a member reads a tag of a private turn, receipt or job: {sorted(by_tag)}'
    mine, tags = ledger(w['h'])
    # The ledger's read rule itself keeps every charge of the owner's private chat from the member (the
    # rows, not only their tags); this day has no charge of shared work, so the member reads none of it
    assert not {r['id'] for r in theirs} & {r['id'] for r in mine if r['build']}, 'no charge of the private chat'
    assert float(tags[turn]) == pytest.approx(owners['total_usd'], abs=1e-9), 'the owner reads their own turn'
    # one charge by its id: the same rule (the member cannot reach it at all)
    row = next(r for r in mine if r['build'] == turn)
    one = f"kalmex_usage_ledger?select=build&id=eq.{row['id']}"
    assert data_api(w, m, one).json() == [] and data_api(w, w['owner'], one).json() == [{'build': turn}]
    # once the chat is shared, its turns and their cost are the member's to read
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('update kalmex_chat_directory set shared_at = now() where id = %s', (w['cid'],))
    try:
        _, shared = ledger(hm)
        assert float(shared[turn]) == pytest.approx(owners['total_usd'], abs=1e-9)
    finally:
        with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
            c.execute('update kalmex_chat_directory set shared_at = null where id = %s', (w['cid'],))
    # another business reads nothing of this one
    other, wb = s.owner_with_workspace('Receipt truth ledger other business')
    theirs_b, _ = ledger({'Authorization': f'Bearer {other.token}', 'X-Kalmex-Workspace': wb})
    assert not [r for r in theirs_b if r['id'] in {x['id'] for x in mine}]


def test_a_tags_cost_is_read_past_a_thousand_charges_and_counts_what_is_open(day):
    """Last in the file (it adds charges to one turn's tag): 1,200 more charges under the tag, 3 of them still
    reserved. The total is the ledger's own sum, not the first page of it."""
    from services.supabase_client import RequestAccess
    from services.usage.ledger import cost_by_tag
    w, s = day, day['s']
    tag = f"turn:{w['t_follow']}"
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        cols = [r[0] for r in c.execute(
            "select column_name from information_schema.columns where table_schema = 'public' and "
            "table_name = 'kalmex_usage_ledger' and is_generated = 'NEVER' order by ordinal_position").fetchall()]
        src = c.execute('select id from public.kalmex_usage_ledger where user_id = %s and build = %s limit 1',
                        (w['ws'], tag)).fetchone()[0]
        others = [col for col in cols if col != 'id']
        copy = 'insert into public.kalmex_usage_ledger (id, {into}) select gen_random_uuid(), {what} from '                'public.kalmex_usage_ledger, generate_series(1, %s) where id = %s'
        c.execute(copy.format(into=', '.join(others), what=', '.join(others)), (1197, src))
        # three more that are reserved and not settled yet: no cost, counted as open
        still_open = {'status': "'reserved'", 'cost_usd': 'null', 'settled_at': 'null', 'basis': "''"}
        c.execute(copy.format(into=', '.join(others), what=', '.join(still_open.get(col, col) for col in others)),
                  (3, src))
        count, total = c.execute('select count(*), coalesce(sum(cost_usd), 0) from public.kalmex_usage_ledger '
                                 'where user_id = %s and build = %s', (w['ws'], tag)).fetchone()
    assert count > 1200
    got = cost_by_tag(RequestAccess(w['owner'].token, w['ws'], '/test').client(), w['ws'], tag)
    assert got['charges'] == count and got['open'] == 3
    assert Decimal(str(got['total_usd'])).quantize(Decimal('0.00000001')) == Decimal(total).quantize(
        Decimal('0.00000001'))
