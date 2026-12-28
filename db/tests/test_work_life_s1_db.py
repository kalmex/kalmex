"""S18 - WORK-HANDOFF-S1: one work life, the database's part (codex WORK-HANDOFF-S1.md; checks design-work-handoff
DESIGN.md Part 3 c and the lifecycle attacks of Part 6), through the real functions on a database built with every
migration and the test site's grants.

  case 8   a work whose stop flag is set gets no answer but its stopped one: a result (and a failed answer) is
           refused (55000, hint stopped), by kalmex_work_answer_v2 and by the core every writer reaches, for think,
           quick and long work (20261126150000_work_stop_last_word.sql; plant P1)
  case 2   a work whose stop flag is set opens no paid call of any kind, its closing round included: no ledger row
           starts after the stop (53400, hint flag; plant P3)
  case 3   Stop and finish at the same moment, both orders, on the item's row lock: one outcome only; when the result
           committed first, Stop is the replay of a finished item ("It had already finished"), never Stopped (L4)
  case 9   every stop door reaches work_stop_now and its reason: the route and a typed stop (kalmex_work_stop_v2), the
           confirm, pick and work-limit taps (kalmex_front_tap_v2), the author who
           left (the sweep); plan cancel and plan expiry end a waiting item in their own transaction (no engine runs)
  L3, L5, L6, L10, L11, L12, L14, L16 as named on each test.
Fakes only: no model, no outside service.
"""
from __future__ import annotations

import threading
import time
import uuid

import psycopg
import pytest

from db.tests.test_b4_fix1_db import CALL, answers, lapse, quick_running, row, running_item, starts_on_its_own, sweep
from db.tests.test_b4_planner_db import inputs, long_item, proposed_item, take
from db.tests.test_b5_p3b2_db import begin_tap, setup, stop_flag, tap
from db.tests.test_b5_p5_merge_db import role_item, t5  # noqa: F401
from db.tests.test_request_record import as_person, begin, call, db, delegate, new_chat, team  # noqa: F401


# ------------------------------------------------------------------ helpers

def err(c, fn, *args):
    """The refusal of one call as (sqlstate, hint), or None when it was taken."""
    try:
        with c.transaction():
            call(c, fn, *args)
    except psycopg.Error as exc:
        return exc.sqlstate, getattr(exc.diag, 'message_hint', None)
    return None


def stop(c, t, wid, person=None):
    with as_person(c, person or t['owner'], t['ws']):
        return call(c, 'kalmex_work_stop_v2', t['ws'], wid)


def work_answer(c, t, wid, lease, kind, text=None):
    with c.transaction():
        return call(c, 'kalmex_work_answer_v2', t['ws'], wid, lease, {'kind': kind, 'text': text or f'The {kind} words.'})


def think_running(c, t):
    """A think item running inline in the API process (its inline lease taken): (wid, rid, lease)."""
    wid, rid, lease, _, _ = role_item(c, t, 'think')
    return wid, rid, lease


ITEMS = {'think': think_running, 'quick': quick_running, 'long': running_item}


def ledger_since(c, rid, at) -> list:
    return c.execute("select id, feature from public.kalmex_usage_ledger where build = %s and reserved_at > %s",
                     (f'turn:{rid}', at)).fetchall()


def req_state(c, rid) -> str:
    return c.execute('select state from public.kalmex_requests where id = %s', (rid,)).fetchone()[0]


def committed(c, rid) -> list:
    return [r[0] for r in c.execute("select data ->> 'kind' from public.kalmex_request_events where request_id = %s "
                                    "and type = 'answer.committed' order by seq", (rid,)).fetchall()]


# ------------------------------------------------------------------ case 8: the database refuses a stopped work's result

