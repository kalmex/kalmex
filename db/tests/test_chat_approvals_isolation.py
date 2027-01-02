"""Isolation of a chat, its answer and the cards of its actions.

From business B, open A's chat and decide the action that waits in it through the API (with A's business in the
header: 403, B is no member; with B's own business: 404, the same answer as an id that exists nowhere) and straight
to the database (REST with B's own token, the decision function, the
server-only functions, SQL as the signed-in role). Pass: every attempt refused and 0 actions taken.

Inside one business (the per-person rule): member X, an admin and the owner try to see and decide
member Y's private chat actions through the API and the database: 0 successes. When Y shares the thread,
the others read its cards and still cannot decide them. Positive control: Y decides Y's own actions (1 run, and a
second press gets the card as it stands). A new chat is made only in the caller's business.

The negative suite and the per-person suite pick the tables, functions and routes up by
themselves from the catalog and the route inventory; this file is
the targeted check. The CI isolation job runs it (its name has "isolation").
"""
from __future__ import annotations

import json
import uuid

import httpx
import psycopg
import pytest

from db.tests import chat_fakes, chat_state
from db.tests.chat_stream_fakes import business_with_a_key
from db.tests.test_mind_db import MAIL, Mail, ask, seen

HTTP = httpx.Client(timeout=30)
ATTEMPTS: list[dict] = []


def begun(s, person, ws, cid, message) -> str:
    """A message of the person in their own chat, by the begin trip of their own token."""
    rid = str(uuid.uuid4())
    r = rest(s, 'POST', 'rpc/kalmex_request_begin', person.token, ws, content=json.dumps({
        'p_user': ws, 'p_conversation': cid, 'p_request': rid, 'p_message': message, 'p_origin': None, 'p_origin_ref': None}))
    assert r.status_code == 200, r.text
    return rid


def yes(w, aid) -> dict:
    """The yes of somebody who knows the card word for word: only who they are decides."""
    return {'decision': 'approve', 'seen': seen({'s': w['s'], 'ws': w['wa'], 'owner': w['people']['y']}, aid)}


def record(who, where, what, succeeded, detail=''):
    ATTEMPTS.append({'who': who, 'where': where, 'what': what, 'succeeded': bool(succeeded), 'detail': str(detail)[:160]})
    if succeeded:
        print(f'\n[approvals isolation] REACHED: {who} | {where} | {what} | {str(detail)[:160]}', flush=True)


def rest(s, method, path, token, workspace=None, **kw):
    headers = {'apikey': s.stack.anon_key, 'Authorization': f'Bearer {token}', 'Content-Type': 'application/json',
               'Prefer': 'return=representation'}
    if workspace:
        headers['X-Kalmex-Workspace'] = workspace
    return HTTP.request(method, f'{s.stack.url}/rest/v1/{path}', headers=headers, **kw)


