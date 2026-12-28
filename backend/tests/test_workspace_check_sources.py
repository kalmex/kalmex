"""Independent probes of S114 (verify-s114). Offline: every source is faked below the adapter."""
import asyncio
import hashlib
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore
from types import SimpleNamespace

import pytest
from services import workspace_check as sc

SECRET = 'private-provider-canary'


@pytest.fixture(autouse=True)
def diagnostic_pool(monkeypatch):
    # A timed-out synchronous fake may still be unwinding when the next test starts.
    with ThreadPoolExecutor(max_workers=sc.POOL_SIZE, thread_name_prefix='workspace-check-test') as pool:
        monkeypatch.setattr(sc, '_POOL', pool)
        monkeypatch.setattr(sc, '_SLOTS', BoundedSemaphore(sc.POOL_SIZE))
        yield


class FakeTable:
    def __init__(self, data=None, exc=None, sleep=0, seen=None, responses=None):
        self.data, self.exc, self.sleep, self.seen = data, exc, sleep, seen if seen is not None else []
        self.responses = responses or {}

    def __getattr__(self, name):
        def chain(*a, **k):
            self.seen.append((name, a, k))
            if name == 'rpc' and a[0] in self.responses:
                return FakeTable(data=self.responses[a[0]])
            return self
        return chain

    def execute(self):
        if self.sleep:
            time.sleep(self.sleep)
        if self.exc:
            raise self.exc
        return SimpleNamespace(data=self.data)


def fake_db(monkeypatch, **kw):
    from services import supabase_client
    t = FakeTable(**kw)
    monkeypatch.setattr(supabase_client, 'get_supabase', lambda: t)
    return t


def test_backup_with_both_manifest_files_missing_fails(monkeypatch, tmp_path):
    from datetime import datetime, timezone
    path = tmp_path / 'manifest.json'
    path.write_text(json.dumps({'version': 1, 'captured_at': datetime.now(timezone.utc).isoformat(),
        'hashes': {'database.dump': 'fake', 'rows/storage.objects.json': 'fake'}}), encoding='utf-8')
    monkeypatch.setenv('KALMEX_BACKUP_MANIFEST', str(path))
    monkeypatch.setenv('KALMEX_BACKUP_INTERVAL_HOURS', '24')
    row = asyncio.run(sc.line('backup', sc.Sources('ws-a')))
    assert row == {'key': 'backup', 'state': 'fail', 'fix': 'service', 'code': 'backup_invalid'}


def _adapter(**calls):
    """The Google adapter with these calls replaced (its rules of services and scopes stay the real ones)."""
    from services.connectors.google import GoogleAdapter
    a = GoogleAdapter()
    for name, fn in calls.items():
        setattr(a, name, fn)
    return a


def test_only_post_contacts_providers(monkeypatch, caplog):
    from datetime import datetime, timedelta, timezone
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from routers.system_check import router
    from services.auth import Principal, current_principal, current_user
    from services.connectors import registry, store
    from services.usage import ledger

    lists = Lists()
    brain_world(monkeypatch, {'ANTHROPIC_API_KEY': SECRET}, lists)
    current = {'id': 'local', 'provider': 'google', 'status': 'connected', 'services': ['mail'], 'scopes': ['openid', 'email', 'https://www.googleapis.com/auth/gmail.readonly'], 
               'token_version': 1, 'access_expires_at': datetime.now(timezone.utc) + timedelta(hours=1)}
    requests = []

    def probe(token, services):
        requests.append((token, services))
        return SimpleNamespace(outcome='ok')

    monkeypatch.setattr(store, 'rows', lambda ws: [current])
    monkeypatch.setattr(store, 'row', lambda ws, cid: current)
    monkeypatch.setattr(store, 'tokens', lambda *args: ('synthetic-token', 'synthetic-refresh'))
    monkeypatch.setattr(store, 'set_status', lambda *args: None)
    monkeypatch.setattr(store, '_cache', {})
    monkeypatch.setattr(registry, 'adapter', lambda provider: _adapter(probe=probe))
    monkeypatch.setattr(ledger, 'summary', lambda ws: {'cap_reached': False})
    fake_db(monkeypatch, responses={
        'kalmex_whoami': {'ok': True, 'workspace_id': 'ws-a'},
        'kalmex_check_worker': False,
    })

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[current_user] = lambda: 'ws-a'
    app.dependency_overrides[current_principal] = lambda: Principal('p-1', 's-1', 'ws-a', 'owner')
    with TestClient(app) as client, caplog.at_level(logging.INFO, logger='uvicorn.error'):
        assert client.get('/system-check/run').status_code == 405
        assert client.get('/system-check/stream').status_code == 404
        assert not requests and not lists.keys
        response = client.post('/system-check/run')
        assert response.status_code == 200
        assert response.headers['cache-control'] == 'no-store'
        states = {row['key']: row['state'] for row in response.json()}
        assert all(states[key] == 'ok' for key in ('key.anthropic', 'brain', 'jobs', 'connections'))
        assert requests == [('synthetic-token', ['mail'])]
        assert len(lists.keys) == 1
        assert SECRET not in response.text
        assert SECRET not in caplog.text


