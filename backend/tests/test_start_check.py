"""Offline acceptance for the first sign-in, worker report and ledger."""
import asyncio
import json
import sys
from pathlib import Path

import pytest
from services import runtime_settings as settings, system_check
from services.workspace_check import Sources

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize('program,setting', [(program, s) for program in settings.BOTH
                                            for s in settings.settings_for(program) if s.required])
@pytest.mark.parametrize('value', [None, '', '  '])
def test_required_names_only(program, setting, value):
    env = {s.name: 'private-canary' for s in settings.settings_for(program) if s.required}
    settings.require(program, env)
    del env[setting.name]
    if value is not None:
        env[setting.name] = value
    with pytest.raises(RuntimeError) as error:
        settings.require(program, env)
    assert str(error.value) == 'Missing ' + program + ' settings: ' + setting.name
    if setting.alias:
        settings.require(program, {**env, setting.alias: 'private-canary'})


def test_compose_and_guide():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from tools.self_host.settings import guide, inputs
    services = json.loads((ROOT / 'compose.yaml').read_text())['services']
    for program, service in zip(settings.BOTH, ['backend', 'worker']):
        assert inputs(program).items() <= services[service]['environment'].items()
    assert guide() == (ROOT / 'docs/self-host/SETTINGS.md').read_text()
    assert 'require(WEB)' in (ROOT / 'backend/main.py').read_text()
    assert 'require(BACKGROUND)' in (ROOT / 'backend/worker.py').read_text()


def test_worker_settings_do_not_use_the_web_copy(monkeypatch):
    for s in settings.SETTINGS:
        monkeypatch.setenv(s.name, 'private-canary')
    names = settings.configured(settings.BACKGROUND)
    names.remove('GOOGLE_OAUTH_CLIENT_SECRET')
    rows = list(system_check.settings_lines(names))
    assert 'private-canary' not in json.dumps(rows)
    assert [r['key'] for r in rows if r['state'] == 'failed'] == ['background.GOOGLE_OAUTH_CLIENT_SECRET']
    monkeypatch.delenv('GOOGLE_OAUTH_CLIENT_SECRET')
    monkeypatch.delenv('GOOGLE_OAUTH_CLIENT_ID')
    names.remove('GOOGLE_OAUTH_CLIENT_ID')
    rows = list(system_check.settings_lines(names))
    assert not any(r['state'] == 'failed' for r in rows)
    # optional features nobody set up are one line, with no name of a setting
    off = [r for r in rows if r['state'] == 'not_tested']
    assert [r['key'] for r in off] == ['optional'] and 'GOOGLE' not in off[0]['words']
    assert list(system_check.settings_lines(None))[-1]['state'] == 'not_tested'


def test_current_key_and_selected_models(monkeypatch):
    from services import vault, supabase_client
    from services.ai import selection, model_lists
    from services.workspace_check import Result, PASS
    seen = []
    monkeypatch.setattr(supabase_client, 'get_supabase', lambda: object())
    monkeypatch.setattr(vault, 'load', lambda ws, **kw: {'OPENAI_API_KEY': 'private-canary'})
    monkeypatch.setattr(selection, 'resolve', lambda kind, **kw: selection.Choice(kind, kind, 'openai'))
    async def probe(provider, key):
        seen.append(provider)
        if len(seen) > 1:
            raise model_lists.ListError(provider, key, 401 if len(seen) == 2 else 503)
        return [{'model': 'conversation'}]
    async def ok(self):
        return Result(PASS)
    for name in ('spending', 'database', 'connections', 'worker'):
        monkeypatch.setattr(Sources, name, ok)
    monkeypatch.setattr(model_lists, 'fetch', probe)
    def check():
        rows = asyncio.run(system_check.run('workspace', role='member', person_id='person'))
        assert 'private-canary' not in json.dumps(rows)
        assert all({'state', 'words', 'action', 'key'} <= r.keys() for r in rows)
        return {r['key']: r['state'] for r in rows}
    rows = check()
    assert rows['brain'] == rows['key.openai'] == 'ok' and rows['jobs'] == 'failed'
    assert check()['key.openai'] == 'failed'
    assert check()['key.openai'] == 'not_tested'
    assert len(seen) == 3


def test_recent_requests_share_usage(monkeypatch):
    from routers import ai_models, usage
    from services import supabase_client
    from services.registry import reads
    from services.usage import ledger
    client = object()
    rows = [dict(id=str(i), feature=feature, cost_usd=amount, reserved_at='2026-12-15', build='private-canary')
            for i, (feature, amount) in enumerate([('chat', .05), ('jobs', .23), ('search', .005)])]
    def read(db, workspace, operation, **kw):
        assert db is client and workspace == 'business' and operation == 'rows'
        return rows, False
    monkeypatch.setattr(reads, 'costs_charges', read)
    monkeypatch.setattr(supabase_client, 'get_supabase', lambda: client)
    monkeypatch.setattr(usage, 'get_supabase', lambda: client)
    monkeypatch.setattr(ledger, 'caller_sees_figures', lambda: False)
    charges = asyncio.run(usage.ledger_rows(user_id='business'))['charges']
    recent = asyncio.run(ai_models.requests(20, 0, 'business'))
    assert recent['scope'] == 'member' and 'private-canary' not in json.dumps(recent)
    assert [(r['id'], r['cost_usd']) for r in recent['items']] == [(r['id'], r['cost_usd']) for r in charges]
