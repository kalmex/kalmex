"""Service-only idle snapshots on the fully migrated test database."""
import asyncio
from datetime import datetime, timedelta, timezone
import uuid

import httpx
import psycopg


def test_two_workers_one_durable_claim_and_a_due_schedule(app_stack, monkeypatch):
    from services.background import worker
    from services.supabase_client import service_scope
    owner, ws = app_stack.owner_with_workspace('Quiet queue')
    kind = 'test:' + uuid.uuid4().hex
    monkeypatch.setattr(worker, 'HANDLERS', {kind: (None, False)})
    a, b = worker.Worker(worker_id='a'), worker.Worker(worker_id='b')
    with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as db:
        cid = app_stack.call('POST', '/brain/v2/chats', owner.token, ws).json()['conversation_id']
        jid = db.execute("insert into public.kalmex_jobs(id,user_id,kind,request) values(gen_random_uuid(),%s,%s,'test') returning id",
                         (ws, kind)).fetchone()[0]

        db.execute("insert into kalmex_private.session_activity(session_id,last_seen) values (%s,now()) "
                   "on conflict(session_id) do update set last_seen=now()", (owner.claims['session_id'],))

        async def race():
            db.execute("insert into public.kalmex_conversation_sources(id,user_id,conversation_id,name,sha256,mime,deleted_at) "
                       "values (gen_random_uuid(),%s,%s,'idle-test',repeat('a',64),'text/plain',now()-interval '29 days')", (ws, cid))
            early = await a.tick(beat=True, maintain=False, dispatch=True, claim=False)
            assert ws not in early['dispatch']['members']
            db.execute("update kalmex_private.session_activity set last_seen=now()-interval '4 minutes' "
                       "where session_id=%s", (owner.claims['session_id'],))
            db.execute("update kalmex_private.worker_heartbeats set seen_at=now()-interval '95 seconds' "
                       "where worker_id='a'")
            assert db.execute("select public.kalmex_worker_status()").fetchone()[0]
            # Exercise each boundary with the clock used by that probe. On Windows
            # Python and PostgreSQL can report different milliseconds for the same instant.
            from services.background.schedules import _with_expired_records
            cutoff = datetime.now(timezone.utc) - timedelta(days=30)
            db.execute("update public.kalmex_conversation_sources set deleted_at=%s where user_id=%s", (cutoff, ws))
            with service_scope('job:dispatcher'):
                assert await _with_expired_records([ws]) == {ws}
            db.execute("update public.kalmex_conversation_sources set deleted_at=now()-interval '30 days' where user_id=%s", (ws,))
            results = await asyncio.gather(*(
                w.tick(beat=True, maintain=True, dispatch=True, claim=True) for w in (a, b)))
            assert [r['job']['id'] for r in results if r['job']] == [str(jid)]
            assert all(r['active'] is True for r in results)
            inputs = results[0]['dispatch']
            assert ws in inputs['members'] and ws in inputs['demand']['recovery_expiry']
            inputs['members'] = [ws]
            version = worker.jobs.version()
            with service_scope('job:dispatcher'):
                first = await a.dispatcher.tick(inputs=inputs)
                again = await b.dispatcher.tick(inputs=inputs)
            assert first['queued'] and not again['queued'] and worker.jobs.version() > version

        asyncio.run(race())
        assert db.execute('select attempt_count from public.kalmex_jobs where id=%s', (jid,)).fetchone() == (1,)
        db.execute("update public.kalmex_jobs set status='cancelled' where user_id=%s", (ws,))


def test_worker_tick_rejects_people_and_named_businesses(app_stack):
    s = app_stack.stack
    owner, ws = app_stack.owner_with_workspace('No worker access')
    params = dict(p_worker='no', p_kinds=[], p_workspace_limit=1, p_claim=False, p_stale_seconds=None,
                  p_release='', p_version='', p_started_at=None, p_jobs_done=0, p_names=[])
    for token, headers in ((owner.token, {}), (s.anon_key, {}), (s.service_key, {'X-Kalmex-Workspace': ws})):
        response = httpx.post(s.url + '/rest/v1/rpc/kalmex_worker_tick', json=params, headers={
            'apikey': s.anon_key, 'Authorization': 'Bearer ' + token, **headers})
        assert response.status_code in (401, 403), response.status_code


def test_live_snapshot_is_service_only_and_contains_only_requested_sessions(app_stack):
    s = app_stack.stack
    owner, ws = app_stack.owner_with_workspace('Live snapshot')
    other, _ = app_stack.owner_with_workspace('Another workspace')
    sid = owner.claims['session_id']
    params = {'p_keys': [[ws, owner.user_id]], 'p_sessions': [sid], 'p_after': None}
    url = s.url + '/rest/v1/rpc/kalmex_live_marks'
    for token, headers in ((owner.token, {}), (s.anon_key, {}), (s.service_key, {'X-Kalmex-Workspace': ws})):
        response = httpx.post(url, json=params, headers={
            'apikey': s.anon_key, 'Authorization': 'Bearer ' + token, **headers})
        assert response.status_code in (401, 403), response.status_code
    response = httpx.post(url, json=params, headers={'apikey': s.anon_key, 'Authorization': 'Bearer ' + s.service_key})
    assert response.status_code == 200
    result = response.json()
    assert result['alive'] == [sid] and other.claims['session_id'] not in result['alive']
    assert all(r['person_id'] == owner.user_id and r['user_id'] == ws for r in result['marks'])