# ---------------------------------------------------------------- worker and database adapters
@pytest.mark.parametrize('value,state', [(True, 'pass'), (False, 'fail'), (None, 'unknown'), ('true', 'unknown'), ([True], 'unknown')])
def test_worker_values(monkeypatch, value, state):
    t = fake_db(monkeypatch, data=value)
    row = asyncio.run(sc.line('worker', sc.Sources('ws-a')))
    assert row['state'] == state
    assert ('rpc', ('kalmex_check_worker', {'p_user': 'ws-a'}), {}) in t.seen


def test_worker_error_carries_secret(monkeypatch):
    fake_db(monkeypatch, exc=RuntimeError('JWT ' + SECRET))
    row = asyncio.run(sc.line('worker', sc.Sources('ws-a')))
    assert row == {'key': 'worker', 'state': 'unknown', 'fix': 'background'}


def test_worker_hang_is_bounded(monkeypatch):
    monkeypatch.setattr(sc, 'TIMEOUT', .01)
    fake_db(monkeypatch, data=True, sleep=.1)
    async def timed():
        t0 = time.monotonic(); o = await sc.line('worker', sc.Sources('ws-a')); return o, time.monotonic() - t0
    row, took = asyncio.run(timed())
    assert took < 3.5
    assert row['state'] == 'unknown'
    print('worker hang line took', round(took, 2))


@pytest.mark.parametrize('data,state', [
    ({'ok': True, 'workspace_id': 'ws-a'}, 'pass'),
    ({'ok': True, 'workspace_id': None}, 'fail'),
    ({'ok': False, 'workspace_id': 'ws-a'}, 'fail'),
])
def test_database(monkeypatch, data, state):
    t = fake_db(monkeypatch, data=data)
    assert asyncio.run(sc.line('database', sc.Sources('ws-a')))['state'] == state
    assert ('rpc', ('kalmex_whoami', {'p_workspace': 'ws-a'}), {}) in t.seen


def test_database_exception(monkeypatch):
    fake_db(monkeypatch, exc=RuntimeError(SECRET))
    row = asyncio.run(sc.line('database', sc.Sources('ws-a')))
    assert row['state'] == 'unknown' and SECRET not in json.dumps(row)


# ---------------------------------------------------------------- update adapter
@pytest.mark.parametrize('env,state', [
    ({}, 'unknown'),
    ({'KALMEX_LATEST_APP_VERSION_WEB': '1.2.0'}, 'unknown'),  # running version unknown
    ({'KALMEX_LATEST_APP_VERSION_WEB': '1.2.0', 'KALMEX_VERSION': '1.2.0'}, 'pass'),
    ({'KALMEX_LATEST_APP_VERSION_WEB': '1.2.0', 'KALMEX_VERSION': '1.1.9'}, 'fail'),
    ({'KALMEX_LATEST_APP_VERSION_WEB': '1.2.0', 'KALMEX_VERSION': 'garbage'}, 'unknown'),
    ({'KALMEX_LATEST_APP_VERSION_WEB': 'garbage', 'KALMEX_VERSION': '1.0.0'}, 'unknown'),
])
def test_update(monkeypatch, env, state):
    for k in ('KALMEX_LATEST_APP_VERSION_WEB', 'KALMEX_VERSION', 'KALMEX_MIN_APP_VERSION_WEB'):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    row = asyncio.run(sc.line('update', sc.Sources('ws-a')))
    assert row['state'] == state, row


# ---------------------------------------------------------------- AI keys and brain, real router
class Lists:
    """model_lists.fetch stand-in: per provider a list, an error status, or a hang."""
    def __init__(self, **by):
        self.by, self.keys = by, []

    async def fetch(self, provider, key):
        from services.ai import model_lists
        self.keys.append((provider, key))
        how = self.by.get(provider, 'list')
        if how == 'hang':
            await asyncio.sleep(30)
        if isinstance(how, int):
            raise model_lists.ListError(provider, 'refused ' + key, how)
        if how == 'boom':
            raise RuntimeError('provider body ' + key)
        if how == 'empty':
            return []
        from services.ai import catalog
        return [{'model': m, 'status': 'current', 'display_name': m}
                for m, e in catalog.data()['models'].items() if e['provider'] == provider]


