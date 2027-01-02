"""The ledger's functions for a paid call: a reservation at the cap, system spend written once, and a job that waits for
the ledger."""

from decimal import Decimal
import uuid

import psycopg
import pytest


def _reservation(conn, workspace, amount, *, optional=False, cap=150):
    args = (workspace, uuid.uuid4(), 'anthropic', 'test', 'test', 'chat', 'person:test', optional,
            Decimal(str(amount)), 0, Decimal(str(cap)), 600, 1)
    return conn.execute(f"select public.reserve_kalmex_usage({','.join(['%s'] * len(args))})", args).fetchone()[0]


def test_at_the_cap_work_that_can_wait_pauses_and_the_rest_goes_on(app_stack):
    _, workspace = app_stack.owner_with_workspace('Reservation at the cap')
    with psycopg.connect(app_stack.stack.dsn()) as conn:
        assert _reservation(conn, workspace, 2, optional=True, cap=1)['outcome'] == 'paused'
        assert _reservation(conn, workspace, 2, cap=1)['outcome'] == 'reserved'
        conn.rollback()


def test_system_reservation_and_accounting_are_idempotent(app_stack):
    with psycopg.connect(app_stack.stack.dsn()) as conn:
        key = uuid.uuid4()

        def write(cost, reserve):
            return conn.execute(
                "select record_kalmex_system_usage(%s,'test','','test',%s,'estimated','{}','',%s)",
                (key, cost, reserve),
            ).fetchone()[0]

        assert write(2, True) == {'outcome': 'reserved'}
        assert write(3, True) == {'outcome': 'replay'}
        assert write(1, False) == {'outcome': 'settled'}
        assert write(3, False) == {'outcome': 'already'}
        assert conn.execute('select cost_usd, reserved from kalmex_private.system_usage where id = %s',
                            (key,)).fetchone() == (1, False)
        conn.rollback()


def test_ledger_deferral_grows_and_parks_before_losing_last_attempt(app_stack):
    _, workspace = app_stack.owner_with_workspace('Deferred usage')
    with psycopg.connect(app_stack.stack.dsn()) as conn:
        job_id, = conn.execute(
            "insert into kalmex_jobs (id,user_id,kind,request,status,worker_id,attempt_count,max_attempts) "
            "values (%s,%s,'agent_run','retry test','working','worker-a',3,3) returning id",
            (uuid.uuid4(), workspace),
        ).fetchone()
        assert conn.execute("select retry_kalmex_job(%s, 'worker-b', 'accounting unavailable', 60, false, 1920, false)",
                            (job_id,)).fetchone()[0]['outcome'] == 'not_owned'
        for seconds in (60, 120, 240, 480, 960, 1920):
            assert conn.execute("select retry_kalmex_job(%s, 'worker-a', 'accounting unavailable', 60, false, 1920, false)",
                                (job_id,)).fetchone()[0]['outcome'] == 'retry'
            status, attempt, delay = conn.execute(
                "select status, attempt_count, extract(epoch from run_after - now()) from kalmex_jobs where id=%s",
                (job_id,),
            ).fetchone()
            assert (status, attempt, delay) == ('waiting', 2, seconds)
            conn.execute("update kalmex_jobs set status='working',worker_id='worker-a',attempt_count=3 where id=%s",
                         (job_id,))
        assert conn.execute("select retry_kalmex_job(%s, 'worker-a', 'accounting unavailable', 60, false, 1920, false)",
                            (job_id,)).fetchone()[0]['outcome'] == 'failed'
        status, attempt, reason = conn.execute(
            'select status, attempt_count, failure_reason from kalmex_jobs where id=%s', (job_id,),
        ).fetchone()
        assert (status, attempt) == ('failed', 2)
        assert 'usage accounting' in reason


@pytest.mark.parametrize('permanent', [False, True])
def test_ordinary_job_failure_resets_ledger_deferrals(app_stack, permanent):
    _, workspace = app_stack.owner_with_workspace('Reset deferred usage')
    with psycopg.connect(app_stack.stack.dsn()) as conn:
        job, = conn.execute(
            "insert into kalmex_jobs (id,user_id,kind,request,status,worker_id,attempt_count,max_attempts) "
            "values (%s,%s,'agent_run','retry test','working','worker-a',2,4) returning id",
            (uuid.uuid4(), workspace),
        ).fetchone()

        other_job, = conn.execute(
            "insert into kalmex_jobs (id,user_id,kind,request,status,worker_id,attempt_count,max_attempts) "
            "values (%s,%s,'agent_run','other retry','working','worker-b',2,4) returning id",
            (uuid.uuid4(), workspace),
        ).fetchone()
        other_outcome = conn.execute(
            "select retry_kalmex_job(%s,'worker-b','ledger down',60,false,1920,false)", (other_job,),
        ).fetchone()[0]
        assert other_outcome['outcome'] == 'retry'
        query = "select id from kalmex_private.job_ledger_deferrals where user_id=%s"

        def ledger_refusal():
            return conn.execute("select retry_kalmex_job(%s,'worker-a','ledger down',60,false,1920,false)", (job,)).fetchone()[0]

        def claim():
            conn.execute("update kalmex_jobs set status='working', worker_id='worker-a', "
                         "attempt_count=attempt_count+1 where id=%s", (job,))

        assert ledger_refusal()['outcome'] == 'retry'
        claim()
        assert ledger_refusal()['outcome'] == 'retry'
        claim()
        outcome = conn.execute(
            "select retry_kalmex_job(%s,'worker-a','ordinary failure',60,true,null,%s)", (job, permanent),
        ).fetchone()[0]['outcome']
        assert outcome == ('failed' if permanent else 'retry')
        assert conn.execute(query, (workspace,)).fetchall() == [(other_job,)]
        claim()
        assert ledger_refusal()['outcome'] == 'retry'
        assert conn.execute("select run_after = now() + interval '60 seconds' from kalmex_jobs where id=%s", (job,)).fetchone() == (True,)
        conn.rollback()
