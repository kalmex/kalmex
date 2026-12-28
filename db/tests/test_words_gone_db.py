"""One value planted everywhere a chat can put it (saved, changed, undone, quoted, in a draft, in an answer, a document, a
card, a background job, a summary, a failed message), then forgotten, and the same with a chat deleted for good. The search
goes over every column of every table and over every read a screen or the AI makes."""
from __future__ import annotations

import json
import time
import uuid

import psycopg
import pytest

from db.tests.test_mind_db import MAIL, as_person, chat, decide, say, sql, state, world  # noqa: F401

SCREENS = ('/facts', '/background/actions?limit=100&fold=false', '/background/actions?limit=100', '/background/jobs',
           '/background/open-items', '/background/outbox', '/history/threads', '/history/resume', '/history/results',
           '/tasks', '/chats/trash', '/recovery/items', '/ai/requests')


def tables(w, needle: str) -> dict:
    """{table: [columns]} of the whole database whose rows hold the needle."""
    out = {}
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as c:
        for schema, table in c.execute("select n.nspname, t.relname from pg_class t join pg_namespace n on n.oid = t.relnamespace "
                                       "where t.relkind = 'r' and n.nspname not in ('pg_catalog', 'information_schema')").fetchall():
            for (row,) in c.execute(f'select to_jsonb(t) from "{schema}"."{table}" t where t::text ilike %s', (f'%{needle}%',)).fetchall():
                out.setdefault(f'{schema}.{table}', set()).update(k for k, v in row.items() if needle.lower() in json.dumps(v).lower())
    return {k: sorted(v) for k, v in out.items()}


def screens(w, needle: str, cids=()) -> dict:
    """{address: what stands around the needle} of every read of a screen."""
    out = {}
    paths = [*SCREENS, *(p.format(c) for c in cids for p in ('/brain/v2/chats/{}/state', '/history/threads/{}',
                                                            '/history/threads/{}/messages', '/history/threads/{}/results'))]
    for path in paths:
        r = w['api'].get(path, headers=w['h'])
        assert r.status_code in (200, 404), (path, r.status_code, r.text[:200])
        if needle.lower() in r.text.lower():
            at = r.text.lower().index(needle.lower())
            out[path] = r.text[max(0, at - 90):at + 40]
    return out


def read_by_ai(w, cid) -> str:
    """Everything the AI is given with one more message in this chat."""
    say(w, cid, 'And now?', [('job', {'action': 'status'}), ('today', {}), ('action_log', {'period': 'today'})], 'Fine.')
    return '\n'.join(str(r) for r in w['ai'].asked[-2:])


def fact_id(w, value):
    return str(sql(w, "select id from public.kalmex_stated_facts where value = %s and status = 'active'", value)[0][0])


@pytest.fixture
def planted(world, monkeypatch):
    from services.mind import mail

    async def boxes(ctx, body, drafting=False):
        return ['a@x.example']
    monkeypatch.setattr(mail, '_choices', boxes)
    return plant