@pytest.fixture(autouse=True)
def selected_model(monkeypatch):
    from services.ai import catalog
    model = catalog.recommended('conversation')[0]
    monkeypatch.setattr(sc.Sources, 'choice', lambda self, kind: SimpleNamespace(
        model=model, provider=catalog.provider_for(model), local=None))


def brain_world(monkeypatch, keys, lists):
    from services import vault
    from services.ai import model_lists, router
    monkeypatch.setattr(vault, 'load', lambda ws, **k: dict(keys))
    monkeypatch.setattr(model_lists, 'fetch', lists.fetch)
    monkeypatch.setattr(router, '_held_keys', lambda ws: {p: False for p in router.KEY_NAMES})
    monkeypatch.setattr(router, '_read_lists', lambda ws: {p: None for p in router.PROVIDER_ORDER})


def run_lines(keys=('ai_keys', 'brain'), *, verify_providers=True):
    async def go():
        s = sc.Sources('ws-a', verify_providers=verify_providers)
        try:
            return await asyncio.gather(*(sc.line(k, s) for k in keys))
        finally:
            await s.close()
    return asyncio.run(go())


def test_keys_and_brain_pass(monkeypatch):
    lists = Lists()
    brain_world(monkeypatch, {'ANTHROPIC_API_KEY': SECRET}, lists)
    rows = run_lines()
    assert [r['state'] for r in rows] == ['pass', 'pass'], rows
    assert lists.keys == [('anthropic', SECRET)]


@pytest.mark.parametrize('said,state', [
    ({'anthropic': 'no_credit', 'openai': 'no_credit'}, 'fail'),          # the greeting said "Everything works" and nothing was answered
    ({'anthropic': 'no_credit', 'openai': 'ok'}, 'pass'), ({'anthropic': 'no_credit'}, 'pass'), ({}, 'pass')])
def test_empty_accounts_answer_nothing_although_they_list_their_models(monkeypatch, said, state):
    from services.ai import health
    brain_world(monkeypatch, {'ANTHROPIC_API_KEY': SECRET, 'OPENAI_API_KEY': SECRET + 'o'}, Lists())
    monkeypatch.setattr(health, 'read', lambda ws: dict(said))
    keys, brain = run_lines()
    assert keys['state'] == 'pass' and brain['state'] == state and brain['fix'] == 'models', brain
    assert brain.get('providers') == (['anthropic', 'openai'] if state == 'fail' else None)


def test_an_empty_account_and_a_refused_key_answer_nothing(monkeypatch):
    from services.ai import health
    brain_world(monkeypatch, {'ANTHROPIC_API_KEY': SECRET, 'OPENAI_API_KEY': SECRET + 'o'}, Lists(openai=401))
    monkeypatch.setattr(health, 'read', lambda ws: {'anthropic': 'no_credit'})
    assert [r['state'] for r in run_lines()] == ['fail', 'fail']


@pytest.mark.parametrize('status', [401, 403])
def test_keys_refused(monkeypatch, status):
    from services import vault
    import httpx

    async def get(_client, url, *, headers, params, timeout):
        assert url.endswith('/models')
        assert headers['x-api-key'] == SECRET
        return httpx.Response(status, json={'error': SECRET})

    monkeypatch.setattr(vault, 'load', lambda ws, **k: {'ANTHROPIC_API_KEY': SECRET})
    monkeypatch.setattr(httpx.AsyncClient, 'get', get)
    rows = run_lines()
    assert rows[0]['state'] == 'fail' and rows[0]['providers'] == ['anthropic'], rows
    assert rows[1]['state'] == 'fail', rows
    assert SECRET not in json.dumps(rows)


def test_one_key_refused_other_works(monkeypatch):
    lists = Lists(openai=401)
    brain_world(monkeypatch, {'ANTHROPIC_API_KEY': SECRET, 'OPENAI_API_KEY': SECRET + 'o'}, lists)
    rows = run_lines()
    assert rows[0]['state'] == 'fail' and rows[0]['providers'] == ['openai'], rows
    assert rows[1]['state'] == 'pass', rows


