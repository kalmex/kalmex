"""S114: offline outcomes, bounded waits, safe output and workspace routing."""
import asyncio
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from services import workspace_check as sc


class Fake(sc.Sources):
    optional = frozenset(sc.OPTIONAL)

    def __init__(self, workspace='business-a', plan='core', enabled=True):
        super().__init__(workspace)
        self.tier, self.enabled, self.calls = plan, enabled, []

    def available(self, key):
        return True

    async def plan(self):
        return self.tier

    async def hosted_enabled(self):
        return self.enabled

    def __getattribute__(self, name):
        if name in sc.CORE + sc.HOSTED + sc.OPTIONAL:
            async def probe():
                self.calls.append((self.workspace, name))
                return sc.Result(sc.PASS, days=12, balance=30)
            return probe
        return super().__getattribute__(name)


@pytest.mark.parametrize('key', sorted(set(sc.CORE + sc.HOSTED + sc.OPTIONAL)))
@pytest.mark.parametrize('outcome', ['pass', 'fail', 'timeout', 'exception', 'invalid'])
def test_every_line_pass_failure_timeout_and_safe_error(monkeypatch, key, outcome):
    monkeypatch.setattr(sc, 'TIMEOUT', .01)
    async def probe():
        if outcome == 'timeout':
            await asyncio.sleep(2)
        if outcome == 'exception':
            raise RuntimeError('secret-canary-provider-body')
        if outcome == 'invalid':
            return {'secret': 'secret-canary-provider-body'}
        return sc.Result(outcome, code='secret-canary-provider-body',
                         providers=('google', 'secret-canary-provider-body'))
    row = asyncio.run(sc.line(key, SimpleNamespace(**{key: probe})))
    assert row['state'] == (outcome if outcome in ('pass', 'fail') else 'unknown')
    assert row['fix'] in sc.FIXES.values()
    assert 'secret-canary' not in json.dumps(row)
    if outcome == 'pass':
        assert 'providers' not in row


@pytest.mark.parametrize('plan,enabled,expected', [
    ('core', True, set(sc.CORE) | {'provider_balance'}),
    ('lite', True, set(sc.HOSTED) | {'credits', 'payment'}),
    ('pro', True, set(sc.HOSTED) | {'credits', 'payment'}),
    ('pro', False, set(sc.CORE) | {'provider_balance'}),
])
def test_plan_flag_and_source_presence(plan, enabled, expected):
    fake = Fake(plan=plan, enabled=enabled)
    result = asyncio.run(sc.run('business-a', sources=fake))
    assert {r['key'] for r in result['results']} == expected
    assert result['verdict'] == 'clear'
    assert all(ws == 'business-a' for ws, _ in fake.calls)
    fake.optional = frozenset()
    result = asyncio.run(sc.run('business-a', sources=fake))
    assert not set(sc.OPTIONAL) & {r['key'] for r in result['results']}


@pytest.mark.parametrize('state', ['fail', 'unknown', 'timeout'])
def test_whole_run_is_bounded_and_never_closes_unchecked(monkeypatch, state):
    import time
    monkeypatch.setattr(sc, 'TIMEOUT', .01)
    class Unhealthy(Fake):
        def __getattribute__(self, name):
            if name in sc.CORE + sc.HOSTED + sc.OPTIONAL:
                async def probe():
                    if state == 'timeout':
                        await asyncio.sleep(5)
                    return sc.Result(state)
                return probe
            return super().__getattribute__(name)
    start = time.monotonic()
    result = asyncio.run(sc.run('business-a', sources=Unhealthy()))
    assert time.monotonic() - start < 1, 'S114 checks must run concurrently'
    assert len(result['results']) == len(sc.CORE) + 1
    assert result['verdict'] == 'fault'
    assert all(r['state'] != 'pass' for r in result['results'])


def test_missing_backup_is_not_a_pass(monkeypatch):
    monkeypatch.delenv('KALMEX_BACKUP_MANIFEST', raising=False)
    assert asyncio.run(sc.Sources('business-a').backup()).state == 'unknown'


@pytest.mark.parametrize('age,expected', [(60, 'pass'), (100000, 'fail'), (-60, 'unknown')])
def test_published_backup_age(tmp_path, monkeypatch, age, expected):
    monkeypatch.setenv('KALMEX_BACKUP_INTERVAL_HOURS', '24')
    from datetime import datetime, timedelta, timezone
    path = tmp_path / 'manifest.json'
    (tmp_path / 'rows').mkdir()
    hashes = {}
    for name in ('database.dump', 'rows/storage.objects.json'):
        payload = name.encode('utf-8')
        (tmp_path / name).write_bytes(payload)
        hashes[name] = hashlib.sha256(payload).hexdigest()
    path.write_text(json.dumps({'version': 1, 'captured_at': (datetime.now(timezone.utc) - timedelta(seconds=age)).isoformat(),
                               'hashes': hashes}))
    monkeypatch.setenv('KALMEX_BACKUP_MANIFEST', str(path))
    assert asyncio.run(sc.Sources('business-a').backup()).state == expected


