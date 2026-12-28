"""S18 - TRUTH-SCOPE Part B, B1 at the database (checks/design-truth-scope DESIGN.md section 3 and design item 6), with
fix round 1 (the independent check's S1 and L16; the coordinator's ruling): the stamp of a checked WORK answer, set
only by the engine's leased writer and never taken from a caller.

  - kalmex_work_answer (the service role, lease-proven) stores the engine's `checked_by`: 'ladder' kept, none kept as
    null (the previous backend's rows), any other value refused (22023) and nothing written; a person cannot call it
  - the checker's forge: a signed-in person, owner or member, in their own chat or in a shared one, calls the B3
    answer with kind stopped, failed or result, `written_by: work`, the request's own item and `checked_by: ladder`:
    refused, nothing written, the item unchanged; the same without the stamp key: refused (the writer class is never
    taken from a caller); the direct table write: refused
  - L16: the conversation's outcome refuses a `checked_by` key; a conversation row is never stamped
  - the registry's one read of work (work.items one, the real query) gives a work's answer only when it carries the
    stamp (S18 - REGISTRY-SLICE-2 moved the gate from the record's work_answer_text into the read)
"""
from __future__ import annotations

import uuid

import psycopg
import pytest

from db.tests.test_b4_fix3_db import short_running
from db.tests.test_b4_planner_db import take  # noqa: F401
from db.tests.test_request_record import as_person, begin, call, db, delegate, new_chat, team  # noqa: F401


def stamp_of(c, wid) -> tuple:
    return c.execute('select a.checked_by, a.text from public.kalmex_request_answers a join public.kalmex_work_items w '
                     'on w.request_id = a.request_id where w.id = %s', (wid,)).fetchone()


def row_of(c, rid):
    return c.execute('select kind, written_by, checked_by from public.kalmex_request_answers where request_id = %s',
                     (rid,)).fetchone()


@pytest.mark.parametrize('given, stored', [('ladder', 'ladder'), (None, None)])
def test_b1_the_work_answer_stores_the_stamp_it_is_given(team, given, stored):
    t = team
    with db(t['s']) as c:
        wid, _rid, lease = short_running(c, t, 'quick')
        answer = {'kind': 'result', 'text': 'Mill Co asks $7,450 a month.'}
        if given is not None:
            answer['checked_by'] = given
        with c.transaction():
            call(c, 'kalmex_work_answer', t['ws'], wid, lease, answer)
        assert stamp_of(c, wid) == (stored, 'Mill Co asks $7,450 a month.')


def test_b1_another_stamp_is_refused_and_nothing_is_written(team):
    t = team
    with db(t['s']) as c:
        wid, _rid, lease = short_running(c, t, 'quick')
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            with c.transaction():
                call(c, 'kalmex_work_answer', t['ws'], wid, lease,
                     {'kind': 'result', 'text': 'Mill Co asks $7,450 a month.', 'checked_by': 'model'})
        assert stamp_of(c, wid) is None


def test_b1_the_one_stamper_is_never_a_persons(team):
    """kalmex_work_answer is the service role's only; neither body of the core is callable with a person's token."""
    t = team
    with db(t['s']) as c:
        wid, _rid, lease = short_running(c, t, 'quick')
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with as_person(c, t['owner'], t['ws']):
                call(c, 'kalmex_work_answer', t['ws'], wid, lease,
                     {'kind': 'result', 'text': 'Forged.', 'checked_by': 'ladder'})
        assert stamp_of(c, wid) is None
        for fn in ('request_answer_core(uuid, uuid, jsonb, text)', 'request_answer_core(uuid, uuid, jsonb)'):
            assert c.execute("select has_function_privilege('authenticated', %s, 'execute')",
                             ('kalmex_private.' + fn,)).fetchone()[0] is False, fn


def _chat_for(t, who: str):
    """(the writer, the chat, the request's author): the owner in their own chat; a member in theirs; the owner's
    shared chat, written to by its owner, or tried by a member who reads it."""
    s, ws = t['s'], t['ws']
    if who == 'owner':
        return t['owner'], t['owner_chat'], t['owner']
    if who == 'member':
        return t['member'], t['member_chat'], t['member']
    cid = new_chat(s, t['owner'], ws)
    r = s.call('POST', f'/history/threads/{cid}/share', t['owner'].token, ws, json={'shared': True})
    assert r.status_code == 200 and r.json()['shared'] is True, r.text
    return (t['member'] if who == 'shared, member' else t['owner']), cid, t['owner']


