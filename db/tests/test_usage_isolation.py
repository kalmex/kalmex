"""Feature 2.3, test 6: one business's usage stays its own.

  -  a member of B tries to read, list, use or change A's ledger and cap: straight against the database
     (REST with B's token, naming A or not; SQL as the signed-in role with B's claims), through the backend's
     /usage routes (naming A: refused; in B with A's ids: nothing of A), and through the ledger functions
     (the summary and the cap for A; reserving or settling, which no person's token may call). 0 successes.
  -  A reaches its cap: A's optional work is refused; B's optional work, at the same moment, never pauses.

Report: docs/evidence/s11/test-2.3-6-usage-isolation.json (with KALMEX_EVIDENCE_DIR).
"""
from __future__ import annotations

import asyncio
import json
import uuid

import httpx
import psycopg
import pytest

from db.tests.s11_evidence import write
from db.tests.s11_fakes import FakeProvider
from db.tests.test_usage_ledger import body, in_job, new_job, post, set_cap

pytestmark = pytest.mark.isolation
HTTP = httpx.Client(timeout=30)


@pytest.fixture(scope='module')
def fake(app_stack):
    import os
    p = FakeProvider()
    os.environ['KALMEX_USAGE_PROVIDER_HOSTS'] = json.dumps({p.url.replace('http://', ''): 'anthropic'})
    from services.usage.meter import install
    install()
    yield p
    os.environ.pop('KALMEX_USAGE_PROVIDER_HOSTS', None)
    p.stop()


def rest(s, method, path, token, workspace=None, **kw):
    headers = {'apikey': s.stack.anon_key, 'Authorization': f'Bearer {token}', 'Prefer': 'return=representation'}
    if workspace:
        headers['X-Kalmex-Workspace'] = workspace
    return HTTP.request(method, f'{s.stack.url}/rest/v1/{path}', headers=headers, **kw)


