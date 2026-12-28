"""Feature 1.4 with S10's model router: the daily model lists are a schedule of the job worker.

S10 (docs/MODEL-ROUTER.md, "S11"): the job kind `ai_model_lists` reads each AI provider's current models with the
business's own key (free list calls) and moves job types off retired models with a notice. Here three businesses:
one holds an Anthropic key, one an OpenAI key, one no AI key. The dispatcher queues the schedule for the two with
a key only (any one of the AI keys: `needs_any`), as essential work (never paused at the spending cap); the first
business is at its cap. The real job worker's code runs each job in its business's bound context (claimed as the
fair claim does, then `Worker.execute`), the providers are S10's fake (each provider's own list answer). Pass:
queued for exactly the two key holders, essential; both completed; each business read only its own provider's
list and stored it under its own business; nothing in the usage ledger (list calls are free); the business without
a key got no job and no list.

Report: docs/evidence/s11/test-1.4-ai-model-lists-schedule.json (with KALMEX_EVIDENCE_DIR).
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import psycopg
from psycopg.rows import dict_row

from db.tests.ai_router_fakes import FakeProviders
from db.tests.s11_evidence import write


def test_the_daily_model_lists_run_for_every_business_with_an_ai_key(app_stack):
    from services.background import worker as background
    from services.background.dispatcher import Dispatcher
    from services.background.schedules import SCHEDULES, kind_of
    from services.supabase_client import get_supabase, service_scope
    s = app_stack
    owner_a, with_anthropic = s.owner_with_workspace('Model lists: an Anthropic key')
    owner_o, with_openai = s.owner_with_workspace('Model lists: an OpenAI key')
    _, without = s.owner_with_workspace('Model lists: no AI key')
    for owner, ws, values in ((owner_a, with_anthropic, {'ANTHROPIC_API_KEY': 'fake-anthropic-key-for-tests'}),
                              (owner_o, with_openai, {'OPENAI_API_KEY': 'fake-openai-key-for-tests'})):
        r = s.call('PUT', '/workspace/connections', owner.token, ws, json={'values': values})
        assert r.status_code == 200, r.text
    businesses = (with_anthropic, with_openai, without)
    with service_scope('job:test'):
        get_supabase().rpc('kalmex_save_spend_cap', {'p_user': with_anthropic, 'p_cap': 0.01}).execute()
    schedule = next(x for x in SCHEDULES if x.key == 'ai_model_lists')
    assert schedule.enabled and schedule.essential and not schedule.outbound and not schedule.needs, schedule
    assert set(schedule.needs_any) == {'ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'GOOGLE_API_KEY'}, schedule

    # a moment inside the window (03:00 to 24:00) on each business's own clock
    base = datetime.now(timezone.utc).replace(minute=30, second=0, microsecond=0)
    now = next(m for m in (base + timedelta(hours=h) for h in range(48))
               if all(schedule.period(ws, m) for ws in businesses))

    async def tick():
        with service_scope('job:test'):
            return await Dispatcher(schedules=[schedule]).tick(now)
    ticked = asyncio.run(tick())
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.row_factory = dict_row
        queued = c.execute("select * from public.kalmex_jobs where schedule_key = 'ai_model_lists' "
                           "and user_id = any(%s::uuid[]) order by created_at", (list(businesses),)).fetchall()
        assert {str(j['user_id']) for j in queued} == {with_anthropic, with_openai}, queued
        assert all(j['essential'] and j['kind'] == kind_of(schedule) and j['status'] == 'waiting' for j in queued), queued

        # the job worker's own code runs each job: claimed as the fair claim does, then Worker.execute
        if not background.HANDLERS:
            background.register_builtin()
        w = background.Worker(worker_id='model-lists-test', dispatch=False, platform=False)
        fake = FakeProviders()
        ledger_before = c.execute('select count(*) as n from public.kalmex_usage_ledger where user_id = any(%s::uuid[])',
                                  (list(businesses),)).fetchone()['n']

        async def run_all():
            for job in queued:
                claimed = c.execute("update public.kalmex_jobs set status = 'working', worker_id = %s, claimed_at = now(), "
                                    'heartbeat_at = now(), updated_at = now(), attempt_count = attempt_count + 1 '
                                    'where id = %s returning *', (w.worker_id, job['id'])).fetchone()
                await w.execute({k: (str(v) if k in ('id', 'user_id') else v) for k, v in claimed.items()})
        with fake.installed():
            asyncio.run(run_all())
        done = c.execute("select user_id, status, result, failure_reason from public.kalmex_jobs where schedule_key = "
                         "'ai_model_lists' and user_id = any(%s::uuid[])", (list(businesses),)).fetchall()
        lists = c.execute('select user_id, provider, count(*) as models from public.ai_provider_models '
                          'where user_id = any(%s::uuid[]) group by 1, 2 order by 1, 2', (list(businesses),)).fetchall()
        ledger_after = c.execute('select count(*) as n from public.kalmex_usage_ledger where user_id = any(%s::uuid[])',
                                 (list(businesses),)).fetchone()['n']
    by_business = {str(r['user_id']): r for r in done}
    stored = {(str(r['user_id']), r['provider']): r['models'] for r in lists}
    name = {with_anthropic: 'anthropic key (at its spending cap)', with_openai: 'openai key', without: 'no AI key'}
    report = {
        'dispatcher_tick': ticked, 'at': now.isoformat(),
        'queued_for': sorted(name[str(j['user_id'])] for j in queued),
        'essential': all(j['essential'] for j in queued),
        'jobs': {name[k]: {'status': v['status'], 'result': v['result'], 'failure': v['failure_reason']}
                 for k, v in by_business.items()},
        'model_lists_stored': {f'{name[k]}: {p}': n for (k, p), n in stored.items()},
        'list_calls_at_the_providers': sorted(fake.list_calls),
        'usage_ledger_rows_added': ledger_after - ledger_before,
    }
    write('test-1.4-ai-model-lists-schedule.json', report)
    assert all(v['status'] == 'completed' for v in by_business.values()), report
    assert set(stored) == {(with_anthropic, 'anthropic'), (with_openai, 'openai')}, report
    assert all(n > 0 for n in stored.values()), report
    assert set(fake.list_calls) == {'anthropic', 'openai'}, report
    assert by_business[with_anthropic]['result']['providers'] == {'anthropic': True}, report
    assert by_business[with_openai]['result']['providers'] == {'openai': True}, report
    assert ledger_after == ledger_before, report
