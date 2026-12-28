"""Feature 2.2 after S10 - MODEL-SELECTOR-M3: the router sends the model its caller resolved and logs it,
against the real backend, PostgREST and a migration-built database (db/tests/appstack.py), with a fake provider in
place of the outside APIs (db/tests/ai_router_fakes.py: each provider answers in its own shape; the model lists are
the recorded answers of tools/self_host/offline/model_lists). Which model runs is the one setting's
(services/ai/selection.py; its database tests: db/tests/test_model_settings_db.py).

1  the given model runs: one request per provider on the model named by the caller, and the request log says which
   model, which kind of work and who chose it;
3  every call logged: searches and picture reads (with an image) and a failing provider: every call has its kind,
   model, business and cost (measured, or not billed), none unknown;
4  the model's provider key removed: a clear answer naming the model, and nothing sent to any provider (no switch);
6  the daily model list: all three providers read and stored, the picker shows each provider's current models;
   then one new and one retired model: the new one appears (marked new until it has a price), the retired one is
   marked and can no longer run (the one reader skips it);
7  the old job type routes are gone (A1 of design Part 9: 404 or 405).
Test 5 (isolation) is db/tests/test_ai_router_isolation.py.
"""
from __future__ import annotations

import json
from pathlib import Path

import psycopg
import pytest

from db.tests.ai_router_fakes import FakeProviders

ROOT = Path(__file__).resolve().parents[2]
PNG = 'iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAFklEQVR4nGO4IydHEmIY1TCqYfhqAACaMxgQdGu1YAAAAABJRU5ErkJggg=='      # a 16 x 16 red square
KEYS = {'ANTHROPIC_API_KEY': 'fake-anthropic-key-for-tests', 'OPENAI_API_KEY': 'fake-openai-key-for-tests',
        'GOOGLE_API_KEY': 'fake-google-key-for-tests'}


@pytest.fixture(scope='module')
def biz(app_stack):
    s = app_stack
    owner, ws = s.owner_with_workspace('Router business')
    r = s.call('PUT', '/workspace/connections', owner.token, ws, json={'values': KEYS})
    assert r.status_code == 200, r.text
    fake = FakeProviders()
    with fake.installed():
        r = s.call('GET', '/ai/models', owner.token, ws)          # never read before: read now
        assert r.status_code == 200, r.text
    assert sorted(set(fake.list_calls)) == ['anthropic', 'google', 'openai'], fake.list_calls
    return {'s': s, 'owner': owner, 'ws': ws}


def _job(ws):
    """The context of a background job for one business (service key, the business named)."""
    from contextlib import ExitStack
    from services.supabase_client import service_scope
    from services.tenancy import workspace_context
    stack = ExitStack()
    stack.enter_context(service_scope('job:test-model-router'))
    stack.enter_context(workspace_context(ws))
    return stack


def send(ws, kind='pictures', model='claude-sonnet-5-5', prompt='Write a two-line thank-you note to a customer.',
         **extra):
    """One request of a kind of work on the given model, inside the business's own job context."""
    import asyncio
    from services.ai import router
    with _job(ws):
        return asyncio.run(router.run(kind, model=model, prompt=prompt, workspace_id=ws, **extra))


def log_rows(s, ws) -> list[dict]:
    with psycopg.connect(s.stack.dsn()) as c:
        c.row_factory = psycopg.rows.dict_row
        return c.execute('select * from public.ai_request_log where user_id = %s order by created_at, id', (ws,)).fetchall()


