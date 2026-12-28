"""Apply the new migration after the base and exercise both database signatures."""

from decimal import Decimal
import uuid

import psycopg
import pytest

from db import migrate
from db.smoke.stack import Stack

BRANCH_VERSIONS = {'20261116140800', '20261121190000', '20261122194500'}


def _reservation(conn, workspace, provider, amount, person=None, *, optional=False, cap=150, model='test'):
    args = (workspace, uuid.uuid4(), provider, model, 'test', 'speech', 'person:legacy', optional,
            Decimal(str(amount)), 0, Decimal(str(cap)), 600, 1)
    if person is not None:
        args += (person, True)
    placeholders = ','.join(['%s'] * len(args))
    return conn.execute(f'select public.reserve_kalmex_usage({placeholders})', args).fetchone()[0]


@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_live_usage_rpc_answers_survive_new_signatures(cluster):
    name = 's87_usage_' + uuid.uuid4().hex[:8]
    cluster.create_db(name)
    stack = Stack(cluster.port, name)
    try:
        from tempfile import TemporaryDirectory
        from pathlib import Path

        def apply_phase(branch_files, *, shim=False):
            with TemporaryDirectory() as folder:
                for migration in migrate.list_migrations():
                    if migration.path.parent == migrate.MIGRATIONS and (migration.version in BRANCH_VERSIONS) == branch_files:
                        (Path(folder) / migration.path.name).write_bytes(migration.path.read_bytes())
                migrate.apply_release(stack.dsn(), folder=Path(folder), shim=shim, log=lambda *_: None)

        apply_phase(False, shim=True)

        def live_answers():
            with psycopg.connect(stack.dsn()) as conn:
                functions = conn.execute('''
                    select oid::regprocedure::text, pg_get_functiondef(oid)
                    from pg_proc where proname in ('reserve_kalmex_usage', 'record_kalmex_system_usage', 'retry_kalmex_job')
                      and pronargs in (13, 8, 4) order by 1
                ''').fetchall()
                system = conn.execute(
                    "select record_kalmex_system_usage(%s,'test','','test',1,'estimated','{}','')",
                    (uuid.uuid4(),),
                ).fetchone()[0]
                workspace, = conn.execute("insert into workspaces (name) values ('Live compatibility') returning id").fetchone()
                voice = [_reservation(conn, workspace, 'elevenlabs', .5)['outcome'] for _ in range(11)]
                chat = _reservation(conn, workspace, 'anthropic', 1, cap=1)['outcome']
                job, = conn.execute('''
                    insert into kalmex_jobs (id, user_id, kind, request, status, worker_id, attempt_count, max_attempts)
                    values (%s, %s, 'agent_run', 'retry test', 'working', 'worker-a', 3, 3) returning id
                ''', (uuid.uuid4(), workspace)).fetchone()
                retry, = conn.execute("select retry_kalmex_job(%s, 'worker-a', 'offline', 60)", (job,)).fetchone()
                conn.rollback()
                return functions, system, voice, chat, retry

        before = live_answers()
        apply_phase(True)
        assert live_answers() == before
        assert before[1:] == ({'outcome': 'recorded'}, ['reserved'] * 11, 'reserved',
                              {'outcome': 'failed', 'attempts': 3})
    finally:
        cluster.drop_db(name)


def test_voice_caps_on_the_new_rpc_only(app_stack):
    owner, workspace = app_stack.owner_with_workspace('Voice reservation limits')
    with psycopg.connect(app_stack.stack.dsn()) as conn:
        for _ in range(10):
            assert _reservation(conn, workspace, 'elevenlabs', .5, owner.user_id)['outcome'] == 'reserved'
        assert _reservation(conn, workspace, 'elevenlabs', .5, owner.user_id) == {
            'outcome': 'paused', 'reason': 'voice_budget',
        }
        assert _reservation(conn, workspace, 'elevenlabs', .5)['outcome'] == 'reserved'
        assert _reservation(conn, workspace, 'anthropic', 1, owner.user_id, optional=True, cap=1)['outcome'] == 'paused'
        assert _reservation(conn, workspace, 'anthropic', 1, cap=1)['outcome'] == 'reserved'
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


