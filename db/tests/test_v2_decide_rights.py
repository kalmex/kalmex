"""Chat creation, private and shared approval decisions, and streams with real row rules."""
from __future__ import annotations

import json
import os
import uuid

import httpx
import psycopg
import pytest

from db.tests import chat_fakes
from db.tests.chat_stream_fakes import business_with_a_key, flag_on
from db.tests.test_chat_approvals import CountingHandler, propose_in_request

pytestmark = pytest.mark.isolation
KIND = 'test.v2rights'


@pytest.fixture(scope='module')
def world(app_stack, request):
    from services import chat_approvals
    s = app_stack
    owner, wa = business_with_a_key(s, 'V2 rights A')
    b, wb = business_with_a_key(s, 'V2 rights B')
    flag_on(s, 'chat_approvals', wa, wb)
    people = {'owner': owner, 'b': b}
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for name, role in (('x', 'member'), ('y', 'member'), ('admin', 'admin')):
            p = s.sign_up()
            c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                      (wa, p.user_id, role))
            people[name] = p
    handler = CountingHandler(delay=0.05)
    chat_approvals.register(KIND, handler.run, title='V2 rights test action')
    request.addfinalizer(lambda: chat_approvals.unregister(KIND))
    server = chat_fakes.serve(s.main.app)
    request.addfinalizer(server.stop)
    api = httpx.Client(base_url=server.url, timeout=60)

    def call(person, method, path, ws, **kw):
        return api.request(method, path, headers={'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws},
                           **kw)
    y = people['y']
    made = [call(y, 'POST', '/brain/v2/chats', wa) for _ in range(2)]
    assert all(r.status_code == 201 for r in made), [r.text for r in made]
    private, shared = (r.json()['conversation_id'] for r in made)
    acts = {}
    for name, cid in (('private', private), ('shared', shared)):
        row, _ = propose_in_request(s, y, wa, cid, name, kind=KIND)
        acts[name] = row['id']
    assert call(y, 'POST', f'/history/threads/{shared}/share', wa, json={'shared': True}).status_code == 200
    return {'s': s, 'api': api, 'call': call, 'people': people, 'wa': wa, 'wb': wb, 'private': private, 'shared': shared,
            'acts': acts, 'handler': handler}


def executions(w):
    with psycopg.connect(w['s'].stack.dsn()) as c:
        return c.execute('select coalesce(sum(executions), 0) from public.kalmex_chat_approvals where user_id = %s',
                         (w['wa'],)).fetchone()[0]


def states(w):
    with psycopg.connect(w['s'].stack.dsn()) as c:
        return dict(c.execute('select id::text, status from public.kalmex_chat_approvals where user_id = %s',
                              (w['wa'],)).fetchall())


CASES = [
    # (who, header business, chat, the answer the old route gives)
    ('b', 'wa', 'private', 403), ('b', 'wb', 'private', 404),
    ('b', 'wa', 'shared', 403), ('b', 'wb', 'shared', 404),
    ('x', 'wa', 'private', 404), ('admin', 'wa', 'private', 404), ('owner', 'wa', 'private', 404),
    ('x', 'wa', 'shared', 403), ('admin', 'wa', 'shared', 403), ('owner', 'wa', 'shared', 403),
]


@pytest.mark.parametrize('who,header,chat,expect', CASES)
def test_nobody_but_the_author_decides(world, who, header, chat, expect):
    w = world
    before, standing = executions(w), states(w)
    for approve in (True, False):
        aid = w['acts'][chat]
        new = w['call'](w['people'][who], 'POST', f'/brain/v2/approvals/{aid}/decide', w[header],
                        json={'approve': approve, 'click': str(uuid.uuid4())})
        assert new.status_code == expect, (who, header, chat, new.status_code)
        assert 'outcome' not in new.text and 'state' not in new.text, new.text[:200]
    assert executions(w) == before and states(w) == standing and w['handler'].runs[w['acts'][chat]] == 0


def test_an_approval_id_that_exists_nowhere_is_404(world):
    w = world
    r = w['call'](w['people']['y'], 'POST', f'/brain/v2/approvals/{uuid.uuid4()}/decide', w['wa'], json={'approve': True})
    assert r.status_code == 404, r.text


def test_zz_the_author_decides_once_and_a_second_click_gets_the_standing_decision(world):
    """Positive control (after the refusals above, so they are not a blanket refusal)."""
    w = world
    y, wa, call = w['people']['y'], w['wa'], w['call']
    aid = w['acts']['private']
    before = executions(w)
    first = call(y, 'POST', f'/brain/v2/approvals/{aid}/decide', wa, json={'approve': True, 'click': str(uuid.uuid4())})
    second = call(y, 'POST', f'/brain/v2/approvals/{aid}/decide', wa, json={'approve': True, 'click': str(uuid.uuid4())})
    shared = call(y, 'POST', f"/brain/v2/approvals/{w['acts']['shared']}/decide", wa, json={'approve': False})
    assert first.status_code == 200 and first.json().get('state') == 'done' and first.json()['outcome'] == 'approved', \
        first.text
    assert second.status_code == 409 and second.json()['code'] == 'already_decided', second.text
    assert second.json()['approval']['id'] == aid
    assert shared.status_code == 200 and shared.json().get('state') == 'rejected', shared.text
    assert w['handler'].runs[aid] == 1 and executions(w) == before + 1


def decided_lines(w, aid):
    """The `approval.decided` lines of one approval on its chat's stream (the request events), in order."""
    with psycopg.connect(w['s'].stack.dsn()) as c:
        rows = c.execute("select data from public.kalmex_request_events where type = 'approval.decided' "
                         "and data->>'approval_id' = %s order by seq", (aid,)).fetchall()
    return [r[0] for r in rows]


def _approval_in_a_runtime_request(w, title):
    """An approval asked inside a runtime request of Y's private chat (its turn is the request, so the decide route
    says the decision on the chat's stream): the request begun with Y's own token, the approval proposed by its role."""
    import asyncio

    from services import chat_approvals
    from services.auth import Principal, _principal
    from services.supabase_client import RequestAccess, get_supabase, request_access
    s, y, wa, cid = w['s'], w['people']['y'], w['wa'], w['private']
    rid = str(uuid.uuid4())
    begun = httpx.post(f'{s.stack.url}/rest/v1/rpc/kalmex_request_begin', timeout=30, headers={
        'apikey': s.stack.anon_key, 'Authorization': f'Bearer {y.token}', 'X-Kalmex-Workspace': wa,
        'Content-Type': 'application/json'}, content=json.dumps({'p_user': wa, 'p_conversation': cid, 'p_request': rid,
                                                                 'p_message': title, 'p_origin': None,
                                                                 'p_origin_ref': None}))
    assert begun.status_code == 200, begun.text
    with request_access(RequestAccess(y.token, wa, 'POST /brain/v2/chats/{cid}/requests')):
        token = _principal.set(Principal(y.user_id, y.token, wa, 'member'))
        try:
            row = asyncio.run(chat_approvals.propose(get_supabase(), wa, cid, kind=KIND, title=title, summary=title,
                                                     payload={}, turn_id=rid))
        finally:
            _principal.reset(token)
    return row['id']


def test_zz_two_posts_of_one_decision_write_one_decided_line(world):
    """Fix G1: a second tab's post (409 already_decided) and the same click again write no second `approval.decided`
    line; the call that decides writes exactly one (approved, and a rejection)."""
    w = world
    y, wa, call = w['people']['y'], w['wa'], w['call']
    approve, reject = _approval_in_a_runtime_request(w, 'Decided once'), _approval_in_a_runtime_request(w, 'Rejected once')
    click = str(uuid.uuid4())
    first = call(y, 'POST', f'/brain/v2/approvals/{approve}/decide', wa, json={'approve': True, 'click': click})
    again = call(y, 'POST', f'/brain/v2/approvals/{approve}/decide', wa, json={'approve': True, 'click': click})
    second = call(y, 'POST', f'/brain/v2/approvals/{approve}/decide', wa, json={'approve': True, 'click': str(uuid.uuid4())})
    no = call(y, 'POST', f'/brain/v2/approvals/{reject}/decide', wa, json={'approve': False})
    no_again = call(y, 'POST', f'/brain/v2/approvals/{reject}/decide', wa, json={'approve': False})
    assert first.status_code == 200 and second.status_code == 409 and no.status_code == 200, (first.text, second.text, no.text)
    assert again.status_code in (200, 409) and no_again.status_code == 409, (again.text, no_again.text)
    lines = decided_lines(w, approve)
    assert len(lines) == 1 and lines[0]['state'] in ('approved', 'done'), lines
    assert [d['state'] for d in decided_lines(w, reject)] == ['rejected']


# ------------------------------------------------------------------ POST /brain/v2/chats

def test_a_new_chat_is_made_only_in_the_callers_business(world):
    w = world
    s, call, wa, wb = w['s'], w['call'], w['wa'], w['wb']
    y, b = w['people']['y'], w['people']['b']
    mine = call(y, 'POST', '/brain/v2/chats', wa)
    theirs = call(b, 'POST', '/brain/v2/chats', wb)
    wrong = call(b, 'POST', '/brain/v2/chats', wa)               # B names A's business: no member
    assert mine.status_code == 201 and theirs.status_code == 201, (mine.text, theirs.text)
    assert wrong.status_code == 403, wrong.text
    cid, other = mine.json()['conversation_id'], theirs.json()['conversation_id']
    with psycopg.connect(s.stack.dsn()) as c:
        rows = dict(c.execute('select id::text, user_id::text from public.kalmex_chat_sessions where id in (%s, %s)',
                              (cid, other)).fetchall())
        # A's chats are the two of the fixture and Y's new one: B's call with A's header made none
        in_a = c.execute('select count(*) from public.kalmex_chat_sessions where user_id = %s', (wa,)).fetchone()[0]
    assert rows == {cid: wa, other: wb}
    assert in_a == 3
    # business B cannot see A's new chat: the routes, with either business in the header, and the data API
    for ws, want in ((wb, 404), (wa, 403)):
        for method, path, body in (('GET', f'/brain/v2/chats/{cid}/state', None),
                                   ('POST', f'/brain/v2/chats/{cid}/requests', {'id': str(uuid.uuid4()), 'message': 'x'}),
                                   ('POST', f'/brain/v2/chats/{cid}/warm', None),
                                   ('GET', f'/history/threads/{cid}', None)):
            r = call(b, method, path, ws, **({'json': body} if body is not None else {}))
            assert r.status_code == want, (ws == wa, path, r.status_code, r.text[:200])
        assert stream_status(w, b, cid, ws) == want
    for header in (None, wa, wb):
        h = {'apikey': s.stack.anon_key, 'Authorization': f'Bearer {b.token}'}
        if header:
            h['X-Kalmex-Workspace'] = header
        for table in ('kalmex_chat_sessions', 'kalmex_chat_directory'):
            r = httpx.get(f'{s.stack.url}/rest/v1/{table}', params={'select': 'id', 'id': f'eq.{cid}'}, headers=h,
                          timeout=30)
            assert r.status_code >= 400 or r.json() == [], (table, header, r.status_code, r.text[:200])
    with psycopg.connect(s.stack.dsn()) as c:
        assert c.execute('select count(*) from public.kalmex_requests where conversation_id = %s', (cid,)).fetchone()[0] == 0


def stream_status(w, person, cid, ws) -> int:
    """The stream of a chat opened by another business: its status only (never a frame)."""
    with w['api'].stream('GET', f'/brain/v2/chats/{cid}/stream', params={'after': 0},
                         headers={'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws}) as r:
        return r.status_code


def test_zz_report(world):
    w = world
    print('\n[slice 1 v2 decide rights] ' + json.dumps({'actions run': executions(w), 'runs': dict(w['handler'].runs)}))
