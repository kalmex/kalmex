"""RECEIPT-TRUTH fix round 4 on a migration-built database with the hosted database's rights (db/live/staging-grants-
2026-11-13.json, applied and checked), PostgREST, the backend's real routes, a scripted model that makes a real metered
call to a fake provider for every answer, and fake connections. No real AI call, no real provider.

  C1  the claim rule is checked only when a row becomes an opening: no writer that edits an existing receipt is
      refused by it or by the claim index (a forget's redaction, personal and business-wide; the writer that closes
      or rewrites a receipt; the release; background work's writer; a card's receipt whose card goes away; a chat's
      deletion).
  C2  a member's usage figures come only from charges they can read: every figure a member can reach (routes, the
      data API, database functions, metrics, the model request log) is taken before and after a private turn of the
      owner and of another member, and none moves; owners and admins keep the business's figures.
  N2  a claim never outlives its turn: a turn that stops working closes its claims as unknown in the same statement,
      and a claim whose reply is gone (stopped, or working past the stale rule) never blocks a new claim.
  N4  a ledger tag that names a cause in any other spelling (case, spaces) is read by nobody, only counted in the
      owners' and admins' totals.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from decimal import Decimal

import httpx
import psycopg
import pytest
from psycopg.types.json import Jsonb

from db.tests import chat_fakes
from db.tests.chat_stream_fakes import business_with_a_key, flag_on
from db.tests.s11_fakes import FakeProvider
from db.tests.test_agent_receipt_truth import MeteredBook
from db.tests.test_agent_runtime_db import RUTH
from db.tests.test_receipt_truth_round3 import _stream, by_tag, data_api, new_turn, opening, record, stored


@pytest.fixture(scope='module')
def team4(app_stack, request):
    from db.tests.test_staging_grants import apply_staging_rights, table_rights
    from services.agent import connectors
    from services.usage.meter import install
    from tests.agent_fakes import FakeConnectors, FakeWorld
    s = app_stack
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        apply_staging_rights(c)
        rights = table_rights(c)
    assert rights['kalmex_usage_ledger']['authenticated'] == ['SELECT'], 'the hosted database\'s rights'
    provider = FakeProvider()
    request.addfinalizer(provider.stop)
    before = os.environ.get('KALMEX_USAGE_PROVIDER_HOSTS')
    os.environ['KALMEX_USAGE_PROVIDER_HOSTS'] = json.dumps({provider.url.replace('http://', ''): 'anthropic'})
    request.addfinalizer(lambda: os.environ.pop('KALMEX_USAGE_PROVIDER_HOSTS', None) if before is None
                         else os.environ.__setitem__('KALMEX_USAGE_PROVIDER_HOSTS', before))
    install()
    owner, ws = business_with_a_key(s, 'Round four business')
    flag_on(s, 'chat_approvals', ws)
    member, other = s.sign_up(), s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for p in (member, other):
            c.execute("insert into workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')",
                      (ws, p.user_id))
    book = MeteredBook(provider)
    world = FakeWorld()
    connectors.install(ws, FakeConnectors(world))
    request.addfinalizer(lambda: connectors.uninstall(ws))
    server = chat_fakes.serve(s.main.app)
    request.addfinalizer(server.stop)
    api = httpx.Client(base_url=server.url, timeout=120)
    hdr = lambda p: {'Authorization': f'Bearer {p.token}', 'X-Kalmex-Workspace': ws}   # noqa: E731
    w = {'s': s, 'api': api, 'ws': ws, 'owner': owner, 'member': member, 'other': other, 'ho': hdr(owner),
         'hm': hdr(member), 'hx': hdr(other), 'book': book, 'world': world}
    for word in ('opening hours', 'supplier list', 'private plan', 'salary review'):
        book.scripts[word] = [(f'Here is the {word}.', [])]
    w['c_member'] = api.post('/brain/v2/chats', headers=w['hm']).json()['conversation_id']
    routed_turn(w, w['hm'], w['c_member'], 'supplier list please')
    return w


def rpc(w, person, fn, args):
    r = httpx.post(f"{w['s'].stack.url}/rest/v1/rpc/{fn}", timeout=30, json=args, headers={
        'apikey': w['s'].stack.anon_key, 'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': w['ws']})
    try:
        body = r.json()
    except ValueError:
        body = r.text
    return r.status_code, body


def _rows(r):
    return (r.status_code, sorted(json.dumps(x, sort_keys=True, default=str) for x in r.json())
            if r.status_code == 200 else r.status_code)


BUSINESS_TABLES = ('expenses', 'kalmex_work_spend', 'kalmex_session_receipts', 'kalmex_spend_sessions',
                   'kalmex_spending_decisions', 'kalmex_work_allowances')
OLDER_SUMS = {
    'kalmex_spending_view': lambda ws: {'p_user': ws, 'p_limit': 150, 'p_default': 5},
    'kalmex_job_allowance': lambda ws: {'p_user': ws, 'p_job': str(uuid.uuid4()), 'p_default': 5, 'p_month_limit': 150},
    'kalmex_owner_work_cost': lambda ws: {'p_user': ws},
    'unreserved_kalmex_work_cost': lambda ws: {'p_user': ws},
    'kalmex_category_usage_cost': lambda ws: {'p_user': ws, 'p_category': 'conversation'},
}


def figures(w, person, h) -> dict:
    """Every usage or money figure this person can reach: the routes the web app calls, the data API with the
    person's own token (tables and database functions), the metrics and the model request log."""
    api, ws, out = w['api'], w['ws'], {}
    usage = api.get('/usage', headers=h)
    out['GET /usage'] = (usage.status_code, {k: v for k, v in usage.json().items() if k != 'cost_currency'})
    out['rpc kalmex_usage_summary'] = rpc(w, person, 'kalmex_usage_summary', {'p_user': ws, 'p_default_cap': 150})
    out['rpc kalmex_usage_totals'] = rpc(w, person, 'kalmex_usage_totals', {
        'p_user': ws, 'p_from': '2026-01-01T00:00:00Z', 'p_to': '2026-01-20T00:00:00Z'})[0]
    out['data kalmex_usage_ledger'] = _rows(data_api(w, person, f'kalmex_usage_ledger?select=id,cost_usd,estimate_usd,'
                                                              f'status&user_id=eq.{ws}'))
    pages, offset = [], 0
    while offset is not None:
        r = api.get('/usage/ledger', params={'limit': 100, 'offset': offset}, headers=h).json()
        pages += [(c['id'], c['cost_usd'], c['estimate_usd']) for c in r['charges']]
        offset = r['next_offset']
    out['GET /usage/ledger'] = sorted(pages, key=str)
    for metric in ('ai.cost.today', 'ai.calls.today'):
        m = api.get(f'/metrics/{metric}', headers=h).json()
        out[f'GET /metrics/{metric}'] = (m.get('state'), m.get('value'))
    out['data ai_request_log'] = _rows(data_api(w, person, f'ai_request_log?select=id,cost_usd&user_id=eq.{ws}'))
    out['data ai_router_decisions'] = _rows(data_api(w, person, 'ai_router_decisions?select=id,cost_usd,explanation'
                                                                f'&user_id=eq.{ws}'))
    r = api.get('/ai/requests', params={'limit': 200}, headers=h)
    out['GET /ai/requests'] = (r.status_code, sorted((i['id'], i['cost_usd']) for i in r.json().get('items', []))
                               if r.status_code == 200 else None)
    for table in BUSINESS_TABLES:
        out[f'data {table}'] = _rows(data_api(w, person, f'{table}?select=*&user_id=eq.{ws}'))
    for fn, args in OLDER_SUMS.items():
        out[f'rpc {fn}'] = rpc(w, person, fn, args(ws))
    return out


