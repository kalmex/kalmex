"""At the database: who an answer says it is written by is never taken from a caller, and no person writes the answers' table.

  - the core that writes every answer is no person's to call
  - the forge: a signed-in person, owner or member, in their own chat or in a shared one, calls the request answer with a
    kind only older work wrote (stopped, failed, result), with `written_by: work` and without it: refused, nothing written
  - the writer's own commit stores `conversation` whatever its caller names
  - the direct table write is refused
"""
from __future__ import annotations

import json
import uuid

import psycopg
import pytest

from db.tests.test_begin_trip_db import trip
from db.tests.test_request_record import as_person, begin, call, db, new_chat, team  # noqa: F401


def row_of(c, rid):
    return c.execute('select kind, written_by from public.kalmex_request_answers where request_id = %s',
                     (rid,)).fetchone()


def test_the_one_writer_of_answers_is_never_a_persons(team):
    """The body behind every answer is not callable with a person's token, nor with any other key of the API."""
    t = team
    with db(t['s']) as c:
        rid, _ = begin(c, t['owner'], t['ws'], new_chat(t['s'], t['owner'], t['ws']), 'Hello')
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with as_person(c, t['owner'], t['ws']):
                c.execute('select kalmex_private.request_answer_core(%s, %s, %s)',
                          (t['ws'], rid, json.dumps({'kind': 'answer', 'text': 'Forged.', 'written_by': 'conversation'})))
        assert row_of(c, rid) is None
        for role in ('anon', 'authenticated', 'service_role'):
            assert c.execute("select has_function_privilege(%s, 'kalmex_private.request_answer_core(uuid, uuid, jsonb)', 'execute')",
                             (role,)).fetchone()[0] is False, role


def _chat_for(t, who: str):
    """(the writer, the chat, the request's author): the owner in their own chat; a member in theirs; the owner's
    shared chat, written to by its owner, or tried by a member who reads it."""
    s, ws = t['s'], t['ws']
    if who in ('owner', 'member'):
        return t[who], new_chat(s, t[who], ws), t[who]
    cid = new_chat(s, t['owner'], ws)
    r = s.call('POST', f'/history/threads/{cid}/share', t['owner'].token, ws, json={'shared': True})
    assert r.status_code == 200 and r.json()['shared'] is True, r.text
    return (t['member'] if who == 'shared, member' else t['owner']), cid, t['owner']


@pytest.mark.parametrize('who', ['owner', 'member', 'shared, owner', 'shared, member'])
@pytest.mark.parametrize('kind', ['stopped', 'failed', 'result', 'answer'])
def test_a_forged_answer_of_work_is_refused(team, kind, who):
    """An answer that says work wrote it, or has a kind only work wrote, cannot be written through the request answer."""
    t = team
    with db(t['s']) as c:
        writer, cid, author = _chat_for(t, who)
        rid, _ = begin(c, author, t['ws'], cid, f'Find a flour price {uuid.uuid4().hex[:6]}')
        forged = {'kind': kind, 'text': 'Mill Co asks $9,999 a month.', 'written_by': 'work'}
        for payload in (forged, *([] if kind == 'answer' else [{k: v for k, v in forged.items() if k != 'written_by'}])):
            with pytest.raises(psycopg.Error):
                with as_person(c, writer, t['ws']):
                    call(c, 'kalmex_request_answer', t['ws'], rid, payload)
        assert row_of(c, rid) is None
        assert c.execute('select state from public.kalmex_requests where id = %s', (rid,)).fetchone()[0] == 'received'


def test_the_direct_table_write_is_refused(team):
    t = team
    with db(t['s']) as c:
        rid, _ = begin(c, t['owner'], t['ws'], new_chat(t['s'], t['owner'], t['ws']), 'Hello')
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with as_person(c, t['owner'], t['ws']):
                c.execute('insert into public.kalmex_request_answers (request_id, user_id, conversation_id, kind, '
                          "text, written_by) select id, user_id, conversation_id, 'answer', 'x', 'conversation' "
                          'from public.kalmex_requests where id = %s', (rid,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with as_person(c, t['owner'], t['ws']):
                c.execute("update public.kalmex_request_answers set text = 'x' where request_id = %s", (rid,))


@pytest.mark.parametrize('named', ['work', 'conversation', None])
def test_the_writers_commit_is_the_conversations_whatever_its_caller_names(team, named):
    t = team
    with db(t['s']) as c:
        cid, rid = new_chat(t['s'], t['owner'], t['ws']), str(uuid.uuid4())
        lease = trip(c, t, cid, rid, usd=None)[0]['lease']
        with as_person(c, t['owner'], t['ws']):
            call(c, 'kalmex_request_outcome_v4', t['ws'], rid, {
                'outcome': 'answer', 'basis': 'chat', 'answer': {'text': 'Hello there.', 'written_by': named, 'kind': 'result'}}, lease)
        assert row_of(c, rid) == ('answer', 'conversation')
