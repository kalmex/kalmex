"""The ten request kinds every provider must answer in the shared shape (go/no-go test 1).

Used by the offline tests (recorded and mocked provider answers) and by tools/measure/ai_provider_check.py
(live calls). No owner or customer data: the prompts are generic and the picture is a generated square.
"""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from typing import Callable

from services.ai.catalog import model_info
from services.ai.sealed import ModelText, open_tree
from services.ai.types import (FINISH_REASONS, Image, JsonOutput, Message, Request, Response,
                               Tool, ToolCall, ToolResult, Usage)

WEATHER = Tool(
    name='get_weather',
    description='Current weather for a city.',
    parameters={'type': 'object', 'additionalProperties': False, 'required': ['city', 'unit'],
                'properties': {'city': {'type': 'string', 'description': 'City name, for example Paris'},
                               'unit': {'type': 'string', 'enum': ['celsius', 'fahrenheit']}}},
    strict=True)
CITY_FACTS = JsonOutput(name='city_facts', schema={
    'type': 'object', 'additionalProperties': False, 'required': ['city', 'country', 'population_millions'],
    'properties': {'city': {'type': 'string'}, 'country': {'type': 'string'},
                   'population_millions': {'type': 'number'}}})
WEATHER_RESULT = '{"city": "Paris", "temperature": 21, "unit": "celsius", "sky": "clear"}'
WEATHER_QUESTION = 'What is the weather in Paris right now? Use the get_weather tool, in celsius.'


def solid_png(width: int = 64, height: int = 64, rgb=(220, 20, 20)) -> bytes:
    """A plain PNG of one colour, built without image libraries."""
    rows = b''.join(b'\x00' + bytes(rgb) * width for _ in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))


def rule_book(rules: int = 150) -> str:
    """A long, stable system prompt (about 2,500 tokens) for the prompt-caching kind."""
    lines = ['You answer questions about the numbered rules below. Reply with the code only.']
    lines += [f'Rule {n}: when someone asks about item {n}, the answer code is KX{n * 7}. '
              f'Item {n} belongs to group {n % 9} and is reviewed every {n % 5 + 1} weeks.' for n in range(1, rules + 1)]
    return '\n'.join(lines)


@dataclass(frozen=True)
class Kind:
    name: str
    stream: bool
    build: Callable[[str, Response | None], Request]
    check: Callable[[Response, list], list]


def _low(model: str) -> str | None:
    info = model_info(model)
    return 'low' if info.known and 'low' in (info.efforts or ()) else None


def _req(model: str, messages, **kw) -> Request:
    kw.setdefault('max_output_tokens', 2048)
    kw.setdefault('effort', _low(model))
    return Request(model=model, messages=tuple(messages), **kw)


def _tool_answer(model: str, prior: Response | None) -> Request:
    if prior is not None and prior.tool_calls:
        assistant, call = prior.message, prior.tool_calls[0]
    else:
        call = ToolCall('call_1', 'get_weather', {'city': 'Paris', 'unit': 'celsius'})
        assistant = Message('assistant', (call,))
    return _req(model, [Message.user(WEATHER_QUESTION), assistant,
                        Message('user', (ToolResult(call.id, 'get_weather', WEATHER_RESULT),))],
                tools=(WEATHER,), system='Answer in one short sentence.')


def _words(value):
    """The answer's words for a pass or fail check of the shared shape (go/no-go test 1): only problem codes leave."""
    return open_tree(value)


def _expect(condition: bool, problem: str) -> list:
    return [] if condition else [problem]


def _calls_ok(resp: Response) -> list:
    problems = _expect(bool(resp.tool_calls), 'no tool call')
    for call in resp.tool_calls:
        problems += _expect(call.name == 'get_weather', f'unexpected tool {call.name!r}')
        problems += _expect(isinstance(call.arguments, dict) and 'paris' in str(_words(call.arguments).get('city', '')).lower(),
                            'tool arguments did not parse to the expected object')
    return problems + _expect(resp.finish_reason == 'tool_calls', f'finish_reason {resp.finish_reason}')


def _streamed(resp: Response, events: list) -> list:
    texts = [_words(e.text) for e in events if e.type == 'text']
    problems = _expect(bool(events) and events[-1].type == 'done' and sum(e.type == 'done' for e in events) == 1,
                       'stream did not end with exactly one done event')
    return problems + _expect(''.join(texts) == _words(resp.text), 'streamed pieces differ from the final text')