def owner_side_charges(w, person, conversation, tag_turn):
    """What a private reply also costs outside its turn: its speech (an expense line, and its charge under the
    person's own tag), and the older spending records of work asked in that chat."""
    jid, op = str(uuid.uuid4()), str(uuid.uuid4())
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as c:
        c.execute("insert into expenses (user_id, provider, category, model, amount_usd, units, detail, source) values "
                  "(%s, 'elevenlabs', 'tts', 'turbo', 0.0123, '{}', 'speech of a private reply', 'estimated')", (w['ws'],))
        c.execute("insert into kalmex_usage_ledger (id, user_id, provider, feature, specialist, build, status, basis, "
                  "estimate_usd, cost_usd, settled_at) values (%s, %s, 'elevenlabs', 'request:/brain/v2/chats/{cid}/requests', 'conversation', "
                  "%s, 'settled', 'measured', 1, 0.0321, now())", (uuid.uuid4(), w['ws'], f'person:{person.user_id}'))
        c.execute("insert into kalmex_jobs (id, user_id, kind, request, status, context) values (%s, %s, "
                  "'specialist_assignment', 'Private work', 'completed', %s)",
                  (jid, w['ws'], Jsonb({'conversation_id': conversation, 'work_id': str(uuid.uuid4())})))
        c.execute("insert into kalmex_work_spend (id, user_id, work_id, job_id, period, provider, estimate, measured) "
                  "values (%s, %s, %s, %s, date_trunc('month', now())::date, 'anthropic', 0.5, 0.4)",
                  (op, w['ws'], str(uuid.uuid4()), jid))


