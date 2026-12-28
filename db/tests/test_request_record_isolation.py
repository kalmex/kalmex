"""B3 fix round 3: every id the request record functions accept, from the three places an id must never reach into
(the independent check of 15 Nov, Y1), as the chat's own author with the test site's grants:

  another business            a request, work item, output, saved result or handle job of another business
  another member's private    the same of a private chat of another member of this business
  another chat                the same of another chat of the caller's own (an id of this business the caller may read,
                              but not of the request or chat the call names)

Each id goes into each argument and each JSON path that takes it (kalmex_request_answer's work_item_id;
kalmex_request_outcome's work.id and work.job_id; kalmex_request_output_add's id, work_item_id, result_id and
revision_of; the request of an event and the request a retry names; the work item of an update, a note and a stop).
Pass: every call is refused as "not found in this business" and nothing of any of the three places changes (no answer,
output, work item, job or event is written, no state moves). The generated suites cover the same functions with ids
of another business (test_isolation_negative_suite, one JSON path at a time) and with another member's ids
(test_chat_history_isolation); this file adds the third place and names every pair.
"""
from __future__ import annotations

import json
import uuid

import psycopg
import pytest

from db.tests.test_request_record import (REFUSED, as_person, begin, call, db, delegate, engine,  # noqa: F401
                                          lease_of, new_chat, team)


def _result(c, ws, cid, title) -> str:
    """A saved result of a chat with a job in the same workspace."""
    rid = str(uuid.uuid4())
    job = str(uuid.uuid4())
    with c.transaction():
        c.execute("insert into public.kalmex_jobs (id, user_id, kind, request, status) "
                  "values (%s, %s, 'agent_task', %s, 'completed')", (job, ws, title))
        c.execute("insert into public.kalmex_chat_results (id, user_id, conversation_id, job_id, kind, title, answer) "
                  "values (%s, %s, %s, %s, 'report', %s, 'x')", (rid, ws, cid, job, title))
    return rid


def _place(c, person, ws, cid, words) -> dict:
    """A request of `cid` delegated to worker work (so it has a work item and a handle job), with an output pointing at a
    saved result of the chat."""
    rid, _ = begin(c, person, ws, cid, words)
    out = delegate(c, person, ws, rid, words[:40], kind='long', executor='worker')
    result = _result(c, ws, cid, words)
    output = call(c, 'kalmex_request_output_add', ws, rid, {'kind': 'document', 'title': words[:40], 'result_id': result})
    return {'request': rid, 'work': out['work_item_id'], 'job': out['job_id'], 'output': output['id'], 'result': result}


def _fingerprint(c, workspaces) -> tuple:
    tables = ('kalmex_requests', 'kalmex_request_answers', 'kalmex_request_outputs', 'kalmex_work_items',
              'kalmex_request_events', 'kalmex_jobs', 'kalmex_chat_turns')
    return tuple(c.execute(f"select coalesce(md5(string_agg(x::text, '|' order by x::text)), 'empty') "
                           f'from public.{t} x where x.user_id = any(%s::uuid[])', (workspaces,)).fetchone()[0]
                 for t in tables)


@pytest.fixture(scope='module')
def places(team):
    s, ws, owner, member = team['s'], team['ws'], team['owner'], team['member']
    with db(s) as c:
        chat, other_chat = new_chat(s, owner, ws), new_chat(s, owner, ws)
        member_chat = new_chat(s, member, ws)
        foreign_chat = new_chat(s, team['other'], team['other_ws'])
        # the caller's targets: a request waiting for its outcome, and one whose own work runs
        target, _ = begin(c, owner, ws, chat, 'The request the calls name')
        working, _ = begin(c, owner, ws, chat, 'The request whose work runs')
        own = delegate(c, owner, ws, working, 'Own running work', kind='quick', executor='inline')
        engine(c, ws, own['work_item_id'], {'state': 'running'})        # B4: the engine's write, with its lease
        found = {
            'another business': _place(c, team['other'], team['other_ws'], foreign_chat, 'Foreign business research'),
            "another member's private chat": _place(c, member, ws, member_chat, 'Private salary research'),
            'another chat': _place(c, owner, ws, other_chat, 'Research in another chat'),
        }
    return {'chat': chat, 'target': target, 'working': working, 'own_work': own['work_item_id'], 'found': found}


