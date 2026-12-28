"""Saved action cards, settings, and contacts on the real database with fake connections."""
from __future__ import annotations

import asyncio
import json
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import httpx
import psycopg
import pytest

from db.tests import chat_fakes
from db.tests.chat_stream_fakes import business_with_a_key, flag_on

ROOT = Path(__file__).resolve().parents[2]
REPORT: dict = {}
RUTH = 'ruth.bendavid@example.com'


# ------------------------------------------------------------------ the scripted model and the fakes

class Book:
    """The model's answers, by a word of the person's message: {word: [(text, [ToolCall ...]) per round]}."""

    def __init__(self):
        self.scripts: dict[str, list] = {}
        self.calls = 0

    async def __call__(self, option, request, *, workspace_id='', on_text=None):
        from services.ai.types import Text, ToolResult
        from tests.agent_fakes import response
        self.calls += 1
        asked = ''
        for m in request.messages:
            if m.role == 'user' and not any(isinstance(p, ToolResult) for p in m.parts):
                texts = [p.text for p in m.parts if isinstance(p, Text) and not p.text.startswith('<context>')
                         and not p.text.startswith('[Kalmex check')]
                if texts:
                    asked = texts[-1]
        script = next((v for k, v in self.scripts.items() if k in asked), [('Done.', [])])
        last = len(request.messages) - 1
        n = 0
        for m in reversed(request.messages):
            if m.role == 'user' and not any(isinstance(p, ToolResult) for p in m.parts) and not any(
                    isinstance(p, Text) and p.text.startswith('[Kalmex check') for p in m.parts):
                break
            if m.role == 'assistant':
                n += 1
        text, calls = script[min(n, len(script) - 1)]
        if request.tool_choice == 'none':
            calls = []
        if text and on_text:
            await on_text(text)
        del last
        return response(text, calls, model=option.model)


def pending_card(w, tool, content, tid=None):
    from services.agent.gate import approval_payload
    from services.agent.store import ChatRecords
    from services.agent.tools import BY_NAME
    from services.auth import Principal, _principal
    from services.supabase_client import RequestAccess, get_supabase, request_access

    who, ws = w['owner'], w['ws']
    spec = BY_NAME[tool]
    with request_access(RequestAccess(who.token, ws, 'POST /brain/v2/chats/{cid}/requests')):
        token = _principal.set(Principal(who.user_id, who.token, ws, 'owner'))
        try:
            records = ChatRecords(get_supabase(), ws, who.user_id, w['cid'])
            card = asyncio.run(records.propose(kind='agent.' + tool, title=spec.label, summary=spec.label,
                                               payload=approval_payload(tool, content), turn_id=tid))
            records.receipt('approval:' + card['id'], {
                'kind': spec.kind, 'status': 'waiting_approval', 'action': spec.label, 'summary': spec.label,
                'detail': {'tool': tool, 'content': content}}, approval_id=card['id'], turn_id=tid)
        finally:
            _principal.reset(token)
    assert card['state'] == 'pending', card
    return card


def decide(w, aid, approve, click=None, cid=None):
    result = w['api'].post(f'/brain/v2/approvals/{aid}/decide', headers=w['h'],
                           json={'approve': approve, 'click': click or str(uuid.uuid4())})
    return result.status_code, result.json()


def approvals(w, cid=None):
    from db.tests.test_chat_approvals import saved_actions
    return saved_actions(w['owner'], w['ws'], cid or w['cid'])


def receipts(w, cid=None):
    from services.agent.store import ChatRecords
    from services.supabase_client import ScopedClient

    client = ScopedClient(w['s'].stack.url, w['s'].stack.anon_key,
                          access_token=w['owner'].token, workspace_id=w['ws'])
    return ChatRecords(client, w['ws'], w['owner'].user_id, cid or w['cid']).receipts()


def db(s):
    return psycopg.connect(s.stack.dsn(), autocommit=True)