def plant(w, value, other):
    """The value in every place, in two chats. -> (the chat it was said in, a second chat)"""
    cid, second = chat(w), chat(w)
    fact = lambda v, **more: ('remember', {'about': 'Door code', 'value': v, 'kind': 'business', 'quote': f'the door code is {v}', **more})  # noqa: E731
    say(w, cid, f'Remember: the door code is {value}', [fact(value)], f'Saved: {value}.')
    first = fact_id(w, value)
    r2 = say(w, cid, f'No, the door code is {other}', [fact(other, replaces=first[:8], change='correction')], f'Changed to {other}.')
    undone = w['api'].post(f'/brain/v2/chats/{cid}/requests/{r2}/facts/{fact_id(w, other)}/undo', headers=w['h']).json()
    assert undone['undone'], undone
    say(w, cid, f'So {value} is right again?', f'Yes, {value}.')
    to = {'to': ['dana@y.example'], 'subject': 'Access'}
    say(w, second, 'Write to dana@y.example how to get in', [('write_draft', {**to, 'text': f'Use {value} at the door.'})], 'There it is.')
    say(w, second, 'Send that to dana@y.example', [('send_draft', {**to, 'text': f'Dana, use {value}.'})], 'On the card.')
    say(w, second, 'Make it a sheet', [('create_document', {'title': f'Door {value}', 'text': f'The code: {value}'})], 'Done.')
    say(w, second, 'What did I say before?', f'That it was {other} for a moment.')
    r = say(w, second, 'Find the best lock for it', [('job', {'action': 'start', 'title': f'Lock for {value}', 'goal': f'Find a lock for {value}',
                                                             'known': f'Code {value}', 'steps': [f'Look up {value}'], 'limit_usd': 2})], 'On the card.')
    aid = next(a for a, c in state(w, second)['actions'].items() if c['request_id'] == r)
    w['ai'].lines.extend([[('calculate', {'expression': '1+1'})], f'A lock that takes {value}.'])
    assert decide(w, aid, 'approve').json()['state'] == 'done'
    for _ in range(100):
        if sql(w, 'select state from public.kalmex_mind_jobs where request_id = %s', r) == [('done',)]:
            break
        time.sleep(0.1)
    failed = say(w, second, f'Is {value} safe?', RuntimeError('broken'))
    assert state(w, second)['requests'][failed]['state'] == 'failed'
    with as_person(w) as client:
        ids = [str(i) for i, in sql(w, 'select id from public.kalmex_requests where conversation_id = %s', cid)]
        client.rpc('kalmex_mind_keep', {'p_user': w['ws'], 'p_request': ids[0], 'p_part': 'mind_summary', 'p_content': {
            'text': f'They spoke of {value}', 'upto': 1, 'of': ids[:1]}}).execute()
    third = chat(w)
    say(w, third, f'A friend said {other} opens it', 'I do not know that.')
    return cid, second, failed, third


def erase(w, value):
    fid = fact_id(w, value)
    mark = w['api'].get(f'/facts/{fid}?preview=true', headers=w['h']).json()['mark']
    r = w['api'].post(f'/facts/{fid}/erase', headers=w['h'], json={'mark': mark})
    assert r.status_code == 200, r.text


def test_a_forgotten_value_stands_only_where_it_was_said_and_a_deleted_one_nowhere(world, planted):
    w, value, other = world, 'Falcon-8842', 'Heron-3371'
    cid, second, failed, third = planted(w, value, other)
    assert len(tables(w, value)) >= 12, 'the value really was everywhere'
    sent = sql(w, 'update public.kalmex_mail_drafts set sent = %s where conversation_id = %s and body::text like %s returning id',
               json.dumps({'mailbox': 'a@x.example'}), second, '%Dana, use%')
    before = {n: m for n, m in sql(w, "select id::text, message from public.kalmex_requests where user_id = %s", w['ws'])}
    fid = fact_id(w, value)

    # forget: it can be restored, so it stays in What Kalmex knows and in the chats that hold it, and nowhere else
    assert w['api'].post(f'/facts/{fid}/forget', headers=w['h']).status_code == 200
    own = [f'/{a}/{c}' for a in ('brain/v2/chats', 'history/threads') for c in (cid, second, third)]
    elsewhere = {p for p in screens(w, value, (cid, second, third)) if not any(p.startswith(o) for o in own)}
    assert elsewhere == {'/facts', '/history/results'}, 'its own list, and the list of the documents themselves'
    for c in (cid, second, third):
        assert value not in read_by_ai(w, c)
    for body in ({}, {'message': before[failed]}):
        r = w['api'].post(f'/brain/v2/chats/{second}/requests', headers=w['h'], json={
            'id': str(uuid.uuid4()), 'origin': 'retry', 'origin_ref': failed, **body})
        assert (r.status_code, r.json()['code']) == (409, 'message_forgotten')

    # restored it is back, with nothing lost
    assert w['api'].post(f'/facts/{fid}/restore', headers=w['h'], json={}).status_code == 200
    assert any('Lock for ' + value in str(r) for r in w['api'].get('/background/actions?limit=100&fold=false', headers=w['h']).json()['rows'])

    # deleted for good: every value the fact ever had is gone from every table, but for the mail that was sent
    erase(w, value)
    assert tables(w, value) == {'public.kalmex_mail_drafts': ['body']}
    assert sql(w, 'select id from public.kalmex_mail_drafts where conversation_id = %s', second) == sent
    assert tables(w, other) == {}
    for n in (value, other):
        assert screens(w, n, (cid, second, third)) == {} and all(n not in read_by_ai(w, c) for c in (cid, second, third))
    waiting, = sql(w, "select id, status from public.kalmex_chat_approvals where conversation_id = %s and payload ->> 'tool' = 'send_draft'", second)
    assert waiting[1] == 'expired' and decide(w, waiting[0], 'approve').status_code in (404, 409)
    assert not w['mail'].runs[str(waiting[0])], 'a mail with a hole in it is never sent'
    after = {n: m for n, m in sql(w, "select id::text, message from public.kalmex_requests where user_id = %s", w['ws'])}
    assert after[next(n for n, m in before.items() if m == 'Make it a sheet')] == 'Make it a sheet'


