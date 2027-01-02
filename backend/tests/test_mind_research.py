"""A report from the public web (services/mind/research.py): who may do it, what it is given, how often it may look, what it costs."""
import json
from types import SimpleNamespace

import pytest

from services import ai
from services.ai import catalog, selection
from services.ai.selection import Choice, Inputs
from services.mind import research

SOL, SONNET = 'gpt-6.2-sol', 'claude-sonnet-5-6'


def test_a_model_that_searches_itself_may_and_one_whose_search_is_off_or_here_may_not():
    assert research.can(SOL) and research.can(SONNET) and research.can('gpt-6-luna')
    assert not research.can('gemini-4-carbon') and not research.can('local:any') and not research.can(None)


@pytest.mark.parametrize('model,provider', [(SOL, 'openai'), (SONNET, 'anthropic')])
def test_the_call_holds_the_request_the_profile_and_the_search_and_nothing_else(model, provider):
    asked = 'write a report about AI assistents'
    request = research.request(model, 'high', {'name': 'Reed', 'city': 'Haifa', 'about': 'Makes gates'}, 'Friday, 25 December 2026', asked, 12)
    assert not request.tools and len(request.messages) == 1 and asked in str(request.messages[0].text) and 'Haifa' in str(request.system)
    assert 'Reed' not in str(request.system) and 'gates' not in str(request.system)
    (tool,) = request.provider_options[provider]['tools']
    assert tool['type'].startswith('web_search') and 12 in (tool.get('max_uses'), request.provider_options[provider].get('max_tool_calls'))


def billed(model, looks, brings, written=6449):
    """What the company takes for a report, look by look. One that reads again is asked anew after each look, with everything before it: what
    came last is written to its cache, the rest read from there. Anthropic hands the call back after ten; here its cache is gone by then."""
    one = research.search(model)
    write = read = 0
    if one.get('reads_again'):
        held = write = 400
        for n in range(1, looks + 1):
            read, write, held = read + held, write + brings, held + brings
            if n % 10 == 0:
                write += held
    usage = ai.Usage(input_tokens=write + read or 400 + looks * brings, output_tokens=written, cache_read_tokens=read, cache_write_tokens=write)
    return catalog.cost(model, usage) + looks * 0.01


SEARCHERS = [m for m in catalog.data()['models'] if research.can(m)]


@pytest.mark.parametrize('model', SEARCHERS)
def test_the_looks_fit_the_money_and_no_bill_is_above_what_was_held(model):
    assert {catalog.model_info(m).provider for m in SEARCHERS} == {'anthropic', 'openai'}
    before = 0
    for usd in (0.5, 1.0, 3.0, 10.0):
        most, room = research.plan(model, usd)
        assert most >= before and (most == 0 or research.LOOKS[0] <= most <= research.LOOKS[1])
        before = most
        if most:
            hold = research.held(model, most, room)
            # seen: 2,500 to 4,400 tokens a look with Claude Sonnet 5.5, 7,345 in Anthropic's own example, 6,600 to 8,400 with OpenAI
            assert billed(model, most, 7345 if research.search(model).get('reads_again') else 8400, room) <= hold <= usd
            assert billed(model, most, 5300) <= hold


def test_a_report_of_a_dollar_looks_often_enough_and_the_card_says_about_what_it_costs():
    looks = {m: research.plan(m, 1.0)[0] for m in (SOL, SONNET, 'claude-sonnet-5-5', 'claude-opus-5-6')}
    assert looks[SOL] == 23 and looks[SONNET] == looks['claude-sonnet-5-5'] >= 12 and looks['claude-opus-5-6'] >= 9, looks
    assert research.expected('gpt-6.3-astra') > 1 > research.expected(SOL)
    for model in looks:
        most, _ = research.plan(model, 1.0)
        assert billed(model, min(most, 20), 5300) <= research.expected(model, 1.0) <= 1.0, model


@pytest.mark.parametrize('model', [SONNET, SOL])
def test_a_company_that_reads_everything_again_is_asked_to_keep_it(model):
    """Anthropic keeps what a search brought for the next look by itself, but only in a request that asks for its cache at all. Without that,
    20 looks were 583,010 tokens at the full price."""
    from services.ai import anthropic_adapter
    from services.mind import ask_web
    ctx = SimpleNamespace(business=SimpleNamespace(for_block=lambda: {}), now=__import__('datetime').datetime(2027, 1, 1), question='x')
    for request in (research.request(model, 'high', {}, 'Friday', 'x', 12), ask_web.request(model, ctx, 'x', True)):
        assert request.cache is (model == SONNET)
        if model == SONNET:
            body = anthropic_adapter.AnthropicAdapter('key').build(request, catalog.model_info(model), stream=True)[2]
            assert body['cache_control'] == {'type': 'ephemeral'} == body['system'][-1]['cache_control']