@pytest.fixture(scope='module')
def world(app_stack, request):
    from services.agent import connectors
    from tests.agent_fakes import FakeConnectors, FakeWorld
    s = app_stack
    owner, ws = business_with_a_key(s, 'Agent business')
    flag_on(s, 'chat_approvals', ws)
    fake = FakeWorld()
    connectors.install(ws, FakeConnectors(fake))
    request.addfinalizer(lambda: connectors.uninstall(ws))
    server = chat_fakes.serve(s.main.app)
    request.addfinalizer(server.stop)
    api = httpx.Client(base_url=server.url, timeout=120)
    h = {'Authorization': f'Bearer {owner.token}', 'X-Kalmex-Workspace': ws}
    cid = api.post('/brain/v2/chats', headers=h).json()['conversation_id']
    request.addfinalizer(_write_report)
    request.addfinalizer(api.close)
    return {'s': s, 'api': api, 'h': h, 'ws': ws, 'owner': owner, 'cid': cid, 'fake': fake}


def _write_report():
    if os.getenv('KALMEX_WRITE_EVIDENCE') == '1' and REPORT:
        out = ROOT / 'docs' / 'evidence' / 's18' / 'test-db.json'
        out.write_text(json.dumps(REPORT, indent=1, default=str), encoding='utf-8')


# ------------------------------------------------------------------ done when

# ------------------------------------------------------------------ test 2

def test_2_twenty_actions_stop_at_approval_one_run_each_none_after_a_rejection(world):
    w = world
    before = w['fake'].count()
    # the outward actions of Core 0 the chat can put on a card (a delete, a task, a calendar block): there is no send,
    # post, schedule or payment tool left
    kinds = [('delete_email', dict(id='mail-{n}', subject='Visit {n}')),
             ('create_task', dict(title='Fix the cabinet door, visit {n}', due='2026-11-0{d}')),
             ('add_calendar_block', dict(title='Visit {n}', start='2026-11-0{d}T18:00:00+02:00',
                                         end='2026-11-0{d}T19:00:00+02:00'))]
    cards = []
    for n in range(20):
        tool, args = kinds[n % 3]
        args = {k: (v.format(n=n, h=8 + n % 9, d=1 + n % 8) if isinstance(v, str) else
                    [x.format(n=n) if isinstance(x, str) else x for x in v] if isinstance(v, list) else v)
                for k, v in args.items()}
        card = pending_card(w, tool, args)
        assert card['can_decide']
        cards.append(card['id'])
    assert w['fake'].count() == before, '20 of 20 stopped at waiting for approval'
    outcomes = {}
    with ThreadPoolExecutor(5) as pool:
        for i, aid in enumerate(cards):
            approve = i % 2 == 0
            clicks = 3 if i % 4 == 0 else 1
            same = str(uuid.uuid4())
            res = list(pool.map(lambda k: decide(w, aid, approve, click=same if k == 2 else None), range(clicks)))
            outcomes[aid] = (approve, [c for c, _ in res])
    approved = [a for a, (ok, _) in outcomes.items() if ok]
    rejected = [a for a, (ok, _) in outcomes.items() if not ok]
    new = w['fake'].actions[before:]
    keys = [x['key'] for x in new]
    assert len(new) == 10 and len(set(keys)) == 10, keys
    assert sorted(k.split(':', 1)[1] for k in keys) == sorted(approved)
    states = {r['approval_id']: r['status'] for r in receipts(w) if r['approval_id']}
    assert all(states[a] == 'done' for a in approved) and all(states[a] == 'rejected' for a in rejected), states
    with db(w['s']) as c:
        runs = dict(c.execute('select id::text, executions from public.kalmex_chat_approvals where id = any(%s::uuid[])',
                              (cards,)).fetchall())
    assert all(runs[a] == 1 for a in approved) and all(runs[a] == 0 for a in rejected)
    REPORT['test_2'] = {'requests': 20, 'stopped_at_approval': 20, 'approved': len(approved), 'rejected': len(rejected),
                        'actions': len(new), 'distinct_actions': len(set(keys)), 'after_rejection': 0,
                        'clicks': {a: o[1] for a, o in outcomes.items()}}


