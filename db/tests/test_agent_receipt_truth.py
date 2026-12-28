"""Current paid requests, carried approvals and historical receipt reads on the real database with fake providers."""
from __future__ import annotations

import asyncio
import json
import os
import uuid
from collections import defaultdict
from decimal import Decimal

import httpx
import psycopg
import pytest

from db.tests import chat_fakes
from db.tests.chat_stream_fakes import business_with_a_key, flag_on
from db.tests.s11_fakes import FakeProvider
from db.tests.test_agent_runtime_db import Book, approvals, decide, pending_card, receipts

BODY = {'model': 'claude-haiku-5-5', 'max_tokens': 200, 'messages': [{'role': 'user', 'content': 'x' * 800}]}


class MeteredBook(Book):
    """The scripted model, with one metered HTTP call to the fake provider for every answer (as a real model call
    is): the meter writes its ledger row with the tags in force."""

    def __init__(self, provider):
        super().__init__()
        self.provider = provider

    async def __call__(self, option, request, *, workspace_id='', on_text=None):
        async with httpx.AsyncClient(timeout=30) as c:
            await c.post(self.provider.url + '/v1/messages', json=BODY)
        return await super().__call__(option, request, workspace_id=workspace_id, on_text=on_text)


def paying_connectors(world, provider):
    """The fake connections, where every outward action also spends (one metered call), as a paid provider would."""
    from tests.agent_fakes import FakeConnectors

    class Paying(FakeConnectors):
        async def act(self, tool, content, key, ctx):
            async with httpx.AsyncClient(timeout=30) as c:
                await c.post(provider.url + '/v1/messages', json=BODY)
            return await super().act(tool, content, key, ctx)
    return Paying(world)


@pytest.fixture(scope='module')
def day(app_stack, request):
    from services.agent import connectors
    from services.usage.meter import install
    from tests.agent_fakes import FakeWorld
    s = app_stack
    provider = FakeProvider()
    request.addfinalizer(provider.stop)
    before = os.environ.get('KALMEX_USAGE_PROVIDER_HOSTS')
    os.environ['KALMEX_USAGE_PROVIDER_HOSTS'] = json.dumps({provider.url.replace('http://', ''): 'anthropic'})
    request.addfinalizer(lambda: os.environ.pop('KALMEX_USAGE_PROVIDER_HOSTS', None) if before is None
                         else os.environ.__setitem__('KALMEX_USAGE_PROVIDER_HOSTS', before))
    install()
    owner, ws = business_with_a_key(s, 'Receipt truth day')
    flag_on(s, 'chat_approvals', ws)
    fake = FakeWorld()
    connectors.install(ws, paying_connectors(fake, provider))
    request.addfinalizer(lambda: connectors.uninstall(ws))
    server = chat_fakes.serve(s.main.app)
    request.addfinalizer(server.stop)
    api = httpx.Client(base_url=server.url, timeout=120)
    h = {'Authorization': f'Bearer {owner.token}', 'X-Kalmex-Workspace': ws}
    cid = api.post('/brain/v2/chats', headers=h).json()['conversation_id']
    w = {'s': s, 'api': api, 'h': h, 'ws': ws, 'owner': owner, 'cid': cid, 'fake': fake}

    from db.tests.test_receipt_truth_round3 import _stream
    w['t_first'], w['a_first'], code, card = approve_a_delete(w, 'spring offer', 'Spring offer')
    assert code == 200 and card['state'] == 'done', card
    w['t_follow'] = _stream(w, h, cid, 'Please prepare a follow up delete.')
    pending_card(w, 'delete_email', {'id': f'mail-{uuid.uuid4()}', 'subject': 'Follow up'}, w['t_follow'])
    fake.answers['delete_email'] = {'status': 'accepted'}
    try:
        w['t_ambiguous'], w['a_ambiguous'], w['ambiguous_code'], w['ambiguous_card'] = approve_a_delete(
            w, 'price list', 'Price list')
    finally:
        fake.answers.clear()
    w['receipts'] = receipts(w)
    with psycopg.connect(s.stack.dsn()) as c:
        c.row_factory = psycopg.rows.dict_row
        w['ledger'] = c.execute('select build, feature, cost_usd, status from public.kalmex_usage_ledger '
                                'where user_id = %s', (ws,)).fetchall()
        w['rows'] = c.execute('select id, outcome_key, kind, status, detail from public.kalmex_agent_receipts '
                              'where user_id = %s', (ws,)).fetchall()
    return w