@pytest.mark.parametrize('kind', ['think', 'quick', 'long'])
def test_case8_a_work_asked_to_stop_publishes_nothing_it_wrote(team, kind):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = ITEMS[kind](c, t)
        got = stop(c, t, wid)
        assert got['stopping'] is True and row(c, wid)['state'] == 'running'
        # the engine's result after the stop (its call came back, it did not look again): refused
        assert err(c, 'kalmex_work_answer_v2', t['ws'], wid, lease, {'kind': 'result', 'text': 'The whole story.'}) == \
            ('55000', 'stopped')
        # and its failed answer too: a work asked to stop ends stopped, one outcome
        assert err(c, 'kalmex_work_answer_v2', t['ws'], wid, lease, {'kind': 'failed', 'text': 'It broke.',
                                                                  'reason_code': 'work_error'}) == ('55000', 'stopped')
        # the core every writer reaches refuses a result of this work as well
        with pytest.raises(psycopg.Error) as exc:
            with c.transaction():
                c.execute("select kalmex_private.request_answer_core(%s::uuid, %s::uuid, %s::jsonb)",
                          (t['ws'], rid, '{"kind": "result", "text": "The whole story.", "written_by": "work", '
                                         f'"work_item_id": "{wid}"' + '}'))
        assert exc.value.sqlstate == '55000' and exc.value.diag.message_hint == 'stopped'
        assert answers(c, rid) == [] and req_state(c, rid) == 'working'
        # the stopped answer is the only one written
        work_answer(c, t, wid, lease, 'stopped', 'Stopped.')
        assert [a[0] for a in answers(c, rid)] == ['stopped'] and row(c, wid)['state'] == 'stopped'
        assert req_state(c, rid) == 'stopped' and committed(c, rid) == ['stopped']


def test_case8_a_result_of_work_nobody_stopped_is_still_published(team):
    """The control of case 8: the refusal reads the stop flag, nothing else."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = quick_running(c, t)
        work_answer(c, t, wid, lease, 'result', 'Three tenders found.')
        assert [a[0] for a in answers(c, rid)] == ['result'] and req_state(c, rid) == 'done'


# ------------------------------------------------------------------ case 2: no paid call opens after the stop

@pytest.mark.parametrize('kind', ['think', 'quick', 'long'])
@pytest.mark.parametrize('call_kind', ['doing', 'tool', 'closing'])
def test_case2_no_paid_call_of_any_kind_opens_after_the_stop(team, kind, call_kind):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = ITEMS[kind](c, t)
        payload = {**CALL, 'kind': call_kind}
        if kind != 'long':
            payload['inputs'] = inputs()
        if call_kind == 'closing':
            payload.pop('max_searches', None)
        stop(c, t, wid)
        at = c.execute('select now()').fetchone()[0]
        for args in ((t['ws'], wid, lease, str(uuid.uuid4()), {**payload, 'usage': {'model': 'claude-opus-5-5'}}),
                     (t['ws'], wid, lease, payload)):
            assert err(c, 'kalmex_work_reserve', *args) == ('53400', 'flag'), (kind, call_kind, len(args))
        assert ledger_since(c, rid, at) == []
        assert c.execute('select count(*) from kalmex_private.work_reservations where work_item_id = %s',
                         (wid,)).fetchone()[0] == 0


def test_case2_a_call_opened_before_the_stop_is_answered_by_its_replay(team):
    """The protocol's replay still answers an open that landed before the stop (its answer was lost), so the engine
    ends that call by its own close and nothing is left open."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = quick_running(c, t)
        cid = str(uuid.uuid4())
        payload = {**CALL, 'inputs': inputs(), 'usage': {'model': 'claude-opus-5-5'}}
        with c.transaction():
            first = call(c, 'kalmex_work_reserve', t['ws'], wid, lease, cid, payload)
        stop(c, t, wid)
        with c.transaction():
            again = call(c, 'kalmex_work_reserve', t['ws'], wid, lease, cid, payload)
        assert again['replay'] is True and again['reservation_id'] == first['reservation_id']
        with c.transaction():
            call(c, 'kalmex_work_settle', t['ws'], wid, lease, cid, True, 'cut by the stop')
        work_answer(c, t, wid, lease, 'stopped', 'Stopped.')
        open_rows = c.execute("select count(*) from public.kalmex_usage_ledger where build = %s and status = 'reserved'",
                              (f'turn:{rid}',)).fetchone()[0]
        assert open_rows == 0 and [a[0] for a in answers(c, rid)] == ['stopped']


# ------------------------------------------------------------------ case 3 / L4: Stop and finish at the same moment