def test_a_common_word_goes_only_where_the_fact_was_used(world):
    w, cid = world, chat(world)
    say(w, cid, 'Remember: deliveries come on Monday', [('remember', {
        'about': 'Delivery day', 'value': 'Monday', 'kind': 'business', 'quote': 'deliveries come on Monday'})], 'Saved.')
    used = say(w, cid, 'When do they come?', 'On Monday.')
    sql(w, "insert into public.kalmex_chat_turns (id, user_id, conversation_id, author_id, message, status) values "
        "(gen_random_uuid(), %s, %s, %s, 'My sister visits next Monday', 'done')", w['ws'], cid, w['owner'].user_id)
    erase(w, 'Monday')
    assert sql(w, 'select text from public.kalmex_request_answers where request_id = %s', used) == [('On [forgotten].',)]
    assert sql(w, "select count(*) from public.kalmex_chat_turns where conversation_id = %s and message = 'My sister visits next Monday'",
               cid) == [(1,)]


def test_an_answer_written_while_a_fact_is_deleted_keeps_nothing_of_it(world):
    w, cid, value = world, chat(world), 'Merlin-7304'        # a word of this test alone: the search goes over the whole database, and other tests' rows stay in it
    say(w, cid, f'Remember: the safe code is {value}', [('remember', {
        'about': 'Safe code', 'value': value, 'kind': 'business', 'quote': f'the safe code is {value}'})], 'Saved.')
    w['ai'].wait = 1.5
    rid = say(w, cid, 'What is the safe code?', f'Well, {value}.', wait=False)
    time.sleep(1.0)
    erase(w, value)
    for _ in range(100):
        if sql(w, 'select 1 from public.kalmex_request_answers where request_id = %s', rid):
            break
        time.sleep(0.1)
    w['ai'].wait = 0.0
    assert tables(w, value) == {}
    assert 'forgotten' in str(sql(w, 'select text from public.kalmex_request_answers where request_id = %s', rid))


