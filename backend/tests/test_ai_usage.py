"""Go/no-go test 4: the token numbers the adapter records equal the provider's own numbers, exactly.

The provider's numbers are read straight from the response bytes by the live check script's own reader
(written separately from the adapters). Also checked here: cost from the catalog prices, and that the
catalog agrees with the older price tables still used by the conversation path.
"""
from datetime import date

import pytest

from services import ai
from services.ai import catalog, conformance
from _ai_fakes import MODELS, Capture, answer, call, fixture, live_check_module, prior_tool_call, run

PROVIDERS = tuple(MODELS)
WIRE = live_check_module()


@pytest.mark.parametrize('provider', PROVIDERS)
@pytest.mark.parametrize('kind_name', [k.name for k in conformance.KINDS])
def test_usage_equals_the_providers_numbers_exactly(provider, kind_name):
    kind = conformance.BY_NAME[kind_name]
    prior = prior_tool_call(provider) if kind_name == 'tool_result' else None
    request = kind.build(MODELS[provider], prior)
    resp, _ = run(call(request, Capture(lambda r: answer(provider, kind_name)), stream=kind.stream))
    raw, streamed = fixture(provider, kind_name)
    wire = WIRE.wire_usage(provider, raw, streamed)
    assert dict(resp.usage.raw) == wire
    expected = WIRE.expected_numbers(provider, wire)
    assert {k: getattr(resp.usage, k) for k in expected} == expected


def test_cache_numbers_from_each_provider():
    anthropic = run(call(conformance.BY_NAME['cached_prefix'].build('claude-haiku-5-5', None),
                         Capture(lambda r: answer('anthropic', 'cached_prefix'))))[0].usage
    assert anthropic.cache_read_tokens > 7000 and anthropic.input_tokens == (
        anthropic.raw['input_tokens'] + anthropic.raw['cache_read_input_tokens'] + anthropic.raw['cache_creation_input_tokens'])
    openai = run(call(conformance.BY_NAME['cached_prefix'].build('gpt-6-luna', None),
                      Capture(lambda r: answer('openai', 'cached_prefix'))))[0].usage
    assert openai.cache_read_tokens == 7936 and openai.uncached_input_tokens == 8012 - 7936
    google = run(call(conformance.BY_NAME['cached_prefix'].build('gemini-3.8-flash', None),
                      Capture(lambda r: answer('google', 'cached_prefix'))))[0].usage
    assert google.cache_read_tokens == 7884 and google.reasoning_tokens == 35 and google.output_tokens == 39


def test_cost_follows_the_published_prices():
    u = ai.Usage(input_tokens=10_000, output_tokens=1_000, cache_read_tokens=6_000, cache_write_tokens=2_000)
    # Claude Opus 5.5: 4 / 20 per million, cache read 0.20, 5-minute writes 1.25 x input
    assert catalog.cost('claude-opus-5-5', u) == pytest.approx((2_000 * 4 + 6_000 * 0.2 + 2_000 * 5 + 1_000 * 20) / 1e6)
    long = ai.Usage(input_tokens=10_000, output_tokens=0, cache_write_tokens=2_000, cache_write_long_tokens=2_000)
    assert catalog.cost('claude-opus-5-5', long) == pytest.approx((8_000 * 4 + 2_000 * 8) / 1e6)   # 1-hour writes 2 x
    assert catalog.cost('gpt-6.1-sol', long) == pytest.approx((8_000 * 2 + 2_000 * 5) / 1e6)       # 12-hour writes 2.5 x
    # long prompts: Haiku 5.5 above 100k input, GPT above 272k, Gemini 3.1 Pro above 200k
    assert catalog.cost('claude-haiku-5-5', ai.Usage(input_tokens=200_000, output_tokens=1_000)) == pytest.approx(
        (200_000 * 0.5 + 1_000 * 2.5) / 1e6)
    assert catalog.cost('gpt-6-luna', ai.Usage(input_tokens=300_000, output_tokens=1_000)) == pytest.approx(
        (300_000 * 0.2 + 1_000 * 0.75) / 1e6)
    # announced price changes apply from their dates
    flash = ai.Usage(input_tokens=1_000_000, output_tokens=0)
    assert catalog.cost('gemini-3.8-flash', flash, on=date(2026, 12, 31)) == pytest.approx(0.75)
    assert catalog.cost('gemini-3.8-flash', flash, on=date(2027, 1, 1)) == pytest.approx(1.5)
    assert catalog.cost('gemini-4-argon', flash, on=date(2026, 12, 1)) == pytest.approx(4.0)
    assert catalog.cost('claude-future-9', flash) is None


def test_live_cache_reads_make_a_repeated_prefix_much_cheaper():
    """Recorded live: the repeated 8,008-token prompt read 8,004 tokens from the cache."""
    u = run(call(conformance.BY_NAME['cached_prefix'].build('claude-haiku-5-5', None),
                 Capture(lambda r: answer('anthropic', 'cached_prefix'))))[0].usage
    cached = catalog.cost('claude-haiku-5-5', u)
    uncached = catalog.cost('claude-haiku-5-5', ai.Usage(input_tokens=u.input_tokens, output_tokens=u.output_tokens))
    assert cached < uncached * 0.25