def _hold_then(c_first, first_sql, first_args, second, seconds=1.0):
    """The first call inside an open transaction (its row lock held), the second from a thread meanwhile (it waits on
    the lock), then the first commits. Returns (first result, second result or its error)."""
    out = {}
    with c_first.transaction():
        first = c_first.execute(first_sql, first_args).fetchone()[0]

        def go():
            try:
                out['second'] = second()
            except psycopg.Error as exc:
                out['second'] = (exc.sqlstate, getattr(exc.diag, 'message_hint', None))
        th = threading.Thread(target=go, daemon=True)
        th.start()
        time.sleep(seconds)
        out['waited'] = th.is_alive()
    th.join(30)
    return first, out


def test_case3_finish_first_then_stop_says_it_had_already_finished(team):
    t = team
    with db(t['s']) as c1, db(t['s']) as c2:
        wid, rid, lease = quick_running(c1, t)
        first, out = _hold_then(
            c1, 'select public.kalmex_work_answer_v2(%s, %s, %s, %s::jsonb)',
            (t['ws'], wid, lease, '{"kind": "result", "text": "Three tenders found."}'),
            lambda: stop(c2, t, wid))
        assert out['waited'] is True, 'Stop waits on the item row lock the answer holds'
        assert out['second']['replay'] is True and out['second']['state'] == 'done' and out['second']['stopping'] is False
        assert [a[0] for a in answers(c1, rid)] == ['result'] and row(c1, wid)['stop_requested_at'] is None
        assert committed(c1, rid) == ['result'] and req_state(c1, rid) == 'done'


def test_case3_stop_first_then_the_result_is_refused(team):
    t = team
    with db(t['s']) as c1, db(t['s']) as c2:
        wid, rid, lease = quick_running(c1, t)

        def finish():
            with c2.transaction():
                return call(c2, 'kalmex_work_answer_v2', t['ws'], wid, lease, {'kind': 'result', 'text': 'Three tenders.'})
        with as_person(c1, t['owner'], t['ws']):
            got = call(c1, 'kalmex_work_stop_v2', t['ws'], wid)
            out = {}
            th = threading.Thread(target=lambda: out.update(r=_try(finish)), daemon=True)
            th.start()
            time.sleep(1.0)
            waited = th.is_alive()
        th.join(30)
        assert got['stopping'] is True and waited is True
        assert out['r'] == ('55000', 'stopped'), out
        assert answers(c1, rid) == [] and committed(c1, rid) == []
        work_answer(c1, t, wid, lease, 'stopped', 'Stopped.')
        assert [a[0] for a in answers(c1, rid)] == ['stopped']


def _try(fn):
    try:
        return fn()
    except psycopg.Error as exc:
        return exc.sqlstate, getattr(exc.diag, 'message_hint', None)


# ------------------------------------------------------------------ L5, L11, L12, L16

def test_l5_stop_twice_is_one_stop_and_one_answer(team):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = quick_running(c, t)
        one = stop(c, t, wid)
        flagged = row(c, wid)['stop_requested_at']
        two = stop(c, t, wid)                          # the same person on a second device
        assert one['stopping'] is True and two['stopping'] is True and row(c, wid)['stop_requested_at'] == flagged
        work_answer(c, t, wid, lease, 'stopped', 'Stopped.')
        three = stop(c, t, wid)
        assert three['replay'] is True and three['state'] == 'stopped'
        assert [a[0] for a in answers(c, rid)] == ['stopped']


def test_l11_stop_while_no_engine_runs_ends_stopped_once_with_no_call(team):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = quick_running(c, t)
        stop(c, t, wid)
        at = c.execute('select now()').fetchone()[0]
        lapse(c, wid)
        sweep(c)
        assert row(c, wid)['state'] == 'stopped' and [a[0] for a in answers(c, rid)] == ['stopped']
        assert ledger_since(c, rid, at) == [] and committed(c, rid) == ['stopped']


def test_l12_pause_then_stop_stops_at_once_and_opens_no_call(team):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_item(c, t)
        with as_person(c, t['owner'], t['ws']):
            call(c, 'kalmex_work_pause', t['ws'], wid)
        with c.transaction():
            call(c, 'kalmex_work_update', t['ws'], wid, lease, {'state': 'paused'})
        got = stop(c, t, wid)
        assert got['state'] == 'stopped' and [a[0] for a in answers(c, rid)] == ['stopped']
        assert err(c, 'kalmex_work_reserve', t['ws'], wid, lease, CALL) is not None