def test_no_keys(monkeypatch):
    brain_world(monkeypatch, {}, Lists())
    rows = run_lines()
    assert rows[0] == {'key': 'ai_keys', 'state': 'fail', 'fix': 'keys', 'code': 'missing'}
    assert rows[1]['state'] == 'fail'


@pytest.mark.parametrize('answers,works,said', [(True, True, 'pass'), (True, False, 'fail'), (False, True, 'fail')])
def test_no_key_is_missing_when_the_persons_own_model_does_everything(monkeypatch, answers, works, said):
    """Owner, 27 Dec: their own model did everything and the check said the AI keys need attention."""
    from types import SimpleNamespace
    brain_world(monkeypatch, {}, Lists())
    own = {'conversation': answers, 'jobs': works}
    monkeypatch.setattr(sc.Sources, 'choice', lambda self, kind: SimpleNamespace(model='m', local=own[kind], provider='local'))
    keys = run_lines(('ai_keys',))[0]
    assert keys['state'] == said
    assert keys.get('code') == ('not_needed' if said == 'pass' else 'missing')


def test_a_key_nobody_needs_gets_no_line(monkeypatch):
    from services import system_check

    async def found(workspace, sources):
        return {'results': [{'key': 'ai_keys', 'state': sc.PASS, 'fix': 'keys', 'code': 'not_needed'},
                            {'key': 'brain', 'state': sc.PASS, 'fix': 'models'}]}

    async def none(workspace):
        return []
    monkeypatch.setattr(sc, 'run', found)
    monkeypatch.setattr(system_check, 'worker_settings', none)
    lines = asyncio.run(system_check.run('ws-a'))
    assert not [row for row in lines if row['key'].startswith(('ai_keys', 'key.'))]
    assert [row['state'] for row in lines if row['key'] == 'brain'] == ['ok']


@pytest.mark.parametrize('how', [500, 429, 'boom'])
def test_keys_provider_error_is_could_not_check(monkeypatch, how):
    brain_world(monkeypatch, {'ANTHROPIC_API_KEY': SECRET}, Lists(anthropic=how))
    rows = run_lines()
    assert [r['state'] for r in rows] == ['unknown', 'unknown'], rows
    assert SECRET not in json.dumps(rows)


def test_keys_hang_bounded(monkeypatch):
    monkeypatch.setattr(sc, 'TIMEOUT', .2)
    brain_world(monkeypatch, {'ANTHROPIC_API_KEY': SECRET}, Lists(anthropic='hang'))
    start = time.monotonic()
    rows = run_lines()
    took = time.monotonic() - start
    assert [r['state'] for r in rows] == ['unknown', 'unknown'], rows
    assert took < 3.5, took


def test_other_provider_cannot_replace_the_conversation_model(monkeypatch):
    # an OpenAI key beside a refused Anthropic list: the line stays the conversation model's (no other provider's)
    brain_world(monkeypatch, {'ANTHROPIC_API_KEY': SECRET, 'OPENAI_API_KEY': 'x'}, Lists(anthropic=401))
    rows = run_lines()
    assert rows[1]['state'] == 'fail', rows


def test_conversation_line_checks_kalmex_recommendation(monkeypatch):
    """S10 - MODEL-SELECTOR-M2: the conversation has no fixed model (no environment override either): the line checks
    Kalmex's recommendation for replies, the model a business that chose nothing answers on; a list without it fails."""
    from services.ai import catalog

    brain_world(monkeypatch, {'ANTHROPIC_API_KEY': SECRET}, Lists())
    from services.ai import model_lists
    model = catalog.recommended('conversation')[0]

    async def fetch_other_model(provider, key):
        return [{'model': next(m for m in catalog.data()['models'] if m != model
                               and catalog.provider_for(m) == catalog.provider_for(model)), 'status': 'current'}]

    monkeypatch.setattr(model_lists, 'fetch', fetch_other_model)
    assert [r['state'] for r in run_lines()] == ['pass', 'fail']


def test_empty_list_is_failure(monkeypatch):
    from services import vault
    import httpx

    async def get(_client, url, *, headers, params, timeout):
        assert url.endswith('/models')
        assert headers['x-api-key'] == SECRET
        return httpx.Response(200, json={'data': []})

    monkeypatch.setattr(vault, 'load', lambda ws, **k: {'ANTHROPIC_API_KEY': SECRET})
    monkeypatch.setattr(httpx.AsyncClient, 'get', get)
    rows = run_lines()
    assert [r['state'] for r in rows] == ['fail', 'fail'], rows