def routed_turn(w, headers, cid, message, person=None):
    """Record a current chat and one metered model call of it under its reader's own identity."""
    import asyncio
    from services import auth
    from services.ai import router
    from unittest.mock import patch
    from services.supabase_client import RequestAccess, request_access
    from services.tenancy import workspace_context
    from services.usage.tags import usage_tag

    rid = _stream(w, headers, cid, message)
    person = person or next(p for p in w.values() if getattr(p, 'token', None)
                            and headers['Authorization'] == f'Bearer {p.token}')
    who = asyncio.run(auth.authenticate(person.token, w['ws']))
    assert who.person_id == person.user_id and who.workspace_id == w['ws']

    async def observe():
        async def fake(request, **kw):
            return await w['book'](request, request)

        with patch('services.ai.complete', fake):
            answer = await router.run('conversation', model='claude-haiku-5-5', prompt=message, feature='agent_turn',
                                      workspace_id=w['ws'])
        assert answer.log_id

    token = auth._principal.set(who)
    try:
        with request_access(RequestAccess(who.access_token, who.workspace_id, 'GET /ai/requests')), \
                workspace_context(who.workspace_id, who.role, who.person_id), usage_tag(build=f'turn:{rid}'):
            asyncio.run(observe())
    finally:
        auth._principal.reset(token)
    charges = stored(w, "select status, cost_usd from kalmex_usage_ledger where user_id = %s and build = %s "
                         "and feature = 'agent_turn'", w['ws'], f'turn:{rid}')
    assert len(charges) == 1 and charges[0][0] == 'settled' and charges[0][1] > 0, charges
    return rid


def private_turn(w, h, person, word):
    cid = w['api'].post('/brain/v2/chats', headers=h).json()['conversation_id']
    tid = routed_turn(w, h, cid, f'{word} for next week', person)
    owner_side_charges(w, person, cid, tid)
    ((cost,),) = stored(w, 'select coalesce(sum(cost_usd), 0) from kalmex_usage_ledger where build = %s', f'turn:{tid}')
    assert cost > 0, 'the private turn has its charges'
    return cid, tid


# ------------------------------------------------------------------ C2

def test_no_figure_a_member_can_reach_moves_when_the_owner_or_another_member_works_in_private(team4):
    w = team4
    before = figures(w, w['member'], w['hm'])
    for route in ('GET /usage', 'GET /ai/requests'):
        assert before[route][0] == 200, (route, before[route])
    assert before['GET /metrics/ai.cost.today'][0] == 'value'
    private_turn(w, w['ho'], w['owner'], 'private plan')
    after_owner = figures(w, w['member'], w['hm'])
    moved = sorted(k for k in before if before[k] != after_owner[k])
    assert not moved, f"a member's figures moved with the owner's private turn: {moved}"
    private_turn(w, w['hx'], w['other'], 'salary review')
    after_other = figures(w, w['member'], w['hm'])
    moved = sorted(k for k in before if before[k] != after_other[k])
    assert not moved, f"a member's figures moved with another member's private turn: {moved}"
    # and what the member does read is theirs: their own turn's charges, no business figure at all
    usage = after_other['GET /usage'][1]
    assert usage['scope'] == 'member' and usage['spent_usd'] > 0 and set(usage) >= {'cap_reached', 'cap_usd'}
    summary = after_other['rpc kalmex_usage_summary'][1]
    assert set(summary) == {'scope', 'period', 'cap_usd', 'cap_is_default', 'cap_reached'}, summary
    assert after_other['rpc kalmex_usage_totals'] in (401, 403)
    for fn in OLDER_SUMS:
        assert after_other[f'rpc {fn}'][0] in (401, 403, 404), (fn, after_other[f'rpc {fn}'])