KINDS = (
    Kind('plain', False,
         lambda m, p: _req(m, [Message.user('In one short sentence: what is the capital of France?')]),
         lambda r, e: _expect('paris' in _words(r.text).lower(), 'answer does not name Paris')),
    Kind('stream', True,
         lambda m, p: _req(m, [Message.user('Write the numbers one to five as words, separated by commas.')]),
         lambda r, e: _streamed(r, e) + _expect(len([x for x in e if x.type == 'text']) >= 1, 'no text pieces')
         + _expect('three' in _words(r.text).lower(), 'numbers missing')),
    Kind('conversation', False,
         lambda m, p: _req(m, [Message.user('My favourite colour is green. Please remember it.'),
                               Message.assistant('Noted: your favourite colour is green.'),
                               Message.user('What is my favourite colour? Answer with one word.')],
                           system='You are a concise assistant.'),
         lambda r, e: _expect('green' in _words(r.text).lower(), 'history was not used')),
    Kind('tool_call', False,
         lambda m, p: _req(m, [Message.user(WEATHER_QUESTION)], tools=(WEATHER,), system='Use the tools when they help.'),
         lambda r, e: _calls_ok(r)),
    Kind('tool_result', False, _tool_answer,
         lambda r, e: _expect('21' in _words(r.text), 'tool result not used') + _expect(not r.tool_calls, 'called a tool again')),
    Kind('json_output', False,
         lambda m, p: _req(m, [Message.user('Give the basic facts about Paris.')], json_output=CITY_FACTS),
         lambda r, e: _expect(isinstance(r.json, dict) and set(r.json) == {'city', 'country', 'population_millions'}
                              and isinstance(r.json.get('population_millions'), (int, float))
                              and 'france' in str(_words(r.json).get('country', '')).lower(), 'JSON missing or wrong')),
    Kind('image_input', False,
         lambda m, p: _req(m, [Message.user('What colour is this square? Answer with one word.',
                                            Image.from_bytes(solid_png(), 'image/png'))]),
         lambda r, e: _expect('red' in _words(r.text).lower(), 'image not read')),
    Kind('stream_tool_call', True,
         lambda m, p: _req(m, [Message.user(WEATHER_QUESTION)], tools=(WEATHER,), system='Use the tools when they help.'),
         lambda r, e: _calls_ok(r) + _streamed(r, e)
         + _expect([x.tool_call for x in e if x.type == 'tool_call'] == list(r.tool_calls), 'streamed tool calls differ')),
    Kind('cached_prefix', False,
         lambda m, p: _req(m, [Message.user('Which code does rule 17 give? Reply with the code only.')],
                           system=rule_book(), cache=True),
         lambda r, e: _expect('KX119' in _words(r.text).upper(), 'stable prefix not used')),
    Kind('output_limit', False,
         lambda m, p: _req(m, [Message.user('Count from 1 to 300, separated by commas.')], max_output_tokens=24),
         lambda r, e: _expect(r.finish_reason == 'length', f'finish_reason {r.finish_reason}, expected length')),
)
BY_NAME = {k.name: k for k in KINDS}


def shape_problems(resp: Response, request: Request) -> list:
    """Everything the shared Response shape promises, independent of the request kind."""
    p = []
    if not isinstance(resp, Response):
        return [f'not a Response: {type(resp).__name__}']
    p += _expect(resp.provider in ('anthropic', 'openai', 'google'), 'unknown provider')
    p += _expect(resp.model == request.model and isinstance(resp.model_version, str) and resp.model_version, 'model fields')
    p += _expect(isinstance(resp.id, str) and bool(resp.id), 'missing id')
    p += _expect(isinstance(resp.text, ModelText), 'text is not sealed model text')
    p += _expect(resp.finish_reason in FINISH_REASONS, f'finish_reason {resp.finish_reason!r}')
    u = resp.usage
    p += _expect(isinstance(u, Usage) and all(type(getattr(u, f)) is int and getattr(u, f) >= 0 for f in
                 ('input_tokens', 'output_tokens', 'cache_read_tokens', 'cache_write_tokens',
                  'cache_write_long_tokens', 'reasoning_tokens')), 'usage numbers')
    p += _expect(u.input_tokens > 0 and u.cache_read_tokens + u.cache_write_tokens <= u.input_tokens
                 and u.cache_write_long_tokens <= u.cache_write_tokens and u.reasoning_tokens <= u.output_tokens,
                 'usage totals inconsistent')
    p += _expect(isinstance(u.raw, dict) and bool(u.raw), 'raw usage missing')
    p += _expect(isinstance(resp.tool_calls, tuple) and all(isinstance(c, ToolCall) and c.id and isinstance(c.arguments, dict)
                                                            for c in resp.tool_calls), 'tool calls not parsed')
    p += _expect(resp.message.role == 'assistant' and resp.message.native is not None
                 and resp.message.native.provider == resp.provider, 'assistant message')
    p += _expect(resp.cost_usd is None or resp.cost_usd >= 0, 'cost')
    p += _expect(resp.attempts >= 1, 'attempts')
    return p


def check(kind: Kind, resp: Response, request: Request, events: list) -> list:
    return shape_problems(resp, request) + kind.check(resp, events)
