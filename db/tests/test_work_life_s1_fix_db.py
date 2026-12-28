"""S18 - WORK-HANDOFF-S1-FIX: the database refuses every write of a stopped work (codex WORK-HANDOFF-S1-FIX.md design
point M2; check CHECK-S1.md M2), through the real functions on a database built with every migration and the test
site's grants (20261126170000_work_stop_no_writes.sql and its generated guards, part 29).

  done 3   after a stop, a direct call of each writer writes nothing: no output (kalmex_request_output_put), no
           document (kalmex_work_made_save: no kalmex_jobs row, no saved result), nothing published (no output.added
           event, nothing in the Results list), no answer (kalmex_work_answer_v2); each refusal is 55000 hint stopped
  M2       the save of a document a work made is one transaction under the work's lease: before the stop it saves the
           result and its output once (a second save is its replay); a stale lease, an item that is not running and
           another business are refused; the chat, the author and the request come from the item, never the caller
  M2       Stop and the save serialize on the item's row lock: a save held open makes the stop wait, and the document
           committed before the stop stays; a stop committed first refuses the save
  plant    S1F-P2 (db/tools/work_life_mutations.py): the output writer without its stop rule turns done 3 red
Fakes only: no model, no outside service.
"""
from __future__ import annotations

import threading
import time
import uuid

import psycopg
import pytest

from db.tests.test_b4_fix1_db import quick_running, row
from db.tests.test_b4_planner_db import take
from db.tests.test_b5_p5_merge_db import role_item, t5  # noqa: F401
from db.tests.test_request_record import as_person, begin, call, db, delegate, team  # noqa: F401
from db.tests.test_work_life_s1_db import ITEMS, err, stop, work_answer


def made(title='The tender list', job=None, output=None):
    return {'job_id': job or str(uuid.uuid4()), 'output_id': output or str(uuid.uuid4()), 'title': title,
            'context': {'medium': 'report', 'conversation_id': str(uuid.uuid4()), 'author_id': str(uuid.uuid4())},
            'result': {'answer': 'Three tenders: A, B and C.', 'format': 'report'}}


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


def save(c, t, wid, lease, m):
    with c.transaction():
        return call(c, 'kalmex_work_made_save', t['ws'], wid, lease, m)


# ------------------------------------------------------------------ done 3: nothing is written after a stop

@pytest.mark.parametrize('kind', ['think', 'quick', 'long'])
def test_done3_after_a_stop_no_output_document_publish_or_answer_is_written(team, kind):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = ITEMS[kind](c, t)
        before = counts(c, t, rid)
        assert stop(c, t, wid)['stopping'] is True and row(c, wid)['state'] == 'running'
        # the document the work made (its saved result and its output, one write under the lease)
        assert err(c, 'kalmex_work_made_save', t['ws'], wid, lease, made()) == ('55000', 'stopped')
        # an output under the request, by the output writer every caller uses
        assert err(c, 'kalmex_request_output_put', t['ws'], rid,
                   {'kind': 'document', 'title': 'Late document', 'work_item_id': wid}) == ('55000', 'stopped')
        # an output that names no work item: the request's work was asked to stop, so nothing is added either
        assert err(c, 'kalmex_request_output_put', t['ws'], rid, {'kind': 'document', 'title': 'Late'}) == \
            ('55000', 'stopped')
        # the answer (S1's rule, kept)
        assert err(c, 'kalmex_work_answer_v2', t['ws'], wid, lease, {'kind': 'result', 'text': 'The list.'}) == \
            ('55000', 'stopped')
        assert counts(c, t, rid) == before, 'a stopped work wrote something'
        # its one stopped answer is the only write that lands
        work_answer(c, t, wid, lease, 'stopped', 'Stopped.')
        after = counts(c, t, rid)
        assert after == {**before, 'answers': before['answers'] + 1}