def _calls(places, ws) -> list[tuple[str, str, tuple]]:
    """(label, function, args) of every id of every place in every argument and JSON path that takes it."""
    t, w, chat = places['target'], places['working'], places['chat']
    out = []
    for where, p in places['found'].items():
        out += [
            (f'{where}: answer work_item_id', 'kalmex_request_answer',
             # S18 - TRUTH-SCOPE fix round 1: the B3 answer takes no work answer (`written_by: work`) from a caller; the
             # id path is the result's own work item check
             (ws, w, {'kind': 'result', 'text': 'Forged result.', 'work_item_id': p['work']})),
            (f'{where}: outcome work.id', 'kalmex_request_outcome',
             (ws, t, {'outcome': 'delegate', 'ack': 'On it.', 'work': {'id': p['work'], 'kind': 'quick',
                                                                       'executor': 'inline', 'title': 'Taken work'}})),
            (f'{where}: outcome work.job_id', 'kalmex_request_outcome',
             (ws, t, {'outcome': 'delegate', 'ack': 'On it.', 'work': {'kind': 'long', 'executor': 'worker',
                                                                       'title': 'Taken job', 'job_id': p['job']}})),
            (f'{where}: output id', 'kalmex_request_output_add', (ws, t, {'kind': 'document', 'title': 'Taken',
                                                                          'id': p['output']})),
            (f'{where}: output work_item_id', 'kalmex_request_output_add',
             (ws, w, {'kind': 'document', 'title': 'Taken', 'work_item_id': p['work']})),
            (f'{where}: output result_id', 'kalmex_request_output_add',
             (ws, t, {'kind': 'document', 'title': 'Taken', 'result_id': p['result']})),
            (f'{where}: output revision_of', 'kalmex_request_output_add',
             (ws, t, {'kind': 'document', 'title': 'Taken', 'revision_of': p['output']})),
            (f'{where}: event p_request', 'kalmex_request_event', (ws, chat, p['request'], 'notice', {'code': 'probe'})),
            (f'{where}: begin p_origin_ref (a retry of it)', 'kalmex_request_begin',
             (ws, chat, str(uuid.uuid4()), 'Again please', 'retry', p['request'])),
        ]
        if where != 'another chat':
            # the request and the work item alone: the caller's own request in another chat is the caller's to write
            out += [(f'{where}: {fn} p_request', fn, args) for fn, args in (
                ('kalmex_request_answer', (ws, p['request'], {'kind': 'answer', 'text': 'Forged.'})),
                ('kalmex_request_outcome', (ws, p['request'], {'outcome': 'answer', 'answer': {'text': 'Forged.'}})),
                ('kalmex_request_fail', (ws, p['request'], {'code': 'forged'})),
                ('kalmex_request_live', (ws, p['request'], 'answer', 'Forged words', 'conversation')),
                ('kalmex_request_output_add', (ws, p['request'], {'kind': 'document', 'title': 'Forged'})))]
            # (an owner stops a member's private work only by the overview's reference, D3: never by its id). B4: the
            # engine's update is no person's function at all (test_the_engines_update_is_no_persons_function)
            out += [(f'{where}: work_steer p_work_item', 'kalmex_work_steer', (ws, p['work'], 'Forged note')),
                    (f'{where}: work_stop p_work_item', 'kalmex_work_stop', (ws, p['work']))]
    return out


def test_every_id_of_another_business_another_members_private_chat_and_another_chat_is_refused(team, places):
    s, ws, owner = team['s'], team['ws'], team['owner']
    workspaces = [ws, team['other_ws']]
    calls = _calls(places, ws)
    assert len(calls) == 3 * 9 + 2 * 7
    passed, through = [], []
    with db(s) as c:
        before = _fingerprint(c, workspaces)
        for label, fn, args in calls:
            try:
                with as_person(c, owner, ws):
                    got = call(c, fn, *args)
                through.append(f'{label}: {json.dumps(got, default=str)[:120]}')
            except psycopg.errors.InsufficientPrivilege as exc:
                if REFUSED in str(exc):
                    passed.append(label)
                else:
                    through.append(f'{label}: refused, but not as no id ({str(exc).splitlines()[0]})')
            except psycopg.Error as exc:
                through.append(f'{label}: {type(exc).__name__}: {str(exc).splitlines()[0]}')
        after = _fingerprint(c, workspaces)
    print(f'\n[b3 isolation] {len(passed)} of {len(calls)} ids refused as no id')
    assert not through, through
    assert before == after, 'a refused call changed a row'


def test_the_same_calls_with_the_callers_own_ids_go_through(team, places):
    """The positive control: the same functions with the caller's own ids of the same request and chat are accepted, so
    the refusals above are about the ids, not a blanket refusal."""
    s, ws, owner = team['s'], team['ws'], team['owner']
    t, w, chat = places['target'], places['working'], places['chat']
    with db(s) as c:
        result = _result(c, ws, chat, 'Own result')
        with as_person(c, owner, ws):
            first = call(c, 'kalmex_request_output_add', ws, t, {'kind': 'document', 'title': 'Own', 'result_id': result})
            assert call(c, 'kalmex_request_output_add', ws, t, {'kind': 'document', 'title': 'Own v2',
                                                                'revision_of': first['id']})['revision_of'] == first['id']
            assert call(c, 'kalmex_request_output_add', ws, w, {'kind': 'document', 'title': 'Own work doc',
                                                                'work_item_id': places['own_work']})['work_item_id']
            assert call(c, 'kalmex_request_event', ws, chat, t, 'notice', {'code': 'probe'})['seq'] > 0
            assert call(c, 'kalmex_request_begin', ws, chat, str(uuid.uuid4()), 'Again please', 'retry',
                        t)['state'] == 'received'
        # B4: the work's result is the engine's, with its lease (kalmex_work_answer)
        got = call(c, 'kalmex_work_answer', ws, places['own_work'], lease_of(c, ws, places['own_work']),
                   {'kind': 'result', 'text': 'Own result.'})
        assert got['state'] == 'done'


def test_the_engines_update_is_no_persons_function(team, places):
    """B4 (DESIGN 2.3): kalmex_work_update, in both forms, is the server's: a person's call with any id is refused."""
    s, ws, owner = team['s'], team['ws'], team['owner']
    with db(s) as c:
        for p in places['found'].values():
            for args in ((ws, p['work'], {'spent_usd': 9}), (ws, p['work'], str(uuid.uuid4()), {'spent_usd': 9})):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with as_person(c, owner, ws):
                        call(c, 'kalmex_work_update', *args)