def one(w, **where):
    found = [r for r in w['receipts'] if all(r.get(k) == v for k, v in where.items())]
    assert len(found) == 1, (where, [(r['kind'], r['status'], r['summary']) for r in w['receipts']])
    return found[0]


def test_every_receipt_of_the_day_states_its_outcome_and_who_allowed_it(day):
    assert len(day['receipts']) == 3
    for r in day['receipts']:
        assert r['outcome'] in ('done', 'waiting', 'failed', 'unknown'), r
        assert r['allowed_by'].get('by') in ('approval', 'rule', 'request'), r
    for row in day['rows']:
        # in the stored rows themselves (what any reader of the table gets), not only in the API's view
        assert row['detail'].get('outcome') and (row['detail'].get('allowed_by') or {}).get('by'), row
    assert not [r for r in day['rows'] if r['kind'] == 'delete' and r['status'] == 'done'
                and r['detail'].get('outcome') != 'done']


def test_the_approved_delete_is_done_by_the_providers_word_and_allowed_by_its_approval(day):
    r = one(day, approval_id=day['a_first'])
    assert (r['status'], r['outcome']) == ('done', 'done')
    assert r['detail']['receipt']['status'] == 'done', 'the provider confirmed it'
    assert r['allowed_by'] == {'by': 'approval', 'approval_id': day['a_first'], 'state': 'approved',
                               'approved_by': str(day['owner'].user_id)}


def test_a_delete_the_provider_only_accepted_is_unknown_never_done(day):
    card = day['ambiguous_card']
    assert day['ambiguous_code'] == 200 and (card['state'], card['action_outcome']) == ('unknown', 'unknown'), card
    assert card['error_code'] == 'not_confirmed', 'the card says "Not confirmed", never "Failed"'
    r = one(day, approval_id=day['a_ambiguous'])
    assert (r['status'], r['outcome']) == ('unknown', 'unknown')
    assert r['detail']['reason_code'] == 'uncertain' and r['detail']['receipt']['status'] == 'accepted'
    assert r['allowed_by']['by'] == 'approval' and r['allowed_by']['approved_by'] == str(day['owner'].user_id)
    assert day['fake'].count('delete_email') == 2, 'it ran once and is not repeated'


def test_the_cost_of_each_turn_and_each_action_sums_from_its_tag_in_the_one_ledger(day):
    from services.supabase_client import RequestAccess
    from services.usage.ledger import cost_by_tag
    ledger = day['ledger']
    assert ledger and all(r['status'] == 'settled' for r in ledger)
    assert all(r['build'].startswith(('turn:', 'receipt:')) for r in ledger), sorted({r['build'] for r in ledger})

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
    done_one = one(day, approval_id=day['a_first'])
    unknown = one(day, approval_id=day['a_ambiguous'])
    for r in (done_one, unknown):
        tag = r['cost_tags']['receipt']
        assert tag == f"receipt:{r['id']}" and len([x for x in ledger if x['build'] == tag]) == 1, r['summary']
        assert cost_by_tag(client, day['ws'], tag)['total_usd'] > 0
    assert done_one['cost_tags']['turn'] == f"turn:{day['t_first']}"
    # one ledger: every charge of the day is under exactly one of the day's tags
    tags = {f'turn:{day[t]}' for t in ('t_first', 't_follow', 't_ambiguous')} | {
        r['cost_tags']['receipt'] for r in (done_one, unknown)}
    assert {r['build'] for r in ledger} == tags
    assert cost_by_tag(client, day['ws'], 'receipt:00000000-0000-0000-0000-000000000000')['recorded'] is False


