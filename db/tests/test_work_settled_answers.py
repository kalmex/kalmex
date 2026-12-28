"""The active routes and service writers store the ledger amount in answers and events."""

from decimal import Decimal

import psycopg
import pytest

from db.tests.test_b4_planner_db import long_item, take
from db.tests.test_registry_costs_rights import put
from db.tests.test_registry_work_db import proposed_item, quick_item
from db.tests.test_request_record import as_person, call, db, lease_of, new_chat, team  # noqa: F401


@pytest.mark.parametrize('outcome', ['refusal', 'stop', 'expiry', 'finished', 'no_settled_charge'])
def test_expanded_writer_uses_only_settled_work_charges(team, outcome):
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        if outcome == 'expiry':
            c.execute(
                'insert into public.kalmex_work_settings (user_id, plan_card_expiry_hours) values (%s, 0.000556) '
                'on conflict (user_id) do update set plan_card_expiry_hours = excluded.plan_card_expiry_hours', (ws,),
            )
        if outcome == 'finished':
            wid, rid = quick_item(c, owner, ws, cid, 'Finish a work item')
        else:
            wid, rid, plan, _ = proposed_item(c, team, cid=cid)
        if outcome == 'expiry':
            c.execute('update public.kalmex_work_settings set plan_card_expiry_hours = 24 where user_id = %s', (ws,))
        expected = None if outcome == 'no_settled_charge' else Decimal('0.25')
        if expected is not None:
            put(c, ws, f'turn:{rid}', expected, part='work', feature='work.do')
        put(c, ws, f'turn:{rid}', '0.21', part='conversation')
        put(c, ws, f'turn:{rid}', None, part='work', feature='work.do', status='reserved')
        c.execute('update public.kalmex_work_items set spent_usd = 0.49 where id = %s', (wid,))
        if outcome == 'finished':
            call(c, 'kalmex_work_answer_v2', ws, wid, lease_of(c, ws, wid),
                 {'kind': 'result', 'text': 'Finished.'})
        elif outcome == 'expiry':
            c.execute('select pg_sleep(2.1)')
            call(c, 'kalmex_work_sweep_v2', True, True)
        elif outcome == 'stop':
            with as_person(c, owner, ws):
                call(c, 'kalmex_work_stop_v2', ws, wid)
        else:
            with as_person(c, owner, ws):
                call(c, 'kalmex_work_plan_decide_v2', ws, plan, 'cancel', 'cancel-1')
        text, cost, notes = c.execute(
            'select text, cost_usd, notes from public.kalmex_request_answers where request_id = %s', (rid,)
        ).fetchone()
        event, = c.execute(
            "select data from public.kalmex_request_events where request_id = %s and type = 'answer.committed'",
            (rid,),
        ).fetchone()

    def amount(value):
        return Decimal(str(value)) if value is not None else None

    assert cost == expected
    assert amount(event['cost_usd']) == expected
    if outcome != 'finished':
        assert amount(notes[0]['usd']) == expected
        assert '0.49' not in text
        assert ('0.25 USD' in text) == (expected is not None)


def test_expanded_service_rpcs_preserve_the_old_credential_boundary(team):
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        wid, _ = quick_item(c, owner, ws, cid, 'Service-only answer')
        lease = lease_of(c, ws, wid)
        answer = {'kind': 'result', 'text': 'Finished.'}
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(c, owner, ws):
            call(c, 'kalmex_work_answer_v2', ws, wid, lease, answer)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(c, owner, ws):
            call(c, 'kalmex_work_sweep_v2', True, True)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), c.transaction():
            c.execute('set local role service_role')
            call(c, 'kalmex_work_answer_v2', team['other_ws'], wid, lease, answer)


@pytest.mark.parametrize(('state', 'code', 'line'), [
    ('queued', 'start_lost', 'This work did not start. You can ask again.'),
    ('planning', 'planning_stopped', 'Planning stopped. You can ask again.'),
])
def test_sweep_failure_records_settled_cost_without_an_unverified_charge_claim(team, state, code, line):
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        wid, rid = long_item(c, owner, ws, cid)
        if state == 'planning':
            lease = take(c, ws, 'work', wid, 'planner')['token']
            call(c, 'kalmex_work_update', ws, wid, lease, {'state': state})
        c.execute("update kalmex_private.leases set until = now() - interval '1 minute' "
                  "where subject = 'work' and subject_id = %s", (wid,))
        if state == 'queued':
            # Age this fixture past the queue grace period. Run the sweep with its normal triggers.
            with c.transaction():
                c.execute('set local session_replication_role = replica')
                c.execute("update public.kalmex_work_items set created_at = now() - interval '1 hour' where id = %s",
                          (wid,))
        c.execute('update public.kalmex_work_items '
                  'set swept = (select max_attempts from kalmex_private.work_estimate_floor), spent_usd = 0.49 '
                  'where id = %s', (wid,))
        put(c, ws, f'turn:{rid}', '0.25', part='work', feature='work.do')
        call(c, 'kalmex_work_sweep_v2', True, True)
        text, cost, notes = c.execute(
            'select text, cost_usd, notes from public.kalmex_request_answers where request_id = %s', (rid,)
        ).fetchone()
    assert text == line and cost == Decimal('0.25')
    assert notes == [{'key': f'work.answer.{code}', 'usd': 0.25, 'source': 'settled_ledger'}]


def test_expanded_answer_keeps_the_recorded_stop_as_the_last_word(team):
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        wid, rid = quick_item(c, owner, ws, cid, 'Stop before publication')
        lease = lease_of(c, ws, wid)
        c.execute('select kalmex_private.work_stop_now_v2(%s, %s)', (ws, wid))
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState) as exc:
            call(c, 'kalmex_work_answer_v2', ws, wid, lease, {'kind': 'result', 'text': 'Late result.'})
        assert exc.value.diag.message_hint == 'stopped'
        assert c.execute('select 1 from public.kalmex_request_answers where request_id = %s', (rid,)).fetchone() is None