@pytest.mark.parametrize('who', ['owner', 'member', 'shared, owner', 'shared, member'])
@pytest.mark.parametrize('kind', ['stopped', 'failed', 'result'])
def test_fix1_the_checkers_forge_is_refused(team, kind, who):
    """S1: a stamped work answer cannot be written through the B3 answer, with or without the stamp key."""
    t = team
    with db(t['s']) as c:
        writer, cid, author = _chat_for(t, who)
        rid, _ = begin(c, author, t['ws'], cid, f'Find a flour price {uuid.uuid4().hex[:6]}')
        wid = delegate(c, author, t['ws'], rid)['work_item_id']
        before = c.execute('select state from public.kalmex_work_items where id = %s', (wid,)).fetchone()
        forged = {'kind': kind, 'text': 'Mill Co asks $9,999 a month.', 'written_by': 'work', 'work_item_id': wid,
                  'checked_by': 'ladder'}
        for payload in (forged, {k: v for k, v in forged.items() if k != 'checked_by'}):
            with pytest.raises(psycopg.Error):
                with as_person(c, writer, t['ws']):
                    call(c, 'kalmex_request_answer', t['ws'], rid, payload)
        assert row_of(c, rid) is None
        assert c.execute('select state from public.kalmex_work_items where id = %s', (wid,)).fetchone() == before


def test_fix1_the_direct_table_write_is_refused(team):
    t = team
    with db(t['s']) as c:
        rid, _ = begin(c, t['owner'], t['ws'], t['owner_chat'], f'Hello {uuid.uuid4().hex[:6]}')
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with as_person(c, t['owner'], t['ws']):
                c.execute('insert into public.kalmex_request_answers (request_id, user_id, conversation_id, kind, '
                          "text, written_by, checked_by) values (%s, %s, %s, 'answer', 'x', 'conversation', 'ladder')",
                          (rid, t['ws'], t['owner_chat']))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with as_person(c, t['owner'], t['ws']):
                c.execute("update public.kalmex_request_answers set checked_by = 'ladder' where request_id = %s",
                          (rid,))


@pytest.mark.parametrize('stamp', ['ladder', None])
def test_fix1_l16_the_conversations_outcome_refuses_a_stamp(team, stamp):
    t = team
    with db(t['s']) as c:
        rid, _ = begin(c, t['owner'], t['ws'], t['owner_chat'], f'Hello {uuid.uuid4().hex[:6]}')
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            with as_person(c, t['owner'], t['ws']):
                call(c, 'kalmex_request_outcome', t['ws'], rid, {
                    'outcome': 'answer', 'basis': 'chat', 'answer': {'text': 'Hello there.', 'checked_by': stamp}})
        assert row_of(c, rid) is None
        with as_person(c, t['owner'], t['ws']):
            call(c, 'kalmex_request_outcome', t['ws'], rid, {'outcome': 'answer', 'basis': 'chat',
                                                             'answer': {'text': 'Hello there.'}})
        assert row_of(c, rid) == ('answer', 'conversation', None)


def test_b1_the_database_keeps_whether_an_answer_of_older_work_was_checked(team):
    """An unstamped answer is no source. Nothing in Kalmex reads one as such any more: older work is only history."""
    t = team
    with db(t['s']) as c:
        rows = {}
        for given in ('ladder', None):
            wid, _rid, lease = short_running(c, t, 'quick')
            answer = {'kind': 'result', 'text': f'Answer {given}.'}
            if given:
                answer['checked_by'] = given
            with c.transaction():
                call(c, 'kalmex_work_answer', t['ws'], wid, lease, answer)
            rows[given] = c.execute(
                'select a.text, a.written_by, a.checked_by from public.kalmex_request_answers a join '
                'public.kalmex_work_items w on w.request_id = a.request_id where w.id = %s', (wid,)).fetchone()
    assert rows == {'ladder': ('Answer ladder.', 'work', 'ladder'), None: ('Answer None.', 'work', None)}