def test_automatic_diagnostics_never_request_a_provider_list(monkeypatch):
    lists = Lists()
    brain_world(monkeypatch, {'ANTHROPIC_API_KEY': SECRET}, lists)
    assert [r['code'] for r in run_lines(verify_providers=False)] == ['check_required', 'check_required']
    assert lists.keys == []


# ---------------------------------------------------------------- whole run, real Sources, everything hangs in threads
def test_whole_run_all_hanging(monkeypatch, caplog):
    from services import vault, feature_flags
    from services.usage import ledger
    from services.connectors import store
    caplog.set_level(logging.DEBUG)
    def slow(*a, **k):
        time.sleep(.1)
        raise RuntimeError(SECRET)
    monkeypatch.setattr(vault, 'load', slow)
    monkeypatch.setattr(ledger, 'summary', slow)
    monkeypatch.setattr(store, 'rows', slow)
    monkeypatch.setattr(sc, 'TIMEOUT', .01)
    fake_db(monkeypatch, data=True, sleep=.1)
    monkeypatch.setenv('KALMEX_LATEST_APP_VERSION_WEB', '1.0.0')
    monkeypatch.setenv('KALMEX_VERSION', '1.0.0')
    async def timed():
        t0 = time.monotonic(); o = await sc.run('ws-a'); return o, time.monotonic() - t0
    out, took = asyncio.run(timed())
    print('whole run took', round(took, 2), out)
    assert took < 5
    assert out['verdict'] == 'fault'
    assert SECRET not in json.dumps(out)
    assert SECRET not in caplog.text


def test_whole_run_secret_everywhere(monkeypatch, caplog):
    """Every source raises or returns something carrying a secret: nothing of it crosses."""
    from services import vault
    from services.usage import ledger
    from services.connectors import store, health
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(vault, 'load', lambda ws, **k: {'ANTHROPIC_API_KEY': SECRET})
    lists = Lists(anthropic=401)
    from services.ai import model_lists
    monkeypatch.setattr(model_lists, 'fetch', lists.fetch)
    monkeypatch.setattr(ledger, 'summary', lambda ws: {'cap_usd': SECRET, 'spent_usd': 1, 'reserved_usd': 0})
    monkeypatch.setattr(store, 'rows', lambda ws: [{'id': 'c1', 'provider': SECRET, 'label': SECRET, 'account_name': SECRET},
                                                   {'id': 'c2', 'provider': 'google', 'label': SECRET}])
    monkeypatch.setattr(health, 'check', lambda ws, row, **kwargs: {
        'status': 'needs_reconnect', 'probe_ok': False, 'probe_reason': SECRET, 'detail': SECRET})
    fake_db(monkeypatch, exc=RuntimeError(SECRET))
    out = asyncio.run(sc.run('ws-a', verify_providers=True, role='owner'))
    dumped = json.dumps(out)
    print(dumped)
    assert SECRET not in dumped
    assert SECRET not in caplog.text
    conn = next(r for r in out['results'] if r['key'] == 'connections')
    assert conn['state'] == 'fail' and conn['providers'] == ['google']


def test_unnamed_failing_connection_provider(monkeypatch):
    """A failing connection whose provider is not in the allowlist: the line fails but names nobody."""
    from services.connectors import store, health
    monkeypatch.setattr(store, 'rows', lambda ws: [{'id': 'c1', 'provider': 'linkedin'}])
    monkeypatch.setattr(health, 'check', lambda ws, row, **kwargs: {'status': 'needs_reconnect', 'probe_ok': False})
    row = asyncio.run(sc.line('connections', sc.Sources('ws-a', verify_providers=True, role='owner')))
    print(row)
    assert row['state'] == 'fail'


