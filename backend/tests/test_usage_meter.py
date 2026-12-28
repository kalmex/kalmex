"""Feature 2.3: the meter reads every provider's usage numbers, its reservation is an upper bound, and
nothing it cannot read is charged as measured. No database here (db/tests/test_usage_ledger.py runs the
ledger itself); these check the pure parts: what a request may cost and what an answer did cost."""
import json

import httpx

from services.usage import meter, prices, tags
from services.usage.meter import Call


def request(provider_host, path, body, query=''):
    return httpx.Request('POST', f'https://{provider_host}{path}{query}', json=body)


def call(provider, host, path, body, query=''):
    return Call(provider, request(host, path, body, query))


def test_priced_paths_only():
    assert meter.provider_of(request('api.anthropic.com', '/v1/messages', {})) == 'anthropic'
    assert meter.provider_of(request('api.anthropic.com', '/v1/messages/count_tokens', {})) is None
    assert meter.provider_of(httpx.Request('GET', 'https://api.anthropic.com/v1/models')) is None
    assert meter.provider_of(request('generativelanguage.googleapis.com', '/v1beta/models/gemini-3.8-flash:generateContent', {})) == 'google'
    assert meter.provider_of(request('api.deepgram.com', '/v1/listen', {}, '?model=nova-3')) == 'deepgram'
    assert meter.provider_of(request('example.com', '/v1/messages', {})) is None


def test_anthropic_answer_and_stream_are_measured_with_cache_and_tools():
    body = {'model': 'claude-opus-5-5', 'max_tokens': 500, 'messages': [{'role': 'user', 'content': 'hi ' * 400}]}
    c = call('anthropic', 'api.anthropic.com', '/v1/messages', body)
    c.take({'id': 'msg_1', 'type': 'message', 'usage': {'input_tokens': 100, 'output_tokens': 50,
            'cache_read_input_tokens': 1000, 'cache_creation_input_tokens': 200,
            'server_tool_use': {'web_search_requests': 2}}})
    cost, basis, units, _ = c.cost()
    expected = prices.token_cost('claude-opus-5-5', input_tokens=1300, output_tokens=50, cache_read=1000,
                                 cache_write=200) + prices.tool_cost('anthropic:web_search', 2)
    assert basis == 'measured' and abs(cost - expected) < 1e-12 and units['input_tokens'] == 1300
    s = call('anthropic', 'api.anthropic.com', '/v1/messages', {**body, 'stream': True})
    for name, data in (('message_start', {'type': 'message_start', 'message': {'id': 'm', 'usage': {'input_tokens': 300, 'output_tokens': 1}}}),
                       ('content_block_delta', {'type': 'content_block_delta', 'delta': {'text': 'hello'}}),
                       ('message_delta', {'type': 'message_delta', 'usage': {'output_tokens': 40}}),
                       ('message_stop', {'type': 'message_stop'})):
        s.feed(f'event: {name}\ndata: {json.dumps(data)}\n\n'.encode())
    cost, basis, units, _ = s.cost()
    assert basis == 'measured' and units == {'input_tokens': 300, 'output_tokens': 40, 'cache_read_tokens': 0,
                                             'cache_write_tokens': 0, 'web_searches': 0}


def test_a_cut_stream_is_estimated_not_measured():
    s = call('anthropic', 'api.anthropic.com', '/v1/messages', {'model': 'claude-haiku-5-5', 'max_tokens': 100,
                                                                'stream': True, 'messages': []})
    s.feed(b'data: {"type":"message_start","message":{"usage":{"input_tokens":20,"output_tokens":1}}}\n\n')
    assert s.cost()[1] == 'estimated'