def test_backup_never_exports_manifest_or_errors(tmp_path, monkeypatch):
    path = tmp_path / 'manifest.json'
    path.write_text('private-canary-invalid-json')
    monkeypatch.setenv('KALMEX_BACKUP_MANIFEST', str(path))
    row = asyncio.run(sc.line('backup', sc.Sources('business-a')))
    assert row['state'] == 'fail' and row['code'] == 'backup_invalid'
    assert 'private-canary' not in json.dumps(row)


def test_sources_use_own_vault_keys_and_only_free_model_lists(monkeypatch):
    from services import vault
    from services.ai import model_lists
    seen = []
    def load(ws, **kwargs):
        seen.append(('vault', ws))
        return {'ANTHROPIC_API_KEY': ws + '-private-canary'}
    async def fetch(provider, key):
        seen.append(('free-list', key))
        return [{'model': 'fake-model', 'status': 'current'}]
    monkeypatch.setattr(vault, 'load', load)
    monkeypatch.setattr(model_lists, 'fetch', fetch)
    async def both():
        return await asyncio.gather(
            sc.Sources('business-a', verify_providers=True).ai_keys(),
            sc.Sources('business-b', verify_providers=True).ai_keys(),
        )
    assert all(r.state == 'pass' for r in asyncio.run(both()))
    assert set(seen) == {('vault', 'business-a'), ('vault', 'business-b'),
                         ('free-list', 'business-a-private-canary'), ('free-list', 'business-b-private-canary')}


@pytest.mark.parametrize('state', ['connected', 'needs_reconnect', 'unavailable'])
def test_connection_checks_only_own_rows_and_names_only_failures(monkeypatch, state):
    from services.connectors import store, health
    seen = []
    monkeypatch.setattr(store, 'rows', lambda ws: [{'id': ws + '-connection', 'provider': 'google'}])
    def check(ws, row, *, prove):
        assert prove is False
        seen.append((ws, row['id']))
        return {'status': state, 'probe_ok': state == 'connected', 'secret': 'never-export'}
    monkeypatch.setattr(health, 'check', check)
    result = asyncio.run(sc.line('connections', sc.Sources('business-b', verify_providers=True, role='owner')))
    assert seen == [('business-b', 'business-b-connection')]
    assert result['state'] == ('pass' if state == 'connected' else 'fail')
    assert ('providers' in result) == (state != 'connected')
    assert 'never-export' not in json.dumps(result)


@pytest.mark.parametrize('reached,state', [(False, 'pass'), (True, 'fail'), (None, 'unknown')])
def test_real_spend_adapter(monkeypatch, reached, state):
    from services.usage import ledger
    seen = []
    def summary(ws):
        seen.append(ws)
        return {'cap_reached': reached}
    monkeypatch.setattr(ledger, 'summary', summary)
    assert asyncio.run(sc.Sources('business-b').spending()).state == state
    assert seen == ['business-b']


def test_route_requires_auth_and_passes_verified_workspace(monkeypatch):
    from fastapi import FastAPI, HTTPException
    from fastapi.testclient import TestClient
    from routers import system_check
    from services.auth import Principal, current_principal, current_user
    app = FastAPI()
    app.include_router(system_check.router)
    async def refused():
        raise HTTPException(401)
    app.dependency_overrides[current_user] = refused
    app.dependency_overrides[current_principal] = refused
    runner = AsyncMock(return_value={'results': [], 'verdict': 'fault'})
    monkeypatch.setattr(system_check.system_check, 'run', runner)
    with TestClient(app) as client:
        assert client.get('/system-check/run').status_code == 405
        assert client.post('/system-check/run').status_code == 401
        assert not runner.called
        app.dependency_overrides[current_user] = lambda: 'business-b'
        app.dependency_overrides[current_principal] = lambda: Principal('p-1', 's-1', 'business-b', 'owner')
        assert client.post('/system-check/run?workspace=business-a', json={'workspace': 'business-a'}).status_code == 200
        runner.assert_awaited_once_with('business-b', role='owner', person_id='p-1')
        assert client.get('/system-check/stream').status_code == 404