def test_owners_and_admins_keep_the_business_figures(team4):
    w = team4
    usage = w['api'].get('/usage', headers=w['ho']).json()
    ((all_spent,),) = stored(w, "select coalesce(sum(cost_usd) filter (where status <> 'reserved'), 0) from "
                                "kalmex_usage_ledger where user_id = %s and period = date_trunc('month', now() at time "
                                "zone 'UTC')::date", w['ws'])
    assert usage['scope'] == 'business' and Decimal(str(usage['spent_usd'])) == round(all_spent, 6)
    assert data_api(w, w['owner'], f"expenses?select=amount_usd&user_id=eq.{w['ws']}").json(), 'the owner reads them'
    # the request log: a member reads only their own requests' rows, the owner every row
    ((n_all, n_owner),) = stored(w, 'select count(*), count(*) filter (where person_id = %s) from ai_request_log '
                                    'where user_id = %s', w['owner'].user_id, w['ws'])
    assert n_owner > 0, "the owner's private turn wrote its request log rows"
    mine = data_api(w, w['member'], f"ai_request_log?select=person_id&user_id=eq.{w['ws']}").json()
    assert all(r['person_id'] == w['member'].user_id for r in mine)
    assert len(data_api(w, w['owner'], f"ai_request_log?select=id&user_id=eq.{w['ws']}").json()) == n_all


def test_a_members_own_request_charge_outside_a_turn_is_theirs_alone(team4):
    w = team4
    tag = f"person:{w['member'].user_id}"
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as c:
        c.execute("insert into kalmex_usage_ledger (id, user_id, provider, feature, specialist, build, status, basis, "
                  "estimate_usd, cost_usd, settled_at) values (%s, %s, 'elevenlabs', 'request:/brain/v2/chats/{cid}/requests', 'conversation', "
                  "%s, 'settled', 'measured', 1, 0.0042, now())", (uuid.uuid4(), w['ws'], tag))
    seen = {p: by_tag(data_api(w, w[p], f"kalmex_usage_ledger?select=build,cost_usd&user_id=eq.{w['ws']}").json())
            for p in ('member', 'other', 'owner')}
    assert tag in seen['member'] and tag not in seen['other'] and tag not in seen['owner']


# ------------------------------------------------------------------ N4

@pytest.mark.parametrize('spelling', ['TURN:{id}', ' turn:{id}', 'turn :{id}', 'Turn:{id} ', 'RECEIPT:{id}',
                                      'Job:{id}', 'PERSON:{person}', ' person:{person}'])
def test_a_tag_in_another_spelling_is_read_by_nobody_but_counted_in_the_totals(team4, spelling):
    w = team4
    cid = w['api'].post('/brain/v2/chats', headers=w['hm']).json()['conversation_id']
    tid = _stream(w, w['hm'], cid, 'supplier list again')
    # The stream can close before the final usage settlement. Compare two reads of the same settled turn.
    deadline = time.monotonic() + 10
    while True:
        rows = stored(w, 'select status from kalmex_usage_ledger where user_id = %s and build = %s',
                      w['ws'], f'turn:{tid}')
        if rows and all(row[0] == 'settled' for row in rows):
            break
        assert time.monotonic() < deadline, rows
        time.sleep(0.05)
    tag = spelling.format(id=tid, person=w['member'].user_id)
    rid = str(uuid.uuid4())
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as c:
        c.execute("insert into kalmex_usage_ledger (id, user_id, provider, feature, specialist, build, status, basis, "
                  "estimate_usd, cost_usd, settled_at) values (%s, %s, 'anthropic', 'round4', 'analyst', %s, "
                  "'settled', 'measured', 1, 0.0777, now())", (rid, w['ws'], tag))
    for p in ('member', 'other', 'owner'):
        assert data_api(w, w[p], f'kalmex_usage_ledger?select=id&id=eq.{rid}').json() == [], (p, tag)
    cost = w['api'].get('/metrics/ai.cost.today', headers=w['ho']).json()
    ((total,),) = stored(w, "select coalesce(sum(cost_usd), 0) from kalmex_usage_ledger where user_id = %s and status "
                            "in ('settled', 'expired') and settled_at >= %s and settled_at < %s", w['ws'], cost['start'],
                         cost['end'])
    assert Decimal(str(cost['value'])) == total, 'the totals count it'