# ------------------------------------------------------------------ fix round 1

def approve_a_delete(w, word, subject):
    from db.tests.test_receipt_truth_round3 import _stream
    tid = _stream(w, w['h'], w['cid'], f'Delete the {word} e-mail from Ruth.')
    card = pending_card(w, 'delete_email', {'id': f'mail-{uuid.uuid4()}', 'subject': subject}, tid)
    code, decided = decide(w, card['id'], True)
    return tid, card['id'], code, decided


def test_a_delete_the_provider_only_queued_waits_for_the_provider_on_its_card(day):
    day['fake'].answers['delete_email'] = {'status': 'queued'}
    try:
        _, aid, code, card = approve_a_delete(day, 'catalogue', 'Catalogue')
    finally:
        day['fake'].answers.clear()
    assert code == 200 and (card['state'], card['action_outcome']) == ('waiting', 'waiting'), card
    r = next(i for i in receipts(day) if i.get('approval_id') == aid)
    assert (r['status'], r['outcome']) == ('waiting', 'waiting') and r['allowed_by']['by'] == 'approval'
    listed = next(a for a in approvals(day) if a['id'] == aid)
    assert listed['state'] == 'waiting', 'the list of the thread says the same as the decision did'


def test_the_decide_routes_time_limit_after_the_provider_took_it_is_unknown(day, monkeypatch):
    """chat_approvals.RUN_TIMEOUT ends the run after the provider took the action: not known, never failed."""
    from services import chat_approvals
    from services.agent import connectors
    from tests.agent_fakes import FakeConnectors

    class Slow(FakeConnectors):
        async def act(self, tool, content, key, ctx):
            got = await super().act(tool, content, key, ctx)
            await asyncio.sleep(3.0)
            return got
    usual = connectors.for_workspace(day['ws'])
    monkeypatch.setattr(chat_approvals, 'RUN_TIMEOUT', 0.5)
    connectors.install(day['ws'], Slow(day['fake']))
    try:
        _, aid, code, card = approve_a_delete(day, 'invoice', 'Invoice')
    finally:
        connectors.install(day['ws'], usual)
    assert sum(1 for a in day['fake'].actions if a['content'].get('subject') == 'Invoice') == 1, 'it ran'
    assert code == 200 and (card['state'], card['action_outcome'], card['error_code']) == ('unknown', 'unknown',
                                                                                  'action_timeout'), card
    r = next(i for i in receipts(day) if i.get('approval_id') == aid)
    assert (r['status'], r['outcome'], r['detail']['reason_code']) == ('unknown', 'unknown', 'uncertain')
    assert r['allowed_by'] == {'by': 'approval', 'approval_id': aid, 'state': 'approved',
                               'approved_by': str(day['owner'].user_id)}
    with psycopg.connect(day['s'].stack.dsn()) as c:
        (stored,) = c.execute('select detail from public.kalmex_agent_receipts where approval_id = %s',
                              (aid,)).fetchone()
    assert stored['outcome'] == 'unknown', 'closed in the stored row itself, not only in the view'


def test_a_tags_cost_is_read_only_by_a_person_who_can_read_the_turn_itself(day):
    """The owner's chat is private: a member of the same business (an admin) reads neither its receipts nor the
    cost of its turns and actions; another business reads nothing. Once the chat is shared the member reads both."""
    from services.supabase_client import RequestAccess
    from services.usage.ledger import cost_by_tag
    w, s = day, day['s']
    turn = f"turn:{w['t_first']}"
    receipt = one(w, approval_id=w['a_first'])['cost_tags']['receipt']
    owner = RequestAccess(w['owner'].token, w['ws'], '/test').client()
    assert cost_by_tag(owner, w['ws'], turn)['recorded'] and cost_by_tag(owner, w['ws'], receipt)['recorded']
    m = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into workspace_members (workspace_id, user_id, role) values (%s, %s, 'admin')",
                  (w['ws'], m.user_id))
    member = RequestAccess(m.token, w['ws'], '/test').client()
    hm = {'Authorization': f'Bearer {m.token}', 'X-Kalmex-Workspace': w['ws']}
    assert w['api'].get(f"/brain/v2/chats/{w['cid']}/state", headers=hm).status_code in (403, 404)
    for tag in (turn, receipt):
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
        assert w['api'].get(f"/brain/v2/chats/{w['cid']}/state", headers=hm).status_code == 200
        assert cost_by_tag(member, w['ws'], turn)['recorded'], 'a shared chat: its turn and its cost are readable'
    finally:
        with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
            c.execute('update kalmex_chat_directory set shared_at = null where id = %s', (w['cid'],))


