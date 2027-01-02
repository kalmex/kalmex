"""A question of the chat and the message that answers it, on the database.

A database built with every migration in the real order and the rights an installation has. Fakes only: the real database
functions called as the server or as a person; no provider, no model, no network. Lease tokens are never printed.

  a question with choices is closed once, by the first later message of the same person in the same chat
  a message repeats one of its own chat only: another chat's is refused at the trip
  200 races of an answer against the worker's round over messages whose server stopped: no deadlock, the answer whole or
  nothing
"""
from __future__ import annotations

import threading
import uuid

import psycopg

from db.tests.message_writer import age, answer, role_request, t5  # noqa: F401
from db.tests.test_begin_trip_db import _as, lapse, refused, trip
from db.tests.test_request_record import db, new_chat, team  # noqa: F401

ANSWERED = 'Noted.'


def ask_with_form(c, t, cid, *, options=('Monday', 'Tuesday')):
    """A question of Kalmex in chat `cid` with its choices (its id is the form's id)."""
    rid, lease, _, _ = role_request(c, t, cid=cid)
    form = {'form_id': rid, 'title': '', 'fields': [{'key': 'day', 'kind': 'choice', 'label': 'Which day?', 'options': list(options)}]}
    _as(c, t, 'kalmex_request_outcome_v4', t['ws'], rid, {'outcome': 'ask', 'answer': {'text': 'Which day?', 'form': form}}, lease)
    return rid


def marks(c, question):
    return [by for by, in c.execute("select data ->> 'by_request_id' from public.kalmex_request_events where request_id = %s "
                                    "and type = 'form.answered' order by seq", (question,)).fetchall()]


def test_a_question_is_closed_once_by_the_first_message_after_it(t5):
    t = t5
    with db(t['s']) as c:
        cid = new_chat(t['s'], t['owner'], t['ws'])
        before = role_request(c, t, cid=cid)[0]
        question = ask_with_form(c, t, cid)
        first, second = role_request(c, t, cid=cid)[0], role_request(c, t, cid=cid)[0]
        elsewhere = role_request(c, t)[0]
        # an earlier message, one of another chat, and a message that asked nothing close no question
        for asked, by in ((question, before), (question, elsewhere), (before, first)):
            assert _as(c, t, 'kalmex_mind_answered', t['ws'], asked, by) is False
        assert marks(c, question) == []
        assert [_as(c, t, 'kalmex_mind_answered', t['ws'], question, by) for by in (first, first, second)] == [True, False, False]
        assert marks(c, question) == [first]


def test_a_retry_names_a_message_of_its_own_chat(t5):
    t = t5
    with db(t['s']) as c:
        rid = role_request(c, t)[0]
        other = new_chat(t['s'], t['owner'], t['ws'])
        assert refused(lambda: trip(c, t, other, str(uuid.uuid4()), usd=None, message='Again', origin='retry', origin_ref=rid))[0] == '42501'
        # a message comes from a person or is a retry, and nothing else
        assert refused(lambda: trip(c, t, other, str(uuid.uuid4()), usd=None, message='Again', origin='form', origin_ref=rid))[0] in ('42501', '22023')


def _race(t, one, two):
    """Two callers at once, each on its own connection: the sqlstate of every refusal, and 'unfinished' for a caller that
    did not end (a lock held for good)."""
    errors, ended, gate = [], [], threading.Barrier(2)

    def run(fn):
        try:
            with db(t['s']) as c:
                gate.wait(5)
                fn(c)
            ended.append(fn.__name__)
        except psycopg.Error as exc:
            errors.append(exc.sqlstate)
            ended.append(fn.__name__)
        except BaseException as exc:  # noqa: BLE001 - any other end of a racer is a finding too
            errors.append(f'{type(exc).__name__}: {exc}')
            ended.append(fn.__name__)
    threads = [threading.Thread(target=run, args=(f,)) for f in (one, two)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(60)
    errors += ['unfinished'] * (2 - len(ended))
    return errors


def test_answer_races_the_sweep(t5):
    """200 races of an answer against the worker's round: no deadlock surfaces. The round has real work: the writer of the
    answer is gone. Either the answer lands or the round failed its message first (no answer); never both, never a half."""
    t = t5
    deadlocks = 0
    for _ in range(200):
        with db(t['s']) as c:
            rid, lease, _, _ = role_request(c, t)
            age(c, rid, 120)
            lapse(c, rid)

        def the_answer(c2):
            answer(c2, t, rid, lease, ANSWERED)

        def the_sweep(c2):
            with c2.transaction():
                c2.execute('select public.kalmex_work_sweep_v2(true, true)')
        errors = _race(t, the_answer, the_sweep)
        deadlocks += errors.count('40P01')
        with db(t['s']) as c:
            state = c.execute('select state from public.kalmex_requests where id = %s', (rid,)).fetchone()[0]
            got = c.execute('select kind, text from public.kalmex_request_answers where request_id = %s', (rid,)).fetchone()
            if state == 'failed':                 # the round won: the answer did nothing (its own refusal: 55000)
                assert errors in ([], ['55000']), errors
                assert got is None
            else:                                 # the answer won: one whole answer
                assert errors == [], errors
                assert got == ('answer', ANSWERED) and state == 'answered'
    assert deadlocks == 0