def test_1_the_given_model_runs_and_the_log_says_so(biz):
    s, ws = biz['s'], biz['ws']
    fake = FakeProviders()
    plan = [('claude-sonnet-5-5', 'anthropic', 'request'), ('gpt-6.1-sol', 'openai', 'job_type'),
            ('gemini-3.8-flash', 'google', 'default')]
    with fake.installed():
        for model, provider, chosen_by in plan:
            answer = send(ws, model=model, chosen_by=chosen_by)
            assert answer.route.model == model and fake.messages[-1] == (provider, model), fake.messages
            row = log_rows(s, ws)[-1]
            assert (row['model'], row['provider'], row['job_type'], row['chosen_by']) == \
                (model, provider, 'pictures', chosen_by), row
    print(f'\n[router] test 1: {len(plan)} of {len(plan)} requests on the model given, logged with who chose it')


def test_3_every_call_logged(biz):
    from services.ai import Image, ProviderError
    s, ws = biz['s'], biz['ws']
    fake = FakeProviders()
    before = len(log_rows(s, ws))
    with fake.installed():
        send(ws, kind='search', model='claude-haiku-5-5')
        send(ws, kind='pictures', model='gpt-6-luna')
        send(ws, kind='pictures', model='claude-sonnet-5-5', prompt='What colour is this small square?',
             image=Image(PNG, 'image/png'))
        fake.fail['anthropic'] = 400              # a refused request: logged, costs nothing
        with pytest.raises(ProviderError):
            send(ws, kind='search', model='claude-sonnet-5-5')
        fake.fail.clear()
    rows = log_rows(s, ws)[before:]
    assert len(rows) == 4 == len(fake.requests), (len(rows), len(fake.requests))
    unknown = [r for r in rows if not (r['job_type'] in ('search', 'pictures') and r['model']
                                       and str(r['user_id']) == ws and r['cost_basis'] in ('measured', 'not_billed')
                                       and r['provider'] and r['chosen_by'] in ('request', 'job_type', 'default'))]
    measured = [r for r in rows if r['status'] == 'ok']
    assert all(float(r['cost_usd']) > 0 and r['cost_basis'] == 'measured' for r in measured), measured
    failed = [r for r in rows if r['status'] == 'failed']
    assert len(failed) == 1 and failed[0]['cost_basis'] == 'not_billed' and failed[0]['error_kind'] == 'bad_request'
    print(f'\n[router] test 3: {len(rows)} calls, {len(rows) - len(unknown)} with kind, model, business and cost; '
          f'unknown: {len(unknown)}')
    assert not unknown, unknown


def test_4_missing_key_is_said_and_never_switched(biz):
    from services.ai import router
    s, owner, ws = biz['s'], biz['owner'], biz['ws']
    fake = FakeProviders()
    r = s.call('DELETE', '/workspace/connections/OPENAI_API_KEY', owner.token, ws)
    assert r.status_code == 200, r.text
    try:
        with fake.installed():
            with pytest.raises(router.ModelUnavailable) as refused:
                send(ws, model='gpt-6.1-sol')
        body = refused.value.to_dict()
        assert body['code'] == 'model_unavailable' and body['model'] == 'gpt-6.1-sol' and body['reason'] == 'no_key'
        assert 'GPT 6.1 Sol' in body['detail'], body
        assert fake.messages == [] and fake.requests == [], 'a request went out'
        print(f"\n[router] test 4: {body['detail']}")
    finally:
        r = s.call('PUT', '/workspace/connections', owner.token, ws,
                   json={'values': {'OPENAI_API_KEY': KEYS['OPENAI_API_KEY']}})
        assert r.status_code == 200, r.text


