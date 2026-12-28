"""Go/no-go test 2: a provider failure returns its own named error, and only the right ones are retried.

Seven failures on each provider (server error, timeout, network failure, rate limit, wrong key, refusal,
too-long input), both for finished and for streamed answers. Server error, timeout and rate limit are
retried (two retries by default, never more than three); every other failure is returned at once.
"""
from services.ai.sealed import open_for_test
import asyncio
import json

import httpx
import pytest

from services import ai
from services.ai import conformance
from services.ai.retry import RetryPolicy
from _ai_fakes import MODELS, Capture, answer, call, run

PROVIDERS = tuple(MODELS)


def error_body(provider, status, kind, message, **extra):
    if provider == 'anthropic':
        return {'type': 'error', 'error': {'type': kind, 'message': message}, 'request_id': 'req_x'}
    if provider == 'openai':
        return {'error': {'message': message, 'type': kind, 'param': None, 'code': extra.get('code', kind)}}
    return {'error': {'code': status, 'message': message, 'status': kind, 'details': extra.get('details', [])}}


def json_response(status, data, **headers):
    return httpx.Response(status, content=json.dumps(data).encode(), headers={'content-type': 'application/json', **headers})


def sse_response(events):
    text = ''.join((f'event: {e["type"]}\n' if 'type' in e else '') + 'data: ' + json.dumps(e) + '\n\n' for e in events)
    return httpx.Response(200, content=text.encode(), headers={'content-type': 'text/event-stream'})


def streamed_refusal(provider):
    if provider == 'anthropic':
        return sse_response([
            {'type': 'message_start', 'message': {'id': 'msg_r', 'model': 'claude-haiku-5-5', 'content': [],
                                                  'usage': {'input_tokens': 9, 'output_tokens': 1}}},
            {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'text', 'text': ''}},
            {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'text_delta', 'text': 'I'}},
            {'type': 'content_block_stop', 'index': 0},
            {'type': 'message_delta', 'delta': {'stop_reason': 'refusal', 'stop_details': {'type': 'refusal', 'category': 'cyber'}},
             'usage': {'output_tokens': 3}},
            {'type': 'message_stop'}])
    if provider == 'openai':
        message = {'id': 'msg_r', 'type': 'message', 'status': 'completed', 'role': 'assistant',
                   'content': [{'type': 'refusal', 'refusal': 'I cannot help with that.'}]}
        return sse_response([
            {'type': 'response.created', 'response': {'id': 'resp_r', 'status': 'in_progress'}},
            {'type': 'response.refusal.delta', 'item_id': 'msg_r', 'delta': 'I cannot help with that.'},
            {'type': 'response.output_item.done', 'output_index': 0, 'item': message},
            {'type': 'response.completed', 'response': {'id': 'resp_r', 'status': 'completed', 'model': 'gpt-6-luna',
                                                        'output': [message], 'usage': {'input_tokens': 9, 'output_tokens': 7}}}])
    return sse_response([{'candidates': [{'content': {'role': 'model', 'parts': []}, 'finishReason': 'SAFETY', 'index': 0}],
                          'usageMetadata': {'promptTokenCount': 9}, 'modelVersion': 'gemini-3.8-flash', 'responseId': 'r'}])


def refusal(provider, request):
    if json.loads(request.content).get('stream') or 'alt=sse' in str(request.url):
        return streamed_refusal(provider)
    if provider == 'anthropic':
        data = json.loads(answer('anthropic', 'plain').content)
        data.update(stop_reason='refusal', stop_details={'type': 'refusal', 'category': 'cyber', 'explanation': 'declined'})
        data['content'] = []
    elif provider == 'openai':
        data = json.loads(answer('openai', 'plain').content)
        data['output'][1]['content'] = [{'type': 'refusal', 'refusal': 'I cannot help with that.'}]
    else:
        data = json.loads(answer('google', 'plain').content)
        data['candidates'][0].update(finishReason='SAFETY', content={'role': 'model', 'parts': []})
    return json_response(200, data)


