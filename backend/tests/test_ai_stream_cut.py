"""Go/no-go test 3: a connection lost halfway through a streamed answer.

A real local socket server streams each provider's own event format and then either drops the connection
or goes silent. Every run must end with StreamInterruptedError carrying exactly the text already passed
on, and nothing may hang: a dropped connection is noticed at once, a silent one after idle_timeout
(25 s by default, shortened here to keep the suite quick).
"""
import asyncio

import httpx
import pytest

from services import ai
from services.ai.sealed import open_for_test
from services.ai.types import Request
from _ai_fakes import MODELS, CuttingServer, local_client, long_stream, run

PROVIDERS = tuple(MODELS)
PIECES = [f'Sentence {n} of a long streamed answer about bread. ' for n in range(1, 41)]


async def cut_run(provider, fraction, mode, idle_timeout=1.0):
    body = long_stream(provider, PIECES)
    first_text = body.index(PIECES[0].encode()) + len(PIECES[0]) + 200     # safely after the first piece
    async with CuttingServer(body) as server:
        server.cut_at = max(first_text, int(len(body) * fraction))
        server.mode = mode
        request = Request(model=MODELS[provider], messages=(ai.Message.user('Write about bread.'),),
                          max_output_tokens=2000, idle_timeout=idle_timeout, timeout=60)
        seen, error = [], None
        loop = asyncio.get_running_loop()
        async with local_client() as client:
            try:
                async for event in ai.stream(request, http=client, base_url=server.url, key='k'):
                    if event.type == 'text':
                        seen.append(event.text)
            except ai.ProviderError as exc:
                error = exc
        waited = loop.time() - server.cut_time if server.cut_time else None
    from services.ai.sealed import open_for_test
    return error, ''.join(open_for_test(s) for s in seen), waited


@pytest.mark.parametrize('provider', PROVIDERS)
def test_ten_dropped_connections_return_the_partial_text(provider):
    results = []
    for i in range(10):
        fraction = 0.25 + 0.05 * i                     # from a quarter to about three quarters of the answer
        error, seen, waited = run(cut_run(provider, fraction, 'close'))
        assert isinstance(error, ai.StreamInterruptedError), (i, error)
        assert open_for_test(error.partial_text) == seen and seen and ''.join(PIECES).startswith(seen)
        assert error.cause == 'network' and error.attempts == 1
        assert waited is not None and waited < 5
        results.append(len(seen))
    assert results == sorted(results) and results[0] < results[-1]        # cuts really fell at different points


@pytest.mark.parametrize('provider', PROVIDERS)
def test_a_silent_connection_is_given_up_after_the_idle_limit(provider):
    error, seen, waited = run(cut_run(provider, 0.5, 'stall', idle_timeout=1.0))
    assert isinstance(error, ai.StreamInterruptedError) and error.cause == 'timeout'
    assert open_for_test(error.partial_text) == seen and seen
    assert 0.9 < waited < 3


def test_the_default_idle_limit_is_under_thirty_seconds():
    assert Request(model='claude-haiku-5-5', messages=()).idle_timeout < 30


def test_an_uncut_stream_through_the_same_server_completes():
    async def scenario():
        body = long_stream('anthropic', PIECES)
        async with CuttingServer(body) as server:
            request = Request(model='claude-haiku-5-5', messages=(ai.Message.user('hi'),), max_output_tokens=2000)
            async with local_client() as client:
                return await ai.complete(request, http=client, base_url=server.url, key='k', stream=True)
    resp = run(scenario())
    assert open_for_test(resp.text) == ''.join(PIECES) and resp.finish_reason == 'stop'


def test_silence_while_the_model_thinks_is_not_a_dead_stream():
    """Hidden reasoning sends nothing (a live Claude Haiku 5.5 run was silent for 29.6 s): the idle limit
    applies only once the answer is being written."""
    async def scenario():
        async def events():
            yield (b'event: message_start\ndata: {"type":"message_start","message":{"id":"m","model":"claude-haiku-5-5",'
                   b'"content":[],"usage":{"input_tokens":5,"output_tokens":1}}}\n\n'
                   b'event: content_block_start\ndata: {"type":"content_block_start","index":0,'
                   b'"content_block":{"type":"thinking","thinking":""}}\n\n')
            await asyncio.sleep(1.5)                       # longer than idle_timeout below
            yield (b'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,'
                   b'"delta":{"type":"signature_delta","signature":"sig"}}\n\n'
                   b'event: content_block_stop\ndata: {"type":"content_block_stop","index":0}\n\n'
                   b'event: content_block_start\ndata: {"type":"content_block_start","index":1,"content_block":{"type":"text","text":""}}\n\n'
                   b'event: content_block_delta\ndata: {"type":"content_block_delta","index":1,"delta":{"type":"text_delta","text":"42"}}\n\n'
                   b'event: content_block_stop\ndata: {"type":"content_block_stop","index":1}\n\n'
                   b'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":9}}\n\n'
                   b'event: message_stop\ndata: {"type":"message_stop"}\n\n')

        def handler(request):
            return httpx.Response(200, content=events(), headers={'content-type': 'text/event-stream'})
        request = Request(model='claude-haiku-5-5', messages=(ai.Message.user('hi'),), idle_timeout=0.5, timeout=10)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await ai.complete(request, http=client, key='k', stream=True)
    resp = run(scenario())
    assert open_for_test(resp.text) == '42' and open_for_test(resp.message.native.data)[0] == {'type': 'thinking', 'thinking': '', 'signature': 'sig'}
