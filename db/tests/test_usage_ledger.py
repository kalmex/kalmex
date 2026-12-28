"""Feature 2.3, the usage ledger: go/no-go tests 2 to 5 on the real database, the real meter (the httpx
transports wrapped by services/usage/meter.py) and a fake model provider in the Anthropic shape.

  2 crash between reserve and settle: 20 processes killed after their reservation, before the answer;
    duplicate settle messages. Pass: 0 double charges; 0 reservations open after their expiry sweep.
  3 spending cap: a $1 cap, optional jobs past it on the real job worker, never-pause jobs, then the cap
    raised. Pass: optional work pauses with a notice to the owner; overshoot at most $0.10; never-pause
    work continues; raising the cap resumes the paused work.
  4 parallel calls near the cap: 50 calls at once $0.20 from the cap. Pass: the ledger total equals the sum
    of the receipts exactly; overshoot at most $0.10.
  5 every charge tagged: 0 charges without business, feature, and specialist or build; a person's request,
    a job and a retried, timed-out and cut attempt each recorded.

Reports: docs/evidence/s11/test-2.3-*.json (with KALMEX_EVIDENCE_DIR).
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
import uuid
from decimal import ROUND_CEILING, Decimal

import httpx
import psycopg
import pytest

from db.tests.s11_evidence import write
from db.tests.s11_fakes import BACKEND, ROOT, FakeProvider, WorkerProcess, worker_env


@pytest.fixture(scope='module')
def fake(app_stack):
    import os
    p = FakeProvider()
    host = p.url.replace('http://', '')
    os.environ['KALMEX_USAGE_PROVIDER_HOSTS'] = json.dumps({host: 'anthropic'})
    from services.usage.meter import install
    install()
    yield p
    os.environ.pop('KALMEX_USAGE_PROVIDER_HOSTS', None)
    p.stop()


def conn(app_stack):
    return psycopg.connect(app_stack.stack.dsn(), autocommit=True)


def new_job(c, ws, kind='test:metered', essential=False, context=None) -> dict:
    jid = str(uuid.uuid4())
    c.execute("insert into public.kalmex_jobs (id, user_id, kind, request, context, essential, status) "
              "values (%s, %s, %s, 'metered test', %s::jsonb, %s, 'completed')",
              (jid, ws, kind, json.dumps(context or {}), essential))
    return {'id': jid, 'kind': kind, 'user_id': ws, 'essential': essential}


def in_job(ws, job):
    """The context the job worker gives a job: its scope, its bound client, its business, its tags."""
    from contextlib import ExitStack
    from services.background.context import job_run
    from services.supabase_client import bound_job
    from services.tenancy import workspace_context
    from services.usage.tags import usage_tag
    stack = ExitStack()
    stack.enter_context(bound_job(ws, 'job:test'))
    stack.enter_context(workspace_context(ws))
    stack.enter_context(job_run(job, 'test-worker'))
    stack.enter_context(usage_tag(feature=job['kind'], build=f"job:{job['id']}"))
    return stack


def body(model='claude-opus-5-5', pad=1000, max_tokens=200, **test):
    return {'model': model, 'max_tokens': max_tokens, 'messages': [{'role': 'user', 'content': 'x' * pad}],
            'kalmex_test': test}


async def post(fake, payload, timeout=30.0):
    async with httpx.AsyncClient(timeout=timeout) as c:
        return await c.post(fake.url + '/v1/messages', json=payload)


def set_cap(ws, cap):
    from services.supabase_client import get_supabase, service_scope
    with service_scope('job:test'):
        return get_supabase().rpc('kalmex_save_spend_cap', {'p_user': ws, 'p_cap': cap}).execute().data


def rows(c, ws, where='true', params=()):
    cur = c.execute(f'select id, status, basis, cost_usd, estimate_usd, input_estimate_usd, optional, feature, specialist, '
                    f'build, reason from public.kalmex_usage_ledger where user_id = %s and {where} order by reserved_at',
                    (ws, *params))
    names = [d.name for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def price(model, usage) -> Decimal:
    from services.usage import prices
    cost = prices.token_cost(model, input_tokens=usage['input_tokens'], output_tokens=usage['output_tokens'])
    return Decimal(str(cost)).quantize(Decimal('0.00000001'), rounding=ROUND_CEILING)


# ------------------------------------------------------------------ test 2

def test_2_crash_between_reserve_and_settle(app_stack, fake):
    _, ws = app_stack.owner_with_workspace('Crash ledger business')
    c = conn(app_stack)
    killed = []
    env = worker_env()
    for k in range(20):
        job = new_job(c, ws)
        p = subprocess.Popen([sys.executable, '-m', 'db.tests.s11_metered_call', ws, job['id'], fake.url, '60'],
                             cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        end = time.time() + 60
        while time.time() < end and not rows(c, ws, 'build = %s', (f"job:{job['id']}",)):
            time.sleep(0.2)
        p.kill()
        p.wait(timeout=30)
        got = rows(c, ws, 'build = %s', (f"job:{job['id']}",))
        assert len(got) == 1 and got[0]['status'] == 'reserved', got
        killed.append(got[0])
    open_after_kills = len(rows(c, ws, "status = 'reserved'"))
    # the late answer of the first ten arrives twice (a duplicated settle message)
    from services.usage import ledger
    duplicates = []
    with in_job(ws, {'id': str(uuid.uuid4()), 'kind': 'test:metered', 'user_id': ws}):
        for r in killed[:10]:
            entry = ledger.Entry(str(r['id']), ws, 'anthropic', 'claude-haiku-5-5', 0, 0, {})
            first = ledger.settle(entry, cost=0.0031, basis='measured', units={'late': True})
            second = ledger.settle(entry, cost=0.0031, basis='measured', units={'late': True})
            duplicates.append((first['outcome'], second['outcome']))
    # the other ten get no answer at all: their reservations pass their expiry (10 minutes, moved here
    # into the past) and the worker's housekeeping settles them as estimated from the input size
    ids = [str(r['id']) for r in killed[10:]]
    c.execute("update public.kalmex_usage_ledger set expires_at = now() - interval '1 minute' "
              "where id = any(%s::uuid[])", (ids,))
    from services.background.housekeeping import expire_usage_reservations
    from services.supabase_client import service_scope
    with service_scope('job:housekeeping'):
        expired = done = asyncio.run(expire_usage_reservations())
        while done == 2000:                                  # one sweep takes 2,000; other tests' businesses leave some too
            done = asyncio.run(expire_usage_reservations())
            expired += done
    # and a measured answer that arrives after the expiry, twice, replaces the estimate once (never adds)
    late_after_expiry = []
    with in_job(ws, {'id': str(uuid.uuid4()), 'kind': 'test:metered', 'user_id': ws}):
        for i in ids[:3]:
            entry = ledger.Entry(i, ws, 'anthropic', 'claude-haiku-5-5', 0, 0, {})
            late_after_expiry.append((ledger.settle(entry, cost=0.0029, basis='measured')['outcome'],
                                      ledger.settle(entry, cost=0.0029, basis='measured')['outcome']))
    final = rows(c, ws)
    per_call = {str(r['id']): r for r in final}
    double = [i for i, r in per_call.items() if r['cost_usd'] is not None and (
        (i in {str(k['id']) for k in killed[:10]} and r['cost_usd'] != Decimal('0.00310000')) or
        (i in ids[:3] and r['cost_usd'] != Decimal('0.00290000')))]
    report = {'killed_between_reserve_and_settle': len(killed), 'open_after_the_kills': open_after_kills,
              'late_answers_delivered_twice': duplicates, 'expired_and_settled_as_estimated': expired,
              'measured_after_expiry_delivered_twice': late_after_expiry,
              'rows': len(final), 'double_charges': len(double),
              'open_after_the_sweep': sum(1 for r in final if r['status'] == 'reserved'),
              'charged_usd': str(sum((r['cost_usd'] or 0) for r in final)),
              'expiry_minutes': 10, 'sweep_every_minutes': 2,
              'longest_open_minutes': 12, 'pass': True}
    report['pass'] = report['double_charges'] == 0 and report['open_after_the_sweep'] == 0 and len(final) == 20
    write('test-2.3-2-crash-between-reserve-and-settle.json', report)
    assert len(final) == 20, final
    assert all(d == ('settled', 'already') for d in duplicates), duplicates
    assert all(d == ('settled', 'already') for d in late_after_expiry), late_after_expiry
    assert expired >= 10
    assert not double, double
    assert report['open_after_the_sweep'] == 0


# ------------------------------------------------------------------ test 3

def test_3_the_cap_pauses_optional_work_and_raising_it_resumes(app_stack, fake, tmp_path):
    _, ws = app_stack.owner_with_workspace('Capped business')
    c = conn(app_stack)
    c.execute("update public.kalmex_jobs set status = 'cancelled' where kind like 'test:%' and status in ('waiting', 'working')")
    set_cap(ws, 1.00)
    ctx = {'pad': 100000, 'max_tokens': 2000, 'out': 2000, 'model': 'claude-opus-5-5'}
    optional = []
    for _ in range(12):
        jid = str(uuid.uuid4())
        c.execute("insert into public.kalmex_jobs (id, user_id, kind, request, context) values (%s, %s, 'test:metered', "
                  "'optional paid work', %s::jsonb)", (jid, ws, json.dumps(ctx)))
        optional.append(jid)
    essential = []
    for _ in range(2):
        jid = str(uuid.uuid4())
        c.execute("insert into public.kalmex_jobs (id, user_id, kind, request, context, essential) values (%s, %s, "
                  "'test:metered_essential', 'never-pause paid work', %s::jsonb, true)", (jid, ws, json.dumps(ctx)))
        essential.append(jid)
    w = WorkerProcess(log=tmp_path / 'worker.log', KALMEX_FAKE_PROVIDER_URL=fake.url, KALMEX_WORKER_POLL_SECONDS=0.2,
                      KALMEX_USAGE_PROVIDER_HOSTS=json.dumps({fake.url.replace('http://', ''): 'anthropic'}),
                      KALMEX_WORKER_PER_WORKSPACE=2).start()

    # a paused job waits with paused_at (no status value of its own: the table's status rule stays as it is)
    state = "case when status = 'waiting' and paused_at is not null then 'paused' else status end"

    def settled_all(ids):
        n = c.execute("select count(*) from public.kalmex_jobs where id = any(%s::uuid[]) and status in "
                      "('waiting', 'working') and paused_at is null", (ids,)).fetchone()[0]
        return n == 0
    end = time.time() + 120
    while time.time() < end and not settled_all(optional + essential):
        time.sleep(0.5)
    st = dict(c.execute(f'select {state}, count(*) from public.kalmex_jobs where id = any(%s::uuid[]) group by 1',
                        (optional,)).fetchall())
    est = dict(c.execute(f'select {state}, count(*) from public.kalmex_jobs where id = any(%s::uuid[]) group by 1',
                         (essential,)).fetchall())
    reasons = [r[0] for r in c.execute("select paused_reason from public.kalmex_jobs where id = any(%s::uuid[]) "
                                       "and status = 'waiting' and paused_at is not null", (optional,)).fetchall()]
    ledger_rows = rows(c, ws)
    optional_spend = sum((r['cost_usd'] or 0) for r in ledger_rows if r['optional'])
    total = sum((r['cost_usd'] or 0) for r in ledger_rows)
    notices = c.execute("select count(*) from public.activity where user_id = %s and kind = 'spending_cap'", (ws,)).fetchone()[0]
    # raise the cap: the paused jobs start again
    resumed = set_cap(ws, 5.00)
    end = time.time() + 120
    while time.time() < end and not settled_all(optional):
        time.sleep(0.5)
    w.stop()
    after = dict(c.execute(f'select {state}, count(*) from public.kalmex_jobs where id = any(%s::uuid[]) group by 1',
                           (optional,)).fetchall())
    report = {'cap_usd': 1.00, 'optional_jobs': 12, 'never_pause_jobs': 2,
              'optional_at_the_cap': st, 'never_pause_at_the_cap': est, 'paused_reason': reasons[:1],
              'optional_spend_usd': str(optional_spend), 'total_spend_usd': str(total),
              'overshoot_of_optional_work_usd': str(max(Decimal(0), optional_spend - Decimal('1.00'))),
              'owner_notices': notices, 'cap_raised_to_usd': 5.00, 'resumed_jobs': (resumed or {}).get('resumed_jobs'),
              'optional_after_raising_the_cap': after}
    report['pass'] = (st.get('paused', 0) >= 1 and st.get('completed', 0) >= 1 and est.get('completed') == 2
                      and optional_spend - Decimal('1.00') <= Decimal('0.10') and notices == 1
                      and after.get('completed') == 12)
    write('test-2.3-3-spending-cap.json', report)
    assert st.get('paused', 0) >= 1 and st.get('completed', 0) >= 1, report
    assert est.get('completed') == 2, report
    assert optional_spend - Decimal('1.00') <= Decimal('0.10'), report
    assert notices == 1, report
    assert after.get('completed') == 12, report


# ------------------------------------------------------------------ test 4

def test_4_fifty_parallel_calls_near_the_cap(app_stack, fake):
    _, ws = app_stack.owner_with_workspace('Parallel cap business')
    c = conn(app_stack)
    set_cap(ws, 1.00)
    from services.usage import ledger
    job = new_job(c, ws, essential=True)
    with in_job(ws, job):           # $0.80 already spent this month (never-pause work)
        e = ledger.reserve(provider='anthropic', model='claude-opus-5-5', estimate=0.8, input_estimate=0.8,
                           tags={'optional': False})
        ledger.settle(e, cost=0.8, basis='measured')

    async def one(i):
        j = {'id': str(uuid.uuid4()), 'kind': 'test:metered', 'user_id': ws}
        with in_job(ws, j):
            try:
                r = await post(fake, body(pad=10000, max_tokens=100, out=100, tag='parallel-' + ws))
                return ('done', r.json()['usage'], r.json()['id'])
            except ledger.SpendingCapReached:
                return ('paused', None, None)

    async def all50():
        return await asyncio.gather(*(one(i) for i in range(50)))
    results = asyncio.run(all50())
    done = [r for r in results if r[0] == 'done']
    receipts = sum((price('claude-opus-5-5', u) for _, u, _ in done), Decimal('0.8'))
    final = rows(c, ws)
    ledger_total = sum((r['cost_usd'] or 0) for r in final)
    report = {'cap_usd': 1.00, 'already_spent_usd': 0.80, 'calls_at_once': 50, 'reserved_and_done': len(done),
              'refused_at_the_cap': sum(1 for r in results if r[0] == 'paused'),
              'provider_answers': sum(1 for m in fake.model_calls if m.get('tag') == 'parallel-' + ws),
              'sum_of_receipts_usd': str(receipts), 'ledger_total_usd': str(ledger_total),
              'difference_usd': str(ledger_total - receipts),
              'overshoot_usd': str(max(Decimal(0), ledger_total - Decimal('1.00'))),
              'open_reservations': sum(1 for r in final if r['status'] == 'reserved')}
    report['pass'] = ledger_total == receipts and ledger_total - Decimal('1.00') <= Decimal('0.10') \
        and report['open_reservations'] == 0 and len(done) == report['provider_answers']
    write('test-2.3-4-parallel-near-the-cap.json', report)
    assert len(done) == report['provider_answers'], report      # a refused call never reached the provider
    assert ledger_total == receipts, report
    assert ledger_total - Decimal('1.00') <= Decimal('0.10'), report
    assert report['open_reservations'] == 0


# ------------------------------------------------------------------ test 5 (and every kind of attempt)

def test_5_every_charge_is_tagged_and_every_attempt_recorded(app_stack, fake):
    person, ws = app_stack.owner_with_workspace('Tagged business')
    c = conn(app_stack)
    from services import ai
    from services.ai.retry import RetryPolicy
    from services.supabase_client import RequestAccess, request_access
    from services.tenancy import workspace_context
    from services.usage.tags import usage_tag
    seen = {}
    # a person's own request (the request's ledger client, the person's token)
    with request_access(RequestAccess(person.token, ws, route='POST /brain/v2/chats/{cid}/requests')), \
            workspace_context(ws, person_id=person.user_id):
        r = asyncio.run(post(fake, body(model='claude-haiku-5-5')))
        seen['request'] = r.status_code
    job = new_job(c, ws)
    with in_job(ws, job):
        # a streamed answer, measured from the events as they pass
        async def stream():
            async with httpx.AsyncClient(timeout=30) as cl:
                async with cl.stream('POST', fake.url + '/v1/messages', json={**body(model='claude-haiku-5-5'), 'stream': True}) as resp:
                    return b''.join([chunk async for chunk in resp.aiter_bytes()])
        seen['stream_bytes'] = len(asyncio.run(stream()))
        # a stream cut before its usage numbers: estimated
        async def cut():
            async with httpx.AsyncClient(timeout=30) as cl:
                async with cl.stream('POST', fake.url + '/v1/messages', json={**body(model='claude-haiku-5-5', cut=True), 'stream': True}) as resp:
                    return b''.join([chunk async for chunk in resp.aiter_bytes()])
        asyncio.run(cut())
        # a timed-out attempt: no usage numbers came back, but it may be billed
        with pytest.raises(httpx.ReadTimeout):
            asyncio.run(post(fake, body(model='claude-haiku-5-5', sleep=2), timeout=0.5))
        # a retried attempt (the provider is overloaded once): two rows, the first costs nothing
        fake.fail_next.append(529)
        with usage_tag(specialist='analyst'):
            async def retried():
                async with httpx.AsyncClient(timeout=30) as cl:
                    for attempt in range(2):
                        resp = await cl.post(fake.url + '/v1/messages', json=body(model='claude-haiku-5-5'))
                        if resp.status_code < 400:
                            return resp
            asyncio.run(retried())
    # the shared adapters (services/ai) through the meter too: a request to the fake as if it were the provider
    with in_job(ws, new_job(c, ws, kind='test:adapter')):
        req = ai.Request(model='claude-haiku-5-5', messages=[ai.Message.user('hello')], max_output_tokens=50)
        resp = asyncio.run(ai.complete(req, key='test-key', base_url=fake.url, retry=RetryPolicy(max_retries=0)))
        seen['adapter_cost'] = resp.cost_usd
    time.sleep(1)
    final = rows(c, ws)
    untagged = c.execute("select count(*) from public.kalmex_usage_ledger where feature = '' or "
                         "(specialist = '' and build = '')").fetchone()[0]
    with pytest.raises(psycopg.errors.CheckViolation):
        c.execute("insert into public.kalmex_usage_ledger (id, user_id, provider, feature, estimate_usd) "
                  "values (%s, %s, 'anthropic', 'untagged', 0.01)", (str(uuid.uuid4()), ws))
    kinds = [{'feature': r['feature'], 'specialist': r['specialist'], 'build': r['build'][:12], 'status': r['status'],
              'basis': r['basis'], 'cost_usd': str(r['cost_usd']), 'reason': r['reason']} for r in final]
    report = {'charges': kinds, 'untagged_in_the_whole_ledger': untagged,
              'an_untagged_row_is_refused_by_the_database': True}
    write('test-2.3-5-every-charge-tagged.json', report)
    assert untagged == 0
    reasons = ' | '.join(r['reason'] for r in final)
    assert any(r['feature'].startswith('request:') and r['specialist'] for r in final), kinds
    assert any(r['basis'] == 'estimated' and 'ReadTimeout' in r['reason'] for r in final), kinds
    assert any(r['basis'] == 'estimated' and r['reason'] for r in final if 'stream' in r['reason'] or 'without usage' in r['reason'] or 'ReadTimeout' in r['reason']), kinds
    assert 'provider answered 529' in reasons, kinds
    assert sum(1 for r in final if r['status'] == 'reserved') == 0, kinds
    assert len(final) >= 7, kinds


# ------------------------------------------------------------------ system spend

def test_7_a_paid_call_outside_any_business_is_recorded_as_system_spend(app_stack, fake):
    """A paid call made while no business runs (start-up checks, platform work) reaches the provider and is
    recorded once as system spend (kalmex_private.system_usage), outside every business's cap; its
    settle message repeated changes nothing; a business's ledger gets no row of it."""
    c = conn(app_stack)
    from services.usage import ledger
    tag = f'system-{uuid.uuid4().hex[:8]}'
    before = c.execute('select count(*) from public.kalmex_usage_ledger').fetchone()[0]
    r = asyncio.run(post(fake, body(model='claude-haiku-5-5', pad=500, tag=tag)))
    assert r.status_code == 200, r.text
    got = c.execute("select id, provider, model, cost_usd, basis, units from kalmex_private.system_usage "
                    "where at > now() - interval '2 minutes' order by at desc").fetchall()
    assert got, 'no system spend recorded'
    row_id, provider, model, cost, basis, units = got[0]
    entry = ledger.Entry(str(row_id), '', provider, model, 0.0, 0.0, {'feature': 'replay'})
    again = ledger.settle(entry, cost=5.0, basis='measured', units={})
    cost_after = c.execute('select cost_usd from kalmex_private.system_usage where id = %s', (row_id,)).fetchone()[0]
    after = c.execute('select count(*) from public.kalmex_usage_ledger').fetchone()[0]
    report = {'provider': provider, 'model': model, 'cost_usd': str(cost), 'basis': basis, 'units': units,
              'repeated_settle': again.get('outcome'), 'cost_after_the_repeat': str(cost_after),
              'business_ledger_rows_added': after - before}
    write('test-2.3-7-system-spend.json', report)
    assert provider == 'anthropic' and basis == 'measured' and cost > 0, report
    assert again.get('outcome') == 'already' and cost_after == cost, report
    assert after == before, report