def test_transient_job_retry_preserves_last_attempt(app_stack):
    _, workspace = app_stack.owner_with_workspace('Usage outage retry')
    with psycopg.connect(app_stack.stack.dsn()) as conn:
        job_id, = conn.execute('''
            insert into kalmex_jobs
              (id, user_id, kind, request, status, worker_id, attempt_count, max_attempts)
            values (%s, %s, 'agent_run', 'retry test', 'working', 'worker-a', 3, 3)
            returning id
        ''', (uuid.uuid4(), workspace)).fetchone()
        assert conn.execute("select retry_kalmex_job(%s, 'worker-b', 'offline', 60, false)",
                            (job_id,)).fetchone()[0]['outcome'] == 'not_owned'
        assert conn.execute("select retry_kalmex_job(%s, 'worker-a', 'offline', 60, false)",
                            (job_id,)).fetchone()[0]['outcome'] == 'retry'
        assert conn.execute('''
            select status, worker_id, attempt_count, run_after >= now() + interval '60 seconds'
            from kalmex_jobs where id = %s
        ''', (job_id,)).fetchone() == ('waiting', None, 2, True)
        conn.rollback()


def test_voice_models_share_cap_and_remain_optional(app_stack):
    owner, workspace = app_stack.owner_with_workspace('Speech budget')
    with psycopg.connect(app_stack.stack.dsn()) as conn:
        assert _reservation(conn, workspace, 'example', 1, owner.user_id,
                            model='TTS-1', cap=0.5)['outcome'] == 'paused'
        assert _reservation(conn, workspace, 'example', 5, owner.user_id, model='TTS-1')['outcome'] == 'reserved'
        assert _reservation(conn, workspace, 'example', 0.5, owner.user_id,
                            model='whisper-1')['reason'] == 'voice_budget'
        assert _reservation(conn, workspace, 'example', 0.5, owner.user_id,
                            model='CHAT-AUDIO')['reason'] == 'voice_budget'


def test_ledger_deferral_grows_and_parks_before_losing_last_attempt(app_stack):
    _, workspace = app_stack.owner_with_workspace('Deferred usage')
    with psycopg.connect(app_stack.stack.dsn()) as conn:
        job_id, = conn.execute(
            "insert into kalmex_jobs (id,user_id,kind,request,status,worker_id,attempt_count,max_attempts) "
            "values (%s,%s,'agent_run','retry test','working','worker-a',3,3) returning id",
            (uuid.uuid4(), workspace),
        ).fetchone()
        for seconds in (60, 120, 240, 480, 960, 1920):
            assert conn.execute("select retry_kalmex_job(%s, 'worker-a', 'accounting unavailable', 60, false, 1920)",
                                (job_id,)).fetchone()[0]['outcome'] == 'retry'
            status, attempt, delay = conn.execute(
                "select status, attempt_count, extract(epoch from run_after - now()) from kalmex_jobs where id=%s",
                (job_id,),
            ).fetchone()
            assert (status, attempt, delay) == ('waiting', 2, seconds)
            conn.execute("update kalmex_jobs set status='working',worker_id='worker-a',attempt_count=3 where id=%s",
                         (job_id,))
        assert conn.execute("select retry_kalmex_job(%s, 'worker-a', 'accounting unavailable', 60, false, 1920)",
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
            "select retry_kalmex_job(%s,'worker-b','ledger down',60,false,1920)", (other_job,),
        ).fetchone()[0]
        assert other_outcome['outcome'] == 'retry'
        query = "select id from kalmex_private.job_ledger_deferrals where user_id=%s"

        def ledger_refusal():
            return conn.execute("select retry_kalmex_job(%s,'worker-a','ledger down',60,false,1920)", (job,)).fetchone()[0]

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
