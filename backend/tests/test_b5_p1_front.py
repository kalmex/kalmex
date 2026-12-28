"""Provider request constraints and defaults."""
from __future__ import annotations

import asyncio
import importlib
import json
from pathlib import Path

import pytest

from tests.b5_fakes import TEST_KEY, FrontFake, act, outcome, text, thinking, tool

BACKEND = Path(__file__).resolve().parents[1]
OUTCOMES = ('answer', 'ask', 'cannot', 'control', 'delegate')
# Design 2: the act tools (draft added by S18 - LINES-RULES-G1)
ACTS = ('ask', 'cannot', 'control', 'delegate', 'draft')
SAY = 'Hello there. This is a short answer of two sentences.'
CONTEXT = {'now': '2026-11-17T08:00:00+02:00', 'board': [], 'open_form': None}


def feature(module: str, *attrs: str):
    try:
        mod = importlib.import_module(module)
    except ImportError as exc:
        pytest.fail(f'feature missing: {module} ({exc})')
    for a in attrs:
        if not hasattr(mod, a):
            pytest.fail(f'feature missing: {module}.{a}')
    return mod


def conf_file() -> dict:
    data = json.loads((BACKEND / 'services' / 'brain' / 'data' / 'models.json').read_text(encoding='utf-8'))
    return data.get('conversation') or pytest.fail('feature missing: models.json key conversation')


def built(request):
    """(url, headers, body) exactly as the client would send it."""
    from services.ai.client import prepare
    adapter, info = prepare(request, key=TEST_KEY)
    return adapter.build(request, info, stream=True)


def encode(value) -> bytes:
    from services.ai.client import _encode
    return _encode(value)


async def _stream(fake, request):
    """Stream one request through the real client and the fake: (events, error)."""
    from services.ai.client import stream_events
    events, error = [], None
    async with fake.client() as http:
        try:
            async for ev in stream_events(request, http=http, key=TEST_KEY):
                events.append(ev)
        except Exception as exc:  # noqa: BLE001 - the error is the result here
            error = exc
    return events, error


def stream(fake, request):
    return asyncio.run(asyncio.wait_for(_stream(fake, request), 30))


# ------------------------------------------------------------------ the conversation entry of models.json (3.10)

def test_p1_models_json_conversation_entry():
    """Proves (DESIGN 3.10, 3.4 deadlines, 18.18 item 2; Design 2, 8.15): models.json names the conversation's wire:
    adaptive thinking, auto tool choice, the 1,000-token outcome bound, the hold of one sentence and two lookup rounds,
    probed null until the paid probe, and the deadlines as data with the one request deadline of 40 s. No model and no
    effort: each request resolves its model through the one setting, at the kind's effort
    (low, catalogue/kinds.json). No backup model (S10 - MODEL-SELECTOR-M5, design Part 8: a pause hands over through
    the one reader)."""
    from services.ai import catalog
    conf = conf_file()
    assert 'model' not in conf and 'effort' not in conf and catalog.kind('conversation')['effort'] == 'low'
    assert conf['thinking'] == {'type': 'adaptive'} and conf['tool_choice'] == 'auto'
    # S18 - WORK-HANDOFF-S3: room for a plain answer of about 2,000 words (outcome.ANSWER_MAX)
    assert conf['max_tokens'] == 4000 and conf['probed'] is None
    assert conf['text_hold_sentences'] == 1 and conf['lookup_rounds'] == 2
    assert 'backup' not in conf
    d = conf['deadlines']
    assert {'begin', 'whole', 'instant', 'commit', 'beat', 'request'} <= set(d)
    assert d['request'] == 40 and d['beat'] <= 5
    assert not any(key.startswith('first_token') for key in d), 'the first-content policy lives in the model catalogue'


# ------------------------------------------------------------------ the wire (3.1, M1; attacks 1, 3, 27)


def test_p1_client_refuses_thinking_a_model_rejects():
    """Proves (F5, by construction in the client): a thinking setting the model's catalog entry does not accept is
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


def test_p1_client_refuses_cache_marks_the_provider_rejects():
    """Proves (F8, attack 102): more than 4 marks, or a 1 h mark after a 5 min one, is refused before sending, by the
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