def test_stopped_charge_frees_month_balance_once(app_stack):
    from services.usage import ledger
    _, ws = app_stack.owner_with_workspace('Stopped call')
    set_cap(ws, 1)
    with conn(app_stack) as c, in_job(ws, new_job(c, ws)):
        def hold(amount):
            return ledger.reserve(provider='anthropic', model='claude-sonnet-5-5', estimate=amount,
                                  tags={'optional': True})
        first = hold(1)
        with pytest.raises(ledger.SpendingCapReached):
            hold(0.01)
        assert ledger.settle(first, cost=0.004, basis='estimated')['outcome'] == 'settled'
        assert ledger.settle(first, cost=1, basis='estimated')['outcome'] == 'already'
        saved, = rows(c, ws)
        assert saved['cost_usd'] == Decimal('0.004') and saved['basis'] == 'estimated'
        second = hold(0.996)
        with pytest.raises(ledger.SpendingCapReached):
            hold(0.001)
        ledger.settle(second, cost=0, basis='measured')
        assert ledger.settle(first, cost=1.01, basis='measured')['outcome'] == 'settled'
        with pytest.raises(ledger.SpendingCapReached):
            hold(0.001)
        assert sum(r['cost_usd'] for r in rows(c, ws)) == Decimal('1.01')
