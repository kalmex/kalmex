"""S10.33 point 8g: a saved key is tested by one real, smallest call; green means tested. Stand-in providers (the recorded and
documented answer shapes of Anthropic, OpenAI and Google over a mock transport); no real AI, no key value anywhere."""
from __future__ import annotations

import asyncio

import httpx
import pytest

from services.ai import health, key_trial, router
from tests._ai_fakes import answer

PROVIDERS = ('anthropic', 'openai', 'google')


@pytest.fixture
def world(monkeypatch):
    seen = {'notes': [], 'logs': []}
    monkeypatch.setattr('services.connections.connection', lambda name, default=None, workspace_id=None: 'stand-in-key')
    monkeypatch.setattr(health, 'note', lambda ws, provider, word: seen['notes'].append((provider, word)))
    monkeypatch.setattr(router, 'record_sync', lambda ws, entry: seen['logs'].append(entry) or 'log1')
    return seen


def _run(provider, handler):
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            return await key_trial.run('ws-1', provider, http=http)
    return asyncio.run(go())


@pytest.mark.parametrize('provider', PROVIDERS)
def test_a_good_answer_is_green_and_is_in_the_usage_log_with_its_cost(world, provider):
    seen_requests = []

    def handler(request):
        seen_requests.append(request)
        return answer(provider, 'stream')
    got = _run(provider, handler)
    assert got['state'] == 'ok' and got['model'] == key_trial.cheapest(provider)
    assert world['notes'] == [(provider, 'ok')]
    assert len(seen_requests) == 1                                  # one call, the smallest
    assert world['logs'] and world['logs'][0]['feature'] == 'ai.key_test' and world['logs'][0]['status'] == 'ok'
    assert 'cost_usd' in got and got['cost_usd'] >= 0


@pytest.mark.parametrize('provider', PROVIDERS)
@pytest.mark.parametrize('status,word', [(401, 'rejected'), (402, 'no_credit'), (403, 'not_allowed'), (529, 'unreachable')])
def test_a_bad_answer_is_red_or_amber_in_words_never_green(world, provider, status, word):
    def handler(request):
        body = {'error': {'type': 'error', 'message': 'x', 'status': 'PERMISSION_DENIED' if status == 403 else 'ERR',
                          'code': 'insufficient_quota' if status == 402 else 'x'}}
        return httpx.Response(status, json=body)
    got = _run(provider, handler)
    assert got['state'] == word and world['notes'] == [(provider, word)]


def test_the_cheapest_ready_model_of_each_provider_is_a_priced_model_of_it():
    from services.ai import catalog
    for provider in PROVIDERS:
        model = key_trial.cheapest(provider)
        assert model and catalog.provider_for(model) == provider and catalog.prices(model)
        others = [m for m, e in catalog.default().models.items() if e.get('provider') == provider and e.get('status') != 'retired'
                  and catalog.prices(m) and catalog.default().ready_for(m, 'conversation')]
        if others and catalog.default().ready_for(model, 'conversation'):
            cost = lambda m: float(catalog.prices(m)['input']) + float(catalog.prices(m)['output'])
            assert cost(model) <= min(cost(m) for m in others)


def test_no_key_is_neither_green_nor_recorded(monkeypatch):
    monkeypatch.setattr('services.connections.connection', lambda name, default=None, workspace_id=None: None)
    notes = []
    monkeypatch.setattr(health, 'note', lambda *a: notes.append(a))
    got = _run('openai', lambda request: httpx.Response(200))
    assert got['state'] == 'no_key' and notes == []


def test_a_real_call_that_works_refreshes_the_good_word_and_a_bad_one_turns_it_red(monkeypatch):
    rows = {}
    notes = []
    monkeypatch.setattr(health, 'read_rows', lambda ws: dict(rows))
    monkeypatch.setattr(health, 'note', lambda ws, p, w: notes.append((p, w)))
    health.clear_if_bad('ws', 'openai')
    assert notes == [('openai', 'ok')]                                   # a first success writes "checked at"
    notes.clear()
    from datetime import datetime, timezone
    rows['openai'] = {'state': 'ok', 'at': datetime.now(timezone.utc).isoformat()}
    health.clear_if_bad('ws', 'openai')
    assert notes == []                                                   # fresh: no write on every answer
    rows['openai'] = {'state': 'ok', 'at': '2026-01-01T00:00:00+00:00'}
    health.clear_if_bad('ws', 'openai')
    assert notes == [('openai', 'ok')]                                   # old: refreshed
    notes.clear()
    health.note_error('ws', 'openai', 'authentication')
    health.note_error('ws', 'openai', 'quota_exceeded')
    assert notes == [('openai', 'rejected'), ('openai', 'no_credit')]