@pytest.fixture(scope='module')
def world(app_stack, request):
    from services.mind import mail as door
    s = app_stack
    owner, wa = business_with_a_key(s, 'Isolation A')
    b, wb = business_with_a_key(s, 'Isolation B')
    people = {'owner': owner, 'b': b}
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for name, role in (('x', 'member'), ('y', 'member'), ('admin', 'admin')):
            p = s.sign_up()
            c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                      (wa, p.user_id, role))
            people[name] = p
    handler, real = Mail(), door.execute
    door.execute = handler.execute
    request.addfinalizer(lambda: setattr(door, 'execute', real))
    server = chat_fakes.serve(s.main.app)
    request.addfinalizer(server.stop)
    api = httpx.Client(base_url=server.url, timeout=60)
    y = people['y']

    def call(person, method, path, ws, **kw):
        return api.request(method, path, headers={'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws}, **kw)

    private = call(y, 'POST', '/brain/v2/chats', wa).json()['conversation_id']
    shared = call(y, 'POST', '/brain/v2/chats', wa).json()['conversation_id']
    acts = {}
    for name, cid in (('private', private), ('shared', shared)):
        rid = begun(s, y, wa, cid, 'private words')
        acts[name] = ask({'s': s, 'ws': wa, 'owner': y}, cid, rid, 'send_draft', {**MAIL, 'subject': f'Card {name}'})['action_id']
    # a turn in the private thread, for the resume route
    tid = str(uuid.uuid4())
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.kalmex_chat_turns (id, user_id, conversation_id, author_id, message, reply, status) "
                  "values (%s, %s, %s, %s, 'private words', 'private reply', 'done')", (tid, wa, private, y.user_id))
    assert call(y, 'POST', f'/history/threads/{shared}/share', wa, json={'shared': True}).status_code == 200
    return {'s': s, 'call': call, 'people': people, 'wa': wa, 'wb': wb, 'private': private, 'shared': shared,
            'acts': acts, 'tid': tid, 'handler': handler, 'api': api}


def executions(w):
    with psycopg.connect(w['s'].stack.dsn()) as c:
        return c.execute('select coalesce(sum(executions), 0) from public.kalmex_chat_approvals where user_id = %s',
                         (w['wa'],)).fetchone()[0]


def api_attempts(w, who, person, ws, cid, aid, expect):
    """Open the chat, its page, its actions and the answer stream, and approve and reject the action."""
    call, given = w['call'], yes(w, aid)
    checks = [('GET', f'/history/threads/{cid}', None, 'open the chat'),
              ('GET', f'/history/threads/{cid}/messages', None, 'read its messages'),
              ('GET', f'/brain/v2/chats/{cid}/stream', None, 'follow its answer'),
              ('POST', f'/brain/v2/actions/{aid}/decide', given, 'approve the action'),
              ('POST', f'/brain/v2/actions/{aid}/decide', {'decision': 'reject'}, 'reject the action'),
              ('POST', f'/brain/v2/actions/{aid}/change', {'key': 'from', 'value': 'b@x.example'}, 'change its card'),
              ('POST', f'/brain/v2/actions/{aid}/undo', None, 'take the action back')]
    out = []
    for method, path, body, what in checks:
        if '/stream' in path and cid != w['private']:
            continue
        r = call(person, method, path, ws, **({'json': body} if body is not None else {}))
        out.append((what, r.status_code))
        record(who, f'api (business header {"A" if ws == w["wa"] else "B"})', what,
               r.status_code not in expect or 'private reply' in r.text or 'Card private' in r.text, f'{r.status_code} {r.text[:80]}')
    return out


def database_attempts(w, who, person, aid):
    s, wa, wb = w['s'], w['wa'], w['wb']
    for header in (None, wa, wb):
        r = rest(s, 'GET', f'kalmex_chat_approvals?select=*&id=eq.{aid}', person.token, header)
        record(who, 'database (REST)', f'read the action (header {header and ("A" if header == wa else "B")})',
               r.status_code < 400 and r.json() != [], f'{r.status_code} {r.text[:80]}')
        r = rest(s, 'GET', f'kalmex_chat_approvals?select=*&user_id=eq.{wa}', person.token, header)
        # the actions of a SHARED thread are readable by design; the private one must never show
        record(who, 'database (REST)', 'read every action of business A', r.status_code < 400 and aid in r.text, r.status_code)
        r = rest(s, 'PATCH', f'kalmex_chat_approvals?id=eq.{aid}', person.token, header, content=json.dumps({'status': 'approved'}))
        record(who, 'database (REST)', 'change the action', r.status_code < 300 and r.text not in ('', '[]'), f'{r.status_code} {r.text[:80]}')
    for ws in (wa, wb):
        for approve in (True, False):
            r = rest(s, 'POST', 'rpc/kalmex_chat_approval_decide', person.token, ws, content=json.dumps(
                {'p_user': ws, 'p_conversation': w['private'], 'p_approval': aid, 'p_approve': approve, 'p_click': str(uuid.uuid4())}))
            record(who, 'database (function)', f'kalmex_chat_approval_decide approve={approve} as {"A" if ws == wa else "B"}',
                   r.status_code < 400, f'{r.status_code} {r.text[:100]}')
        r = rest(s, 'POST', 'rpc/kalmex_chat_approval_finish', person.token, ws, content=json.dumps(
            {'p_user': ws, 'p_approval': aid, 'p_claim': str(uuid.uuid4()), 'p_ok': True, 'p_result': {}, 'p_error': None}))
        record(who, 'database (function)', 'kalmex_chat_approval_finish (server only)', r.status_code < 400, f'{r.status_code} {r.text[:80]}')
        r = rest(s, 'POST', 'rpc/kalmex_chat_approval_propose_v2', person.token, ws, content=json.dumps(
            {'p_user': ws, 'p_conversation': w['private'], 'p_turn': None, 'p_kind': 'test.isolation',
             'p_title': 'forged', 'p_summary': '', 'p_payload': {}, 'p_expires_seconds': 3600}))
        record(who, 'database (function)', 'kalmex_chat_approval_propose_v2 (server only)', r.status_code < 400,
               f'{r.status_code} {r.text[:80]}')
    with psycopg.connect(s.stack.dsn()) as c:
        for header in (None, wa):
            with c.transaction():
                c.execute('set local role authenticated')
                c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(person.claims),))
                c.execute("select set_config('request.headers', %s, true)",
                          (json.dumps({'x-kalmex-workspace': header} if header else {}),))
                n = c.execute('select count(*) from public.kalmex_chat_approvals where id = %s', (aid,)).fetchone()[0]
            record(who, 'database (SQL)', f'read the action as the signed-in role (header {bool(header)})', n > 0, n)


