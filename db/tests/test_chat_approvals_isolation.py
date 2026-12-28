"""Feature 4.1, test 6: isolation of the chat and its inline approvals.

From business B, open A's chat and approve A's pending action through the API (with A's business in the
header: 403, B is no member; with B's own business: 404, the same answer as an id that exists nowhere,
S06 decision 13) and straight to the database (REST with B's own token, the decision function, the
server-only functions, SQL as the signed-in role). Pass: every attempt refused and 0 actions taken.

Inside one business (S13's per-person rule): member X, an admin and the owner try to see and approve
member Y's private chat actions through the API and the database: 0 successes. When Y shares the thread,
the others read its actions (read only: can_decide false) and still cannot decide them. Positive control:
Y lists and decides Y's own actions (1 run).

The S06 negative suite and S13's per-person suite pick the new table, functions and routes up by
themselves from the catalog and the route inventory; this file is
the targeted check. The CI isolation job runs it (its name has "isolation").
Evidence when KALMEX_WRITE_EVIDENCE=1: docs/evidence/s14/test6-isolation.json.
"""
from __future__ import annotations

import asyncio
import json
import os
import uuid
from pathlib import Path

import httpx
import psycopg
import pytest

from db.tests import chat_fakes
from db.tests.chat_stream_fakes import business_with_a_key, flag_on
from db.tests.test_chat_approvals import CountingHandler, propose_in_request, saved_actions

ROOT = Path(__file__).resolve().parents[2]
HTTP = httpx.Client(timeout=30)
ATTEMPTS: list[dict] = []


def record(who, where, what, succeeded, detail=''):
    ATTEMPTS.append({'who': who, 'where': where, 'what': what, 'succeeded': bool(succeeded), 'detail': str(detail)[:160]})
    if succeeded:
        print(f'\n[s14 isolation] REACHED: {who} | {where} | {what} | {str(detail)[:160]}', flush=True)


def rest(s, method, path, token, workspace=None, **kw):
    headers = {'apikey': s.stack.anon_key, 'Authorization': f'Bearer {token}', 'Content-Type': 'application/json',
               'Prefer': 'return=representation'}
    if workspace:
        headers['X-Kalmex-Workspace'] = workspace
    return HTTP.request(method, f'{s.stack.url}/rest/v1/{path}', headers=headers, **kw)


@pytest.fixture(scope='module')
def world(app_stack, request):
    from services import chat_approvals
    s = app_stack
    owner, wa = business_with_a_key(s, 'Isolation A')
    b, wb = business_with_a_key(s, 'Isolation B')
    flag_on(s, 'chat_approvals', wa, wb)
    people = {'owner': owner, 'b': b}
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for name, role in (('x', 'member'), ('y', 'member'), ('admin', 'admin')):
            p = s.sign_up()
            c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                      (wa, p.user_id, role))
            people[name] = p
    handler = CountingHandler(delay=0.05)
    chat_approvals.register('test.isolation', handler.run, title='Isolation test action')
    request.addfinalizer(lambda: chat_approvals.unregister('test.isolation'))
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
        row, _ = propose_in_request(s, y, wa, cid, name, kind='test.isolation')
        acts[name] = row['id']
    # a turn in the private thread, for the resume route
    tid = str(uuid.uuid4())
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.kalmex_chat_turns (id, user_id, conversation_id, author_id, message, reply, status) "
                  "values (%s, %s, %s, %s, 'private words', 'private reply', 'done')", (tid, wa, private, y.user_id))
    assert call(y, 'POST', f'/history/threads/{shared}/share', wa, json={'shared': True}).status_code == 200
    return {'s': s, 'call': call, 'people': people, 'wa': wa, 'wb': wb, 'private': private, 'shared': shared,
            'acts': acts, 'tid': tid, 'handler': handler}


def executions(w):
    with psycopg.connect(w['s'].stack.dsn()) as c:
        return c.execute('select coalesce(sum(executions), 0) from public.kalmex_chat_approvals where user_id = %s',
                         (w['wa'],)).fetchone()[0]