def test_route_secret(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from routers import system_check
    from services.auth import Principal, current_principal, current_user
    async def boom(ws, **_):
        raise RuntimeError(SECRET)
    monkeypatch.setattr(sc, 'run', boom)
    app = FastAPI()
    app.include_router(system_check.router)
    app.dependency_overrides[current_user] = lambda: 'ws-a'
    app.dependency_overrides[current_principal] = lambda: Principal('p-1', 's-1', 'ws-a', 'owner')
    with TestClient(app, raise_server_exceptions=False) as c:
        s = c.get('/system-check/stream')
        r = c.post('/system-check/run')
    assert SECRET not in s.text and SECRET not in r.text
    print('run with failing service ->', r.status_code, r.text[:200])


@pytest.mark.parametrize('key', ['database', 'worker', 'connections', 'spending', 'backup', 'update'])
def test_real_source_timeout(monkeypatch, key, tmp_path):
    from threading import Event
    from services.connectors import store
    from services.usage import ledger
    stopped = Event()
    def hang(*args, **kwargs):
        stopped.wait(2)
        return []
    monkeypatch.setattr(sc, 'TIMEOUT', .02)
    monkeypatch.setattr(store, 'rows', hang)
    monkeypatch.setattr(ledger, 'summary', hang)
    db = fake_db(monkeypatch)
    def db_hang():
        hang()
        return SimpleNamespace(data={'ok': True, 'workspace_id': 'ws-a'} if key == 'database' else True)
    monkeypatch.setattr(db, 'execute', db_hang)
    if key == 'backup':
        monkeypatch.setenv('KALMEX_BACKUP_MANIFEST', str(tmp_path / 'manifest.json'))
        monkeypatch.setattr(sc.Path, 'open', hang)
    if key == 'update':
        from services import app_version
        monkeypatch.setattr(app_version, 'policy', hang)
    try:
        assert asyncio.run(sc.line(key, sc.Sources('ws-a')))['state'] == 'unknown'
    finally:
        stopped.set()


def test_twenty_outage_retries_bound_threads_and_preserve_context(monkeypatch):
    import threading
    from contextvars import ContextVar
    from services import vault
    from services.usage import ledger
    from services.connectors import store
    release = threading.Event()
    identity = ContextVar('diagnostic-test-identity', default=None)
    seen = []
    def hang(*args, **kwargs):
        seen.append(identity.get())
        release.wait(5)
        raise RuntimeError(SECRET)
    monkeypatch.setattr(sc, 'TIMEOUT', .02)
    monkeypatch.setattr(vault, 'load', hang)
    monkeypatch.setattr(store, 'rows', hang)
    monkeypatch.setattr(ledger, 'summary', hang)
    db = fake_db(monkeypatch)
    monkeypatch.setattr(db, 'execute', hang)
    async def retry():
        identity.set('business-a-token')
        for _ in range(20):
            result = await sc.run('ws-a')
            assert result['verdict'] == 'fault'
        assert sum(t.name.startswith('workspace-check-test') for t in threading.enumerate()) <= sc.POOL_SIZE
        assert seen and set(seen) == {'business-a-token'}
    try:
        asyncio.run(retry())
    finally:
        release.set()
    # Drain only this test's bounded calls before other tests start.
    end = time.monotonic() + 2
    while sc._SLOTS._value < sc.POOL_SIZE and time.monotonic() < end:
        time.sleep(.01)
    assert sc._SLOTS._value == sc.POOL_SIZE


def test_pool_preserves_request_credentials_and_refuses_service_key(monkeypatch):
    from services import supabase_client as db
    monkeypatch.setenv('SUPABASE_ANON_KEY', 'test-public-key')
    monkeypatch.setenv('SUPABASE_URL', 'http://localhost:1')
    def inspect():
        client = db.get_supabase()
        assert isinstance(client, db.ScopedClient)
        assert client.access_token == 'test-person-token'
        assert client.headers['X-Kalmex-Workspace'] == 'business-a'
        with pytest.raises(db.ServiceKeyInRequest):
            db.service_client()
    with db.request_access(db.RequestAccess('test-person-token', 'business-a', '/system-check/run')):
        asyncio.run(sc.blocking(inspect))


def test_vault_read_error_is_unknown_even_with_stale_cache(monkeypatch):
    from services import vault
    def unavailable(*args):
        raise RuntimeError(SECRET)
    monkeypatch.setattr(vault, '_rows', unavailable)
    monkeypatch.setitem(vault._values, 'ws-a', (time.monotonic(), {}))
    rows = run_lines()
    assert [r['state'] for r in rows] == ['unknown', 'unknown']


@pytest.mark.parametrize('partial', [True, False])
def test_half_written_backup_refused(monkeypatch, tmp_path, partial):
    folder = tmp_path / ('copy.partial-123' if partial else 'copy')
    folder.mkdir()
    path = folder / 'manifest.json'
    from datetime import datetime, timezone
    names = ('database.dump', 'rows/storage.objects.json') if partial else ('database.dump',)
    hashes = {}
    (folder / 'rows').mkdir()
    for name in names:
        (folder / name).write_bytes(b'synthetic backup file')
        hashes[name] = hashlib.sha256(b'synthetic backup file').hexdigest()
    path.write_text(json.dumps({'version': 1, 'captured_at': datetime.now(timezone.utc).isoformat(),
        'hashes': hashes}))
    monkeypatch.setenv('KALMEX_BACKUP_MANIFEST', str(path))
    monkeypatch.setenv('KALMEX_BACKUP_INTERVAL_HOURS', '24')
    assert asyncio.run(sc.line('backup', sc.Sources('ws-a')))['state'] == 'fail'


@pytest.mark.parametrize('hours,age,state', [('24', 7200, 'pass'), ('1', 3900, 'pass'),
    ('1', 4000, 'fail'), ('24', 96000, 'fail'), ('', 60, 'unknown'), ('nan', 60, 'unknown')])
def test_backup_uses_operator_schedule_and_grace(monkeypatch, tmp_path, hours, age, state):
    from datetime import datetime, timezone, timedelta
    path = tmp_path / 'manifest.json'
    (tmp_path / 'rows').mkdir()
    hashes = {}
    for name in ('database.dump', 'rows/storage.objects.json'):
        payload = name.encode('utf-8')
        (tmp_path / name).write_bytes(payload)
        hashes[name] = hashlib.sha256(payload).hexdigest()
    path.write_text(json.dumps({'version': 1,
        'captured_at': (datetime.now(timezone.utc) - timedelta(seconds=age)).isoformat(),
        'hashes': hashes}))
    monkeypatch.setenv('KALMEX_BACKUP_MANIFEST', str(path))
    monkeypatch.setenv('KALMEX_BACKUP_INTERVAL_HOURS', hours)
    assert asyncio.run(sc.line('backup', sc.Sources('ws-a')))['state'] == state


def test_missing_sources_hidden_and_real_all_green_closes(monkeypatch):
    from services.connectors import store
    from services.usage import ledger
    brain_world(monkeypatch, {'ANTHROPIC_API_KEY': SECRET}, Lists())
    monkeypatch.setattr(store, 'rows', lambda ws: [])
    monkeypatch.setattr(store, 'owner_look', lambda ws: False)      # the server's yes or no on the stored states
    monkeypatch.setattr(ledger, 'summary', lambda ws: {'cap_reached': False})
    monkeypatch.setattr('services.ai.health.read', lambda ws: {'anthropic': 'ok'})
    fake_db(monkeypatch, data=True, responses={'kalmex_whoami': {'ok': True, 'workspace_id': 'ws-a'}})
    for key in ['KALMEX_BACKUP_MANIFEST', 'KALMEX_VERSION', 'KALMEX_LATEST_APP_VERSION_WEB']:
        monkeypatch.delenv(key, raising=False)
    result = asyncio.run(sc.run('ws-a', verify_providers=True))
    assert result['verdict'] == 'clear'
    assert {r['key'] for r in result['results']} == {'ai_keys', 'brain', 'jobs', 'connections', 'spending', 'database', 'worker'}
    monkeypatch.setenv('KALMEX_VERSION', '1.0.0')
    monkeypatch.setenv('KALMEX_LATEST_APP_VERSION_WEB', '2.0.0')
    result = asyncio.run(sc.run('ws-a', verify_providers=True))
    assert result['verdict'] == 'fault'
    assert next(r for r in result['results'] if r['key'] == 'update')['state'] == 'fail'


@pytest.mark.parametrize('mode,refreshes', [('valid', 0), ('expired', 1), ('refused', 1)])
def test_manual_check_uses_real_connection_health_and_refresh_only_when_needed(monkeypatch, mode, refreshes):
    from datetime import datetime, timezone, timedelta
    from services.connectors import store, registry
    expiry = datetime.now(timezone.utc) + timedelta(hours=-1 if mode == 'expired' else 1)
    row = {'id': 'login-probe', 'provider': 'google', 'status': 'connected', 'scopes': ['openid', 'email', 'https://www.googleapis.com/auth/gmail.readonly'], 
           'token_version': 1, 'access_expires_at': expiry, 'services': ['mail']}
    calls = []
    def refresh(token):
        calls.append(token)
        return SimpleNamespace(access_token='fresh-token', refresh_token=None,
                               expires_at=datetime.now(timezone.utc) + timedelta(hours=1))
    def probe(token, services):
        return SimpleNamespace(outcome='unauthorized' if mode == 'refused' and token == 'stored-token' else 'ok')
    def save(ws, cid, holder, access, expires, refresh):
        row.update(token_version=2, access_expires_at=expires)
        return 2
    monkeypatch.setattr(store, 'rows', lambda ws: [row])
    monkeypatch.setattr(store, 'row', lambda ws, cid: row)
    monkeypatch.setattr(store, 'tokens', lambda ws, cid, version: ('stored-token', 'refresh-token'))
    monkeypatch.setattr(store, 'lease', lambda *args: True)
    monkeypatch.setattr(store, 'seal', lambda *args: {})
    monkeypatch.setattr(store, 'store_access', save)
    monkeypatch.setattr(store, 'set_status', lambda *args: 'connected')
    monkeypatch.setattr(store, '_cache', {})
    monkeypatch.setattr(registry, 'adapter', lambda provider: _adapter(refresh=refresh, probe=probe))
    assert asyncio.run(sc.line('connections', sc.Sources('ws-a', verify_providers=True, role='owner')))['state'] == 'pass'
    assert len(calls) == refreshes


def test_undecryptable_vault_is_unknown(monkeypatch):
    from services import vault
    monkeypatch.setattr(vault, '_rows', lambda ws: [{'name': 'ANTHROPIC_API_KEY'}])
    def corrupt(*args):
        raise vault.VaultError(SECRET)
    monkeypatch.setattr(vault, 'decrypt', corrupt)
    assert [r['state'] for r in run_lines()] == ['unknown', 'unknown']


def test_each_run_uses_the_current_google_read_or_refresh(monkeypatch):
    from datetime import datetime, timedelta, timezone

    import httpx
    from services.connectors import google, store

    now = datetime.now(timezone.utc)
    current = {'id': 'google-probe', 'provider': 'google', 'status': 'connected', 'scopes': ['openid', 'email', 'https://www.googleapis.com/auth/gmail.readonly'], 
               'token_version': 1, 'access_expires_at': now + timedelta(hours=1), 'services': ['mail']}
    calls = []
    writes = []
    outage = False

    def provider(request):
        calls.append((request.method, request.url.path))
        if request.method == 'GET' and (not outage or not request.url.path.endswith('/profile')):
            return httpx.Response(200, json={})
        return httpx.Response(503, json={'error': {'message': SECRET}})

    def set_status(ws, cid, state, reason, detail, holder):
        writes.append((state, reason))
        return current['status']  # the first two failures leave a connected record connected

    monkeypatch.setattr(google, '_client', lambda: httpx.Client(transport=httpx.MockTransport(provider)))
    monkeypatch.setenv('GOOGLE_OAUTH_CLIENT_ID', 'test-google-client')
    monkeypatch.setenv('GOOGLE_OAUTH_CLIENT_SECRET', 'test-google-secret')
    monkeypatch.setattr(store, 'rows', lambda ws: [current])
    monkeypatch.setattr(store, 'row', lambda ws, cid: current)
    monkeypatch.setattr(store, 'tokens', lambda *args: ('test-access', 'test-refresh'))
    monkeypatch.setattr(store, 'lease', lambda *args: True)
    monkeypatch.setattr(store, 'set_status', set_status)
    monkeypatch.setattr(store, '_cache', {})

    def run():
        result = asyncio.run(sc.run('ws-a', verify_providers=True, role='owner'))
        return next(row for row in result['results'] if row['key'] == 'connections')

    monkeypatch.setattr(sc.Sources, 'available', lambda self, key: key == 'connections')
    assert run() == {'key': 'connections', 'state': 'pass', 'fix': 'connections'}
    assert len(calls) == 2
    outage = True
    failed = {'key': 'connections', 'state': 'fail', 'fix': 'connections',
              'providers': ['google'], 'reasons': ['provider_unavailable']}
    assert run() == failed
    assert len(calls) == 4 and calls[-1][1].endswith('/profile')
    assert writes[-1] == ('unavailable', 'provider_unavailable') and current['status'] == 'connected'

    current['access_expires_at'] = now - timedelta(hours=1)
    assert run() == failed
    assert len(calls) == 5 and calls[-1][0] == 'POST'
    assert writes == [('connected', ''), ('unavailable', 'provider_unavailable'),
                      ('unavailable', 'provider_unavailable')]


@pytest.mark.parametrize('cap_reached,state', [(False, 'pass'), (True, 'fail'),
                                             (None, 'unknown'), ('false', 'unknown'), (0, 'unknown')])
def test_member_spending_uses_only_the_current_role_safe_cap_result(monkeypatch, cap_reached, state):
    from services.usage import ledger

    def summary(ws):
        assert ws == 'ws-a'
        return {'scope': 'member', 'period': '2026-11-01', 'cap_usd': 10, 'cap_reached': cap_reached}

    monkeypatch.setattr(ledger, 'summary', summary)
    assert asyncio.run(sc.line('spending', sc.Sources('ws-a'))) == {
        'key': 'spending', 'state': state, 'fix': 'usage',
    }