def test_6_daily_model_list_new_and_retired(biz):
    import asyncio
    from services.ai import model_lists, router, selection
    s, owner, ws = biz['s'], biz['owner'], biz['ws']
    fake = FakeProviders()
    with fake.installed():
        report = asyncio.run(model_lists.daily())
    assert report[ws]['providers'].keys() == {'anthropic', 'openai', 'google'}, report[ws]
    assert all(p['ok'] for p in report[ws]['providers'].values()), report[ws]
    view = s.call('GET', '/ai/models', owner.token, ws).json()
    assert 'job_types' not in view and 'smart_router' not in view, sorted(view)
    shown = {p: sorted(m['id'] for m in view['models'] if m['provider'] == p and m['state'] != 'retired')
             for p in ('anthropic', 'openai', 'google')}
    assert 'claude-opus-5-5' in shown['anthropic'] and 'gpt-6.1-sol' in shown['openai'] and \
        'gemini-4-argon' in shown['google'], shown
    assert 'gpt-image-2' not in shown['openai'] and 'gemini-embedding-2' not in shown['google'], shown
    # one new model and one retired one
    fake.add_model('anthropic', 'claude-sonnet-5-7')
    fake.drop_model('anthropic', 'claude-sonnet-5-5')
    fake.drop_model('openai', 'gpt-6-luna')
    with fake.installed():
        report = asyncio.run(model_lists.daily())
    mine = report[ws]
    assert mine['providers']['anthropic']['new'] == ['claude-sonnet-5-7'], mine
    assert mine['providers']['anthropic']['retired'] == ['claude-sonnet-5-5'], mine
    assert 'moves' not in mine, mine
    view = s.call('GET', '/ai/models', owner.token, ws).json()
    models = {m['id']: m for m in view['models']}
    assert models['claude-sonnet-5-7']['state'] == 'new' and not models['claude-sonnet-5-7']['selectable']
    assert models['claude-sonnet-5-5']['state'] == 'retired' and models['claude-sonnet-5-5']['retired_at']
    # the retired model can no longer run: the one reader skips Kalmex's pick for search and names why
    with _job(ws):
        avail = router.availability_sync(ws)
    assert avail.can_run('claude-sonnet-5-5')[1] == 'retired'
    rows = [[p, m, r['status']] for p, by in avail.lists.items() for m, r in (by or {}).items()]
    inputs = {'role': 'owner', 'keys': sorted(KEYS), 'lists': rows,
              'listed': sorted(p for p, v in avail.lists.items() if v is not None)}
    choice = selection.decide('search', inputs)
    assert choice.model is None and {('kalmex', m, 'retired') for m in ('gpt-6-luna', 'claude-sonnet-5-5')} <= set(choice.dropped), choice
    print(f'\n[router] test 6: lists {({p: len(shown[p]) for p in shown})}; new {mine["providers"]["anthropic"]["new"]}, '
          f'retired {mine["providers"]["anthropic"]["retired"]}, skipped by the reader: {choice.dropped}')


def test_7_the_old_job_type_routes_are_gone(biz):
    """A1 of design Part 9: the old router's routes no longer exist (404 or 405), whoever asks."""
    s, owner, ws = biz['s'], biz['owner'], biz['ws']
    for method, path, body in (('PUT', '/ai/job-types/chat', {'model': 'claude-haiku-5-5'}),
                               ('DELETE', '/ai/job-types/chat', None), ('POST', '/ai/job-types/chat/notice-seen', None),
                               ('GET', '/ai/chat-mode', None),
                               ('POST', '/ai/run', {'job_type': 'chat', 'prompt': 'hi', 'model': 'claude-opus-5-5'})):
        r = s.call(method, path, owner.token, ws, **({'json': body} if body is not None else {}))
        assert r.status_code in (404, 405), (method, path, r.status_code, r.text)


@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_function_guards_part_4_is_current(new_db):
    """Part 4 of db/tools/function_guards.py (after S13's chat part): the router's three server-only
    functions get new public guards (their bodies are in kalmex_private), rebuilt from a database built up
    to the router migration."""
    from db import migrate
    from db.tools import function_guards
    part = next(p for p in function_guards.PARTS if p.out.name.startswith('20261026120100'))
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=lambda *_: None, until=part.until)
    assert part.functions() == {'kalmex_ai_request_record', 'kalmex_ai_models_store', 'kalmex_ai_choice_move'}
    assert function_guards.build(dsn, part) == part.out.read_text(encoding='utf-8'), \
        f'rerun: python -m db.tools.function_guards --part {part.number} --dsn <a database built up to {part.until}>'


