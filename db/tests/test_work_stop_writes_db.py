"""The database refuses every write of a stopped work, through the real functions on a database built with every
migration and the test site's grants (20261126170000_work_stop_no_writes.sql and its generated guards).

  stop     after a stop, a direct call of each writer writes nothing: no output (kalmex_request_output_put), nothing
           published (no output.added event, nothing in the Results list), no answer; each refusal is 55000 hint stopped
  save     before the stop an output is added once (a second save of the same one is its replay), for the request's own
           chat and author, and only by a person who may write in that chat
  order    Stop and the output serialize on the item's row lock: an output held open makes the stop wait, and the one
           committed before the stop stays; a stop committed first refuses the next
  plant    the output writer without its stop rule turns the stop case red
Fakes only: no model, no outside service.
"""
from __future__ import annotations

import threading
import time
import uuid

import psycopg
import pytest

from db.tests.test_work_rules_db import quick_running, row
from db.tests.test_request_record import as_person, call, db, team  # noqa: F401
from db.tests.test_work_stop_db import ITEMS, err, refusal, stop, work_answer


def counts(c, t, rid) -> dict:
    """Everything a write of the work could leave for this request: outputs, saved documents (the job rows and the
    Results list), the published output events and the answers."""
    one = lambda sql, *a: c.execute(sql, a).fetchone()[0]  # noqa: E731
    return {
        'outputs': one('select count(*) from public.kalmex_request_outputs where request_id = %s', rid),
        'jobs': one("select count(*) from public.kalmex_jobs where user_id = %s and kind = 'agent_turn_result' "
                    "and context ->> 'turn_id' = %s", t['ws'], str(rid)),
        'results': one("select count(*) from public.kalmex_chat_results where user_id = %s "
                       "and job_id in (select id from public.kalmex_jobs where context ->> 'turn_id' = %s)",
                       t['ws'], str(rid)),
        'published': one("select count(*) from public.kalmex_request_events where request_id = %s "
                         "and type = 'output.added'", rid),
        'answers': one('select count(*) from public.kalmex_request_answers where request_id = %s', rid),
    }


# ------------------------------------------------------------------ done 3: nothing is written after a stop

@pytest.mark.parametrize('kind', ['think', 'quick', 'long'])
def test_done3_after_a_stop_no_output_document_publish_or_answer_is_written(team, kind):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = ITEMS[kind](c, t)
        before = counts(c, t, rid)
        assert stop(c, t, wid)['stopping'] is True and row(c, wid)['state'] == 'running'
        # an output under the request, by the output writer every caller uses
        assert err(c, 'kalmex_request_output_put', t['ws'], rid,
                   {'kind': 'document', 'title': 'Late document', 'work_item_id': wid}) == ('55000', 'stopped')
        # an output that names no work item: the request's work was asked to stop, so nothing is added either
        assert err(c, 'kalmex_request_output_put', t['ws'], rid, {'kind': 'document', 'title': 'Late'}) == \
            ('55000', 'stopped')
        # the answer is refused after the stop
        assert refusal(lambda: work_answer(c, t, wid, lease, 'result', 'The list.'), c) == ('55000', 'stopped')
        assert counts(c, t, rid) == before, 'a stopped work wrote something'
        # its one stopped answer is the only write that lands
        work_answer(c, t, wid, lease, 'stopped', 'Stopped.')
        after = counts(c, t, rid)
        assert after == {**before, 'answers': before['answers'] + 1}