def test_a_search_the_company_did_not_bill_costs_nothing():
    calls = [{'type': 'server_tool_use', 'name': 'web_search', 'input': {'query': str(n)}} for n in range(4)]
    answer = SimpleNamespace(provider='anthropic', usage=ai.Usage(raw={'server_tool_use': {'web_search_requests': 3}}),
                             message=SimpleNamespace(native=ai.types.Native('anthropic', SONNET, calls)))
    assert research.fee(answer) == pytest.approx(0.03)                  # the fourth was refused: more often than it may


def test_the_fee_of_every_look_is_counted_and_the_pages_are_the_ones_the_report_points_to():
    page = 'https://news.example/best'
    out = [{'type': 'web_search_call', 'action': {'type': 'search', 'query': 'a'}}, {'type': 'web_search_call', 'action': {'type': 'open_page', 'url': page}},
           {'type': 'message', 'content': [{'type': 'output_text', 'text': 'x', 'annotations': [
               {'type': 'url_citation', 'url': page + '?utm_source=openai', 'title': 'Best'}, {'type': 'url_citation', 'url': page, 'title': 'Best'}]}]}]
    answer = SimpleNamespace(provider='openai', message=SimpleNamespace(native=ai.types.Native('openai', SOL, out)))
    assert research.fee(answer) == pytest.approx(0.02) and research.sources(answer) == [{'url': page, 'title': 'Best'}]
    claude = [{'type': 'server_tool_use', 'name': 'web_search', 'input': {'query': 'a'}},
              {'type': 'text', 'text': 'x', 'citations': [{'type': 'web_search_result_location', 'url': page, 'title': 'Best'}]}]
    answer = SimpleNamespace(provider='anthropic', message=SimpleNamespace(native=ai.types.Native('anthropic', SONNET, claude)))
    assert research.fee(answer) == pytest.approx(0.01) and research.sources(answer) == [{'url': page, 'title': 'Best'}]


def test_a_link_of_the_report_carries_no_foreign_tag():
    assert research.clean('([a](https://a.example/x?b=1&utm_source=openai#page=2)) and [c](https://c.example/?utm_source=openai)') \
        == '([a](https://a.example/x?b=1#page=2)) and [c](https://c.example/)'


def test_the_title_is_the_reports_own_heading():
    assert research.title('# AI assistants\nText') == 'AI assistants' and research.title('No heading') == ''


# ------------------------------------------------------------------ who searches

def held(**values):
    return dict({'role': 'owner', 'keys': ['ANTHROPIC_API_KEY', 'GOOGLE_API_KEY', 'OPENAI_API_KEY'], 'lists': [], 'listed': [], **values})


def test_the_replies_model_searches_and_works_until_another_one_is_picked():
    def read(kind, chat, models):
        return given[kind]
    for replies, works, searches in ((SOL, SOL, SOL), (SONNET, SONNET, SONNET), ('gemini-4-carbon', 'gemini-4-carbon', None)):
        given = {'conversation': held(person=replies), 'search': held(), 'jobs': held()}
        assert selection.resolve('jobs', read=read).model == works
        got = selection.resolve('search', read=read)
        assert (got.model, got.layer) == (searches, 'conversation') if searches else got.layer == 'kalmex' and research.can(got.model)
    given = {'conversation': held(person=SOL), 'search': held(person='gpt-6-luna'), 'jobs': held()}
    assert (selection.resolve('search', read=read).model, selection.resolve('jobs', read=read).model) == ('gpt-6-luna', SOL)


def test_a_members_background_work_runs_on_what_the_business_gives():
    def runs(**replies):
        given = {'conversation': held(**replies, role='member'), 'jobs': held(role='member')}
        return selection.resolve('jobs', read=lambda kind, chat, models: given[kind]).model
    assert runs(business=SOL) == SOL and runs(person='gpt-6.3-astra') != 'gpt-6.3-astra'


def test_a_search_call_that_breaks_is_booked_with_what_it_had_looked_up(monkeypatch):
    import asyncio

    from services.mind import money
    booked = []
    monkeypatch.setattr('services.usage.ledger.reserve', lambda **k: 'entry')
    monkeypatch.setattr('services.usage.ledger.settle', lambda entry, cost, basis, **k: booked.append(cost))
    monkeypatch.setattr('services.usage.ended.ended_cost', lambda *a, **k: (0.0015, 'estimated', {}))

    async def broken():
        call = money.Call('ws', SOL, 1.0, 1000, 'mind:j', 'job')
        async with call:
            call.progress.sent = True
            call.looked += 20 * research.a_look(SOL)
        await call.settled
    asyncio.run(broken())
    assert booked == [pytest.approx(0.0015 + 20 * (0.01 + 0.02))]


def test_a_model_on_this_computer_never_searches_the_web():
    lead = Choice('conversation', 'local:mine', 'local', local=object())
    own = selection.decide('search', Inputs.of(held()))
    assert selection.following(own, lead) is own
    assert catalog.default().entry(own.model) and json.dumps(own.dropped_list()) is not None