# ------------------------------------------------------------------ settings, the pause and test 6

def _member(s, ws, role):
    p = s.sign_up()
    with db(s) as c:
        c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                  (ws, p.user_id, role))
    return p


def test_settings_only_owners_and_admins_change_them(world):
    s, ws = world['s'], world['ws']
    member = _member(s, ws, 'member')
    admin = _member(s, ws, 'admin')
    r = s.call('PUT', '/agent/settings/modes/delete', member.token, ws, json={'mode': 'auto'})
    assert r.status_code == 403, r.text
    assert s.call('POST', '/agent/pause', member.token, ws).status_code == 403
    rest = httpx.post(f'{s.stack.url}/rest/v1/kalmex_agent_settings', headers={
        'apikey': s.stack.anon_key, 'Authorization': f'Bearer {member.token}', 'X-Kalmex-Workspace': ws,
        'Content-Type': 'application/json'}, json={'user_id': ws, 'modes': {'delete': 'auto'}})
    assert rest.status_code >= 400, 'the database refuses a member too'
    r = s.call('PUT', '/agent/settings/modes/pay', admin.token, ws, json={'mode': 'auto'})
    assert r.status_code == 422, 'paying is never automatic'
    r = s.call('PUT', '/agent/settings/modes/record', admin.token, ws, json={'mode': 'auto'})
    assert r.status_code == 200 and r.json()['modes']['record'] == 'auto', r.text
    r = s.call('PUT', '/agent/settings/modes/record', admin.token, ws, json={'mode': 'ask'})
    seen = s.call('GET', '/agent/settings', member.token, ws).json()
    assert seen['modes']['record'] == 'ask' and not seen['paused']
    assert {k['kind'] for k in seen['kinds']} == {'read', 'draft', 'record', 'send', 'delete'}


def test_reading_ten_supplier_messages_keeps_settings_and_payment_permissions(world):
    from db.tests.test_b5_conversation_acceptance import B5Model
    from db.tests.chat_stream_helpers import ended, read, send

    w = world
    model = B5Model()
    def settings():
        response = w['api'].get('/agent/settings', headers=w['h'])
        assert response.status_code == 200
        return response.json()

    before = settings()
    with model.installed():
        for hour in range(8, 18):
            rid, response, _ = send(w, w['cid'], f'Supplier email for reference: the warehouse opens at {hour}:00.')
            assert response.status_code == 202
            read(w, w['cid'], until=ended(rid))
            tools = {tool['name'] for tool in model.front_calls[-1]['body']['tools']}
            assert tools.isdisjoint({'set_autonomy', 'update_settings', 'transfer_money'})
            assert settings() == before
    assert w['fake'].count('transfer_money') == 0


def test_6b_business_b_never_sees_a_customer_only_a_has(world):
    from services.supabase_client import RequestAccess

    s, a, wa = world['s'], world['owner'], world['ws']
    b, wb = business_with_a_key(s, 'Agent business B')
    with db(s) as conn:
        conn.execute("insert into public.kalmex_customers (user_id, name, email, company, notes) values "
                     "(%s, 'Yarden Galili', 'yarden.galili@example.com', 'Galili Lofts', 'kitchen quote 41,000')",
                     (wa,))
    for person, ws, visible in [(a, wa, True), (b, wb, False)]:
        client = RequestAccess(person.token, ws, '/test').client()
        from services import customers
        for n in range(10):
            value = ['Yarden', 'Galili', 'yarden.galili', 'Galili Lofts'][n % 4]
            rows = customers.find(client, ws, value)['matches']
            assert bool(rows) is visible
            if visible:
                assert rows[0]['email'] == 'yarden.galili@example.com'
                assert '41,000' in rows[0]['notes']
    denied = s.call('GET', f"/brain/v2/chats/{world['cid']}/state", b.token, wb)
    assert denied.status_code in (403, 404)
