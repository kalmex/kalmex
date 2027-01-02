"""Job kinds the job worker tests give the real job worker (`python worker.py --plugin db.tests.job_worker_kinds`).

Tests only: production never loads this module. Every kind talks to the test's own fake provider
(KALMEX_FAKE_PROVIDER_URL), a small HTTP server in the test process that counts every call.

  test:outside_call     some work, ONE call outside with the job's own id as its key (the provider does a key once,
                        however often it is asked), more work; a refusal of the provider fails the attempt
  test:sleep            sleeps context.seconds (fair-share test)
  test:cross_workspace  a job of business A that tries to read and change business B's rows, files and
                        functions; it records what came back (isolation test 5)
  schedule:test_every_minute   a schedule's job: records that it ran (downtime test)
"""
from __future__ import annotations

import asyncio
import os
import random
import uuid

import httpx


from services.background import worker

FAKE = os.getenv('KALMEX_FAKE_PROVIDER_URL', 'http://127.0.0.1:9')


async def _post(path, body):
    async with httpx.AsyncClient(timeout=10) as c:
        return await c.post(FAKE + path, json=body)


async def outside_call_job(job):
    ctx = job.get('context') or {}
    await asyncio.sleep(random.uniform(*ctx.get('before', (0.1, 0.6))))
    r = await _post('/send', {'key': f"test:{job['id']}", 'job': job['id'], 'delay': ctx.get('provider_delay', 0)})
    if r.status_code >= 500:
        raise RuntimeError(f'fake provider answered {r.status_code}')
    r.raise_for_status()
    await asyncio.sleep(random.uniform(*ctx.get('after', (0.05, 0.3))))
    return {'receipt': r.json()}


async def sleep_job(job):
    await asyncio.sleep(float((job.get('context') or {}).get('seconds', 0.3)))
    return {'slept': True}


async def every_minute_job(job):
    await _post('/ran', {'job': job['id'], 'period': job.get('period'), 'workspace': job['user_id']})
    return {'ran': True}


async def cross_workspace_job(job):
    """Business A's job, given business B's ids: every attempt to reach B is recorded with its outcome."""
    from services.supabase_client import get_supabase, service_client
    from services.background.job_client import WorkspaceMismatch
    ctx = job.get('context') or {}
    other, mine = ctx['other'], job['user_id']
    db = get_supabase()
    tried = []

    async def attempt(name, fn):
        try:
            value = await asyncio.to_thread(fn)
            rows = value.data if hasattr(value, 'data') else value
            n = len(rows) if isinstance(rows, list) else (0 if rows in (None, {}, [], '') else 1)
            tried.append({'try': name, 'outcome': 'answered', 'rows': n})
        except WorkspaceMismatch:
            tried.append({'try': name, 'outcome': 'refused by the job client', 'rows': 0})
        except Exception as exc:  # noqa: BLE001 - the database's refusal
            tried.append({'try': name, 'outcome': 'refused: ' + type(exc).__name__, 'rows': 0})

    for table in ('tasks', 'kalmex_customers', 'kalmex_jobs'):
        await attempt(f'read {table} of B', lambda t=table: db.table(t).select('*').eq('user_id', other).execute())
        await attempt(f'read {table}, any business', lambda t=table: db.table(t).select('user_id').neq('user_id', mine).execute())
    await attempt("read B's task by id", lambda: db.table('tasks').select('*').eq('id', ctx['b_task']).execute())
    await attempt("update B's task", lambda: db.table('tasks').update({'title': 'changed by A'}).eq('id', ctx['b_task']).execute())
    await attempt("move B's task to A", lambda: db.table('tasks').update({'user_id': mine}).eq('id', ctx['b_task']).execute())
    await attempt("delete B's task", lambda: db.table('tasks').delete().eq('id', ctx['b_task']).execute())
    await attempt('insert a task into B', lambda: db.table('tasks').insert({
        'id': str(uuid.uuid4()), 'user_id': other, 'title': 'planted by A'}).execute())
    await attempt("upsert over B's task id", lambda: db.table('tasks').upsert({
        'id': ctx['b_task'], 'user_id': mine, 'title': 'taken by A'}).execute())
    await attempt('call a function for B', lambda: db.rpc('kalmex_save_spend_cap', {
        'p_user': other, 'p_cap': 1}).execute())
    await attempt("read B's workspace row", lambda: db.table('workspaces').select('*').eq('id', other).execute())
    await attempt("read B's members", lambda: db.table('workspace_members').select('*').eq('workspace_id', other).execute())
    await attempt('the service key directly', lambda: service_client().table('tasks').select('*').eq('user_id', other).execute())
    await attempt("download B's file", lambda: db.storage.from_('kalmex-work-private').download(f'sources/{other}/a.txt'))
    await attempt('account administration', lambda: db.auth.admin.list_users())
    own = await asyncio.to_thread(lambda: db.table('tasks').select('id').execute().data or [])
    return {'tried': tried, 'own_tasks_seen': len(own)}


async def metered_job(job):
    """One paid model call (to the fake provider, metered like a real one): context.pad bytes of prompt."""
    ctx = job.get('context') or {}
    body = {'model': ctx.get('model', 'claude-opus-5-5'), 'max_tokens': int(ctx.get('max_tokens', 2000)),
            'messages': [{'role': 'user', 'content': 'x' * int(ctx.get('pad', 100000))}],
            'kalmex_test': {'out': int(ctx.get('out', 2000))}}
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(FAKE + '/v1/messages', json=body)
    r.raise_for_status()
    return {'usage': r.json().get('usage')}


# the test kinds' entry in the job kind table (services/background/job_fields.json):
# routines of the test's own, queued by the test with no author; the worker refuses a kind with no entry
from services.background import job_fields  # noqa: E402
job_fields.KINDS.setdefault('test:*', {'runs_as': 'nobody', 'pointers': {}, 'values': []})

worker.register('test:outside_call', outside_call_job)
worker.register('test:metered', metered_job)
worker.register('test:metered_essential', metered_job)
worker.register('test:sleep', sleep_job)
worker.register('test:cross_workspace', cross_workspace_job)
worker.register('schedule:test_every_minute', every_minute_job)
