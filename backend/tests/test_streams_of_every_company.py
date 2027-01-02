"""What OpenAI and Google stream, read piece by piece: thinking is no text, a tool call comes whole, a cut answer says so and a
refusal keeps its cost. The streams have the shapes the real models send, with made-up words."""
from __future__ import annotations

import json

import pytest

from services.ai import client, local_check
from services.ai.errors import RefusalError
from services.ai.sealed import ModelText

MODELS = {'openai': 'gpt-6.2-sol', 'google': 'gemini-4-hydrogen'}
CALC = {'expression': '2340*0.17'}


def _openai(items, status='completed', reason=None):
    out, done = [], []
    for i, item in enumerate(items):
        out.append({'type': 'response.output_item.added', 'output_index': i, 'item': {**item, 'arguments': ''}})
        if item['type'] == 'message':
            for piece in item['content'][0].get('text', '').split('|'):
                out.append({'type': 'response.output_text.delta', 'output_index': i, 'delta': piece})
        item = json.loads(json.dumps(item).replace('|', ''))      # the pieces, joined
        out.append({'type': 'response.output_item.done', 'output_index': i, 'item': item})
        done.append(item)
    usage = {'input_tokens': 100, 'output_tokens': 9, 'input_tokens_details': {'cached_tokens': 40}}
    out.append({'type': f'response.{status}', 'response': {'id': 'r1', 'status': status, 'output': done, 'usage': usage,
                                                          'incomplete_details': {'reason': reason} if reason else None}})
    return out


def _say(text):
    return {'type': 'message', 'content': [{'type': 'output_text', 'text': text}]}


def _fn(name, args, n=0):
    return {'type': 'function_call', 'call_id': f'c{n}', 'name': name, 'arguments': json.dumps(args)}


def _google(parts, reason='STOP'):
    usage = {'promptTokenCount': 100, 'cachedContentTokenCount': 40, 'candidatesTokenCount': 9}
    out = [{'candidates': [{'content': {'role': 'model', 'parts': [p]}}], 'usageMetadata': usage} for p in parts]
    return out + [{'candidates': [{'content': {'role': 'model', 'parts': []}, 'finishReason': reason}], 'usageMetadata': usage}]


STREAMS = {
    ('openai', 'answer'): lambda: _openai([{'type': 'reasoning', 'id': 'x'}, _say('Hello| there.')]),
    ('google', 'answer'): lambda: _google([{'text': 'hm', 'thought': True}, {'text': 'Hello'}, {'text': ' there.'}]),
    ('openai', 'two'): lambda: _openai([_fn('calculate', CALC), _fn('calculate', {'expression': '1+1'}, 1)]),
    ('google', 'two'): lambda: _google([{'functionCall': {'name': 'calculate', 'args': CALC}, 'thoughtSignature': 's'},
                                        {'functionCall': {'name': 'calculate', 'args': {'expression': '1+1'}}}]),
    ('openai', 'cut'): lambda: _openai([_say('Hello')], 'incomplete', 'max_output_tokens'),
    ('google', 'cut'): lambda: _google([{'text': 'Hello'}], 'MAX_TOKENS'),
    ('openai', 'refusal'): lambda: _openai([{'type': 'message', 'content': [{'type': 'refusal', 'refusal': 'No.'}]}]),
    ('google', 'refusal'): lambda: _google([{'text': 'No'}], 'SAFETY'),
}


def _run(provider, name):
    request = local_check.request_of(local_check.data()['cases'][0], MODELS[provider])
    adapter, info = client.prepare(request, key='test')
    state, events = adapter.stream_state(request, info), []
    for ev in STREAMS[(provider, name)]():
        events += state.feed(ev.get('type', ''), json.dumps(ev))
    return state, events


@pytest.mark.parametrize('provider', MODELS)
def test_an_answer_comes_in_pieces_and_thinking_is_no_text(provider):
    state, events = _run(provider, 'answer')
    assert [e.type for e in events] == ['text', 'text'] and state.partial_text == 'Hello there.'
    got = state.result()
    assert got.text == ModelText('Hello there.') and not got.tool_calls
    assert (got.usage.input_tokens, got.usage.cache_read_tokens, got.usage.output_tokens) == (100, 40, 9)


@pytest.mark.parametrize('provider', MODELS)
def test_each_tool_call_comes_with_its_whole_input(provider):
    state, events = _run(provider, 'two')
    assert [e.type for e in events] == ['tool_call', 'tool_call']
    calls = state.result().tool_calls
    assert [c.name for c in calls] == ['calculate', 'calculate']
    assert dict(calls[0].arguments)['expression'] == ModelText(CALC['expression'])


@pytest.mark.parametrize('provider', MODELS)
def test_a_cut_answer_says_so_and_a_refusal_keeps_its_cost(provider):
    state, _ = _run(provider, 'cut')
    assert state.result().finish_reason == 'length'
    state, _ = _run(provider, 'refusal')
    with pytest.raises(RefusalError) as refused:
        state.result()
    assert refused.value.usage.input_tokens == 100