def test_a_chat_in_the_trash_or_private_is_told_nowhere_and_a_deleted_one_is_gone(world, planted):
    w, value = world, 'Kestrel-6620'
    colleague = w['s'].sign_up()
    sql(w, "insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'admin')", w['ws'], colleague.user_id)
    theirs = {**w, 'h': {'Authorization': f'Bearer {colleague.token}', 'X-Kalmex-Workspace': w['ws']}}
    cid, keep = chat(w), chat(w)
    to = {'to': ['dana@y.example'], 'subject': f'About {value}', 'text': f'Dear Dana, {value}'}
    say(w, cid, f'Note {value} for dana@y.example', [('write_draft', to)], f'Noted {value}.')
    r = say(w, cid, 'Send it', [('send_draft', to)], 'Done.')
    aid = next(a for a, c in state(w, cid)['actions'].items() if c['request_id'] == r)
    assert decide(w, aid, 'approve').json()['state'] == 'done'
    assert len(tables(w, value)) >= 8
    assert screens(theirs, value, (cid,)) == {}, "a colleague's screens tell nothing of a private chat, an admin's too"
    assert w['api'].delete(f'/chats/{cid}', headers=w['h']).status_code == 200
    assert set(screens(w, value, (cid,))) <= {'/chats/trash'} and value not in read_by_ai(w, keep)
    r = w['api'].delete(f'/chats/{cid}/erase', headers=w['h'])
    assert r.status_code == 200, r.text
    assert tables(w, value) == {} and screens(w, value, (cid,)) == {} and value not in read_by_ai(w, keep)


def test_a_line_never_tells_the_old_value_of_a_fact_whose_chat_is_in_the_trash(world):
    from db.tests.test_action_doors_rights_db import fact, key_of
    w, old, new = world, chat(world), chat(world)
    first, then = say(w, old, 'Hello', 'Hi.'), say(w, new, 'Hello', 'Hi.')
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as c:
        a = fact(c, w['ws'], w['owner'], old, first, 'Merlin-3333', subject='attic.code')
        b = fact(c, w['ws'], w['owner'], new, then, 'Merlin-4444', subject='attic.code', replaces=a)
        key = key_of(c, b)
    line = lambda: w['api'].get(f'/background/actions?rows={key}&fold=false', headers=w['h']).json()['rows'][0]  # noqa: E731
    assert line()['fact']['old'] == 'Merlin-3333'
    assert w['api'].delete(f'/chats/{old}', headers=w['h']).status_code == 200
    assert line()['fact']['value'] == 'Merlin-4444' and 'Merlin-3333' not in str(line())


# columns of a chat's rows that hold no words of it: codes, names of models, ids, times
CODES = {
    'kalmex_private': None,                 # leases, links and counters; chat_reveals ends by itself after five minutes
    'kalmex_conversation_sources': None, 'kalmex_picture_transcriptions': None,       # a file the person attached stays their file
    'kalmex_chat_reviews': None,            # written by nothing any more
    'kalmex_turn_marks': None,              # "a fact was forgotten here": its label is never the value
    'kalmex_mail_drafts': None,             # deleted whole, or sent
    'kalmex_outbox': None, 'kalmex_job_actions': None,        # what went out, and what a provider answered
    'kalmex_stated_facts': None}
NOT_WORDS = {'status', 'state', 'kind', 'type', 'origin', 'outcome', 'basis', 'live_part', 'routing', 'timing', 'failure', 'written_by',
             'checked_by', 'reason_code', 'executor', 'waiting_for', 'models', 'rule', 'click', 'last_period', 'legacy_key', 'action',
             'summary_error', 'summary_model', 'summary_status', 'first_message_id', 'last_message_id', 'work_ids', 'agent', 'role',
             'answer_scope', 'request_hash', 'part', 'event_type', 'reason', 'scope', 'key', 'period', 'schedule_key', 'worker_id', 'counts',
             'checkpoint', 'chat_id', 'waiting'}


def test_every_column_with_words_of_a_chat_is_in_the_one_list(world):
    """A new table with a chat's words fails here until it says where they stand (kalmex_private.word_places)."""
    listed = {(t, c) for t, cs in sql(world, 'select table_name, columns from kalmex_private.word_places') for c in cs}
    kept = sql(world, "select schema_name, table_name, column_name from kalmex_private.chat_erase_sources where treatment in ('D', 'W')")
    missing = [(t, c) for s, t, c in kept if s not in CODES and t not in CODES and (t, c) not in listed and c not in NOT_WORDS]
    assert missing == []
    for table, column in listed:
        assert sql(world, "select 1 from information_schema.columns where table_schema = 'public' and table_name = %s and column_name = %s "
                   "and data_type in ('text', 'jsonb')", table, column), (table, column)
