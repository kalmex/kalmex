"""Feature 2.3 with S10's model router: every model call lands in the usage ledger with its job type and model.

The router (services/ai/router.py) runs every call inside usage_tag(feature=..., specialist='model_router:<job
type>'); the usage meter (services/usage/meter.py) reserves and settles each attempt. Here a business with keys
asks the router (router.run on the model its caller gave, S10 - MODEL-SELECTOR-M3) for both kinds it serves (search
and pictures), on each provider, and once a provider refuses; the provider is S10's fake
(db/tests/ai_router_fakes.py, each provider's own answer shape) behind the REAL metered transport: the backend's
HTTP client is a plain httpx.AsyncHTTPTransport, the meter wraps it as in production, and only the network
underneath is the fake. For every request of the router's log there is one ledger row with the same business,
provider, model, job type (specialist model_router:<job type>) and cost from the one price table
(services/ai/models.json); the refused request is in the ledger as $0, measured.

Report: docs/evidence/s11/test-2.3-8-router-calls-in-the-ledger.json (with KALMEX_EVIDENCE_DIR).
"""
from __future__ import annotations

from contextlib import contextmanager
from decimal import Decimal

import httpx
import psycopg

from db.tests.ai_router_fakes import HOSTS, FakeProviders
from db.tests.s11_evidence import write

KEYS = {'ANTHROPIC_API_KEY': 'fake-anthropic-key-for-tests', 'OPENAI_API_KEY': 'fake-openai-key-for-tests',
        'GOOGLE_API_KEY': 'fake-google-key-for-tests'}
PNG = 'iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAFklEQVR4nGO4IydHEmIY1TCqYfhqAACaMxgQdGu1YAAAAABJRU5ErkJggg=='


@contextmanager
def metered_fake(fake: FakeProviders):
    """The backend's provider client with the production transport (metered); its network is the fake."""
    from services import provider_http
    from services.usage import meter
    assert meter.installed(), 'the usage meter is not installed in this process'
    real_get, real_send = provider_http.get, meter._original_async

    async def network(self, request):
        if request.url.host in HOSTS:         # a provider: the fake; anything else (the auth check): the network
            return fake(request)
        return await real_send(self, request)
    provider_http.get = lambda **_: httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(), timeout=30)
    meter._original_async = network
    try:
        yield fake
    finally:
        provider_http.get, meter._original_async = real_get, real_send


def test_every_router_call_is_in_the_ledger_with_its_job_type_and_model(app_stack):
    s = app_stack
    owner, ws = s.owner_with_workspace('Router ledger business')
    r = s.call('PUT', '/workspace/connections', owner.token, ws, json={'values': KEYS})
    assert r.status_code == 200, r.text
    fake = FakeProviders()
    with fake.installed():
        assert s.call('GET', '/ai/models', owner.token, ws).status_code == 200      # the model lists, once
    with psycopg.connect(s.stack.dsn()) as c:
        c.row_factory = psycopg.rows.dict_row
        log_before = c.execute('select count(*) as n from public.ai_request_log where user_id = %s', (ws,)).fetchone()['n']
        ledger_before = c.execute('select count(*) as n from public.kalmex_usage_ledger where user_id = %s', (ws,)).fetchone()['n']
    answers = {}
    import asyncio
    from services.ai import Image, ProviderError, router
    from services.supabase_client import service_scope
    from services.tenancy import workspace_context

    def ask(name, kind, model, **kw):
        try:
            with service_scope('job:test-model-router'), workspace_context(ws):
                asyncio.run(router.run(kind, model=model, workspace_id=ws, **kw))
            answers[name] = 200
        except ProviderError:
            answers[name] = 502
    with metered_fake(FakeProviders()) as net:
        ask('search', 'search', 'claude-haiku-5-5', prompt='Write two lines.')
        ask('pictures openai', 'pictures', 'gpt-6-luna', prompt='Write two lines.')
        ask('pictures google', 'pictures', 'gemini-3.8-flash', prompt='Write two lines.')
        ask('pictures image', 'pictures', 'claude-sonnet-5-5', prompt='What colour is it?', image=Image(PNG, 'image/png'))
        net.fail['anthropic'] = 400
        ask('search refused', 'search', 'claude-sonnet-5-5', prompt='Two lines.')
        net.fail.clear()
    with psycopg.connect(s.stack.dsn()) as c:
        c.row_factory = psycopg.rows.dict_row
        log = c.execute('select job_type, provider, model, status, cost_usd, cost_basis from public.ai_request_log '
                        'where user_id = %s order by created_at, id offset %s', (ws, log_before)).fetchall()
        ledger = c.execute('select provider, model, feature, specialist, build, cost_usd, basis, reason, status '
                           'from public.kalmex_usage_ledger where user_id = %s order by reserved_at offset %s',
                           (ws, ledger_before)).fetchall()
    pairs, problems = [], []
    for i, entry in enumerate(log):
        row = ledger[i] if i < len(ledger) else None
        pair = {'job_type': entry['job_type'], 'model': entry['model'], 'provider': entry['provider'],
                'log_cost': str(entry['cost_usd']), 'log_status': entry['status'],
                'ledger': None if row is None else {k: str(v) for k, v in row.items()}}
        pairs.append(pair)
        if row is None:
            problems.append(f'{entry["job_type"]} on {entry["model"]}: no ledger row')
            continue
        if (row['provider'], row['model']) != (entry['provider'], entry['model']):
            problems.append(f'{entry["job_type"]}: ledger {row["provider"]}/{row["model"]}, log {entry["provider"]}/{entry["model"]}')
        if row['specialist'] != f'model_router:{entry["job_type"]}':
            problems.append(f'{entry["job_type"]}: ledger specialist {row["specialist"]}')
        if row['basis'] != 'measured':
            problems.append(f'{entry["job_type"]}: ledger basis {row["basis"]}')
        if entry['status'] == 'ok' and abs(Decimal(str(row['cost_usd'])) - Decimal(str(entry['cost_usd']))) > Decimal('0.000001'):
            problems.append(f'{entry["job_type"]}: ledger ${row["cost_usd"]}, log ${entry["cost_usd"]} (two price tables?)')
        if entry['status'] != 'ok' and Decimal(str(row['cost_usd'])) != 0:
            problems.append(f'{entry["job_type"]} refused: charged ${row["cost_usd"]}')
    report = {'answers': answers, 'router_requests': len(log), 'ledger_rows': len(ledger), 'pairs': pairs,
              'problems': problems, 'price_table': 'services/ai/models.json (both the router log and the ledger)'}
    write('test-2.3-8-router-calls-in-the-ledger.json', report)
    assert answers == {'search': 200, 'pictures openai': 200, 'pictures google': 200, 'pictures image': 200,
                       'search refused': 502}, answers
    assert len(log) == 5 and len(ledger) == len(log), report
    assert not problems, problems