def failure(provider, name):
    """A function that answers every request with the named failure, in that provider's own format."""
    if name == 'server_error':
        status, kind = {'anthropic': (529, 'overloaded_error'), 'openai': (500, 'server_error'),
                        'google': (503, 'UNAVAILABLE')}[provider]
        return lambda r: json_response(status, error_body(provider, status, kind, 'overloaded, try again'))
    if name == 'timeout':
        def slow(request):
            raise httpx.ReadTimeout('timed out', request=request)
        return slow
    if name == 'network_failure':
        def down(request):
            raise httpx.ConnectError('connection refused', request=request)
        return down
    if name == 'rate_limit':
        status, kind = (429, {'anthropic': 'rate_limit_error', 'openai': 'rate_limit_exceeded', 'google': 'RESOURCE_EXHAUSTED'}[provider])
        details = [{'@type': 'type.googleapis.com/google.rpc.RetryInfo', 'retryDelay': '0.01s'}]
        return lambda r: json_response(429, error_body(provider, 429, kind, 'slow down', details=details), **{'retry-after': '0.01'})
    if name == 'wrong_key':
        if provider == 'google':     # Gemini answers a bad key with 400 INVALID_ARGUMENT and reason API_KEY_INVALID
            details = [{'@type': 'type.googleapis.com/google.rpc.ErrorInfo', 'reason': 'API_KEY_INVALID', 'domain': 'googleapis.com'}]
            return lambda r: json_response(400, error_body(provider, 400, 'INVALID_ARGUMENT',
                                                           'API key not valid. Please pass a valid API key.', details=details))
        kind = {'anthropic': 'authentication_error', 'openai': 'invalid_request_error'}[provider]
        return lambda r: json_response(401, error_body(provider, 401, kind, 'invalid x-api-key', code='invalid_api_key'))
    if name == 'refusal':
        return lambda r: refusal(provider, r)
    if name == 'too_long_input':
        message = {'anthropic': 'prompt is too long: 1234567 tokens > 1000000 maximum',
                   'openai': 'Your input exceeds the context window of this model.',
                   'google': 'The input token count (1234567) exceeds the maximum number of tokens allowed (1048576).'}[provider]
        kind = {'anthropic': 'invalid_request_error', 'openai': 'invalid_request_error', 'google': 'INVALID_ARGUMENT'}[provider]
        return lambda r: json_response(400, error_body(provider, 400, kind, message, code='context_length_exceeded'))
    raise KeyError(name)


# A timeout after the request went out is not retried: the attempt may still be billed.
EXPECTED = {'server_error': (ai.ServerError, 3), 'timeout': (ai.ProviderTimeoutError, 1),
            'network_failure': (ai.NetworkError, 1), 'rate_limit': (ai.RateLimitError, 3),
            'wrong_key': (ai.AuthenticationError, 1), 'refusal': (ai.RefusalError, 1),
            'too_long_input': (ai.InputTooLongError, 1)}


async def no_sleep(seconds):
    no_sleep.waits.append(seconds)
no_sleep.waits = []


@pytest.mark.parametrize('stream', (False, True), ids=('complete', 'stream'))
@pytest.mark.parametrize('provider', PROVIDERS)
@pytest.mark.parametrize('name', tuple(EXPECTED))
def test_each_failure_has_its_own_error_and_retry_rule(name, provider, stream):
    expected, attempts = EXPECTED[name]
    capture = Capture(failure(provider, name))
    request = conformance.BY_NAME['plain'].build(MODELS[provider], None)
    no_sleep.waits = []
    with pytest.raises(ai.ProviderError) as caught:
        run(call(request, capture, stream=stream, sleep=no_sleep))
    error = caught.value
    assert type(error) is expected, f'{provider} {name}: {type(error).__name__}'
    assert error.attempts == attempts == len(capture.requests)
    assert error.provider == provider and error.model == MODELS[provider]
    assert error.retryable == (attempts > 1)
    assert len(no_sleep.waits) == attempts - 1
    if name == 'rate_limit':
        assert no_sleep.waits == [0.01, 0.01]          # the provider's own retry-after is honoured
    if name == 'refusal' and provider == 'anthropic':
        assert error.category == 'cyber'
    assert error.__cause__ is None and error.__context__ is None and error.__suppress_context__


def test_seven_of_seven_on_every_provider():
    named = set()
    for provider in PROVIDERS:
        for name, (expected, _) in EXPECTED.items():
            try:
                run(call(conformance.BY_NAME['plain'].build(MODELS[provider], None), Capture(failure(provider, name)), sleep=no_sleep))
            except ai.ProviderError as error:
                named.add((provider, name, type(error).__name__))
    assert len(named) == 21 and len({n for _, _, n in named}) == 7


def test_wrong_key_is_never_retried_whatever_the_policy():
    capture = Capture(failure('anthropic', 'wrong_key'))
    with pytest.raises(ai.AuthenticationError):
        run(call(conformance.BY_NAME['plain'].build('claude-haiku-5-5', None), capture,
                 retry=RetryPolicy(max_retries=3), sleep=no_sleep))
    assert len(capture.requests) == 1


def test_retries_are_capped_at_three():
    with pytest.raises(ValueError):
        RetryPolicy(max_retries=4)
    capture = Capture(failure('openai', 'server_error'))
    with pytest.raises(ai.ServerError) as caught:
        run(call(conformance.BY_NAME['plain'].build('gpt-6-luna', None), capture,
                 retry=RetryPolicy(max_retries=3), sleep=no_sleep))
    assert caught.value.attempts == 4 == len(capture.requests)