def test_done3_the_same_call_with_the_persons_token_is_refused_alike(team):
    """The output writer is callable with the person's token: the stop rule holds for that door as for the server's."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = quick_running(c, t)
        stop(c, t, wid)
        with pytest.raises(psycopg.Error) as exc:
            with as_person(c, t['owner'], t['ws']):
                call(c, 'kalmex_request_output_put', t['ws'], rid, {'kind': 'document', 'title': 'Late'})
        assert (exc.value.sqlstate, exc.value.diag.message_hint) == ('55000', 'stopped')
        assert counts(c, t, rid)['outputs'] == 0


# ------------------------------------------------------------------ An output before a stop

def output(wid, title='The tender list'):
    return {'id': str(uuid.uuid4()), 'kind': 'document', 'title': title, 'work_item_id': wid}


def test_m2_an_output_of_a_request_whose_work_nobody_stopped_is_still_added(team):
    """The control of done 3: the refusal reads the stop flag, nothing else."""
    t = team
    with db(t['s']) as c:
        wid, rid, _ = quick_running(c, t)
        got = call(c, 'kalmex_request_output_put', t['ws'], rid, {'kind': 'document', 'title': 'A note'})
        assert got['title'] == 'A note' and counts(c, t, rid)['published'] == 1


def test_m2_an_output_is_added_once_with_the_requests_own_chat_and_author(team):
    t = team
    with db(t['s']) as c:
        wid, rid, _ = quick_running(c, t)
        o = output(wid)
        got = call(c, 'kalmex_request_output_put', t['ws'], rid, o)
        w = row(c, wid)
        assert (got['id'], got['work_item_id'], got['kind']) == (o['id'], wid, 'document')
        assert (got['conversation_id'], got['author_id']) == (str(w['conversation_id']), str(w['author_id']))
        n = counts(c, t, rid)
        assert (n['outputs'], n['published']) == (1, 1)
        # the same output again (a retry) is its replay: nothing new
        assert call(c, 'kalmex_request_output_put', t['ws'], rid, o).get('replay') is True
        assert counts(c, t, rid) == n


def test_m2_stop_waits_for_an_output_in_flight_and_a_committed_stop_refuses_the_next(team):
    t = team
    s = t['s']
    with db(s) as c, db(s) as c2:
        wid, rid, _ = quick_running(c, t)
        # order 1: the output holds the item's row lock; the stop waits for it, and the one committed first stays
        c2.execute('begin')
        call(c2, 'kalmex_request_output_put', t['ws'], rid, output(wid))
        done = {}

        def stopper():
            with db(s) as c3:
                done['got'] = stop(c3, t, wid)
                done['at'] = time.monotonic()
        th = threading.Thread(target=stopper)
        th.start()
        time.sleep(0.8)
        assert 'got' not in done, 'the stop did not wait for the output in flight'
        committed_at = time.monotonic()
        c2.execute('commit')
        th.join(10)
        assert done['got']['stopping'] is True and done['at'] >= committed_at
        assert counts(c, t, rid)['outputs'] == 1
        # order 2: the stop is committed: the next output of the same work is refused, nothing more is written
        assert err(c, 'kalmex_request_output_put', t['ws'], rid, output(wid, 'Another')) == ('55000', 'stopped')
        assert counts(c, t, rid)['outputs'] == 1


# ------------------------------------------------------------------ who may write in, and read of, the work's chat

@pytest.mark.parametrize('who', ['member', 'admin'])
def test_a_person_who_may_not_write_in_the_chat_adds_no_output_and_reads_no_model_choice_of_it(team, who):
    """The output writer refuses a person who may not write in the request's chat, and the resolver's one read
    (kalmex_model_choice_inputs) a named chat the person may not read. The author passes both."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = quick_running(c, t)          # the owner's private chat
        before = counts(c, t, rid)
        for fn, args in (('kalmex_request_output_put', (t['ws'], rid, output(wid))),
                         ('kalmex_model_choice_inputs', (t['ws'], 'conversation', t['owner_chat'], None))):
            with pytest.raises(psycopg.Error) as exc:
                with as_person(c, t[who], t['ws']):
                    call(c, fn, *args)
            assert (exc.value.sqlstate, exc.value.diag.message_hint) == ('42501', 'person check'), fn
        assert counts(c, t, rid) == before
        with as_person(c, t['owner'], t['ws']):
            assert call(c, 'kalmex_request_output_put', t['ws'], rid, output(wid))['work_item_id'] == wid
            got = call(c, 'kalmex_model_choice_inputs', t['ws'], 'conversation', t['owner_chat'], None)
        assert got['chat_author'] is True and counts(c, t, rid)['outputs'] == before['outputs'] + 1
        assert row(c, wid)['state'] == 'running'