def test_catalog_agrees_with_the_older_price_tables():
    from services.main_brain_settings import MODELS as LEGACY
    data = catalog.data()['models']
    for model, (provider, _levels, incoming, outgoing) in LEGACY.items():
        assert data[model]['provider'] == provider, model
        assert (data[model]['prices']['input'], data[model]['prices']['output']) == (incoming, outgoing), model


def test_launch_proposal_names_current_catalog_models_one_fast_one_top_per_provider():
    proposal = catalog.launch_proposal()
    for provider in ('anthropic', 'openai', 'google'):
        fast, top = proposal[provider]['fast'], proposal[provider]['top']
        for model in (fast, top):
            info = catalog.model_info(model)
            assert info.known and info.provider == provider and info.entry['status'] == 'current'
        assert catalog.prices(fast)['input'] < catalog.prices(top)['input']
    assert 'confirmation' in proposal['status']


def test_every_catalog_entry_is_complete():
    providers = catalog.data()['providers']
    for model, entry in catalog.data()['models'].items():
        assert entry['provider'] in providers and any(model.startswith(p) for p in providers[entry['provider']]['id_prefixes'])
        assert {'input', 'output', 'cache_read'} <= set(entry['prices']) and entry['verified']
        assert entry['status'] in ('current', 'legacy', 'preview', 'retired')


@pytest.mark.parametrize('provider', PROVIDERS)
@pytest.mark.parametrize('point', ['unsent', 'sent', 'first', 'text', 'last', 'final'])
@pytest.mark.parametrize('failure', ['stop', 'disconnect', 'timeout'])
def test_interrupted_stream_price(provider, point, failure, monkeypatch):
    """Replay the saved provider stream to each boundary through the production HTTP client and settlement."""
    import asyncio
    import json
    import httpx
    from services.mind.money import Call
    from services.usage import ledger
    from _ai_fakes import KEY

    request = conformance.BY_NAME['stream'].build(MODELS[provider], None)
    raw, _ = fixture(provider, 'stream')
    frames = raw.replace(b'\r\n', b'\n').strip().split(b'\n\n')
    text = [i for i, frame in enumerate(frames) if any(x in frame for x in
            (b'text_delta', b'output_text.delta', b'"parts"'))]
    end = {'unsent': 0, 'sent': 0, 'first': 1, 'text': text[0]+1, 'last': text[-1]+1, 'final': len(frames)}[point]
    fault = {'stop': asyncio.CancelledError, 'disconnect': httpx.ReadError, 'timeout': httpx.ReadTimeout}[failure]

    class Cut(httpx.AsyncByteStream):
        async def __aiter__(self):
            for frame in frames[:end]:
                yield frame + b'\n\n'
            raise fault('cut')

    rows = []
    monkeypatch.setattr(ledger, 'reserve', lambda **_: 'one')
    monkeypatch.setattr(ledger, 'settle', lambda key, **row: rows.append((key, row)))

    async def replay():
        async with Capture(lambda r: httpx.Response(200, stream=Cut())).client() as client:
            try:
                async with Call('ws', request.model, 0.34, 8192, 'turn:one') as a:
                    if point != 'unsent':
                        async for event in ai.stream(request, key=KEY, http=client, progress=a.progress,
                                                     retry=ai.retry.NO_RETRIES):
                            if event.type == 'done':
                                a.response = event.response
            except (ai.errors.ProviderError, asyncio.CancelledError):
                pass
            await a.settled

    run(replay())
    assert len(rows) == 1 and rows[0][0] == 'one'
    row = rows[0][1]
    if point == 'unsent':
        assert row['cost'] == 0
        return
    counts = WIRE.expected_numbers(provider, WIRE.wire_usage(provider, raw, True))
    if point == 'final':
        assert row['basis'] == 'measured'
        assert row['cost'] == pytest.approx(catalog.cost(request.model, ai.Usage(**counts)))
        return
    assert 0 < row['cost'] < 0.34
    # The first Google event already includes text and thoughts. Unreported reasoning is unknowable.
    if point == 'sent' or (point == 'first' and provider != 'google'):
        initial = 0
        if point == 'first' and provider == 'anthropic':
            initial = json.loads(frames[0].split(b'data: ')[1])['message']['usage']['output_tokens']
        expected = catalog.cost(request.model, ai.Usage(input_tokens=counts['input_tokens'], output_tokens=initial))
        assert expected * 0.95 <= row['cost'] <= expected * 1.25, row
    if point == 'text' or (point == 'first' and provider == 'google'):
        # First visible segments: "One, two, three, four,", "One", "One, two" with reported thoughts.
        prefix = {'anthropic': 8, 'openai': 1, 'google': 3 + counts['reasoning_tokens']}[provider]
        expected = catalog.cost(request.model, ai.Usage(input_tokens=counts['input_tokens'], output_tokens=prefix))
        assert expected * 0.95 <= row['cost'] <= expected * 1.25, row
    if point == 'last':
        visible = counts['output_tokens'] - (counts['reasoning_tokens'] if provider == 'openai' else 0)
        expected = catalog.cost(request.model, ai.Usage(input_tokens=counts['input_tokens'], output_tokens=visible))
        assert expected * 0.95 <= row['cost'] <= expected * 1.25, row


def test_entire_prompt_is_counted():
    from services.usage.ended import input_tokens
    base = {'messages': [{'role': 'user', 'content': 'Hello'}]}
    for key in ('system', 'tools', 'output_config', 'instructions', 'previous_history'):
        assert input_tokens('anthropic', {**base, key: {'description': 'word ' * 800}}) >= 800