def test_done3_the_same_calls_with_the_persons_token_are_refused_alike(team):
    """The guards of part 29 are callable with the person's token (like the leased note writer): the stop rule holds
    for that door as for the server's."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = quick_running(c, t)
        stop(c, t, wid)
        for fn, args in (('kalmex_work_made_save', (t['ws'], wid, lease, made())),
                         ('kalmex_request_output_put', (t['ws'], rid, {'kind': 'document', 'title': 'Late'}))):
            with pytest.raises(psycopg.Error) as exc:
                with as_person(c, t['owner'], t['ws']):
                    call(c, fn, *args)
            assert (exc.value.sqlstate, exc.value.diag.message_hint) == ('55000', 'stopped'), fn
        assert counts(c, t, rid)['outputs'] == 0


# ------------------------------------------------------------------ M2: the one save, before a stop

def test_m2_a_running_work_saves_its_document_once_with_the_items_own_chat_and_author(team):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = quick_running(c, t)
        m = made()
        got = save(c, t, wid, lease, m)
        assert got['id'] == m['output_id'] and got['work_item_id'] == wid and got['kind'] == 'document'
        job = c.execute('select user_id, kind, status, context from public.kalmex_jobs where id = %s',
                        (m['job_id'],)).fetchone()
        w = row(c, wid)
        assert str(job[0]) == t['ws'] and job[1] == 'agent_turn_result' and job[2] == 'completed'
        # never the caller's: the chat, the author and the request are the item's
        assert job[3]['conversation_id'] == str(w['conversation_id']) and job[3]['author_id'] == str(w['author_id'])
        assert job[3]['turn_id'] == str(rid) and job[3]['made_in_work'] == wid and job[3]['medium'] == 'report'
        n = counts(c, t, rid)
        assert (n['outputs'], n['jobs'], n['results'], n['published']) == (1, 1, 1, 1)
        # the same save again (an engine retry) is its replay: nothing new
        assert save(c, t, wid, lease, m).get('replay') is True
        assert counts(c, t, rid) == n


def test_m2_a_stale_lease_a_work_not_running_and_another_business_are_refused(team):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = quick_running(c, t)
        assert err(c, 'kalmex_work_made_save', t['ws'], wid, str(uuid.uuid4()), made())[0] == '55000'
        assert err(c, 'kalmex_work_made_save', t['ws'], wid, lease, {'job_id': 'x'})[0] == '22023'
        with pytest.raises(psycopg.Error) as exc:
            with as_person(c, t['other'], t['other_ws']):
                call(c, 'kalmex_work_made_save', t['other_ws'], wid, lease, made())
        assert exc.value.sqlstate == '42501'
        work_answer(c, t, wid, lease, 'result', 'Three tenders found.')
        assert row(c, wid)['state'] == 'done'
        assert err(c, 'kalmex_work_made_save', t['ws'], wid, lease, made())[0] == '55000'
        assert counts(c, t, rid)['outputs'] == 0


def test_m2_an_output_of_a_request_whose_work_nobody_stopped_is_still_added(team):
    """The control of done 3: the refusal reads the stop flag, nothing else."""
    t = team
    with db(t['s']) as c:
        wid, rid, _ = quick_running(c, t)
        got = call(c, 'kalmex_request_output_put', t['ws'], rid, {'kind': 'document', 'title': 'A note'})
        assert got['title'] == 'A note' and counts(c, t, rid)['published'] == 1


# ------------------------------------------------------------------ M2: Stop and the save serialize

def test_m2_stop_waits_for_a_save_in_flight_and_a_committed_stop_refuses_the_save(team):
    t = team
    s = t['s']
    with db(s) as c, db(s) as c2:
        wid, rid, lease = quick_running(c, t)
        m = made()
        # order 1: the save holds the item's row lock; the stop waits for it, and the document committed first stays
        c2.execute('begin')
        call(c2, 'kalmex_work_made_save', t['ws'], wid, lease, m)
        done = {}

        def stopper():
            with db(s) as c3:
                done['got'] = stop(c3, t, wid)
                done['at'] = time.monotonic()
        th = threading.Thread(target=stopper)
        th.start()
        time.sleep(0.8)
        assert 'got' not in done, 'the stop did not wait for the save in flight'
        committed_at = time.monotonic()
        c2.execute('commit')
        th.join(10)
        assert done['got']['stopping'] is True and done['at'] >= committed_at
        assert counts(c, t, rid)['outputs'] == 1
        # order 2: the stop is committed: the next save of the same work is refused, nothing more is written
        assert err(c, 'kalmex_work_made_save', t['ws'], wid, lease, made('Another')) == ('55000', 'stopped')
        assert counts(c, t, rid)['outputs'] == 1


# ------------------------------------------------------------------ CORE-DEV-GREEN: the per-person check comes first

@pytest.mark.parametrize('who', ['member', 'admin'])
def test_a_person_who_may_not_write_in_the_works_chat_is_refused_before_anything_is_written(team, who):
    """The S13 rule for a write into a chat (CORE-DEV-GREEN, the orchestrator's design of 27 Nov): the save of a
    document a work made checks the caller's write access to the work's chat right after the item is found, before the
    lease and before any kalmex_jobs row or saved result is attempted. The refusal comes from the save itself, never
    from the output writer it ends in (which runs after the job row is written)."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = quick_running(c, t)          # the owner's private chat
        before = counts(c, t, rid)
        m = made()
        # one transaction around the refused call: its own statistics count every row the call inserted, a rolled
        # back one too, so a check placed after the job row's insert is seen (CHECK-CORE-DEV-GREEN L2)
        inserted = ("select coalesce(sum(n_tup_ins), 0) from pg_stat_xact_all_tables "
                    "where relid in ('public.kalmex_jobs'::regclass, 'public.kalmex_chat_results'::regclass, "
                    "'public.kalmex_request_outputs'::regclass)")
        with c.transaction():
            start = c.execute(inserted).fetchone()[0]
            with pytest.raises(psycopg.Error) as exc:
                with as_person(c, t[who], t['ws']):
                    call(c, 'kalmex_work_made_save', t['ws'], wid, lease, m)
            assert c.execute(inserted).fetchone()[0] == start, 'a row was written before the person check'
        assert (exc.value.sqlstate, exc.value.diag.message_hint) == ('42501', 'person check')
        stack = exc.value.diag.context or ''
        assert 'kalmex_work_made_save' in stack and 'kalmex_request_output_put' not in stack, stack
        assert counts(c, t, rid) == before
        assert c.execute('select count(*) from public.kalmex_jobs where id = %s', (m['job_id'],)).fetchone()[0] == 0
        # the author's own save, with the same lease, still works
        with as_person(c, t['owner'], t['ws']):
            got = call(c, 'kalmex_work_made_save', t['ws'], wid, lease, m)
        assert got['id'] == m['output_id']
        assert counts(c, t, rid)['outputs'] == before['outputs'] + 1


@pytest.mark.parametrize('who', ['member', 'admin'])
def test_the_hold_of_a_work_checks_the_person_first_and_the_model_read_checks_the_chat(team, who):
    """CORE-DEV-GREEN (the orchestrator's decisions of 28 Nov): kalmex_work_hold writes into the work's chat, so a person
    who may not write there is refused before the lease or the pause is read; the resolver's one read
    (kalmex_model_choice_inputs) refuses a named chat the person may not read. The author passes both."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = quick_running(c, t)          # the owner's private chat
        for fn, args, hint in (('kalmex_work_hold', (t['ws'], wid, lease), 'person check'),
                               ('kalmex_model_choice_inputs', (t['ws'], 'conversation', t['owner_chat'], None),
                                'person check')):
            with pytest.raises(psycopg.Error) as exc:
                with as_person(c, t[who], t['ws']):
                    call(c, fn, *args)
            assert (exc.value.sqlstate, exc.value.diag.message_hint) == ('42501', hint), fn
        with as_person(c, t['owner'], t['ws']):
            assert call(c, 'kalmex_work_hold', t['ws'], wid, lease)['held'] is False     # not paused: nothing held
            got = call(c, 'kalmex_model_choice_inputs', t['ws'], 'conversation', t['owner_chat'], None)
        assert got['chat_author'] is True
        assert row(c, wid)['state'] == 'running'