def test_a_retry_that_succeeds_returns_the_answer_with_its_attempt_count():
    replies = iter([failure('anthropic', 'server_error'), failure('anthropic', 'rate_limit'),
                    lambda r: answer('anthropic', 'plain')])
    capture = Capture(lambda r: next(replies)(r))
    resp, _ = run(call(conformance.BY_NAME['plain'].build('claude-haiku-5-5', None), capture, sleep=no_sleep))
    assert resp.attempts == 3 and 'Paris' in open_for_test(resp.text)


def test_no_credits_is_not_a_rate_limit_and_is_not_retried():
    capture = Capture(lambda r: json_response(429, error_body('openai', 429, 'insufficient_quota', 'You exceeded your current quota',
                                                              code='insufficient_quota')))
    with pytest.raises(ai.QuotaExceededError):
        run(call(conformance.BY_NAME['plain'].build('gpt-6-luna', None), capture, sleep=no_sleep))
    assert len(capture.requests) == 1
    daily = [{'@type': 'type.googleapis.com/google.rpc.QuotaFailure',
              'violations': [{'quotaId': 'GenerateRequestsPerDayPerProjectPerModel'}]}]
    capture = Capture(lambda r: json_response(429, error_body('google', 429, 'RESOURCE_EXHAUSTED', 'quota', details=daily)))
    with pytest.raises(ai.QuotaExceededError):
        run(call(conformance.BY_NAME['plain'].build('gemini-3.8-flash', None), capture, sleep=no_sleep))


def test_a_long_retry_after_is_returned_to_the_caller_instead_of_waiting():
    capture = Capture(lambda r: json_response(429, error_body('anthropic', 429, 'rate_limit_error', 'slow'), **{'retry-after': '120'}))
    with pytest.raises(ai.RateLimitError) as caught:
        run(call(conformance.BY_NAME['plain'].build('claude-haiku-5-5', None), capture, sleep=no_sleep))
    assert caught.value.retry_after == 120 and caught.value.attempts == 1


def test_a_real_slow_answer_times_out_once_and_is_not_retried():
    # session S11: the model was silent past the time limit after the request went out; that attempt may be
    # billed, so it is not repeated (one question must not become several billed requests)
    async def scenario():
        async def handler(request):
            await asyncio.sleep(5)
        request = ai.Request(**{**conformance.BY_NAME['plain'].build('claude-haiku-5-5', None).__dict__, 'timeout': 0.2})
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            started = asyncio.get_running_loop().time()
            with pytest.raises(ai.ProviderTimeoutError) as caught:
                await ai.complete(request, http=client, key='k', retry=RetryPolicy(max_retries=1, base_delay=0.01))
            return caught.value, asyncio.get_running_loop().time() - started
    error, seconds = run(scenario())
    assert error.attempts == 1 and seconds < 2 and isinstance(error, TimeoutError)


def test_a_connection_that_never_opened_is_retried():
    attempts = []

    async def scenario():
        async def handler(request):
            attempts.append(1)
            raise httpx.ConnectTimeout('no connection', request=request)
        request = conformance.BY_NAME['plain'].build('claude-haiku-5-5', None)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(ai.ProviderTimeoutError):
                await ai.complete(request, http=client, key='k', retry=RetryPolicy(max_retries=2, base_delay=0.01),
                                  sleep=no_sleep)
    run(scenario())
    # session S10: a timeout that cost nothing is retried ONCE, never twice (2 attempts, not 3)
    assert len(attempts) == 2


def test_an_overload_inside_the_stream_is_retried_only_before_the_first_piece():
    overloaded = 'event: error\ndata: {"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}}\n\n'
    start = answer('anthropic', 'stream').content.decode().split('event: content_block_delta')[0]
    replies = iter([overloaded, start + overloaded, start + overloaded])
    capture = Capture(lambda r: httpx.Response(200, content=next(replies).encode(), headers={'content-type': 'text/event-stream'}))
    with pytest.raises(ai.ServerError) as caught:
        run(call(conformance.BY_NAME['stream'].build('claude-haiku-5-5', None), capture, stream=True, sleep=no_sleep))
    # Nothing reached the caller yet (the message had started, but no text), so each failure was retried.
    assert len(capture.requests) == 3 == caught.value.attempts and caught.value.status is None


def test_after_the_first_piece_a_failure_is_never_retried():
    events = answer('anthropic', 'stream').content.decode()
    cut = events.split('event: content_block_stop')[0]
    overloaded = 'event: error\ndata: {"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}}\n\n'
    capture = Capture(lambda r: httpx.Response(200, content=(cut + overloaded).encode(), headers={'content-type': 'text/event-stream'}))
    with pytest.raises(ai.StreamInterruptedError) as caught:
        run(call(conformance.BY_NAME['stream'].build('claude-haiku-5-5', None), capture, stream=True, sleep=no_sleep))
    assert len(capture.requests) == 1 and caught.value.cause == 'server_error' and caught.value.partial_text