def _silent_client(seconds=5.0):
    """A provider that takes the request and then says nothing (no first byte)."""
    import asyncio as _asyncio
    import httpx
    seen = []

    async def handler(request):
        seen.append(request)
        await _asyncio.sleep(seconds)
        return httpx.Response(200, content=b'')
    return httpx.AsyncClient(transport=httpx.MockTransport(handler)), seen


def test_a_request_that_wants_one_answer_still_honours_the_thinking_limit(biz):
    """Follow-up item 3: a caller that wants one finished answer still gets it streamed, so a model that goes
    silent is given up after thinking_timeout (not after the whole attempt limit), once, and the request is logged
    (may be billed, not repeated)."""
    import asyncio
    import time
    from services.ai import ProviderTimeoutError, router
    s, ws = biz['s'], biz['ws']
    fake = FakeProviders()
    with fake.installed():
        send(ws, model='claude-haiku-5-5')
    assert json.loads(fake.requests[-1].content).get('stream') is True, 'the request was not streamed'

    async def go():
        client, seen = _silent_client()
        started = time.monotonic()
        try:
            await router.run('pictures', model='claude-haiku-5-5', prompt='hello', workspace_id=ws, http=client,
                             thinking_timeout=0.5, timeout=60)
        except ProviderTimeoutError as error:
            return error, time.monotonic() - started, len(seen)
        finally:
            await client.aclose()
        raise AssertionError('no timeout')
    with _job(ws):
        error, seconds, attempts = asyncio.run(go())
    row = log_rows(s, ws)[-1]
    print(f'\n[router] silent model: given up after {seconds:.2f} s, {attempts} attempt(s); log {row["status"]} '
          f'{row["error_kind"]} {row["cost_basis"]}')
    assert seconds < 3 and attempts == 1 and error.attempts == 1
    assert (row['status'], row['error_kind'], row['cost_basis']) == ('failed', 'timeout', 'estimated')
    assert float(row['cost_usd']) > 0


def test_a_cancelled_request_is_logged_with_what_it_may_cost(biz):
    """Follow-up item 3: the caller goes away while the model is working: the request went out, so it leaves a
    log row (failed, cancelled, estimated cost) and the cancel goes on."""
    import asyncio
    from services.ai import router
    s, ws = biz['s'], biz['ws']
    before = len(log_rows(s, ws))

    async def go():
        client, seen = _silent_client(10.0)
        task = asyncio.create_task(router.run('pictures', model='claude-haiku-5-5', prompt='Draft a long letter.',
                                              workspace_id=ws, http=client))
        while not seen:
            await asyncio.sleep(0.02)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            return 'cancelled'
        finally:
            await client.aclose()
        return 'finished'
    with _job(ws):
        assert asyncio.run(go()) == 'cancelled'
    rows = log_rows(s, ws)[before:]
    print(f'\n[router] cancelled request: {[(r["status"], r["error_kind"], r["cost_basis"], float(r["cost_usd"])) for r in rows]}')
    assert len(rows) == 1
    assert (rows[0]['status'], rows[0]['error_kind'], rows[0]['cost_basis']) == ('failed', 'cancelled', 'estimated')
    assert float(rows[0]['cost_usd']) > 0 and rows[0]['model'] == 'claude-haiku-5-5'


def test_handover_attempt_keeps_its_attribution_in_the_request_log(biz):
    import asyncio
    from services.ai import router
    s, ws = biz['s'], biz['ws']
    before = len(log_rows(s, ws))
    with FakeProviders().installed(), _job(ws):
        result = asyncio.run(router.run('pictures', prompt='Say hello.', model='gpt-6.1-sol',
                                        workspace_id=ws, handover=True))
    assert result.route.chosen_by == 'handover'
    rows = log_rows(s, ws)[before:]
    assert len(rows) == 1 and rows[0]['chosen_by'] == 'handover', rows