def test_p1_adapter_default_unchanged_for_other_roles():
    """Proves (review 2, section 5): a request that does not set the new fields is built and streamed exactly as
    before P1 - the catalog's adaptive thinking, no eager field, the automatic cache mark when asked, only text,
    tool_call and done events, and the client's own retry of a 529 (B4's engine and planner, the search call)."""
    from services import ai
    tool_def = ai.Tool('answer', 'd', {'type': 'object', 'properties': {}, 'required': []})
    request = ai.Request(model='claude-sonnet-5-5', messages=[ai.Message.user('Hi')], tools=(tool_def,), cache=True,
                         system='Be brief.')
    _, _, body = built(request)
    assert body['thinking'] == {'type': 'adaptive'} and body['cache_control'] == {'type': 'ephemeral'}
    assert 'eager_input_streaming' not in json.dumps(body)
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


# ------------------------------------------------------------------ the parser through the real adapter (I2, 5.2)

CANNOT = {'ability_key': 'send_email', 'say': SAY}
ROWS = {  # name: (script, terminal kind, why) - Design 2 shapes
    'plain text answer': (lambda c: [text(SAY)], 'done', None),
    'thinking block first': (lambda c: [thinking(0.02), text(SAY)], 'done', None),
    'note before an act': (lambda c: [text('Sure, six words before the tool.'), act('cannot', **CANNOT)], 'done',
                           None),
    'act ending end_turn': (lambda c: [act('cannot', **CANNOT, then='end_turn')], 'done', None),
    'say before the object': (lambda c: [tool('cannot', {}, raw=json.dumps({'say': SAY, 'ability_key': 'k'}))],
                              'done', None),
    'basis from the model': (lambda c: [tool('cannot', {}, raw=json.dumps({**CANNOT, 'basis': 'abilities'}))],
                             'broken', 'schema'),
    'two acts': (lambda c: [act('cannot', **CANNOT), act('cannot', **CANNOT)], 'broken', 'two_acts'),
    'broken json': (lambda c: [tool('cannot', {}, raw='{"ability_key":"k","say":"Fine. All good"')], 'broken',
                    'broken_json'),
    'near-miss name': (lambda c: [tool('Cannot', CANNOT)], 'broken', 'unknown_tool'),
    'the old answer tool': (lambda c: [tool('answer', {'basis': 'social', 'say': SAY})], 'broken', 'unknown_tool'),
    'unknown acting tool': (lambda c: [tool('send_email', {'to': 'x@example.org', 'body': 'b'})], 'broken',
                            'unknown_tool'),
    # S18 - WORK-HANDOFF-S3: a text answer the length bound cut is too long for the chat
    'text stop max_tokens': (lambda c: [text(SAY, cut=40, then='max_tokens')], 'broken', 'answer_length'),
    'act stop max_tokens': (lambda c: [act('cannot', **CANNOT, cut=40, then='max_tokens')], 'broken',
                            'stop_max_tokens'),
    'stop refusal': (lambda c: [text(SAY, cut=40, then='refusal')], 'broken', 'stop_refusal'),
    'mid-stream error': (lambda c: [act('cannot', **CANNOT, cut=40, then='error')], 'broken', None),
    # S18 - WORK-HANDOFF-S3: text over ANSWER_MAX is too long for the chat (read in the one rule's table,
    # test_b5_front_real.RULE_TABLE, and the role's own test, test_work_handoff_s3.py; streamed here it is slow)
    'empty say': (lambda c: [act('cannot', ability_key='k', say='')], 'broken', 'say_length'),
    'nested control object': (lambda c: [tool('control', {'control': {'action': 'stop'}, 'say': SAY})], 'broken',
                              'schema'),
    'lookup beside an act': (lambda c: [tool('calculate', {'expression': '1+1'}), act('cannot', **CANNOT)],
                             'lookup', None),
    'lookup': (lambda c: [tool('calculate', {'expression': '1+1'})], 'lookup', None),
    'duplicate say key': (lambda c: [tool('cannot', {}, raw='{"ability_key":"k","say":"One.","say":"Two."}')],
                          'broken', 'duplicate_key'),
}


# ------------------------------------------------------------------ the lookup round's second call (review 2, M1)


# ------------------------------------------------------------------ the cache layout (3.3, I14, M10)


# ------------------------------------------------------------------ outside content and the taint flag (3.7, M3)


# ------------------------------------------------------------------ checks after the parse (3.1)

ABILITY_ROWS = [{'key': 'web_search', 'status': 'yes'}, {'key': 'calendar_block', 'status': 'needs_connection'},
                {'key': 'make_picture', 'status': 'planned'}]


# ------------------------------------------------------------------ the hard rules (3.2, I4)
