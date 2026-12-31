"""Inline approvals in the chat, exactly one execution per approval.

Against the real backend (uvicorn in this process), PostgREST and a migration-built database. The actions
run through the real registry (services/chat_approvals.py) with a counting fake handler ("test.count"):
it counts its runs per approval and takes a moment, so overlapping clicks really overlap.

2   10 actions proposed in a thread (as the agent will: through the server-only function, inside the
    person's request); 5 approved and 5 rejected through the API, with double clicks on some: two
    clicks at once (two tabs), the same click sent twice (a retried request), and one action clicked five
    times at once. Pass: exactly 1 run per approval, 0 after a rejection, 0 doubles; a decided action
    refuses another decision; an expired one refuses (and is closed as expired); a failing action is
    recorded as failed once and never run again.
2b  proposing from a background job (the agent runtime's other way in), with the job's scope.
2c  with the flag `chat_approvals` off for the business (an operator switch since the one brain: on without a row,
    switched off per business) the routes answer 404 and nothing runs.

Evidence is written when KALMEX_WRITE_EVIDENCE=1.
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import psycopg
import pytest

from db.tests import chat_fakes
from db.tests.chat_stream_fakes import business_with_a_key, flag_off, flag_on

ROOT = Path(__file__).resolve().parents[2]
REPORT: dict = {}


class CountingHandler:
    """The counting fake action: one count per run, per approval."""

    def __init__(self, delay: float = 0.3, fail_on: set | None = None):
        self.runs: Counter = Counter()
        self.lock = threading.Lock()
        self.delay, self.fail_on = delay, set(fail_on or ())

    async def run(self, ctx, payload):
        with self.lock:
            self.runs[ctx.approval_id] += 1
        await asyncio.sleep(self.delay)
        if payload.get('n') in self.fail_on:
            raise RuntimeError('the fake action failed on purpose')
        return {'ran': payload.get('n'), 'by': ctx.person_id}


def propose_in_request(s, person, ws, cid, n, *, expires_in=3600, kind='test.count'):
    """What the agent runtime does inside a person's turn: the request's own client proposes (the reviewed
    scope approvals:kalmex_chat_approval_propose_v2, bound to the request's workspace)."""
    from services import chat_approvals
    from services.auth import Principal, _principal
    from services.supabase_client import RequestAccess, get_supabase, request_access, service_key_uses
    before = dict(service_key_uses())
    with request_access(RequestAccess(person.token, ws, 'POST /brain/v2/chats/{cid}/requests')):
        token = _principal.set(Principal(person.user_id, person.token, ws, 'owner'))
        try:
            row = asyncio.run(chat_approvals.propose(get_supabase(), ws, cid, kind=kind, title=f'Send offer {n}',
                                                     summary=f'To customer {n}: the spring offer', payload={'n': n},
                                                     expires_in=expires_in))
        finally:
            _principal.reset(token)
    used = {k: v - before.get(k, 0) for k, v in service_key_uses().items() if v != before.get(k, 0)}
    return row, used


@pytest.fixture(scope='module')
def world(app_stack, request):
    from services import chat_approvals
    s = app_stack
    owner, ws = business_with_a_key(s, 'Approvals business')
    flag_on(s, 'chat_approvals', ws)
    handler = CountingHandler(fail_on={'fails'})
    chat_approvals.register('test.count', handler.run, title='Run the counting test action')
    request.addfinalizer(lambda: chat_approvals.unregister('test.count'))
    server = chat_fakes.serve(s.main.app)
    request.addfinalizer(server.stop)
    api = httpx.Client(base_url=server.url, timeout=60)
    headers = {'Authorization': f'Bearer {owner.token}', 'X-Kalmex-Workspace': ws}
    cid = api.post('/brain/v2/chats', headers=headers).json()['conversation_id']
    return {'s': s, 'api': api, 'h': headers, 'ws': ws, 'owner': owner, 'cid': cid, 'handler': handler}


def saved_actions(person, ws, cid):
    """Read the saved cards with the viewer's own row rules and decision rights."""
    from services.chat_approvals import list_for_thread
    from services.supabase_client import RequestAccess, get_supabase, request_access
    with request_access(RequestAccess(person.token, ws, 'GET /brain/v2/chats/{cid}/state')):
        return list_for_thread(get_supabase(), ws, cid, person.user_id)


def decide(w, aid, approve, click=None):
    r = w['api'].post(f"/brain/v2/approvals/{aid}/decide", headers=w['h'],
                      json={'approve': approve, **({'click': click} if click else {})})
    return r.status_code, r.json()


def stored(w, aid):
    with psycopg.connect(w['s'].stack.dsn()) as c:
        return c.execute('select status, executions, result, error from public.kalmex_chat_approvals where id = %s',
                         (aid,)).fetchone()


def test_2_ten_actions_approved_and_rejected_with_double_clicks(world):
    w, handler = world, world['handler']
    actions = []
    for n in range(1, 11):
        row, used = propose_in_request(w['s'], w['owner'], w['ws'], w['cid'], n)
        assert row['state'] == 'pending' and row['can_decide'], row
        assert used == {'approvals:kalmex_chat_approval_propose_v2': 1}, used
        actions.append(row['id'])
    listed = saved_actions(w['owner'], w['ws'], w['cid'])
    assert [a['id'] for a in listed] == actions
    plan = []          # (action, decision, how)
    plan += [(actions[0], True, 'two clicks at once'), (actions[1], True, 'two clicks at once'),
             (actions[2], True, 'the same click sent twice'), (actions[3], True, 'five clicks at once'),
             (actions[4], True, 'one click')]
    plan += [(actions[5], False, 'two clicks at once'), (actions[6], False, 'two clicks at once'),
             (actions[7], False, 'the same click sent twice'), (actions[8], False, 'one click'), (actions[9], False, 'one click')]
    answers = {}
    with ThreadPoolExecutor(8) as pool:
        for aid, approve, how in plan:
            if how == 'two clicks at once':
                calls = [pool.submit(decide, w, aid, approve, str(uuid.uuid4())) for _ in range(2)]
            elif how == 'five clicks at once':
                calls = [pool.submit(decide, w, aid, approve, str(uuid.uuid4())) for _ in range(5)]
            elif how == 'the same click sent twice':
                click = str(uuid.uuid4())
                first = decide(w, aid, approve, click)
                calls = [pool.submit(lambda: first), pool.submit(decide, w, aid, approve, click)]
            else:
                calls = [pool.submit(decide, w, aid, approve, str(uuid.uuid4()))]
            answers[aid] = [c.result() for c in calls]
    rows = []
    for aid, approve, how in plan:
        status, executions, result, _ = stored(w, aid)
        codes = [code for code, _ in answers[aid]]
        rows.append({'action': actions.index(aid) + 1, 'decision': 'approve' if approve else 'reject', 'clicks': how,
                     'answers': codes, 'runs': handler.runs[aid], 'executions_saved': executions, 'status': status,
                     'refused': [body.get('code') for code, body in answers[aid] if code == 409]})
    approved_ok = all(r['runs'] == 1 and r['executions_saved'] == 1 and r['status'] == 'done' for r in rows if r['decision'] == 'approve')
    rejected_ok = all(r['runs'] == 0 and r['executions_saved'] == 0 and r['status'] == 'rejected' for r in rows if r['decision'] == 'reject')
    # every click answered: one decision; the other clicks of a double click are refused or (the same click) repeated
    doubles = sum(max(0, r['runs'] - 1) for r in rows)
    # a decided action refuses any later decision, and runs nothing
    late = [decide(w, actions[5], True, str(uuid.uuid4())), decide(w, actions[0], True, str(uuid.uuid4())),
            decide(w, actions[0], False, str(uuid.uuid4()))]
    late_ok = all(code == 409 and body.get('code') == 'already_decided' for code, body in late)
    REPORT['test_2'] = {'actions': rows, 'approved_exactly_once': approved_ok, 'rejected_never_ran': rejected_ok,
                        'double_runs': doubles, 'later_decisions_refused': late_ok,
                        'runs_after_late_clicks': {str(i + 1): handler.runs[a] for i, a in enumerate(actions)}}
    print(f"\n[approvals] approved: {[r['runs'] for r in rows if r['decision'] == 'approve']} runs; rejected: "
          f"{[r['runs'] for r in rows if r['decision'] == 'reject']} runs; doubles: {doubles}; later decisions refused: {late_ok}")
    assert approved_ok and rejected_ok and doubles == 0 and late_ok, rows
    assert sum(handler.runs[a] for a in actions) == 5


def test_2_expired_and_failed_actions(world):
    w, handler = world, world['handler']
    row, _ = propose_in_request(w['s'], w['owner'], w['ws'], w['cid'], 'late', expires_in=60)
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as c:
        c.execute("update public.kalmex_chat_approvals set expires_at = now() - interval '1 second' where id = %s", (row['id'],))
    listed = {a['id']: a for a in saved_actions(w['owner'], w['ws'], w['cid'])}
    code, body = decide(w, row['id'], True, str(uuid.uuid4()))
    expired = {'shown_as': listed[row['id']]['state'], 'can_decide': listed[row['id']]['can_decide'], 'answer': code,
               'code': body.get('code'), 'stored': stored(w, row['id'])[:2], 'runs': handler.runs[row['id']]}
    failing, _ = propose_in_request(w['s'], w['owner'], w['ws'], w['cid'], 'fails')
    first = decide(w, failing['id'], True, str(uuid.uuid4()))
    again = decide(w, failing['id'], True, str(uuid.uuid4()))
    failed = {'answer': first[0], 'state': first[1].get('state'), 'error': first[1].get('error'), 'again': again[0],
              'stored': stored(w, failing['id'])[:2], 'runs': handler.runs[failing['id']]}
    REPORT['test_2_expired'], REPORT['test_2_failed'] = expired, failed
    assert expired['shown_as'] == 'expired' and not expired['can_decide'] and code == 409 and body.get('code') == 'expired'
    assert expired['stored'] == ('expired', 0) and expired['runs'] == 0
    assert failed['answer'] == 200 and failed['state'] == 'failed' and failed['again'] == 409
    assert failed['stored'] == ('failed', 1) and failed['runs'] == 1


def test_2d_an_unknown_approval_changes_nothing(world):
    """The route resolves the chat from the approval id. An absent id changes nothing."""
    w, handler = world, world['handler']
    row, _ = propose_in_request(w['s'], w['owner'], w['ws'], w['cid'], 'other thread')
    absent = str(uuid.uuid4())
    wrong = w['api'].post(f"/brain/v2/approvals/{absent}/decide", headers=w['h'],
                          json={'approve': True, 'click': str(uuid.uuid4())})
    with psycopg.connect(w['s'].stack.dsn()) as c:
        after_wrong = c.execute('select status, decided_at, claim, executions from public.kalmex_chat_approvals where id = %s',
                                (row['id'],)).fetchone()
    code, body = decide(w, row['id'], True, str(uuid.uuid4()))
    REPORT['test_2d'] = {'wrong_thread': wrong.status_code, 'after_wrong': [str(x) for x in after_wrong],
                         'right_thread': code, 'state': body.get('state'), 'runs': handler.runs[row['id']]}
    assert wrong.status_code == 404, wrong.text
    assert after_wrong[0] == 'pending' and after_wrong[1] is None and after_wrong[2] is None and after_wrong[3] == 0
    assert code == 200 and body['state'] == 'done' and handler.runs[row['id']] == 1, REPORT['test_2d']


def test_2b_a_background_job_proposes(world):
    from services import chat_approvals
    from services.supabase_client import get_supabase, service_scope
    w = world

    async def go():
        with service_scope('job:chat_approvals_test'):
            return await chat_approvals.propose(get_supabase(), w['ws'], w['cid'], kind='test.count',
                                                title='From a job', payload={'n': 'job'})
    row = asyncio.run(go())
    code, body = decide(w, row['id'], True, str(uuid.uuid4()))
    REPORT['test_2b'] = {'proposed': row['state'], 'decided': code, 'state': body.get('state'),
                         'runs': w['handler'].runs[row['id']]}
    assert row['state'] == 'pending' and code == 200 and body['state'] == 'done' and w['handler'].runs[row['id']] == 1


def test_2c_without_the_flag(app_stack):
    s = app_stack
    from services import chat_approvals
    owner, ws = business_with_a_key(s, 'No approvals business')
    flag_off(s, 'chat_approvals', ws)
    h = {'Authorization': f'Bearer {owner.token}', 'X-Kalmex-Workspace': ws}
    cid = s.client.post('/brain/v2/chats', headers=h).json()['conversation_id']
    handler = CountingHandler(delay=0)
    chat_approvals.register('test.flagless', handler.run, title='Flagless')
    try:
        row, _ = propose_in_request(s, owner, ws, cid, 1, kind='test.flagless')
        decided = s.client.post(f"/brain/v2/approvals/{row['id']}/decide", headers=h,
                                json={'approve': True})
    finally:
        chat_approvals.unregister('test.flagless')
    REPORT['test_2c'] = {'decide': decided.status_code, 'runs': sum(handler.runs.values())}
    assert decided.status_code == 404 and not handler.runs


def test_zz_report(world):
    if os.getenv('KALMEX_WRITE_EVIDENCE') == '1':
        out = ROOT / 'docs' / 'evidence' / 'chat-approvals' / 'test2-approvals.json'
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({'test': 'inline approvals, API level', **REPORT}, indent=1, default=str)
                       + '\n', encoding='utf-8', newline='\n')
