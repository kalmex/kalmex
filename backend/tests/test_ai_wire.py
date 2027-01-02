"""Small building blocks of the AI provider adapters: event parsing, retry timing, catalog lookups."""
import httpx
import pytest

from services import ai
from services.ai import catalog
from services.ai.retry import RetryPolicy, duration_seconds, retry_after_seconds
from services.ai.wire import SSEParser, loads_arguments, redact, user_hash


def events(text):
    parser, out = SSEParser(), []
    for line in text.splitlines():
        out += parser.feed(line)
    return out + parser.flush()


def test_server_sent_events_follow_the_standard():
    assert events('event: a\ndata: {"x":1}\n\n') == [('a', '{"x":1}')]
    assert events(': keep-alive comment\ndata: one\ndata: two\n\n') == [('', 'one\ntwo')]
    assert events('data: {"x":1}\r\n\r\ndata: {"y":2}') == [('', '{"x":1}'), ('', '{"y":2}')]   # CRLF, no final blank
    assert events('event: ping\n\n') == []
    assert events('data:no-space\n\n') == [('', 'no-space')]


def test_retry_timing():
    policy = RetryPolicy(base_delay=1, max_delay=3, jitter=0)
    server = ai.ServerError('x')
    assert [policy.delay(server, n) for n in range(3)] == [1, 2, None]
    assert RetryPolicy(max_retries=3, base_delay=1, max_delay=3, jitter=0).delay(server, 2) == 3
    assert policy.delay(ai.AuthenticationError('x'), 0) is None
    assert policy.delay(ai.RateLimitError('x', retry_after=4.5), 0) == 4.5
    assert policy.delay(ai.RateLimitError('x', retry_after=60), 0) is None
    assert ai.NO_RETRIES.delay(server, 0) is None
    assert retry_after_seconds(httpx.Headers({'retry-after-ms': '1500'})) == 1.5
    assert retry_after_seconds(httpx.Headers({'retry-after': '7'})) == 7
    assert retry_after_seconds(httpx.Headers({'retry-after': 'Wed, 21 Oct 2015 07:28:00 GMT'})) == 0
    assert retry_after_seconds(httpx.Headers({})) is None
    assert duration_seconds('12.5s') == 12.5 and duration_seconds('soon') is None


def test_only_three_kinds_are_retryable():
    kinds = [cls for cls in vars(ai.errors).values()
             if isinstance(cls, type) and issubclass(cls, ai.ProviderError) and cls is not ai.ProviderError]
    retryable = {cls.__name__ for cls in kinds if cls.retryable}
    assert retryable == {'ServerError', 'ProviderTimeoutError', 'RateLimitError'}
    assert len({cls.kind for cls in kinds}) == len(kinds) == 15    # every error has its own name


def test_small_helpers():
    assert loads_arguments('{"a": 1}') == {'a': 1} and loads_arguments('') == {}
    assert loads_arguments('[1]') is None and loads_arguments('{"a": ') is None
    assert redact('key sk-ant-api03-abcdefghijklmnop end', ()) == 'key [redacted] end'
    assert redact('my secret value', ('secret',)) == 'my [redacted] value'
    assert user_hash('') == '' and len(user_hash('owner-1')) == 32 and 'owner-1' not in user_hash('owner-1')


def test_catalog_lookups():
    assert catalog.provider_for('claude-opus-5-5') == 'anthropic'
    assert catalog.provider_for('gpt-7-nova') == 'openai'           # newer than the catalog: by prefix
    assert catalog.provider_for('gemini-5-pro') == 'google'
    with pytest.raises(ai.NotConfiguredError):
        catalog.provider_for('llama-9')
    with pytest.raises(ai.NotConfiguredError):
        catalog.model_info('claude-opus-5-5', 'openai')
    info = catalog.model_info('claude-opus-5-5')
    assert info.known and not info.forced_tool_choice and info.thinking == 'adaptive'


def test_missing_key_is_a_clear_error(monkeypatch):
    for name in ('GEMINI_API_KEY', 'GOOGLE_API_KEY', 'GOOGLE_AI_API_KEY'):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ai.NotConfiguredError) as caught:
        ai.prepare(ai.Request(model='gemini-4-argon', messages=(ai.Message.user('hi'),)))
    assert caught.value.provider == 'google'
    monkeypatch.setenv('GOOGLE_API_KEY', 'from-env')
    adapter, info = ai.prepare(ai.Request(model='gemini-4-argon', messages=(ai.Message.user('hi'),)))
    assert info.provider == 'google' and 'from-env' not in repr(adapter)