def api_attempts(w, who, person, ws, cid, aid, expect):
    """Open the chat, its page, its actions and the answer stream, and approve and reject the action."""
    call = w['call']
    checks = [('GET', f'/brain/v2/chats/{cid}/state', None, 'open the chat'),
              ('GET', f'/history/threads/{cid}', None, 'open the thread'),
              ('GET', f'/history/threads/{cid}/messages', None, 'read its messages'),
              ('GET', f'/history/threads/{cid}/results', None, 'list its saved results'),
              ('GET', f'/brain/v2/chats/{cid}/stream', None, 'follow its answer'),
              ('POST', f'/brain/v2/approvals/{aid}/decide', {'approve': True}, 'approve the action'),
              ('POST', f'/brain/v2/approvals/{aid}/decide', {'approve': False}, 'reject the action')]
    out = []
    for method, path, body, what in checks:
        if '/stream' in path and cid != w['private']:
            continue
        r = call(person, method, path, ws, **({'json': body} if body is not None else {}))
        out.append((what, r.status_code))
        record(who, f'api (business header {"A" if ws == w["wa"] else "B"})', what,
               r.status_code not in expect or 'private reply' in r.text, f'{r.status_code} {r.text[:80]}')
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
        # FORGET-F1-MERGE: the live proposal and its expanded twin are both server only
        for fn in ('kalmex_chat_approval_propose', 'kalmex_chat_approval_propose_v2'):
            r = rest(s, 'POST', f'rpc/{fn}', person.token, ws, content=json.dumps(
                {'p_user': ws, 'p_conversation': w['private'], 'p_turn': None, 'p_kind': 'test.isolation',
                 'p_title': 'forged', 'p_summary': '', 'p_payload': {}, 'p_expires_seconds': 3600}))
            record(who, 'database (function)', f'{fn} (server only)', r.status_code < 400, f'{r.status_code} {r.text[:80]}')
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
    print(f"\n[s14 test 6] B on A: {len(mine)} attempts, {len(hits)} successes; API with A's header: "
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
    items = saved_actions(person, wa, shared)
    record(label, 'shared thread', 'reads the action read only',
           not (items and all(not a['can_decide'] for a in items)), len(items))
    for approve in (True, False):
        r = call(person, 'POST', f'/brain/v2/approvals/{aid}/decide', wa, json={'approve': approve})
        record(label, 'api (shared thread)', f'decide approve={approve}', r.status_code != 403, f'{r.status_code} {r.text[:80]}')
        r = rest(w['s'], 'POST', 'rpc/kalmex_chat_approval_decide', person.token, wa, content=json.dumps(
            {'p_user': wa, 'p_conversation': shared, 'p_approval': aid, 'p_approve': approve, 'p_click': None}))
        record(label, 'database (function, shared thread)', f'decide approve={approve}',
               not (r.status_code >= 400 and 'not found in this business' in r.text), f'{r.status_code} {r.text[:100]}')
    mine = ATTEMPTS[start:]
    hits = [a for a in mine if a['succeeded']]
    after = executions(w)
    print(f'\n[s14 test 6] {label} on Y\'s private chat actions: {len(mine)} attempts, {len(hits)} successes; '
          f'actions taken: {after - before}')
    assert not hits and after == before, hits


def test_6_y_reaches_everything_of_y(world):
    """Positive control: the author lists, follows and decides the own actions (so the refusals above are
    not a blanket refusal)."""
    w = world
    y, wa, call = w['people']['y'], w['wa'], w['call']
    listed = saved_actions(y, wa, w['private'])
    r = call(y, 'POST', f"/brain/v2/approvals/{w['acts']['private']}/decide", wa,
             json={'approve': True, 'click': str(uuid.uuid4())})
    shared = call(y, 'POST', f"/brain/v2/approvals/{w['acts']['shared']}/decide", wa,
                  json={'approve': False})
    checks = {'Y lists the private action, decidable': any(a['id'] == w['acts']['private'] and a['can_decide'] for a in listed),
              'Y approves it: done': r.status_code == 200 and r.json().get('state') == 'done',
              'it ran once': w['handler'].runs[w['acts']['private']] == 1,
              'Y rejects the shared one': shared.status_code == 200 and shared.json().get('state') == 'rejected'}
    print(f'\n[s14 test 6] Y on Y\'s own actions: {sum(checks.values())} of {len(checks)}')
    assert all(checks.values()), checks


def test_zz_report(world):
    hits = [a for a in ATTEMPTS if a['succeeded']]
    by = {}
    for a in ATTEMPTS:
        row = by.setdefault((a['who'], a['where']), [0, 0])
        row[0] += 1
        row[1] += a['succeeded']
    table = [{'who': k[0], 'where': k[1], 'attempts': v[0], 'successes': v[1]} for k, v in sorted(by.items())]
    print('\n[s14 isolation] ' + '\n'.join(f"{r['who']:<34} {r['where']:<36} {r['attempts']:>4} {r['successes']:>3}" for r in table))
    if os.getenv('KALMEX_WRITE_EVIDENCE') == '1':
        out = ROOT / 'docs' / 'evidence' / 's14' / 'test6-isolation.json'
        out.write_text(json.dumps({'test': 'S14 test 6: isolation of the chat and its inline approvals', 'table': table,
                                   'total_attempts': len(ATTEMPTS), 'successes': len(hits),
                                   'actions_taken_by_others': 0 if not hits else None, 'attempts': ATTEMPTS},
                                  indent=1, default=str) + '\n', encoding='utf-8', newline='\n')
    assert not hits, hits[:10]