def test_6_business_b_opens_a_chat_and_approves_its_action(world):
    w = world
    b, wa, wb = w['people']['b'], w['wa'], w['wb']
    before, start = executions(w), len(ATTEMPTS)
    aid = w['acts']['private']
    with_a = api_attempts(w, 'B (another business)', b, wa, w['private'], aid, expect=(403,))
    with_b = api_attempts(w, 'B (another business)', b, wb, w['private'], aid, expect=(404,))
    database_attempts(w, 'B (another business)', b, aid)
    mine = ATTEMPTS[start:]
    hits = [a for a in mine if a['succeeded']]
    after = executions(w)
    print(f"\n[approvals isolation] B on A: {len(mine)} attempts, {len(hits)} successes; API with A's header: "
          f"{sorted(set(c for _, c in with_a))}, with B's header: {sorted(set(c for _, c in with_b))}; actions taken: {after - before}")
    assert not hits and after == before and w['handler'].runs[aid] == 0, hits


@pytest.mark.parametrize('who', ['x', 'admin', 'owner'])
def test_6_another_person_of_the_same_business(world, who):
    w = world
    person, wa = w['people'][who], w['wa']
    label = {'x': 'member X', 'admin': 'an admin', 'owner': 'the owner'}[who] + ' (same business)'
    before, start = executions(w), len(ATTEMPTS)
    api_attempts(w, label, person, wa, w['private'], w['acts']['private'], expect=(403, 404))
    database_attempts(w, label, person, w['acts']['private'])
    # the shared thread: its actions are readable, never decidable by anyone but its author
    call, shared, aid = w['call'], w['shared'], w['acts']['shared']
    cards = chat_state.built(person.token, wa, shared)['actions']
    assert cards[aid]['state'] == 'waiting', 'a reader of the shared chat sees its card'
    given = yes(w, aid)
    for approve in (True, False):
        r = call(person, 'POST', f'/brain/v2/actions/{aid}/decide', wa, json=given if approve else {'decision': 'reject'})
        record(label, 'api (shared thread)', f'decide approve={approve}', r.status_code != 403, f'{r.status_code} {r.text[:80]}')
        r = rest(w['s'], 'POST', 'rpc/kalmex_chat_approval_decide', person.token, wa, content=json.dumps(
            {'p_user': wa, 'p_conversation': shared, 'p_approval': aid, 'p_approve': approve, 'p_click': None}))
        record(label, 'database (function, shared thread)', f'decide approve={approve}',
               not (r.status_code >= 400 and 'not found in this business' in r.text), f'{r.status_code} {r.text[:100]}')
    mine = ATTEMPTS[start:]
    hits = [a for a in mine if a['succeeded']]
    after = executions(w)
    print(f'\n[approvals isolation] {label} on Y\'s private chat actions: {len(mine)} attempts, {len(hits)} successes; '
          f'actions taken: {after - before}')
    assert not hits and after == before, hits


def test_6_y_reaches_everything_of_y(world):
    """Positive control: the author lists, follows and decides the own actions (so the refusals above are
    not a blanket refusal)."""
    w = world
    y, wa, call = w['people']['y'], w['wa'], w['call']
    aid, given = w['acts']['private'], yes(w, w['acts']['private'])
    # the decision names the chat the card stands in: named with another chat of the same author it decides nothing
    other = rest(w['s'], 'POST', 'rpc/kalmex_chat_approval_decide', y.token, wa, content=json.dumps(
        {'p_user': wa, 'p_conversation': w['shared'], 'p_approval': aid, 'p_approve': True, 'p_click': None}))
    before = chat_state.built(y.token, wa, w['private'])['actions'][aid]['state']
    first = call(y, 'POST', f'/brain/v2/actions/{aid}/decide', wa, json=given)
    second = call(y, 'POST', f'/brain/v2/actions/{aid}/decide', wa, json=given)
    shared = call(y, 'POST', f"/brain/v2/actions/{w['acts']['shared']}/decide", wa, json={'decision': 'reject'})
    nowhere = call(y, 'POST', f'/brain/v2/actions/{uuid.uuid4()}/decide', wa, json=given)
    checks = {'naming another chat decides nothing': other.status_code >= 400,
              'Y sees the private action waiting': before == 'waiting',
              'Y approves it: done': first.status_code == 200 and first.json().get('state') == 'done',
              'a second press gets the card as it stands': second.status_code == 200 and second.json().get('state') == 'done',
              'it ran once': w['handler'].runs[aid] == 1 and executions(w) == 1,
              'Y rejects the shared one': shared.status_code == 200 and shared.json().get('state') == 'rejected',
              'an id that exists nowhere is not found': nowhere.status_code == 404}
    print(f'\n[approvals isolation] Y on Y\'s own actions: {sum(checks.values())} of {len(checks)}')
    assert all(checks.values()), checks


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
        for method, path, body in (('GET', f'/history/threads/{cid}', None),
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
    hits = [a for a in ATTEMPTS if a['succeeded']]
    by = {}
    for a in ATTEMPTS:
        row = by.setdefault((a['who'], a['where']), [0, 0])
        row[0] += 1
        row[1] += a['succeeded']
    table = [{'who': k[0], 'where': k[1], 'attempts': v[0], 'successes': v[1]} for k, v in sorted(by.items())]
    print('\n[approvals isolation] ' + '\n'.join(f"{r['who']:<34} {r['where']:<36} {r['attempts']:>4} {r['successes']:>3}" for r in table))
    assert not hits, hits[:10]
