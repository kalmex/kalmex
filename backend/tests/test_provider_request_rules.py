"""Provider request constraints and defaults."""
from __future__ import annotations

import asyncio

import pytest

from tests.chat_provider_fakes import TEST_KEY, FrontFake, outcome

SAY = 'Hello there. This is a short answer of two sentences.'


def built(request):
    """(url, headers, body) exactly as the client would send it."""
    from services.ai.client import prepare
    adapter, info = prepare(request, key=TEST_KEY)
    return adapter.build(request, info, stream=True)


# ------------------------------------------------------------------ the wire


def test_client_refuses_thinking_a_model_rejects():
    """Proves, by construction in the client: a thinking setting the model's catalog entry does not accept is
    refused before sending - between_tools on any model but Sonnet 5.5, with another field, or above effort high;
    disabled on Sonnet 5.5 and Opus 5.5."""
    from services import ai
    from services.ai.client import prepare
    from services.ai.errors import UnsupportedFeatureError
    bad = [('claude-haiku-5-5', {'type': 'between_tools'}, 'low'),
           ('claude-opus-5-5', {'type': 'between_tools'}, 'low'),
           ('claude-sonnet-5-5', {'type': 'between_tools', 'budget_tokens': 100}, 'low'),
           ('claude-sonnet-5-5', {'type': 'between_tools'}, 'xhigh'),
           ('claude-sonnet-5-5', {'type': 'disabled'}, 'low'),
           ('claude-opus-5-5', {'type': 'disabled'}, 'low')]
    for model, th, effort in bad:
        with pytest.raises(UnsupportedFeatureError):
            prepare(ai.Request(model=model, messages=[ai.Message.user('x')], thinking=th, effort=effort), key=TEST_KEY)
    for model, th in (('claude-sonnet-5-5', {'type': 'between_tools'}), ('claude-haiku-5-5', {'type': 'disabled'}),
                      ('claude-haiku-5-5', {'type': 'adaptive'}), ('claude-sonnet-5-5', {})):
        prepare(ai.Request(model=model, messages=[ai.Message.user('x')], thinking=th, effort='low'), key=TEST_KEY)


def test_client_refuses_cache_marks_the_provider_rejects():
    """Proves: more than 4 marks, or a 1 h mark after a 5 min one, is refused before sending, by the
    one function that renders the marks."""
    from services import ai
    from services.ai.client import prepare
    from services.ai.errors import UnsupportedFeatureError
    five = ai.Request(model='claude-sonnet-5-5', system=(ai.Text('s', cache=True),), stable_cache_ttl='long',
                      messages=[ai.Message.user(*(ai.Text(str(i), cache=True) for i in range(4)))])
    late = ai.Request(model='claude-sonnet-5-5', system=(ai.Text('s', cache=True),), cache_ttl='long',
                      stable_cache_ttl='short', messages=[ai.Message.user(ai.Text('w', cache=True))])
    for request in (five, late):
        adapter, info = prepare(request, key=TEST_KEY)
        with pytest.raises(UnsupportedFeatureError):
            adapter.build(request, info, stream=True)


def test_adapter_default_unchanged_for_other_roles():
    """Proves: a request that does not set the new fields is built and streamed exactly as
    before those fields existed - the catalog's adaptive thinking,
    the arguments of every tool streamed as they are written, the automatic cache mark when asked,
    only text, tool_call and done events, and the client's own retry of a
    529."""
    from services import ai
    tool_def = ai.Tool('answer', 'd', {'type': 'object', 'properties': {}, 'required': []})
    request = ai.Request(model='claude-sonnet-5-5', messages=[ai.Message.user('Hi')], tools=(tool_def,), cache=True,
                         system='Be brief.')
    _, _, body = built(request)
    assert body['thinking'] == {'type': 'adaptive'} and body['cache_control'] == {'type': 'ephemeral'}
    assert [t['eager_input_streaming'] for t in body['tools']] == [True]
    n = {'calls': 0}

    def script(call):
        n['calls'] += 1
        return 529 if n['calls'] == 1 else [outcome('answer', say=SAY)]
    fake = FrontFake(script, first_token=0.01, pace=0)

    async def go():
        from services.ai.client import stream_events
        async with fake.client() as http:
            return [e async for e in stream_events(request, http=http, key=TEST_KEY, sleep=lambda s: asyncio.sleep(0))]
    events = asyncio.run(go())
    assert {e.type for e in events} <= {'text', 'tool_call', 'done'} and events[-1].type == 'done'
    assert len(fake.calls) == 2                                     # retried inside the client, as before


# ------------------------------------------------------------------ the parser through the real adapter