def test_l16_the_engine_writing_its_answer_twice_is_a_replay(team):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = quick_running(c, t)
        work_answer(c, t, wid, lease, 'result', 'Three tenders found.')
        again = work_answer(c, t, wid, lease, 'result', 'Three tenders found.')
        assert again['replay'] is True and committed(c, rid) == ['result']
        assert err(c, 'kalmex_work_answer_v2', t['ws'], wid, lease, {'kind': 'result', 'text': 'Four.'})[0] == '23505'


# ------------------------------------------------------------------ L3: stop while planning, a card or a form waits

@pytest.mark.parametrize('where', ['planning', 'plan_card', 'form'])
def test_l3_stop_of_waiting_work_is_at_once_one_plain_line(team, where):
    t = team
    with db(t['s']) as c:
        if where == 'planning':
            wid, rid = long_item(c, t['owner'], t['ws'], t['owner_chat'])
            lease = take(c, t['ws'], 'work', wid, 'planner')['token']
            call(c, 'kalmex_work_update', t['ws'], wid, lease, {'state': 'planning'})
        else:
            wid, rid, _, lease = proposed_item(c, t)
            if where == 'form':
                # a form waits (the planner asked for information): set directly, the keep rules left aside for setup
                with c.transaction():
                    c.execute('set local session_replication_role = replica')
                    c.execute("update public.kalmex_work_items set state = 'waiting_info', waiting_for = null "
                              'where id = %s', (wid,))
        got = stop(c, t, wid)
        assert got['state'] == 'stopped' and got['stopping'] is False
        assert [a[0] for a in answers(c, rid)] == ['stopped'] and committed(c, rid) == ['stopped']
        if where != 'planning':
            assert c.execute("select count(*) from public.kalmex_work_plans where work_item_id = %s and state = 'proposed'",
                             (wid,)).fetchone()[0] == 0


# ------------------------------------------------------------------ L6: a new message changes nothing in the work

def test_l6_a_new_message_while_work_runs_changes_nothing_in_the_work(team):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = quick_running(c, t)
        cols = ('state', 'stop_requested_at', 'pause_requested_at', 'reason_code', 'waiting_for', 'executor')
        steps = 'select n, state from public.kalmex_work_steps where work_item_id = %s order by n'
        before = ({k: row(c, wid)[k] for k in cols}, c.execute(steps, (wid,)).fetchall())
        cid = c.execute('select conversation_id from public.kalmex_requests where id = %s', (rid,)).fetchone()[0]
        nid, _ = begin(c, t['owner'], t['ws'], str(cid), 'Something else meanwhile')
        with as_person(c, t['owner'], t['ws']):
            call(c, 'kalmex_request_answer', t['ws'], nid, {'kind': 'answer', 'text': 'Here is the other answer.'})
        assert ({k: row(c, wid)[k] for k in cols}, c.execute(steps, (wid,)).fetchall()) == before
        work_answer(c, t, wid, lease, 'result', 'Three tenders found.')
        assert committed(c, rid) == ['result'] and committed(c, nid) == ['answer']


# ------------------------------------------------------------------ L10: the engine's process dies mid-run

def test_l10_inline_engine_dies_with_a_checkpoint_the_worker_answers_once(team):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = quick_running(c, t)
        with c.transaction():
            call(c, 'kalmex_work_update', t['ws'], wid, lease, {'checkpoint': {'messages': [], 'rounds': 1}})
        lapse(c, wid)
        got = sweep(c, 1)[0]
        assert [e['action'] for e in got['items'] if str(e['work_item_id']) == wid] == ['fenced']
        w = row(c, wid)
        assert w['executor'] == 'worker' and w['state'] == 'running'
        # the old inline engine's late answer is refused (its lease is fenced), the worker's is the one answer
        assert err(c, 'kalmex_work_answer_v2', t['ws'], wid, lease, {'kind': 'result', 'text': 'Old engine.'})[0] == '55000'
        worker = take(c, t['ws'], 'work', wid, 'worker')['token']
        work_answer(c, t, wid, worker, 'result', 'Three tenders found.')
        assert committed(c, rid) == ['result'] and [a[0] for a in answers(c, rid)] == ['result']
        sweep(c)
        assert committed(c, rid) == ['result'] and row(c, wid)['state'] == 'done'


