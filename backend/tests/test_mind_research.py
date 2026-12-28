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


def test_the_looks_fit_the_money_and_the_hold_is_never_more_than_it():
    for usd in (0.5, 1.0, 3.0):
        n = research.looks(SOL, usd)
        assert research.LOOKS[0] <= n <= research.LOOKS[1]
        assert n in research.LOOKS or research.held(SOL, n) <= usd
    assert research.looks(SOL, 0.5) < research.looks(SOL, 1.0) and research.expected('gpt-6.3-astra') > 1 > research.expected(SOL)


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


def test_a_member_whose_background_work_is_limited_keeps_that_limit():
    member = {'role': 'member', 'allowance': {'mode': 'list', 'models': ['gpt-6-luna']}}

    def runs(rule, **replies):
        given = {'conversation': held(**replies, role='member', allowance={'mode': 'any'}), 'jobs': held(**{**member, 'allowance': rule})}
        return selection.resolve('jobs', read=lambda kind, chat, models: given[kind]).model
    assert runs({'mode': 'any'}, person='gpt-6.3-astra') == 'gpt-6.3-astra'
    assert runs(member['allowance'], person='gpt-6.3-astra') != 'gpt-6.3-astra' and runs(member['allowance'], business='gpt-6.3-astra') != 'gpt-6.3-astra'
    assert runs(None, business=SOL) == SOL and runs(None, person='gpt-6.3-astra') != 'gpt-6.3-astra'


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