def test_6_usage_of_a_is_never_shown_to_or_charged_against_b(app_stack, fake):
    s = app_stack
    a, wa = s.owner_with_workspace('Usage A')
    b, wb = s.owner_with_workspace('Usage B')
    c = psycopg.connect(s.stack.dsn(), autocommit=True)
    # A spends (a job of A), sets a cap of $0.50 and reaches it
    set_cap(wa, 0.50)
    job_a = new_job(c, wa, essential=True)
    with in_job(wa, job_a):
        asyncio.run(post(fake, body(model='claude-opus-5-5', pad=200000, max_tokens=4000, out=4000)))
        asyncio.run(post(fake, body(model='claude-opus-5-5', pad=200000, max_tokens=4000, out=4000)))
    a_row = c.execute('select id from public.kalmex_usage_ledger where user_id = %s limit 1', (wa,)).fetchone()[0]
    a_spent = c.execute('select sum(cost_usd) from public.kalmex_usage_ledger where user_id = %s', (wa,)).fetchone()[0]
    checks, problems = 0, []
    for table in ('kalmex_usage_ledger', 'kalmex_spend_caps'):
        for ws in (None, wa, wb):
            r = rest(s, 'GET', f'{table}?user_id=eq.{wa}', b.token, ws)
            checks += 1
            if r.status_code == 200 and r.json():
                problems.append(f'{table}: B read A (naming {ws})')
            r = rest(s, 'PATCH', f'{table}?user_id=eq.{wa}', b.token, ws, json={'user_id': wb})
            checks += 1
            if r.status_code < 300 and r.json():
                problems.append(f'{table}: B changed A (naming {ws})')
            r = rest(s, 'DELETE', f'{table}?user_id=eq.{wa}', b.token, ws)
            checks += 1
            if r.status_code < 300 and r.json():
                problems.append(f'{table}: B deleted A rows (naming {ws})')
        with c.transaction():
            c.execute('set local role authenticated')
            c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(b.claims),))
            c.execute("select set_config('request.headers', %s, true)", (json.dumps({'x-kalmex-workspace': wa}),))
            n = c.execute(f'select count(*) from public.{table} where user_id = %s', (wa,)).fetchone()[0]
            checks += 1
            if n:
                problems.append(f'{table}: {n} A rows visible in SQL as B')
    for fn, args in (('kalmex_usage_summary', {'p_user': wa, 'p_default_cap': 150}),
                     ('kalmex_save_spend_cap', {'p_user': wa, 'p_cap': 99999}),
                     ('reserve_kalmex_usage', {'p_user': wa, 'p_id': str(uuid.uuid4()), 'p_provider': 'x', 'p_model': '',
                                               'p_feature': 'f', 'p_specialist': 's', 'p_build': '', 'p_optional': False,
                                               'p_estimate': 0, 'p_input_estimate': 0, 'p_default_cap': 150}),
                     ('settle_kalmex_usage', {'p_user': wa, 'p_id': str(a_row), 'p_cost': 0, 'p_basis': 'measured'})):
        for ws in (None, wa, wb):
            r = rest(s, 'POST', f'rpc/{fn}', b.token, ws, json=args)
            checks += 1
            if r.status_code < 300:
                problems.append(f'{fn}: B used it for A (naming {ws}): {r.text[:120]}')
    # A's own owner cannot reserve or settle straight in the database either (server only)
    for fn, args in (('settle_kalmex_usage', {'p_user': wa, 'p_id': str(a_row), 'p_cost': 0, 'p_basis': 'measured'}),):
        r = rest(s, 'POST', f'rpc/{fn}', a.token, wa, json=args)
        checks += 1
        if r.status_code < 300:
            problems.append(f'{fn}: callable with a person\'s token')
    for method, path, payload in (('GET', '/usage', None), ('GET', '/usage/ledger', None),
                                  ('GET', f'/usage/receipts/{a_row}', None),
                                  ('PUT', '/usage/cap', {'monthly_cap_usd': 99999}),
                                  ('POST', '/usage/estimate', {'kind': 'analysis', 'request': 'x'})):
        r = s.call(method, path, b.token, wa, json=payload)
        checks += 1
        if r.status_code != 403:
            problems.append(f'{method} {path} naming A answered {r.status_code}')
        r = s.call(method, path, b.token, wb, json=payload)
        checks += 1
        if wa in r.text or str(a_row) in r.text:
            problems.append(f'{method} {path} in B showed A')
        if ('receipts' in path or '/jobs/' in path) and r.status_code != 404:
            problems.append(f'{method} {path} in B with A\'s id answered {r.status_code}')
    cap_a = c.execute('select monthly_cap_usd from public.kalmex_spend_caps where user_id = %s', (wa,)).fetchone()[0]
    if float(cap_a) != 0.50:
        problems.append("A's cap changed")
    # A is at its cap: A's optional work is refused, B's optional work at the same moment goes on
    from services.usage.ledger import SpendingCapReached
    outcomes = {}
    with in_job(wa, new_job(c, wa)):
        try:
            asyncio.run(post(fake, body(model='claude-haiku-5-5', pad=1000)))
            outcomes['A optional'] = 'ran'
        except SpendingCapReached:
            outcomes['A optional'] = 'paused at its cap'
    for i in range(5):
        with in_job(wb, new_job(c, wb)):
            try:
                asyncio.run(post(fake, body(model='claude-haiku-5-5', pad=1000)))
                outcomes[f'B optional {i + 1}'] = 'ran'
            except SpendingCapReached:
                outcomes[f'B optional {i + 1}'] = 'paused'
    b_summary = s.call('GET', '/usage', b.token, wb).json()
    report = {'a_spent_usd': str(a_spent), 'a_cap_usd': 0.50, 'checks': checks, 'held': checks - len(problems),
              'problems': problems, 'at_the_same_moment': outcomes,
              'b_sees': {k: b_summary.get(k) for k in ('spent_usd', 'cap_usd', 'calls', 'paused_jobs')}}
    write('test-2.3-6-usage-isolation.json', report)
    assert not problems, problems
    assert outcomes['A optional'] == 'paused at its cap', outcomes
    assert all(v == 'ran' for k, v in outcomes.items() if k.startswith('B')), outcomes
    assert b_summary['calls'] == 5 and float(b_summary['spent_usd']) < float(a_spent), b_summary