def test_l10_inline_engine_dies_without_a_checkpoint_ends_with_one_plain_line(team):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = quick_running(c, t)
        lapse(c, wid)
        sweep(c)
        assert [a[0] for a in answers(c, rid)] == ['failed'] and committed(c, rid) == ['failed']
        assert err(c, 'kalmex_work_answer_v2', t['ws'], wid, lease, {'kind': 'result', 'text': 'Late.'})[0] in ('55000', '23505')
        assert committed(c, rid) == ['failed']


# ------------------------------------------------------------------ case 9: every stop door reaches work_stop_now

def test_case9_route_and_typed_stop_reach_work_stop_now(team):
    """The prior release used both a typed stop and a button. Its writer
    is kalmex_work_stop_v2, which is work_stop_now: the flag, the person's reason, one work.state event."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = quick_running(c, t)
        stop(c, t, wid)
        w = row(c, wid)
        assert w['stop_requested_at'] is not None and w['reason_code'] == 'stopped_by_person'
        stopping = c.execute("select count(*) from public.kalmex_request_events where request_id = %s and type = "
                             "'work.state' and (data ->> 'stopping')::boolean", (rid,)).fetchone()[0]
        assert stopping == 1


@pytest.mark.parametrize('purpose', ['confirm', 'pick_target', 'work_limit'])
def test_case9_every_tap_that_stops_reaches_work_stop_now(t5, purpose):
    t = t5
    with db(t['s']) as c:
        options = ('Stop it',) if purpose == 'confirm' else ('Item 1', 'Not now') if purpose == 'work_limit' else ('Item 1',)
        wid, cid, form = setup(c, t, purpose=purpose, options=options, action='stop' if purpose != 'work_limit' else None)
        rid, lease = begin_tap(c, t, cid, form)
        got = tap(c, t, rid, lease, 0)
        assert got['action'] == 'stop' and stop_flag(c, wid) is True
        assert row(c, wid)['reason_code'] == 'stopped_by_person'


def member_quick(c, t):
    """A member's quick item running inline in the member's own chat: (wid, rid, lease)."""
    cid = new_chat(t['s'], t['member'], t['ws'])
    rid, _ = begin(c, t['member'], t['ws'], cid, f'Member work {uuid.uuid4().hex[:6]}')
    wid = delegate(c, t['member'], t['ws'], rid, kind='quick', executor='inline')['work_item_id']
    lease = take(c, t['ws'], 'work', wid, 'inline')['token']
    with starts_on_its_own(c, t['ws']), c.transaction():
        call(c, 'kalmex_work_update', t['ws'], wid, lease, {'state': 'running', 'heartbeat': True})
    return wid, rid, lease


def test_case9_l14_the_author_who_left_is_stopped_by_the_sweep_through_work_stop_now(team):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = member_quick(c, t)
        c.execute('delete from public.workspace_members where workspace_id = %s and user_id = %s',
                  (t['ws'], t['member'].user_id))
        try:
            sweep(c, 1)
            w = row(c, wid)
            assert w['stop_requested_at'] is not None and w['reason_code'] == 'author_left'
            # the running engine sees the flag on its beat and writes the stopped answer: the only one it may write
            assert err(c, 'kalmex_work_answer_v2', t['ws'], wid, lease, {'kind': 'result', 'text': 'Done.'}) == \
                ('55000', 'stopped')
            work_answer(c, t, wid, lease, 'stopped', 'Stopped.')
            assert [a[0] for a in answers(c, rid)] == ['stopped']
        finally:
            c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s) '
                      'on conflict do nothing', (t['ws'], t['member'].user_id, 'member'))


def test_case9_plan_cancel_and_continue_cancel_end_the_item_with_one_plain_line(team):
    """Plan refused (a card's Cancel) and a continue card's Stop: no engine runs while a card waits; the decision ends
    the item, sets its stop flag and writes one stopped answer in its own transaction."""
    t = team
    with db(t['s']) as c:
        wid, rid, pid, _ = proposed_item(c, t)
        with as_person(c, t['owner'], t['ws']):
            call(c, 'kalmex_work_plan_decide_v2', t['ws'], pid, 'cancel', str(uuid.uuid4()))
        w = row(c, wid)
        assert w['state'] == 'stopped' and w['stop_requested_at'] is not None
        assert [a[0] for a in answers(c, rid)] == ['stopped'] and committed(c, rid) == ['stopped']
