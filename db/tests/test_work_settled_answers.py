"""What ends work stores the ledger amount in the answer and its event."""

from decimal import Decimal

import psycopg
import pytest

from db.tests import earlier_work
from db.tests.test_planner_db import long_item, take
from db.tests.test_registry_costs_rights import put
from db.tests.test_registry_work_db import proposed_item, quick_item
from db.tests.test_request_record import as_person, call, db, lease_of, new_chat, team  # noqa: F401


def cancel(c, ws, wid, plan, person):
    """The person said no to the plan: its version cancelled, the work stopped, and the words that say so."""
    with c.transaction():
        c.execute("update public.kalmex_work_plans set state = 'cancelled', decided_by = %s, decided_at = now() where id = %s",
                  (person.user_id, plan))
        c.execute("update public.kalmex_work_items set state = 'stopped', waiting_for = null, reason_code = 'plan_cancelled', "
                  'finished_at = now(), stop_requested_at = now(), stop_requested_by = %s where id = %s', (person.user_id, wid))
        c.execute("select kalmex_private.work_stopped_answer_v2(%s, %s, 'plan_cancelled')", (ws, wid))


@pytest.mark.parametrize('outcome', ['refusal', 'stop', 'expiry', 'no_settled_charge'])
def test_what_ends_work_counts_only_settled_work_charges(team, outcome):
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        if outcome == 'expiry':
            c.execute(
                'insert into public.kalmex_work_settings (user_id, plan_card_expiry_hours) values (%s, 0.000556) '
                'on conflict (user_id) do update set plan_card_expiry_hours = excluded.plan_card_expiry_hours', (ws,),
            )
        wid, rid, plan, _ = proposed_item(c, team, cid=cid)
        if outcome == 'expiry':
            c.execute('update public.kalmex_work_settings set plan_card_expiry_hours = 24 where user_id = %s', (ws,))
        expected = None if outcome == 'no_settled_charge' else Decimal('0.25')
        if expected is not None:
            put(c, ws, f'turn:{rid}', expected, part='work', feature='work.do')
        put(c, ws, f'turn:{rid}', '0.21', part='conversation')
        put(c, ws, f'turn:{rid}', None, part='work', feature='work.do', status='reserved')
        c.execute('update public.kalmex_work_items set spent_usd = 0.49 where id = %s', (wid,))
        if outcome == 'expiry':
            c.execute('select pg_sleep(2.1)')
            call(c, 'kalmex_work_sweep_v2', True, True)
        elif outcome == 'stop':
            earlier_work.stop(c, ws, wid)
        else:
            cancel(c, ws, wid, plan, owner)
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
    assert amount(notes[0]['usd']) == expected
    assert '0.49' not in text
    assert ('0.25 USD' in text) == (expected is not None)


def test_only_the_server_moves_and_sweeps_work_and_only_in_the_business_it_names(team):
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        wid, _ = quick_item(c, owner, ws, cid, 'Moved by the server only')
        lease, change = lease_of(c, ws, wid), {'heartbeat': True}
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(c, owner, ws):
            call(c, 'kalmex_work_update', ws, wid, lease, change)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(c, owner, ws):
            call(c, 'kalmex_work_sweep_v2', True, True)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), c.transaction():
            c.execute('set local role service_role')
            call(c, 'kalmex_work_update', team['other_ws'], wid, lease, change)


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


def test_an_answer_keeps_the_recorded_stop_as_the_last_word(team):
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        wid, rid = quick_item(c, owner, ws, cid, 'Stop before publication')
        earlier_work.stop(c, ws, wid)
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState) as exc:
            earlier_work.answer(c, ws, wid, 'result', 'Late result.')
        assert exc.value.diag.message_hint == 'stopped'
        assert c.execute('select 1 from public.kalmex_request_answers where request_id = %s', (rid,)).fetchone() is None
