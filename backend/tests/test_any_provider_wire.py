"""S10.33: OpenAI's and Google's streams preserve typed blocks on the adapter wire (found by the first real run of
15 Dec 2026: every answer was paid for and refused, because only the Anthropic and local adapters marked the blocks).
The streams have the shapes the real models sent that day, with made-up words."""
from __future__ import annotations

import json
import pytest

from services.ai import catalog, client
from services.ai.sealed import ModelText

MODELS = {'openai': 'gpt-6.2-sol', 'google': 'gemini-4-hydrogen'}


def _state(provider):
    from services.ai import local_check as lc
    import dataclasses
    request = dataclasses.replace(lc.request_of(lc.data()['cases'][0], MODELS[provider]), effort=None, outcome_wire=True)
    assert request.outcome_wire
    adapter, info = client.prepare(request, key='test')
    return adapter.stream_state(request, info)


def _openai(items, status='completed', reason=None):
    out, done = [], []
    for i, item in enumerate(items):
        out.append({'type': 'response.output_item.added', 'output_index': i, 'item': {**item, 'arguments': ''}})
        if item['type'] == 'message':
            for piece in item['content'][0].get('text', '').split('|'):
                out.append({'type': 'response.output_text.delta', 'output_index': i, 'delta': piece})
            if item['content'][0]['type'] == 'refusal':
                out.append({'type': 'response.refusal.delta', 'output_index': i, 'delta': item['content'][0]['refusal']})
        if item['type'] == 'function_call':
            a = item['arguments']
            for piece in (a[:7], a[7:]):
                out.append({'type': 'response.function_call_arguments.delta', 'output_index': i, 'delta': piece})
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


CALC = {'expression': '2340*0.17'}
STREAMS = {
    ('openai', 'answer'): lambda: _openai([{'type': 'reasoning', 'id': 'x'}, _say('Hello| there.')]),
    ('google', 'answer'): lambda: _google([{'text': 'hm', 'thought': True}, {'text': 'Hello'}, {'text': ' there.'}]),
    ('openai', 'lookup'): lambda: _openai([_fn('calculate', CALC)]),
    ('google', 'lookup'): lambda: _google([{'functionCall': {'name': 'calculate', 'args': CALC}, 'thoughtSignature': 's'}]),
    ('openai', 'two'): lambda: _openai([_fn('calculate', CALC), _fn('calculate', {'expression': '1+1'}, 1)]),
    ('google', 'two'): lambda: _google([{'functionCall': {'name': 'calculate', 'args': CALC}},
                                        {'functionCall': {'name': 'calculate', 'args': {'expression': '1+1'}}}]),
    ('openai', 'cut'): lambda: _openai([_say('Hello')], 'incomplete', 'max_output_tokens'),
    ('google', 'cut'): lambda: _google([{'text': 'Hello'}], 'MAX_TOKENS'),
    ('openai', 'refusal'): lambda: _openai([{'type': 'message', 'content': [{'type': 'refusal', 'refusal': 'No.'}]}]),
    ('google', 'refusal'): lambda: _google([{'text': 'No'}], 'SAFETY'),
}


def _run(provider, name):
    state, events = _state(provider), []
    for ev in STREAMS[(provider, name)]():
        for e in state.feed(ev.get('type', ''), json.dumps(ev)):
            events.append(e)
    return state, events


@pytest.mark.parametrize('provider', MODELS)
def test_an_answer_is_valid_and_thinking_is_no_text(provider):
    state, events = _run(provider, 'answer')
    assert not state.result().tool_calls
    assert [e.block for e in events if e.type == 'block_start'] == ['thinking', 'text']
    assert len([e for e in events if e.type == 'block_start']) == len([e for e in events if e.type == 'block_end'])
    assert state.result().text == ModelText('Hello there.')


@pytest.mark.parametrize('provider', MODELS)
@pytest.mark.parametrize('name,count', [('lookup', 1), ('two', 2)])
def test_tools_reach_the_parser_with_their_whole_input(provider, name, count):
    state, _ = _run(provider, name)
    assert len(state.result().tool_calls) == count
    assert state.result().tool_calls[0].name == 'calculate'
    assert dict(state.result().tool_calls[0].arguments)['expression'] == ModelText(CALC['expression'])


@pytest.mark.parametrize('provider', MODELS)
@pytest.mark.parametrize('name,stop', [('cut', 'max_tokens'), ('refusal', 'refusal')])
def test_a_cut_answer_and_a_refusal_are_told_in_the_common_words_and_keep_their_cost(provider, name, stop):
    state, events = _run(provider, name)
    assert [e.text for e in events if e.type == 'stop'] == [stop]
    assert state.result().usage.input_tokens == 100


@pytest.mark.parametrize('provider', MODELS)
def test_the_counts_settle_a_stopped_call_and_a_finished_one(provider):
    from services.usage.ended import ended_cost
    _, events = _run(provider, 'answer')
    counts = [e.usage for e in events if e.type == 'usage']
    assert counts[-1]['final'] is True and not counts[0].get('final')
    cost, basis, units = ended_cost(MODELS[provider], 1.0, raw=counts[-1])
    p = catalog.prices(MODELS[provider])
    assert basis == 'measured' and units['input_tokens'] == 100 and units['cache_read_tokens'] == 40
    assert cost == pytest.approx((60 * p['input'] + 40 * p['cache_read'] + 9 * p['output']) / 1e6)
