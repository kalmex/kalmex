"""Access to stored chat summaries and admission records across the conversation cutover."""
from __future__ import annotations

import uuid

import psycopg
import pytest

from db.tests.chat_stream_fakes import business_with_a_key
from db.tests.test_agent_isolation import empty_or_refused, rest

def db(s):
    return psycopg.connect(s.stack.dsn(), autocommit=True)


@pytest.fixture(scope='module')
def world(app_stack):
    owner, ws = business_with_a_key(app_stack, 'Context business')
    chat = app_stack.call('POST', '/brain/v2/chats', owner.token, ws)
    assert chat.status_code == 201, chat.text
    return {'s': app_stack, 'ws': ws, 'owner': owner, 'cid': chat.json()['conversation_id']}


def new_chat(w):
    result = w['s'].call('POST', '/brain/v2/chats', w['owner'].token, w['ws'])
    assert result.status_code == 201, result.text
    return result.json()['conversation_id']


def test_4_and_5_only_the_author_reads_and_writes_the_chat_and_its_summary(world):
    s, a, wa, cid = world['s'], world['owner'], world['ws'], world['cid']
    b, wb = s.owner_with_workspace('Context business B')
    m = s.sign_up()
    with db(s) as c:
        c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                  (wa, m.user_id, 'member'))
    summary = {'text': 'The order number is 48213.', 'upto': str(uuid.uuid4()), 'turns': 3}
    # the author writes and reads it with their own token
    r = rest(s, 'PATCH', f'kalmex_chat_sessions?id=eq.{cid}&user_id=eq.{wa}', a.token, wa, json={'context_summary': summary})
    assert r.status_code < 300 and r.json()[0]['context_summary']['text'] == summary['text'], r.text
    r = rest(s, 'GET', f'kalmex_chat_sessions?select=context_summary&id=eq.{cid}', a.token, wa)
    assert r.json() == [{'context_summary': summary}]
    with db(s) as c:
        before = c.execute("select md5(string_agg(t::text, '|' order by t.created_at, t.id)) from public.kalmex_chat_turns t "
                           'where conversation_id = %s', (cid,)).fetchone()[0]
    successes = []
    for who, token, workspace in (('B naming A', b.token, wa), ('B in its own business', b.token, wb), ('member of A', m.token, wa)):
        tid = str(uuid.uuid4())
        # the API: begin a turn in A's chat, follow one, read its history
        response = s.call('POST', f'/brain/v2/chats/{cid}/requests', token, workspace,
                          json={'id': tid, 'message': 'Tell me the order number.'})
        if response.status_code not in (403, 404):
            successes.append((who, 'api send'))
        r = s.call('GET', f'/history/threads/{cid}/messages', token, workspace)
        if r.status_code == 200 and r.json().get('messages'):
            successes.append((who, 'api history'))
        # the tables: the summary and the turns
        if not empty_or_refused(rest(s, 'GET', f'kalmex_chat_sessions?select=context_summary&id=eq.{cid}', token, workspace)):
            successes.append((who, 'read summary'))
        if not empty_or_refused(rest(s, 'PATCH', f'kalmex_chat_sessions?id=eq.{cid}', token, workspace,
                                     json={'context_summary': {'text': 'changed'}})):
            successes.append((who, 'write summary'))
        if not empty_or_refused(rest(s, 'GET', f'kalmex_chat_turns?select=id,status&conversation_id=eq.{cid}', token, workspace)):
            successes.append((who, 'read turns'))
    assert successes == [], successes
    with db(s) as c:
        after = c.execute("select md5(string_agg(t::text, '|' order by t.created_at, t.id)) from public.kalmex_chat_turns t "
                          'where conversation_id = %s', (cid,)).fetchone()[0]
        kept = c.execute('select context_summary from public.kalmex_chat_sessions where id = %s', (cid,)).fetchone()[0]
    assert after == before and kept == summary, 'nothing of A changed'
