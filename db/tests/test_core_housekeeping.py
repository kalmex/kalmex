"""Exercise default housekeeping registration, dispatch and execution against the local stack."""
import asyncio
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row


def test_core_housekeeping_through_dispatcher_and_worker(app_stack, monkeypatch):
    from services.background import worker
    from services.background.dispatcher import Dispatcher
    from services.supabase_client import service_scope
    from services.tenancy import active_workspaces

    expected = {'ai_model_lists', 'connection_health', 'outbox_release',
                'chat_memory', 'recovery_expiry', 'chat_erase'}
    owner, workspace = app_stack.owner_with_workspace('Housekeeping')
    dispatcher = Dispatcher()

    # Limit this tick to our workspace in the shared suite database. Discovery, demand,
    # schedule selection, period calculation and the queue write use production code.
    async def this_workspace():
        return [entry for entry in await active_workspaces() if entry.workspace_id == workspace]

    monkeypatch.setattr(dispatcher, 'workspaces', this_workspace)
    monkeypatch.setattr(worker, 'HANDLERS', {})
    worker.register_builtin()
    runner = worker.Worker(dispatch=False, platform=False)
    chat = uuid4()
    with psycopg.connect(app_stack.stack.dsn(), autocommit=True, row_factory=dict_row) as db:
        # A revoked account must be counted without contacting a provider.
        db.execute("""
            insert into public.kalmex_connections (user_id, provider, label, account_id, status, status_reason)
            values (%s, 'google', 'Mailbox', 'test-account', 'needs_reconnect', 'invalid_grant')
        """, (workspace,))
        db.execute('insert into public.kalmex_chat_sessions (id, user_id, author_id) values (%s, %s, %s)',
                   (chat, workspace, owner.user_id))
        db.execute("""
            insert into public.kalmex_chat_trash (user_id, chat_id, author_id, trashed_by, trashed_at, erase_after)
            values (%s, %s, %s, %s, now() - interval '31 days', now() - interval '1 day')
        """, (workspace, chat, owner.user_id, owner.user_id))
        with service_scope('job:dispatcher'):
            tick = asyncio.run(dispatcher.tick())
        assert tick['checked'] == 1

        # Claim only this test's queued jobs. Other cases share the queue and may leave waiting work.
        rows = db.execute("""
            update public.kalmex_jobs set status = 'working', worker_id = %s,
                claimed_at = now(), heartbeat_at = now(), attempt_count = attempt_count + 1
            where user_id = %s and status = 'waiting' and schedule_key in ('connection_health', 'chat_erase')
            returning *
        """, (runner.worker_id, workspace)).fetchall()
        for row in rows:
            asyncio.run(runner.execute({**row, 'user_id': workspace, 'id': str(row['id'])}))
        outcomes = {row['schedule_key']: (row['status'], row['result']) for row in db.execute("""
            select schedule_key, status, result from public.kalmex_jobs
            where user_id = %s and schedule_key in ('connection_health', 'chat_erase')
        """, (workspace,))}
        assert outcomes.get('connection_health') == (
            'completed', {'checked': 1, 'connected': 0, 'needs_reconnect': 1, 'error': 0})
        assert expected <= {schedule.key for schedule in dispatcher.schedules}
        assert {'schedule:' + key for key in expected} <= worker.HANDLERS.keys()
        # The released schema declines erasure until the reviewed row policies are active.
        # In both schemas, the worker must finish and report the real number of erased chats.
        ready = db.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()') is not null as ready"
                           ).fetchone()['ready']
        assert outcomes.get('chat_erase') == ('completed', {'chats_erased': int(ready)})
        erased = db.execute('select count(*) as n from public.kalmex_chat_erase_log where user_id = %s and chat_id = %s',
                            (workspace, chat)).fetchone()['n']
        assert erased == int(ready)
