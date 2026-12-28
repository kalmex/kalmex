"""S10.33 fourth run, point 7: a long text is made from parts that each fit one call, and a cut answer is never a finished one.

Why it failed: a work call may write 4,000 tokens at most. A 12-month marketing plan is about 3,400 tokens alone; a longer
one is cut inside the create_document call, the adapter drops the incomplete call (finish_reason 'length') and the engine
never read finish_reason: the job ended without the document, or with only the sentence before it. Every provider.

The general feature: no cut answer is taken as a finished one, and a text of any length is made from parts.

The engine, its dispatch, its release and the adapters' own parse are the real ones; the model's rounds are scripted from
the three providers' real response shapes (made-up words). No model, no network.
"""
from __future__ import annotations

from tests.work_items import WORK_MODELS  # noqa: E402,F401

import asyncio
import dataclasses
from types import SimpleNamespace

import pytest

from services.agent import connectors
from services.agent.release import ReleasedText
from services.ai import Message, Request, catalog, client
from services.brain.words import words
from tests.test_work_life_s1 import passes, response

MODELS = {'anthropic': 'claude-sonnet-5-5', 'openai': 'gpt-6.2-sol', 'google': 'gemini-4-hydrogen'}
CUT_WORDS = 'Month 1: launch the plan. Month 2: write the first posts and'


@pytest.fixture(autouse=True)
def vault_key(monkeypatch):
    from services import vault
    monkeypatch.setattr(vault, 'key_ring', lambda: (vault.MasterKey('test', bytes(32)),))


def _data(provider, text, calls=()):
    """What the provider sent when the answer reached its output limit (cut inside a create_document call when `calls`)."""
    cut_args = '{"title": "Plan", "content": "Month 1: launch'
    if provider == 'anthropic':
        content = ([{'type': 'text', 'text': text}] if text else [])
        # a call cut in its arguments reaches a stream's accumulator as unparsed text; a whole message holds none, so
        # this shape is the text alone
        return {'id': 'm1', 'model': MODELS[provider], 'content': content, 'stop_reason': 'max_tokens',
                'usage': {'input_tokens': 100, 'output_tokens': 4000}}
    if provider == 'openai':
        output = ([{'type': 'message', 'content': [{'type': 'output_text', 'text': text}]}] if text else [])
        output += [{'type': 'function_call', 'call_id': 'c1', 'name': 'create_document', 'arguments': cut_args}] if calls else []
        return {'id': 'r1', 'status': 'incomplete', 'incomplete_details': {'reason': 'max_output_tokens'}, 'output': output,
                'usage': {'input_tokens': 100, 'output_tokens': 4000}}
    parts = ([{'text': text}] if text else [])      # (a Google call cut in its arguments is the text alone here too)
    return {'responseId': 'g1', 'candidates': [{'content': {'role': 'model', 'parts': parts}, 'finishReason': 'MAX_TOKENS'}],
            'usageMetadata': {'promptTokenCount': 100, 'candidatesTokenCount': 4000}}


def cut(provider, text=CUT_WORDS, calls=False):
    """The adapter's own Response for a cut answer."""
    request = Request(model=MODELS[provider], messages=[Message.user('Write the plan.')], max_output_tokens=4000)
    adapter, info = client.prepare(request, key='test')
    got = adapter.parse(_data(provider, text, calls), request, info)
    assert got.finish_reason == 'length' and got.tool_calls == ()          # the incomplete call is dropped
    return got


def note_text(message):
    return ''.join(getattr(p, 'text', '') for p in message.parts)


# ------------------------------------------------------------------ b. the engine


async def _closing(value):
    return value


# ------------------------------------------------------------------ a. create_document in parts

def _ctx():
    return SimpleNamespace(conversation_id='c', made=[])


def _args(title='Plan', content='# Month 1\n\nLaunch.', **more):
    return {'title': ReleasedText(title), 'content': ReleasedText(content), 'format': 'report', **more}


def test_a_part_is_added_to_the_end_of_the_document_of_the_same_title_one_document_one_version():
    ctx = _ctx()
    first = connectors._document(ctx, _args())
    assert first['title'] == 'Plan' and first['words_so_far'] == 4 and first['last_heading'] == 'Month 1'
    second = connectors._document(ctx, _args(content='# Month 2\n\nWrite the posts.', add_to_end=True))
    assert second['status'] == 'part_added' and second['last_heading'] == 'Month 2' and second['words_so_far'] == 10
    [doc] = ctx.made                                              # one document, never one per part
    assert str(doc['content']) == '# Month 1\n\nLaunch.\n\n# Month 2\n\nWrite the posts.'
    assert isinstance(doc['content'], ReleasedText)


def test_a_part_with_no_first_part_is_a_plain_refusal_in_words():
    ctx = _ctx()
    with pytest.raises(connectors.ToolFailed) as refused:
        connectors._document(ctx, _args(add_to_end=True))
    assert str(refused.value) == words('work.document.no_first_part') and refused.value.fixed is True
    from services.agent import work_read
    assert work_read.told(refused.value) == words('work.document.no_first_part')
    assert ctx.made == []
    connectors._document(ctx, _args(title='Other'))
    with pytest.raises(connectors.ToolFailed):
        connectors._document(ctx, _args(add_to_end=True))            # another title does not count


def test_the_tool_says_how_to_make_a_long_text_and_the_leaf_is_a_boolean():
    from services.agent.tools import BY_NAME
    spec = BY_NAME['create_document']
    assert 'add_to_end' in spec.description and '1,500 words' in spec.description
    assert spec.params['properties']['add_to_end'] == {'type': 'boolean'}
    assert 'add_to_end' not in spec.params['required']


# ------------------------------------------------------------------ c. the planner


# ------------------------------------------------------------------ e. the log line

def test_the_ok_log_line_tells_the_reasoning_tokens(caplog):
    import logging
    request = Request(model=MODELS['google'], messages=[Message.user('x')])
    adapter, info = client.prepare(request, key='test')
    data = _data('google', 'Hi')
    data['usageMetadata']['thoughtsTokenCount'] = 321
    got = adapter.parse(data, request, info)
    with caplog.at_level(logging.INFO, logger='kalmex.ai'):
        async def go():
            return client._finalise(got, request, attempts=1, request_id='x', started=0.0, first_token=None)
        asyncio.run(go())
    assert 'reasoning=321' in caplog.text


def test_the_note_of_gemini_4_carbon_says_only_what_was_measured():
    assert catalog.default().entry('gemini-4-carbon')['kind_effort_about'] == (
        "15 Dec 2026: at high a job's call reached the 4,000 limit with no words")