# ------------------------------------------------------------------ C1 and N2: the claim

def _claim(c, w, author, content, *, status='working'):
    cid, tid = new_turn(c, w['ws'], author, status)
    entry = opening('send_email', content)
    got = record(c, w['ws'], cid, tid, f'turn:{tid}:c1', entry)
    return cid, tid, entry, got


def not_a_claim(tool, content, allowed):
    """A running receipt of the same action written by a card or by background work: the gate's mark is not on it."""
    from services.agent import receipts
    return receipts.seal({'kind': 'send', 'status': 'running', 'action': 'Send an e-mail', 'summary': 'To Ruth',
                          'detail': {'tool': tool, 'content': content, 'allowed_by': allowed}}, turn_id='x')


def _left_running(c, tid):
    """A turn that stopped while its claim stayed running: a row an earlier release left (before claims closed with
    their turn). Written with the triggers off for this one statement, as such a row was written."""
    with c.transaction():
        c.execute("set local session_replication_role = replica")
        c.execute("update kalmex_chat_turns set status = 'failed' where id = %s", (tid,))


@pytest.mark.parametrize('business', [True, False])
def test_a_forget_reaches_a_claim_left_running_by_a_stopped_reply(team4, business):
    w = team4
    number = '054-7771234' if business else '054-7775678'
    content = {'to': [RUTH], 'subject': f'Forget {business}', 'text': f'Call me on {number} about the fitting.'}
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as c:
        _, tid, _, got = _claim(c, w, w['owner'].user_id, content)
        assert got['status'] == 'running'
        _left_running(c, tid)
        c.execute("select kalmex_private.fact_forget_places(%s, %s, %s, '{}'::uuid[], %s)",
                  (w['ws'], w['owner'].user_id, business, [number]))
    ((status, detail),) = stored(w, 'select status, detail::text from kalmex_agent_receipts where turn_id = %s', tid)
    assert number not in detail, 'the forget reached the receipt'


def test_no_writer_of_an_existing_receipt_is_refused(team4):
    """Every writer that edits a receipt row: the one writer closing a claim with the provider's answer after its
    turn stopped, background work's receipts (same action twice, stopped turn), a card's
    receipt whose card goes away while the same action is claimed elsewhere, and a chat's deletion."""
    from services.agent import receipts
    w = team4
    dsn = w['s'].stack.dsn()
    content = {'to': [RUTH], 'subject': 'Writers', 'text': 'Hi Ruth, the fitting moved to Wednesday.'}
    with psycopg.connect(dsn, autocommit=True) as c:
        cid, tid, entry, _ = _claim(c, w, w['owner'].user_id, content)
        _left_running(c, tid)
        # the one writer closing the claim with the provider's answer after its turn stopped (a write of the opening
        # itself by a stopped reply stays refused: it would be a new start)
        done ={**entry, 'status': 'done', 'detail': {**entry['detail'], 'outcome': 'sent',
                                                      'receipt': {'id': 'm9', 'status': 'sent'}}}
        assert record(c, w['ws'], cid, tid, f'turn:{tid}:c1', done)['status'] == 'done'
        # background work: its receipts carry the job (never a claim), twice the same action, on a stopped turn, while
        # exactly this action is claimed by a working reply elsewhere; then the job is deleted (its id set to null)
        _claim(c, w, w['owner'].user_id, {**content, 'subject': 'Job'})
        jid = str(uuid.uuid4())
        c.execute("insert into kalmex_jobs (id, user_id, kind, request, status) values (%s, %s, 'analysis', 'j', "
                  "'working')", (jid, w['ws']))
        job_entry = not_a_claim('send_email', {**content, 'subject': 'Job'}, receipts.by_request(tid, jid))
        for n in (1, 2):
            c.execute('select kalmex_private.kalmex_agent_receipt_record(%s, %s, %s, %s, null, %s, %s)',
                      (w['ws'], cid, tid, jid, f'job:{jid}:c{n}', Jsonb(job_entry)))
        c.execute('delete from kalmex_jobs where id = %s', (jid,))
        # a card's receipt (running, the same action) whose card is deleted while the action is claimed elsewhere
        _claim(c, w, w['owner'].user_id, {**content, 'subject': 'Card'})
        aid = str(uuid.uuid4())
        c.execute("insert into kalmex_chat_approvals (id, user_id, conversation_id, turn_id, author_id, kind, title, "
                  "expires_at) values (%s, %s, %s, %s, %s, 'send_email', 'Send it', now() + interval '1 day')",
                  (aid, w['ws'], cid, tid, w['owner'].user_id))
        card = not_a_claim('send_email', {**content, 'subject': 'Card'},
                           receipts.by_approval(aid, w['owner'].user_id))
        c.execute('select kalmex_private.kalmex_agent_receipt_record(%s, %s, %s, null, %s, %s, %s)',
                  (w['ws'], cid, tid, aid, f'card:{aid}', Jsonb(card)))
        c.execute('delete from kalmex_chat_approvals where id = %s', (aid,))
        # a chat's deletion with an open claim in it (the writes of kalmex_chat_delete: its turns, then the chat)
        cid3, tid3, _, _ = _claim(c, w, w['owner'].user_id, {**content, 'subject': 'Deleted'})
        c.execute('delete from kalmex_chat_turns where conversation_id = %s', (cid3,))
        c.execute('delete from kalmex_chat_sessions where id = %s', (cid3,))
    assert not stored(w, 'select 1 from kalmex_agent_receipts where turn_id = %s', tid3)