# ------------------------------------------------------------------ fix round 2

def new_thread(w):
    return w['api'].post('/brain/v2/chats', headers=w['h']).json()['conversation_id']


def test_in_a_thread_with_two_hundred_older_receipts_an_unknown_delete_is_seen_shown_and_not_done_again(day):
    """The second check's long-thread probe. On the head of fix round 1 the guard and the card read the 200 oldest
    receipts: two deletes, and neither shown."""
    w, s = day, day['s']
    cid = new_thread(w)
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for i in range(205):
            c.execute("insert into kalmex_agent_receipts (user_id, conversation_id, author_id, outcome_key, action, kind,"
                      " status, summary, detail, created_at, updated_at) values (%s,%s,%s,%s,'Read','read','done','x',"
                      " '{\"outcome\": \"done\"}'::jsonb, now() - interval '2 days' + make_interval(secs => %s),"
                      " now() - interval '2 days')", (w['ws'], cid, str(w['owner'].user_id), f'seed:{uuid.uuid4()}', i))
    w = {**w, 'cid': cid}
    w['fake'].answers['delete_email'] = {'status': 'accepted'}
    try:
        tid, aid, code, card = approve_a_delete(w, 'door', 'Cabinet door long')
        assert code == 200 and card['state'] == 'unknown', card
        assert decide(w, aid, True)[0] == 409
    finally:
        w['fake'].answers.clear()
    items = receipts(w)
    assert len(items) == 200 and items == sorted(items, key=lambda item: item['created_at'])
    (latest,) = [item for item in items if item['approval_id'] == aid]
    assert (latest['turn_id'], latest['status'], latest['outcome']) == (tid, 'unknown', 'unknown')
    assert sum(action['content'].get('subject') == 'Cabinet door long' for action in w['fake'].actions) == 1



def test_a_member_reads_no_tag_of_the_owners_private_turns_from_the_ledger_route_and_the_owner_reads_them(day):
    """The second check's probe: the member cannot open the owner's chat and `cost_by_tag` refuses them, but
    `GET /usage/ledger` gave them every row's tag, so the exact cost of each private turn."""
    from services.supabase_client import RequestAccess
    from services.usage.ledger import cost_by_tag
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
    assert w['api'].get(f"/brain/v2/chats/{w['cid']}/state", headers=hm).status_code in (403, 404)
    theirs, by_tag = ledger(hm)
    assert [t for t in by_tag if t] == [], f'a member reads a tag of a private turn, receipt or job: {sorted(by_tag)}'
    mine, tags = ledger(w['h'])
    # fix round 3: the ledger's read rule itself keeps every charge of the owner's private chat from the member (the
    # rows, not only their tags); this day has no charge of shared work, so the member reads none of it
    assert not {r['id'] for r in theirs} & {r['id'] for r in mine if r['build']}, 'no charge of the private chat'
    assert float(tags[turn]) == pytest.approx(owners['total_usd'], abs=1e-9), 'the owner reads their own turn'
    assert [t for t in tags if t.startswith('receipt:')], 'and what their actions spent'
    # one charge by its id: the same rule (the member cannot reach it at all)
    row = next(r for r in mine if r['build'] == turn)
    assert w['api'].get(f"/usage/receipts/{row['id']}", headers=hm).status_code == 404
    assert w['api'].get(f"/usage/receipts/{row['id']}", headers=w['h']).json()['charges'][0]['build'] == turn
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