def test_openai_google_deepgram_numbers():
    o = call('openai', 'api.openai.com', '/v1/responses', {'model': 'gpt-6-luna', 'max_output_tokens': 100})
    o.take({'type': 'response.completed', 'response': {'id': 'r', 'usage': {'input_tokens': 1000, 'output_tokens': 10,
            'input_tokens_details': {'cached_tokens': 400}}, 'output': [{'type': 'web_search_call'}]}})
    cost, basis, units, _ = o.cost()
    assert basis == 'measured' and units['cache_read_tokens'] == 400 and units['web_searches'] == 1
    g = call('google', 'generativelanguage.googleapis.com', '/v1beta/models/gemini-3.8-flash:generateContent', {})
    g.take({'usageMetadata': {'promptTokenCount': 50, 'candidatesTokenCount': 5, 'thoughtsTokenCount': 7},
            'candidates': [{'finishReason': 'STOP'}]})
    assert g.cost()[2]['output_tokens'] == 12 and g.model == 'gemini-3.8-flash'
    d = call('deepgram', 'api.deepgram.com', '/v1/listen', {}, '?model=nova-3')
    d.take({'metadata': {'duration': 90.0, 'request_id': 'x'}})
    cost, basis, units, _ = d.cost()
    assert basis == 'measured' and abs(cost - 90 / 60 * 0.0043) < 1e-12
    sp = call('deepgram', 'api.deepgram.com', '/v1/speak', {'text': 'a' * 1000}, '?model=aura-2-thalia-en')
    assert sp.model == 'aura-2' and abs(sp.cost()[0] - 0.03) < 1e-12


def test_the_reservation_bounds_what_a_text_prompt_can_cost():
    # tokenizers count English at about four characters a token, Hebrew and Chinese at about one or two a
    # token: the bound must stay above a generous version of each (English at three, the others at one)
    for text in ('hello world ' * 3000, 'שלום עולם ' * 3000, '漢字テキスト' * 2000):
        wide = sum(1 for ch in text if ord(ch) > 127)
        for ascii_only in (True, False):          # httpx escapes non-ASCII as \uXXXX; the adapters send UTF-8
            raw = json.dumps({'model': 'claude-sonnet-5-5', 'max_tokens': 1000,
                              'messages': [{'role': 'user', 'content': text}]}, ensure_ascii=ascii_only).encode()
            c = Call('anthropic', httpx.Request('POST', 'https://api.anthropic.com/v1/messages', content=raw))
            upper, input_estimate = c.estimates()
            tokens = wide + (len(text) - wide) // 3 + 50
            worst = prices.token_cost('claude-sonnet-5-5', input_tokens=tokens, output_tokens=1000)
            assert upper >= worst, (text[:10], ascii_only, upper, worst)
            assert 0 < input_estimate < upper


def test_no_numbers_means_estimated_from_the_input_size():
    c = call('anthropic', 'api.anthropic.com', '/v1/messages', {'model': 'claude-haiku-5-5', 'max_tokens': 10,
                                                                'messages': [{'role': 'user', 'content': 'x' * 4000}]})
    cost, basis, _, reason = c.fallback('timeout')
    assert basis == 'estimated' and cost > 0 and reason == 'timeout'


def test_tags_outside_any_request_or_job_still_name_a_feature_and_a_specialist():
    t = tags.resolve()
    assert t['feature'] and t['specialist'] and t['optional'] is False
    with tags.usage_tag(feature='weekly_report', specialist='analyst', optional=True):
        assert tags.resolve() == {'feature': 'weekly_report', 'specialist': 'analyst', 'build': '', 'optional': True}


def test_a_cut_stream_counts_cache_thinking_and_tool_input_once(monkeypatch):
    from types import SimpleNamespace
    c = call('anthropic', 'api.anthropic.com', '/v1/messages', {
        'model': 'claude-sonnet-5-5', 'max_tokens': 1000, 'stream': True, 'messages': [{'content': 'hi'}]})
    c.take({'type': 'message_start', 'message': {'usage': {
        'input_tokens': 20, 'cache_read_input_tokens': 800, 'cache_creation_input_tokens': 30}}})
    for key in ('thinking', 'partial_json', 'text'):
        c.take({'type': 'content_block_delta', 'delta': {key: 'abc ' * 40}})
    c.entry = SimpleNamespace(id='call')
    rows = []
    monkeypatch.setattr(meter.ledger, 'settle', lambda entry, **data: rows.append(data))
    meter._settle_failure(c, TimeoutError())
    meter._settle_failure(c, TimeoutError())
    row, = rows
    assert row['basis'] == 'estimated'
    expected = prices.token_cost(c.model, input_tokens=850, cache_read=800, cache_write=30, output_tokens=120)
    assert expected * 0.95 <= row['cost'] <= expected * 1.25
    assert row['units']['cache_read_tokens'] == 800 and 'abc' not in repr(row)