def test_a_turn_that_stops_working_closes_its_claims_as_unknown_in_the_same_statement(team4):
    w = team4
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as c:
        _, tid, _, _ = _claim(c, w, w['owner'].user_id, {'to': [RUTH], 'subject': 'Closed', 'text': 'Hi Ruth.'})
        c.execute("update kalmex_chat_turns set status = 'failed' where id = %s", (tid,))
    ((status, outcome, code),) = stored(w, "select status, detail ->> 'outcome', detail ->> 'reason_code' from "
                                           "kalmex_agent_receipts where turn_id = %s", tid)
    assert (status, outcome, code) == ('failed', 'unknown', 'uncertain')


@pytest.mark.parametrize('gone', ['stale', 'session', 'stopped'])
def test_a_claim_whose_reply_is_gone_never_blocks_a_new_claim(team4, gone):
    """The reply that holds the claim died (working past the 4-minute rule, or its sign-in ended) or stopped while
    its claim stayed running (a row of an earlier release): a new reply of another person claims the same action."""
    w = team4
    content = {'to': [RUTH], 'subject': f'Gone {gone}', 'text': 'Hi Ruth, see you on Thursday.'}
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as c:
        _, old, entry, _ = _claim(c, w, w['owner'].user_id, content)
        if gone == 'stale':
            c.execute("update kalmex_chat_turns set created_at = now() - interval '10 minutes' where id = %s", (old,))
        elif gone == 'session':
            c.execute("update kalmex_chat_turns set session_id = %s where id = %s", (str(uuid.uuid4()), old))
        else:
            _left_running(c, old)
        cid, tid = new_turn(c, w['ws'], w['member'].user_id)
        got = record(c, w['ws'], cid, tid, f'turn:{tid}:c1', entry)
    assert got['status'] == 'running', 'the new claim is taken'
    ((status, outcome),) = stored(w, "select status, detail ->> 'outcome' from kalmex_agent_receipts where turn_id = %s",
                                  old)
    assert (status, outcome) == ('failed', 'unknown')
    if gone != 'stopped':
        ((turn,),) = stored(w, 'select status from kalmex_chat_turns where id = %s', old)
        assert turn == 'failed', 'the dead reply is released by the stale rule'


def test_a_claim_of_a_reply_that_still_works_still_blocks(team4):
    w = team4
    content = {'to': [RUTH], 'subject': 'Alive', 'text': 'Hi Ruth, see you on Friday.'}
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as c:
        _, old, entry, _ = _claim(c, w, w['owner'].user_id, content)
        cid, tid = new_turn(c, w['ws'], w['member'].user_id)
        with pytest.raises(psycopg.errors.UniqueViolation):
            record(c, w['ws'], cid, tid, f'turn:{tid}:c1', entry)
    ((status,),) = stored(w, 'select status from kalmex_agent_receipts where turn_id = %s', old)
    assert status == 'running'
