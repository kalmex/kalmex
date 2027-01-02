"""Every id the request record functions accept, from the three places an id must never reach into, as the chat's own
author with the rights an installation has:

  another business            a request, output or saved result of another business
  another member's private    the same of a private chat of another member of this business
  another chat                the same of another chat of the caller's own (an id of this business the caller may read,
                              but not of the request or chat the call names)

Each id goes into each argument and each JSON path that takes it (kalmex_request_output_put's id, result_id and
revision_of; the request of an event and the request a retry names; the request of an answer, an outcome, a fail, live words
and an output).
Pass: every call is refused as "not found in this business" and nothing of any of the three places changes (no answer,
output, job or event is written, no state moves). The generated suites cover the same functions with ids
of another business (test_isolation_negative_suite, one JSON path at a time) and with another member's ids
(test_chat_history_isolation); this file adds the third place and names every pair.
"""
from __future__ import annotations

import json
import uuid

import psycopg
import pytest

from db.tests.test_request_record import (REFUSED, as_person, begin, call, card_event, db, hold, new_chat, team,  # noqa: F401
                                          waiting_card)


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
    """A request of `cid` its writer holds, with an output pointing at a saved result of the chat and a waiting card."""
    rid, lease = hold(c, person, ws, cid, words)
    result = _result(c, ws, cid, words)
    output = call(c, 'kalmex_request_output_put', ws, rid, {'kind': 'document', 'title': words[:40], 'result_id': result})
    return {'request': rid, 'lease': lease, 'output': output['id'], 'result': result,
            'card': waiting_card(c, ws, cid, person, rid)}


def _fingerprint(c, workspaces) -> tuple:
    tables = ('kalmex_requests', 'kalmex_request_answers', 'kalmex_request_outputs', 'kalmex_request_events',
              'kalmex_jobs', 'kalmex_chat_turns')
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
        # the caller's target: a request waiting for its outcome
        target, _ = begin(c, owner, ws, chat, 'The request the calls name')
        found = {
            'another business': _place(c, team['other'], team['other_ws'], foreign_chat, 'Foreign business research'),
            "another member's private chat": _place(c, member, ws, member_chat, 'Private salary research'),
            'another chat': _place(c, owner, ws, other_chat, 'Research in another chat'),
        }
    return {'chat': chat, 'target': target, 'found': found}


def _event(ws, card) -> tuple[str, tuple]:
    fn, *args = card_event(ws, card)
    return fn, tuple(args)


def _calls(places, ws) -> list[tuple[str, str, tuple]]:
    """(label, function, args) of every id of every place in every argument and JSON path that takes it."""
    t, chat = places['target'], places['chat']
    out = []
    for where, p in places['found'].items():
        out += [
            (f'{where}: output id', 'kalmex_request_output_put', (ws, t, {'kind': 'document', 'title': 'Taken',
                                                                          'id': p['output']})),
            (f'{where}: output result_id', 'kalmex_request_output_put',
             (ws, t, {'kind': 'document', 'title': 'Taken', 'result_id': p['result']})),
            (f'{where}: output revision_of', 'kalmex_request_output_put',
             (ws, t, {'kind': 'document', 'title': 'Taken', 'revision_of': p['output']})),
            (f'{where}: begin p_origin_ref (a retry of it)', 'kalmex_request_begin',
             (ws, chat, str(uuid.uuid4()), 'Again please', 'retry', p['request'])),
        ]
        if where != 'another chat':
            # the request alone: the caller's own request in another chat is the caller's to write
            out += [(f'{where}: event p_action', *_event(ws, p['card']))]
            out += [(f'{where}: {fn} p_request', fn, args) for fn, args in (
                ('kalmex_request_answer', (ws, p['request'], {'kind': 'answer', 'text': 'Forged.'})),
                ('kalmex_request_outcome_v4', (ws, p['request'], {'outcome': 'answer', 'answer': {'text': 'Forged.'}}, p['lease'])),
                ('kalmex_request_fail', (ws, p['request'], {'code': 'forged'})),
                ('kalmex_request_live', (ws, p['request'], 'answer', 'Forged words', 'conversation')),
                ('kalmex_request_output_put', (ws, p['request'], {'kind': 'document', 'title': 'Forged'})))]
    return out


def test_every_id_of_another_business_another_members_private_chat_and_another_chat_is_refused(team, places):
    s, ws, owner = team['s'], team['ws'], team['owner']
    workspaces = [ws, team['other_ws']]
    calls = _calls(places, ws)
    assert len(calls) == 3 * 4 + 2 * 6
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
    t, chat = places['target'], places['chat']
    with db(s) as c:
        result, card = _result(c, ws, chat, 'Own result'), waiting_card(c, ws, chat, owner, t)
        with as_person(c, owner, ws):
            first = call(c, 'kalmex_request_output_put', ws, t, {'kind': 'document', 'title': 'Own', 'result_id': result})
            assert call(c, 'kalmex_request_output_put', ws, t, {'kind': 'document', 'title': 'Own v2',
                                                                'revision_of': first['id']})['revision_of'] == first['id']
            assert call(c, *card_event(ws, card))['seq'] > 0
            assert call(c, 'kalmex_request_begin', ws, chat, str(uuid.uuid4()), 'Again please', 'retry',
                        t)['state'] == 'received'
