"""Feature 2.2: the model router's rules without a database (the database and API flows are
db/tests/test_ai_router.py and db/tests/test_ai_router_isolation.py).

- the router never chooses (S10 - MODEL-SELECTOR-M3: the one setting does, services/ai/selection.py): what can run
  here (a key, listed, not retired, priced, images only on a model that reads them) for the one reader and the
  picker; a model that cannot run is refused with its reason, never switched;
- the daily model lists of the three providers normalised (recorded answers: Anthropic live, OpenAI and
  Google from their documented shapes), new and retiring models, non-text models left out;
- the time limits (S09 and S17 notes): silence before the answer is bounded, a timeout is retried at most
  once and only when nothing was billed, and the attempt limit grows with the output limit;
- Claude Haiku 5.5 accepts forced tool choice; the other Claude models are still refused locally;
- what a failed request costs in the request log.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest

from services import ai
from services.ai import catalog, model_lists, router
from services.ai.retry import RetryPolicy, may_be_billed

ROOT = str(Path(__file__).resolve().parents[2])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from db.tests.chat_stream_fakes import LISTS  # noqa: E402  the one home of the recorded lists


def pages(provider):
    data = json.loads((LISTS / f'{provider}.json').read_text(encoding='utf-8'))
    return data['pages'] if 'pages' in data else [data]


def rows(provider):
    key = 'models' if provider == 'google' else 'data'
    return [r for p in pages(provider) for r in p[key]]


def avail(keys=('anthropic',), lists=None):
    listed = {p: None for p in router.PROVIDER_ORDER}
    for p, models in (lists or {}).items():
        listed[p] = {m: {'model': m, 'status': s} for m, s in models.items()}
    return router.Availability('ws-test', {p: p in keys for p in router.PROVIDER_ORDER}, listed)


# ------------------------------------------------------------------ which model runs

def test_the_router_holds_no_job_types_and_no_choice():
    """One path: which model runs a kind of work is the one setting's; the router keeps no job types, no
    defaults, no saved choices and no smart branch."""
    for gone in ('JOB_TYPES', 'resolve', 'default_model', '_read_choices', 'takes_smart_route', 'save_choice_sync'):
        assert not hasattr(router, gone), gone
    assert 'choices' not in router.Availability.__dataclass_fields__


def test_retired_new_and_unlisted_models():
    a = avail(keys=('anthropic',), lists={'anthropic': {'claude-sonnet-5-5': 'retired', 'claude-opus-5-5': 'current',
                                                        'claude-sonnet-5-7': 'current', 'claude-haiku-5-5': 'retiring'}})
    assert a.can_run('claude-sonnet-5-5')[:2] == (False, 'retired')
    assert a.can_run('claude-sonnet-5-7')[:2] == (False, 'unpriced')        # new: listed, no price yet
    assert a.can_run('claude-fable-5-1')[:2] == (False, 'not_listed')       # not listed for this key
    assert a.can_run('claude-haiku-5-5')[0]                                  # retiring still runs
    view = router.picker(a)
    states = {m['id']: m['state'] for m in view['models'] if m['provider'] == 'anthropic'}
    assert states == {'claude-haiku-5-5': 'retiring', 'claude-opus-5-5': 'current', 'claude-sonnet-5-5': 'retired',
                      'claude-sonnet-5-7': 'new'}
    assert not next(m for m in view['models'] if m['id'] == 'claude-sonnet-5-7')['selectable']
    assert all(not m['selectable'] and m['reason'] == 'no_key' for m in view['models'] if m['provider'] == 'openai')


def test_pictures_need_a_model_that_reads_images(monkeypatch):
    a = avail(keys=('anthropic',))
    entry = dict(catalog.data()['models']['claude-haiku-5-5'], image_input=False)
    monkeypatch.setitem(catalog.data()['models'], 'claude-text-only', entry)
    assert a.can_run('claude-text-only', 'pictures')[:2] == (False, 'no_images')
    assert a.can_run('claude-text-only', 'search')[0]


def test_no_key_at_all():
    a = avail(keys=())
    assert all(a.can_run(m)[1] == 'no_key' for m in ('claude-sonnet-5-5', 'gpt-6.1-sol', 'gemini-3.8-flash'))


def test_a_thinking_level_must_be_the_models():
    assert router.check_effort('claude-haiku-5-5', 'auto') is None
    assert router.check_effort('claude-haiku-5-5', 'max') == 'max'
    with pytest.raises(router.BadEffort):
        router.check_effort('claude-haiku-5-5', 'turbo')


def test_an_unknown_kind_is_refused_before_anything_is_sent(monkeypatch):
    sent = []
    monkeypatch.setattr(ai, 'complete', lambda *a, **k: sent.append(a))
    with pytest.raises(router.RouterError):
        asyncio.run(router.run('poetry', model='claude-haiku-5-5', prompt='hi', workspace_id='ws-test'))
    assert not sent


# ------------------------------------------------------------------ the daily model lists

def test_the_three_lists_normalised():
    ant = model_lists.normalise_anthropic(rows('anthropic'))
    assert [m['model'] for m in ant][:3] == ['claude-haiku-5-5', 'claude-sonnet-5-5', 'claude-opus-5-5']
    assert all(m['status'] == 'current' for m in ant) and ant[0]['details']['capabilities']['image_input'] is True
    oai = {m['model']: m for m in model_lists.normalise_openai(rows('openai'))}
    assert 'gpt-6.1-sol' in oai and 'gpt-image-2' not in oai and 'gpt-realtime-2.1' not in oai
    assert 'text-embedding-3-small' not in oai and 'whisper-1' not in oai and 'gpt-4o-transcribe' not in oai
    assert oai['gpt-5.6-luna']['status'] == 'retiring' and oai['gpt-5.6-luna']['retires_on'] == '2027-03-01'
    goo = {m['model'] for m in model_lists.normalise_google(rows('google'))}
    assert goo == {'gemini-4-argon', 'gemini-3.8-flash', 'gemini-3.6-flash', 'gemini-3.5-flash-lite', 'gemini-3.1-pro-preview'}


def test_anthropic_lifecycle_marks_a_retiring_model():
    listed = model_lists.normalise_anthropic([
        {'id': 'claude-a', 'lifecycle': 'deprecated', 'retires_at': '2026-12-01T00:00:00Z'},
        {'id': 'claude-b', 'lifecycle': 'retired'}, {'id': 'claude-c', 'lifecycle': 'active'}])
    assert [(m['model'], m['status'], m['retires_on']) for m in listed] == [
        ('claude-a', 'retiring', '2026-12-01'), ('claude-c', 'current', None)]


def test_fetch_pages_through_a_list_and_never_shows_the_key():
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        token = request.url.params.get('pageToken')
        return httpx.Response(200, json=pages('google')[1 if token == 'page-2' else 0])

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            return await model_lists.fetch('google', 'secret-google-key', http=http)
    models = asyncio.run(go())
    assert len(seen) == 2 and seen[0].headers['x-goog-api-key'] == 'secret-google-key'
    assert len(models) == 5

    def refused(request):
        return httpx.Response(401, json={'error': {'message': 'bad key secret-openai-key'}})

    async def bad():
        async with httpx.AsyncClient(transport=httpx.MockTransport(refused)) as http:
            return await model_lists.fetch('openai', 'secret-openai-key', http=http)
    with pytest.raises(model_lists.ListError) as caught:
        asyncio.run(bad())
    assert caught.value.kind == 'the key was refused' and 'secret' not in str(caught.value)


def test_an_empty_list_retires_nothing():
    def empty(request):
        return httpx.Response(200, json={'data': [], 'has_more': False})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(empty)) as http:
            return await model_lists.fetch('anthropic', 'k', http=http)
    with pytest.raises(model_lists.ListError):
        asyncio.run(go())


def test_a_list_older_than_a_day_is_read_again():
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    fresh = (now - timedelta(hours=2)).isoformat()
    old = (now - timedelta(hours=30)).isoformat()
    a = avail(keys=('anthropic', 'openai', 'google'))
    a.lists['anthropic'] = {'claude-opus-5-5': {'status': 'current', 'last_seen': fresh}}
    a.lists['openai'] = {'gpt-6.1-sol': {'status': 'current', 'last_seen': old}}
    assert model_lists.stale_providers(a, now=now) == ['openai', 'google']


# ------------------------------------------------------------------ time limits and retries

def test_silence_before_the_answer_is_bounded_and_long_answers_get_time():
    r = ai.Request(model='claude-opus-5-5', messages=(ai.Message.user('hi'),))
    assert r.thinking_timeout == 120.0 and r.timeout is None
    assert catalog.tokens_per_second('claude-opus-5-5') == 71
    assert catalog.attempt_seconds('claude-opus-5-5', 128000, 120.0) > 2700        # about 47 minutes
    assert catalog.attempt_seconds('claude-opus-5-5', 16000, 120.0) == pytest.approx(120 + 1.5 * 16000 / 71)
    assert catalog.attempt_seconds('claude-haiku-5-5', 100, 120.0) == 180.0        # never under 180 s
    from services.ai.client import with_time_limit
    assert with_time_limit(r).timeout == pytest.approx(catalog.attempt_seconds('claude-opus-5-5', 16000, 120.0))
    assert with_time_limit(ai.Request(model='claude-opus-5-5', messages=(), timeout=5)).timeout == 5


def test_a_timeout_is_retried_at_most_once_and_only_when_nothing_was_billed():
    policy = RetryPolicy(max_retries=3, base_delay=0.0, jitter=0.0)
    not_sent = ai.ProviderTimeoutError('x', provider='anthropic', code='ConnectTimeout')
    sent = ai.ProviderTimeoutError('x', provider='anthropic', code='ReadTimeout')
    provider_504 = ai.ProviderTimeoutError('x', provider='anthropic', status=504)
    assert not may_be_billed(not_sent) and may_be_billed(sent) and not may_be_billed(provider_504)
    assert policy.delay(not_sent, 0) is not None and policy.delay(not_sent, 1) is None
    assert policy.delay(provider_504, 0) is not None and policy.delay(provider_504, 1) is None
    assert policy.delay(sent, 0) is None
    assert policy.delay(ai.ServerError('x', provider='anthropic', status=529), 2) is not None   # others unchanged


def test_a_silent_model_is_given_up_after_the_thinking_limit_once():
    attempts = []

    async def handler(request):
        attempts.append(1)
        await asyncio.sleep(5)        # never answers: silent before its first byte

    async def go():
        request = ai.Request(model='claude-haiku-5-5', messages=(ai.Message.user('hi'),), thinking_timeout=0.3, timeout=30)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            started = asyncio.get_running_loop().time()
            with pytest.raises(ai.ProviderTimeoutError) as caught:
                async for _ in ai.stream(request, http=http, key='k'):
                    pass
            return caught.value, asyncio.get_running_loop().time() - started
    error, seconds = asyncio.run(go())
    assert len(attempts) == 1 and error.attempts == 1 and seconds < 3     # may be billed: not repeated
    assert 'no data for 0.3 s' in error.message


# ------------------------------------------------------------------ forced tool choice and costs

def test_haiku_5_5_accepts_forced_tool_choice_and_the_others_are_refused():
    tool = ai.Tool('lookup', 'Look up a customer', {'type': 'object', 'properties': {'name': {'type': 'string'}}})
    request = ai.Request(model='claude-haiku-5-5', messages=(ai.Message.user('find Dana'),), tools=(tool,),
                         tool_choice='lookup')
    from services.ai.client import prepare
    adapter, info = prepare(request, key='k')
    _, _, body = adapter.build(request, info, stream=False)
    assert info.forced_tool_choice and body['tool_choice'] == {'type': 'tool', 'name': 'lookup'}
    for model in ('claude-opus-5-5', 'claude-sonnet-5-5', 'claude-fable-5-1'):
        with pytest.raises(ai.UnsupportedFeatureError):
            prepare(ai.Request(model=model, messages=request.messages, tools=(tool,), tool_choice='required'), key='k')


def test_what_a_failed_request_costs():
    request = ai.Request(model='claude-haiku-5-5', messages=(ai.Message.user('x' * 4000),))
    cost, basis, usage = router.failure_cost(ai.ServerError('busy', provider='anthropic', status=529), request)
    assert (cost, basis) == (0.0, 'not_billed')
    cost, basis, usage = router.failure_cost(ai.ProviderTimeoutError('slow', provider='anthropic', code='ReadTimeout'), request)
    assert basis == 'estimated' and usage.input_tokens == 1000 and cost > 0
    cut = ai.StreamInterruptedError('cut', provider='anthropic', partial_text='y' * 400)
    cost, basis, usage = router.failure_cost(cut, request)
    assert basis == 'estimated' and usage.output_tokens == 100


def test_sonnet_5_5_cache_read_price_is_the_pages():
    assert catalog.prices('claude-sonnet-5-5')['cache_read'] == 0.1
