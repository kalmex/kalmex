"""The four newest rows against their official pages: every number is typed from the page, none is read from the file."""
from __future__ import annotations

import pytest

from services import ai
from services.ai import catalog, client, router, selection
from tests import model_rules
from services.ai.types import Tool, Usage
from services.mind import money

# input, short cache write, long cache write, cache read, output (US dollars per million tokens), context, longest answer
PAGES = {'claude-opus-5-6': (4, 5, 8, 0.20, 20, 1_000_000, 128_000), 'claude-sonnet-5-6': (2, 2.5, 4, 0.10, 10, 1_000_000, 128_000),
         'gpt-6.2-astra': (8, 10, 20, 0.40, 40, 1_050_000, 128_000), 'gemini-helium': (1.5, 1.5, 1.5, 0.075, 7.5, 1_048_576, 65_536)}
CLAUDE = ('claude-opus-5-6', 'claude-sonnet-5-6')


@pytest.mark.parametrize('model', PAGES)
def test_a_call_costs_what_the_page_says_and_no_more_is_ever_needed_than_was_held(model):
    fresh, short, long, read, out, context, longest = PAGES[model]
    entry = catalog.model_info(model).entry
    assert (entry['context_tokens'], entry['max_output_tokens'], entry['verified']) == (context, longest, '2026-12-24')
    usage = Usage(input_tokens=100_000, output_tokens=2_000, cache_read_tokens=60_000, cache_write_tokens=30_000, cache_write_long_tokens=10_000)
    page = (10_000 * fresh + 20_000 * short + 10_000 * long + 60_000 * read + 2_000 * out) / 1_000_000
    assert catalog.cost(model, usage) == pytest.approx(page, abs=1e-12)
    # held before the call: every two bytes a token at the dearest price of the page, and the longest answer asked for
    assert money.bound(model, 200_000, 8_000) == pytest.approx(((100_000 + 2_000) * max(long, fresh) + 8_000 * out) / 1_000_000, abs=1e-12)
    dearest = Usage(input_tokens=100_000, output_tokens=8_000, cache_write_tokens=100_000, cache_write_long_tokens=100_000)
    assert catalog.cost(model, dearest) <= money.bound(model, 200_000, 8_000)


def test_long_prompts_cost_what_the_pages_say():
    whole = Usage(input_tokens=900_000, output_tokens=1_000)
    assert catalog.cost('claude-opus-5-6', whole) == pytest.approx(3.62) and catalog.cost('claude-sonnet-5-6', whole) == pytest.approx(1.81)
    assert catalog.cost('gpt-6.2-astra', Usage(input_tokens=272_000, output_tokens=1_000)) == pytest.approx(2.216)
    assert catalog.cost('gpt-6.2-astra', Usage(input_tokens=272_001, output_tokens=1_000)) == pytest.approx(272_001 * 16e-6 + 0.06)


@pytest.mark.parametrize('model', CLAUDE)
def test_what_these_models_refuse_is_refused_before_it_is_sent(model):
    from services.ai.errors import UnsupportedFeatureError
    ask = lambda **more: client.prepare(ai.Request(model=model, messages=(ai.Message.user('Hi'),), max_output_tokens=100, **more), key='k')  # noqa: E731
    adapter, info = ask(effort='low')
    body = adapter.build(ai.Request(model=model, messages=(ai.Message.user('Hi'),), max_output_tokens=100, effort='low'), info, stream=True)[2]
    assert body['thinking'] == {'type': 'adaptive'} and body['output_config'] == {'effort': 'low'}
    assert not {'temperature', 'top_p', 'top_k', 'tool_choice'} & set(body)
    tool = Tool('look', 'Look.', {'type': 'object', 'properties': {}})
    for refused in ({'thinking': {'type': 'between_tools'}}, {'thinking': {'type': 'disabled'}}, {'tools': (tool,), 'tool_choice': 'required'}):
        with pytest.raises(UnsupportedFeatureError):
            ask(**refused)


def test_nothing_chooses_them_by_itself_and_a_model_without_a_row_is_still_new():
    cat = catalog.default()
    assert set(PAGES) <= set(model_rules.chat_models(cat))
    named = {m for kind in ('conversation', 'jobs', 'search') for p in ('anthropic', 'openai', 'google') for m in cat.recommended(kind, p)}
    assert not named & set(PAGES)
    assert [cat.recommended(k)[0] for k in ('conversation', 'jobs', 'search')] == ['claude-sonnet-5-5', 'claude-opus-5-5', 'claude-sonnet-5-5']
    assert selection.effort('gpt-6.2-astra', 'conversation') is None, 'the page names no level, so none is sent'
    listed = {'anthropic': {m: {'status': 'current'} for m in (*CLAUDE, 'claude-opus-9')}}
    seen = {m['id']: m for m in router.picker(router.Availability('', {'anthropic': 'k'}, listed))['models'] if m['provider'] == 'anthropic'}
    assert {m: (seen[m]['state'], seen[m]['selectable']) for m in listed['anthropic']} == {
        'claude-opus-5-6': ('current', True), 'claude-sonnet-5-6': ('current', True), 'claude-opus-9': ('new', False)}
    assert catalog.prices('claude-opus-9') is None
    with pytest.raises(money.NotCounted):
        money.bound('claude-opus-9', 100, 100)
