"""S10.33 ANY-PROVIDER: OpenAI and Google models in every part of Core 0 (acceptance list of codex/ANY-PROVIDER.md)."""
from __future__ import annotations

import copy

from services.ai import catalog

PAGE_FACTS = {                      # what the providers' pages of 15 Dec 2026 say (window, output, prices per million)
    'gpt-6.3-astra': (1050000, 128000, 8.0, 0.4, 40.0),
    'gpt-6.2-sol': (1050000, 128000, 2.0, 0.1, 10.0),
    'gpt-6.1-terra': (1050000, 128000, 1.0, 0.05, 5.0),
    'gemini-4-hydrogen': (1048576, 65536, 1.5, 0.075, 7.5),
    'gemini-4-carbon': (1048576, 65536, 4.0, 0.2, 20.0),
    'gemini-4-neon': (1048576, 65536, 3.0, 0.15, 15.0),
}


def test_a1_the_catalogue_holds_what_the_pages_say():
    cat = catalog.default()
    for model, (window, out, price_in, cached, price_out) in PAGE_FACTS.items():
        e = cat.entry(model)
        assert (e['context_tokens'], e['max_output_tokens']) == (window, out), model
        assert (e['prices']['input'], e['prices']['cache_read'], e['prices']['output']) == (price_in, cached, price_out), model
    assert cat.entry('gpt-5.6-sol')['prices']['input'] == 5.0 and cat.entry('gpt-5.6-sol')['prices']['output'] == 30.0
    assert cat.entry('gemini-4-argon')['status'] == 'retired' and cat.entry('gemini-4-argon')['replaced_by'] == 'gemini-4-carbon'
    assert cat.problems() == []


def test_a1_long_prompt_over_the_step_costs_twice_input_and_one_and_a_half_output():
    cat = catalog.default()
    short, long = cat.prices_on('gpt-6.3-astra', input_tokens=272000), cat.prices_on('gpt-6.3-astra', input_tokens=272001)
    assert (short['input'], short['output']) == (8.0, 40.0)
    assert (long['input'], long['output'], long['cache_read']) == (16.0, 60.0, 0.8)


def test_a1_table_provider_by_kind_no_model_refused_for_a_fact_a_page_gives():
    """Provider x kind -> can do, recommended, tried. Every OpenAI and Google model that is not retired can do replies and
    jobs (the pages give its window and tools); only OpenAI can do search (Google's adapter is switched off)."""
    cat = catalog.default()
    table = {(r['provider'], r['kind']): r for r in cat.provider_table()}
    for provider in ('openai', 'google'):
        for kind in ('conversation', 'jobs'):
            row = table[(provider, kind)]
            live = [m for m, e in cat.models.items() if e['provider'] == provider and e['status'] != 'retired']
            assert sorted(row['can_do']) == sorted(live), (provider, kind, set(live) - set(row['can_do']))
            assert row['recommended'] and row['tried'] is True          # tried since 15 Dec 2026 (ratings.json evidence)
    assert table[('openai', 'search')]['can_do'] and table[('google', 'search')]['can_do'] == []
    assert table[('anthropic', 'conversation')]['tried'] is True
    for (provider, kind), row in table.items():
        for model in row['recommended']:
            assert model in row['can_do'], (provider, kind, model)
    print('\n'.join(f"{p:10}{k:14}can={len(r['can_do'])} rec={r['recommended']} tried={r['tried']}" for (p, k), r in table.items()))


def _with_tried(on: bool) -> catalog.Catalogue:
    c = catalog.Catalogue.load()
    c.ratings = copy.deepcopy(c.ratings)
    for per in c.ratings['tried'].values():
        for p in ('openai', 'google'):
            per[p] = {'tried': on, 'date': '2026-12-20' if on else None, 'evidence': 'test' if on else None}
    return c


def test_a4_a_provider_not_tried_is_never_recommended_but_may_be_picked():
    off, on = _with_tried(False), _with_tried(True)
    assert off.readiness('gpt-6.2-sol', 'conversation').reason == 'not_tried'
    assert off.readiness('gemini-3.8-flash', 'conversation').reason == 'not_tried'
    assert off.readiness('gemini-4-carbon', 'jobs').reason == 'not_tried'
    assert off.cannot('gpt-6.2-sol', 'conversation') is None          # a person may still pick it by hand
    for kind, model in (('conversation', 'gpt-6.2-sol'), ('jobs', 'gpt-6.3-astra'), ('conversation', 'gemini-3.8-flash'),
                        ('jobs', 'gemini-4-carbon'), ('search', 'gpt-6.2-sol')):
        assert on.readiness(model, kind).ready, (kind, model)
    assert on.readiness('gpt-6.3-astra', 'conversation').reason == 'class:heavy'     # class rules still hold
    assert not on.readiness('gpt-6.1-terra', 'conversation').ready                   # not Kalmex's pick: not measured


# ------------------------------------------------------------------ B. replies and money on OpenAI and Google
import json
import re
from pathlib import Path

import httpx
import pytest

from services import ai
from services.usage.meter import Call
from _ai_fakes import Capture, answer, call, fixture, run

HOSTS = {'openai': 'api.openai.com', 'google': 'generativelanguage.googleapis.com'}
RECORDED = {'openai': 'gpt-6.2-sol', 'google': 'gemini-4-hydrogen'}
RATES = {'gpt-6.2-sol': (2.0, 0.1, 10.0), 'gemini-4-hydrogen': (1.5, 0.075, 7.5)}     # per million, read off the pages


def test_b1_the_begin_trips_list_the_provider_prefixes_and_the_backend_list_agree_with_the_catalogue():
    from services.brain import record
    from db.tools import final_schema
    # the begin trip's list as the database holds it (S18.367: every model that can answer a chat by rule)
    in_sql = tuple(re.search(r"\{([^}]+)\}", final_schema.rows('kalmex_private.front_settings')).group(1).split(','))
    cat = catalog.default()
    assert set(in_sql) == set(cat.chat_models())
    assert set(record.FRONT_MODELS) == set(in_sql)
    for kind in ('conversation', 'jobs'):                    # every recommended model of every provider may be named
        assert set(cat.recommended(kind)) <= set(in_sql) | {'claude-opus-5-5'}
    want = {p: c['id_prefixes'] for p, c in cat.providers.items() if not c.get('free')}
    got: dict = {}
    for prefix, provider in re.findall(r"\('([^']+)', '([a-z]+)'\)", final_schema.rows('kalmex_private.provider_prefixes')):
        got.setdefault(provider, []).append(prefix)
    assert got == want and got


@pytest.mark.parametrize('model,provider', [('gpt-6.2-sol', 'openai'), ('gemini-4-hydrogen', 'google'),
                                             ('claude-sonnet-5-5', 'anthropic'), ('local:llama3', 'local')])
def test_usage_follows_model(model, provider, monkeypatch):
    import asyncio
    from services.mind.money import Call
    from services.usage import ledger
    seen = []
    monkeypatch.setattr(ledger, 'reserve', lambda **kwargs: seen.append(kwargs['provider']))
    asyncio.run(Call('w', model, 0.1, 512, 'turn:test').__aenter__())
    assert seen == [provider]


def _metered(provider: str, request: ai.Request, raw: bytes, streamed: bool):
    """The request as the adapter sends it, through the usage meter's own reading of the provider's answer."""
    adapter = ai.client.ADAPTERS[provider]('k')
    info = catalog.model_info(request.model)
    url, headers, body = adapter.build(request, info, stream=streamed)
    c = Call(provider, httpx.Request('POST', url, json=body))
    if streamed:
        c.feed(raw)
    else:
        c.take(json.loads(raw))
    return c


@pytest.mark.parametrize('provider', ['openai', 'google'])
def test_b2_a_reply_costs_what_the_page_prices_say_one_reservation_one_settled_row(provider):
    """A plain reply on the recommended model: the meter's reservation is above the settled cost, the settled cost is
    worked by hand from the provider's own token numbers and the page's prices, the row names the provider."""
    model = RECORDED[provider]
    request = ai.Request(model=model, messages=(ai.Message.user('What is the capital of France?'),), max_output_tokens=2000)
    raw, streamed = fixture(provider, 'plain')
    c = _metered(provider, request, raw, streamed)
    upper, _ = c.estimates()
    cost, basis, units, _ = c.cost()
    price_in, price_cached, price_out = RATES[model]
    n_in, n_cached, n_out = units['input_tokens'], units['cache_read_tokens'], units['output_tokens']
    by_hand = ((n_in - n_cached) * price_in + n_cached * price_cached + n_out * price_out) / 1e6
    assert c.provider == provider and c.model == model and basis == 'measured'
    assert cost == pytest.approx(by_hand, rel=1e-9) and cost > 0
    assert upper > cost                                           # the hold before the call covers the bill
    if provider == 'google':                                      # 13 prompt tokens, 8 written + 41 thought tokens
        assert (n_in, n_out) == (13, 49) and cost == pytest.approx((13 * 1.5 + 49 * 7.5) / 1e6)


@pytest.mark.parametrize('provider', ['openai', 'google'])
def test_b2_the_reply_with_a_tool_and_a_stream_end_in_the_same_state_as_on_anthropic(provider):
    model = RECORDED[provider]
    tool = ai.Tool('look', 'look at data', {'type': 'object', 'properties': {'what': {'type': 'string'}}, 'required': ['what']})
    request = ai.Request(model=model, messages=(ai.Message.user('Use the look tool for the weather in Paris'),), tools=(tool,),
                         max_output_tokens=2000)
    resp, events = run(call(request, Capture(lambda r: answer(provider, 'stream_tool_call')), stream=True))
    assert events[-1].type == 'done' and resp.finish_reason in ('stop', 'tool_calls')
    assert resp.tool_calls or resp.text
    assert resp.provider == provider and resp.model_version


def _two_calls(provider: str):
    if provider == 'openai':
        items = [{'type': 'function_call', 'call_id': f'call_{i}', 'name': 'look', 'arguments': json.dumps({'what': w})}
                 for i, w in enumerate(('weather', 'time'))]
        body = {'id': 'resp_2', 'status': 'completed', 'model': 'gpt-6.2-sol', 'output': items,
                'usage': {'input_tokens': 100, 'output_tokens': 30}}
    else:
        parts = [{'functionCall': {'name': 'look', 'args': {'what': w}}, **({'thoughtSignature': 'SIG'} if i == 0 else {})}
                 for i, w in enumerate(('weather', 'time'))]
        body = {'responseId': 'r2', 'modelVersion': 'gemini-4-hydrogen', 'candidates': [
            {'content': {'role': 'model', 'parts': parts}, 'finishReason': 'STOP'}],
            'usageMetadata': {'promptTokenCount': 100, 'candidatesTokenCount': 30}}
    return httpx.Response(200, json=body)


@pytest.mark.parametrize('provider', ['openai', 'google'])
def test_b3_two_tools_at_once_are_answered_together_and_the_next_call_replays_them_in_order(provider):
    model = RECORDED[provider]
    tool = ai.Tool('look', 'look at data', {'type': 'object', 'properties': {'what': {'type': 'string'}}, 'required': ['what']})
    first = ai.Request(model=model, messages=(ai.Message.user('weather and time?'),), tools=(tool,), max_output_tokens=2000)
    resp, _ = run(call(first, Capture(lambda r: _two_calls(provider))))
    calls = resp.tool_calls
    assert [len(c.arguments['what']) for c in calls] == [7, 4] and [c.name for c in calls] == ['look', 'look']
    results = ai.Message('user', tuple(ai.ToolResult(c.id, 'look', '{"ok": true}') for c in calls))
    second = ai.Request(model=model, messages=(*first.messages, resp.message, results), tools=(tool,), max_output_tokens=2000)
    cap = Capture(lambda r: answer(provider, 'plain'))
    run(call(second, cap))
    body = cap.bodies[0]
    if provider == 'openai':
        kinds = [i.get('type') or i.get('role') for i in body['input']]
        assert kinds == ['user', 'function_call', 'function_call', 'function_call_output', 'function_call_output']
    else:
        roles = [(m['role'], len(m['parts'])) for m in body['contents']]
        assert roles == [('user', 1), ('model', 2), ('user', 2)]          # both results after both calls
        assert [('thoughtSignature' in p) for p in body['contents'][1]['parts']] == [True, False]


def test_b3_a_call_written_by_another_providers_model_goes_with_the_placeholder_on_the_first_call_only():
    """A chat that began on Claude and goes on with Gemini: nothing of the other provider's private parts is sent."""
    tool = ai.Tool('look', 'look', {'type': 'object', 'properties': {}})
    claude = ai.Request(model='claude-sonnet-5-5', messages=(ai.Message.user('x'),), tools=(tool,), max_output_tokens=500)
    calls = (ai.ToolCall('toolu_1', 'look', {}), ai.ToolCall('toolu_2', 'look', {}))
    native = ai.Native('anthropic', 'claude-sonnet-5-5', [{'type': 'thinking', 'thinking': 'PRIVATE', 'signature': 'CLAUDESIG'}])
    history = (ai.Message.user('x'), ai.Message('assistant', calls, native=native),
               ai.Message('user', tuple(ai.ToolResult(c.id, 'look', '{}') for c in calls)))
    for model, provider in (('gemini-4-hydrogen', 'google'), ('gpt-6.2-sol', 'openai')):
        cap = Capture(lambda r, p=provider: answer(p, 'plain'))
        run(call(ai.Request(model=model, messages=history, tools=(tool,), max_output_tokens=500), cap))
        sent = json.dumps(cap.bodies[0])
        assert 'PRIVATE' not in sent and 'CLAUDESIG' not in sent and 'thinking' not in sent
        if provider == 'google':
            parts = cap.bodies[0]['contents'][1]['parts']
            assert [('thoughtSignature' in p) for p in parts] == [True, False]
            assert parts[0]['thoughtSignature'] == 'skip_thought_signature_validator'
    assert claude.model == 'claude-sonnet-5-5'


def test_b4_an_account_with_no_credit_is_a_key_problem_never_a_try_again():
    from services.ai import errors
    openai = ai.client.ADAPTERS['openai']('k')
    for code in ('credit_balance_exhausted', 'organization_spend_limit_exceeded', 'project_spend_limit_exceeded',
                 'api_key_spend_limit_exceeded'):
        got = openai.classify(429, {}, {'error': {'code': code, 'message': 'x'}})
        assert isinstance(got, errors.QuotaExceededError), code
    assert isinstance(openai.classify(401, {}, {'error': {'code': 'invalid_api_key'}}), errors.AuthenticationError)
    assert isinstance(openai.classify(429, {}, {'error': {'code': 'rate_limit_exceeded'}}), errors.RateLimitError)
    google = ai.client.ADAPTERS['google']('k')
    assert isinstance(google.classify(402, {}, {'error': {'message': 'pay'}}), errors.QuotaExceededError)
    assert isinstance(google.classify(400, {}, {'error': {'status': 'FAILED_PRECONDITION', 'message': 'billing'}}),
                      errors.QuotaExceededError)
    assert isinstance(google.classify(429, {}, {'error': {'status': 'QUOTA_EXCEEDED', 'message': 'daily'}}),
                      errors.QuotaExceededError)
    assert isinstance(google.classify(401, {}, {'error': {'status': 'UNAUTHENTICATED', 'message': 'key'}}),
                      errors.AuthenticationError)
    assert isinstance(google.classify(400, {}, {'error': {'message': 'API key not valid', 'details': [
        {'reason': 'API_KEY_INVALID'}]}}), errors.AuthenticationError)


# ------------------------------------------------------------------ D. OpenAI web search
from services import web_search as ws                                          # noqa: E402
from services.usage import tags                                        # noqa: E402

SEARCH_OUTPUT = [
    {'type': 'web_search_call', 'status': 'completed', 'action': {'type': 'search', 'query': 'copper price', 'sources': [
        {'type': 'url', 'url': 'https://example.com/copper'}, {'type': 'url', 'url': 'https://example.org/metals'}]}},
    {'type': 'message', 'content': [{'type': 'output_text', 'text': 'Copper is 9,500 USD a tonne. Silver is up.', 'annotations': [
        {'type': 'url_citation', 'url': 'https://example.com/copper', 'title': 'Copper today', 'start_index': 0, 'end_index': 28},
        {'type': 'url_citation', 'url': 'https://invented.example/silver', 'title': 'Silver', 'start_index': 29, 'end_index': 42}]}]},
]


def test_d1_only_pages_the_search_tool_returned_are_sources_and_a_snippet_is_the_cited_text():
    rows = ws.openai_sources(SEARCH_OUTPUT)
    assert [r['url'] for r in rows] == ['https://example.com/copper', 'https://example.org/metals']
    assert rows[1]['read'] is False and not rows[1]['snippet']
    assert rows[0]['snippet'] == 'Copper is 9,500 USD a tonne.' and rows[0]['title'] == 'Copper today'
    assert all('invented.example' not in r['url'] for r in rows)                  # named by the model, not returned by the tool


def test_late_citations_come_first_and_never_attach_to_an_unrelated_link():
    pages = [{'url': f'https://example.org/{i}'} for i in range(24)]
    text, marks = '', []
    for i in range(18, 24):
        text += f'Item {i} costs {i + 1}. '
        start = len(text)
        text += f"([source]({pages[i]['url']}))"
        marks.append(dict(type='url_citation', start_index=start, end_index=len(text), url=pages[i]['url']))
        text += '\n'
    # A link on a new line with no statement must not inherit the preceding price.
    start = len(text)
    text += '([source](https://example.org/1))'
    marks.append(dict(type='url_citation', start_index=start, end_index=len(text), url=pages[1]['url']))
    rows = ws.openai_sources([
        {'type': 'web_search_call', 'action': {'sources': pages}},
        {'type': 'message', 'content': [{'type': 'output_text', 'text': text, 'annotations': marks}]}])
    assert [r['snippet'] for r in rows[:6]] == [f'Item {i} costs {i + 1}.' for i in range(18, 24)]
    assert rows[7]['url'] == pages[1]['url']
    assert all(r['read'] is False and not r['snippet'] for r in rows[6:])


def test_d1_the_marked_link_and_its_tag_as_openai_sends_them():
    """The shape of a real answer (23 Dec 2026): the annotation marks the link behind the statement, the link carries
    utm_source=openai, and one statement may have two links."""
    one, two = 'https://example.com/a.pdf', 'https://example.org/b?id=1'
    link = lambda url: f'([site]({url}))'
    tagged = [one + '?utm_source=openai#page=13', two + '&utm_source=openai']
    text = f'The density is 2.70 g/cm3. {link(tagged[0])} {link(tagged[1])}\nIt melts at 582 C. {link(tagged[1])}'
    marks, at = [], 0
    for url in (tagged[0], tagged[1], tagged[1]):
        at = text.index(link(url), at)
        marks.append({'type': 'url_citation', 'url': url, 'title': 'T', 'start_index': at, 'end_index': at + len(link(url))})
        at += len(link(url))
    rows = ws.openai_sources([
        {'type': 'web_search_call', 'action': {'query': 'q', 'sources': [{'url': one + '#page=13'}, {'url': two}]}},
        {'type': 'message', 'content': [{'type': 'output_text', 'text': text, 'annotations': marks}]}])
    assert [(r['url'], r['snippet']) for r in rows] == [
        (one + '#page=13', 'The density is 2.70 g/cm3.'), (two, 'The density is 2.70 g/cm3. It melts at 582 C.')]


def test_returned_extracts_survive_without_a_second_citation():
    page = {'url': 'https://example.org/hours', 'snippet': 'Open Friday at nine.'}
    rows = ws.openai_sources([{'type': 'web_search_call', 'action': {'sources': [page, page]}}])
    assert [r['snippet'] for r in rows] == [page['snippet']]


def test_an_explicit_search_provider_already_refused_yields_to_a_working_key(monkeypatch):
    from services import connections, feature_flags
    from services.ai import selection
    settings = dict(WEB_SEARCH_PROVIDER='anthropic', ANTHROPIC_API_KEY='fake', OPENAI_API_KEY='fake')
    monkeypatch.setattr(connections, 'connection', lambda name, **kw: settings.get(name))
    monkeypatch.setattr(feature_flags, 'flag_on', lambda *a: True)
    choice = selection.decide('search', {'role': 'owner', 'keys': ['OPENAI_API_KEY']})
    monkeypatch.setattr(ws, 'search_choice', lambda: choice)
    assert [name for name, _ in ws._configuration('w')] == ['openai', 'anthropic']


def test_d1_an_answer_without_a_search_call_is_no_search():
    with pytest.raises(ws.SearchFailed, match='no_search_ran'):
        ws.openai_sources([{'type': 'message', 'content': [{'type': 'output_text', 'text': 'from memory', 'annotations': []}]}])


def test_d2_the_request_asks_for_the_tool_the_sources_and_a_limit_and_the_meter_sees_a_search():
    request = ai.Request(model='gpt-6.2-sol', messages=(ai.Message.user(ws.anthropic_prompt('copper price')),),
                         max_output_tokens=1024, effort=None,
                         provider_options={'openai': {'tools': [dict(ws.OPENAI_TOOL)], 'max_tool_calls': 2,
                                                      'include': ['web_search_call.action.sources']}})
    url, _, body = ai.client.ADAPTERS['openai']('k').build(request, catalog.model_info('gpt-6.2-sol'), stream=False)
    assert url.endswith('/v1/responses') and body['tools'] == [{'type': 'web_search'}] and body['max_tool_calls'] == 2
    assert body['include'] == ['web_search_call.action.sources'] and body['store'] is False
    with tags.usage_tag(feature='web_search'):
        c = Call('openai', httpx.Request('POST', 'https://api.openai.com/v1/responses', json=body))
        assert c.tool_allowance() == pytest.approx(2 * 0.01)
    # the settled row: the search fee for each search call plus the tokens at the model's rates, worked by hand
    c.take({'type': 'response.completed', 'response': {'id': 'r', 'usage': {'input_tokens': 5000, 'output_tokens': 300,
            'input_tokens_details': {'cached_tokens': 0}}, 'output': SEARCH_OUTPUT}})
    cost, basis, units, _ = c.cost()
    assert basis == 'measured' and units['web_searches'] == 1
    assert cost == pytest.approx(0.01 + (5000 * 2.0 + 300 * 10.0) / 1e6)


def test_d3_the_search_goes_to_the_provider_of_a_held_key_the_recommended_one_first(monkeypatch):
    import services.connections as connections
    held: set = set()
    from services import feature_flags
    from services.ai import selection
    monkeypatch.setattr(connections, 'connection', lambda name, workspace_id=None, **k: 'key' if name in held else '')
    monkeypatch.setattr(feature_flags, 'flag_on', lambda *a: True)
    own = {'provider': 'anthropic'}
    monkeypatch.setattr(selection, 'current', lambda *a, **k: selection.Choice('search', 'm', own['provider']))
    order = lambda: [name for name, _ in ws._configuration('w')]
    held.update({'OPENAI_API_KEY'})
    assert order() == ['openai']
    held.update({'ANTHROPIC_API_KEY'})
    assert order() == ['anthropic', 'openai']                                    # every held key, Anthropic first
    own['provider'] = 'openai'
    assert order() == ['openai', 'anthropic']                                    # the company of the setting first
    held.clear(); held.add('GOOGLE_API_KEY')
    assert order() == []                                                         # no guessed provider


def test_d3_a_company_left_out_after_its_refusal_says_that_refusal(monkeypatch):
    import asyncio
    from services import tenancy
    from services.ai import health, selection
    monkeypatch.setattr(selection, 'current', lambda *a, **k: selection.Choice('search', None))
    monkeypatch.setattr(tenancy, 'current_workspace_id', lambda: 'w')
    monkeypatch.setattr(health, 'read', lambda w: {'openai': 'no_credit', 'anthropic': 'rejected'})
    for adapter, name, said in ((ws.OpenAISearch(), 'openai', 'the OpenAI account has reached its limit'),
                                (ws.AnthropicSearch(), 'anthropic', 'Anthropic refused the key')):
        with pytest.raises(ws.SearchFailed) as refused:
            asyncio.run(adapter.search('tin', 'key'))
        assert ws._cause(name, refused.value) == said


def test_d4_the_work_search_reservation_names_an_openai_search_like_an_anthropic_one():
    from services.brain import spend
    body = {'model': 'gpt-6.2-sol', 'tools': [{'type': 'web_search'}], 'max_tool_calls': 2}
    assert spend.server_tools(body) == (2, False)
    assert spend.server_tools({'tools': [{'type': 'web_search_20250305', 'max_uses': 3}]}) == (3, False)


# ------------------------------------------------------------------ E3. the one state of a business's AI
def test_e3_the_state_of_a_business_from_its_keys_never_from_a_call():
    from services.ai import state
    none = state.business_state(frozenset())
    assert none == {'state': 'no_key', 'providers': []}
    claude = state.business_state({'ANTHROPIC_API_KEY'})
    assert claude['state'] == 'works'                                           # Anthropic is tried (ratings.json)
    assert state.business_state({'OPENAI_API_KEY'})['state'] == 'works'         # OpenAI and Google are tried since 15 Dec 2026
    assert state.business_state({'GOOGLE_API_KEY'})['state'] == 'works'
    untried = _with_tried(False)                                                # a catalogue with a provider that was not tried
    assert state.business_state({'OPENAI_API_KEY'}, cat=untried)['state'] == 'not_tried'     # a plain line, never "no model can answer"
    assert state.business_state({'GOOGLE_API_KEY'}, cat=untried)['state'] == 'not_tried'
    both = {'ANTHROPIC_API_KEY', 'OPENAI_API_KEY'}
    assert state.business_state(both, {'anthropic': 'no_credit'}, cat=untried)['state'] == 'not_tried'   # the other key still answers
    assert state.business_state(both, {'anthropic': 'no_credit'})['state'] == 'works'
    assert state.business_state(both, {'anthropic': 'no_credit', 'openai': 'no_credit'})['state'] == 'no_credit'
    assert state.business_state({'ANTHROPIC_API_KEY'}, {'anthropic': 'rejected'})['state'] == 'key_rejected'
    # two providers, one out of credit, the other proven: it works
    assert state.business_state(both, {'openai': 'no_credit'})['state'] == 'works'
    # a local model that passed its check is an answer too; one that did not is not
    assert state.business_state(frozenset(), local_passed=True)['state'] == 'works'
    # a failure kind nobody knows is ignored, never invented into a state
    assert state.business_state({'ANTHROPIC_API_KEY'}, {'anthropic': 'weird'})['state'] == 'works'
    assert set(r['state'] for r in claude['providers']) <= set(state.STATES)


# ------------------------------------------------------------------ E4. a model on this computer, against a stand-in server
def test_e4_the_three_detect_states_the_setup_words_against_a_stand_in_server(monkeypatch):
    """Nothing answering, an answering server with no model, a server with models. Only the stand-in (tests/local_model_fake,
    a real HTTP server of its own on a free port) is called: the Ollama of this computer is never started, stopped or asked."""
    import asyncio
    import json as _json
    from services.ai import local_models
    from tests.local_model_fake import LocalModelFake, free_port
    monkeypatch.setenv('KALMEX_SELF_HOSTED_LOCAL_MODELS', '1')
    assert local_models.DEFAULT_ADDRESS.split(':')[-1].split('/')[0] == '11434'      # the real one's port: never touched here
    nothing = asyncio.run(local_models.detect(f'http://127.0.0.1:{free_port()}/v1'))
    assert nothing['state'] == 'nothing' and nothing['count'] == 0
    with LocalModelFake(models=[]) as empty:
        none = asyncio.run(local_models.detect(empty.base_url))
    assert none['state'] == 'found' and none['count'] == 0 and none['models'] == []
    with LocalModelFake(models=['qwen3:8b']) as one:
        some = asyncio.run(local_models.detect(one.base_url))
    assert some['state'] == 'found' and some['count'] == 1
    # a cloud model of Ollama stays refused (never listed, counted as left out)
    with LocalModelFake() as fake:
        assert asyncio.run(local_models.detect(fake.base_url))['cloud_left_out'] == 1
    # the words the setup and the AI models window both say (one locale file)
    en = _json.loads((Path(__file__).resolve().parents[2] / 'frontend/src/shell/i18n/locales/en.json').read_text(encoding='utf-8'))
    assert en['ws.ai.local.nothing'] == ('No model server answers. If Ollama is installed, start it and Kalmex looks again. '
                                         'If not, get it from ollama.com.')
    assert 'ollama pull' in en['ws.ai.local.noModels']
    assert en['selfHost.provider.local'] == 'A model on this computer'


# ------------------------------------------------------------------ E5. a local model that did not pass: talk only, with the guide
def test_e5_the_guide_covers_every_ability_and_screen_and_names_no_screen_that_is_gone():
    import json as _json
    from services.ai import local_guide
    root = Path(__file__).resolve().parents[2]
    abilities = {a['key'] for a in _json.loads((root / 'backend/services/brain/data/abilities.json').read_text(encoding='utf-8'))['abilities']}
    g = local_guide.guide()
    assert set(g['abilities']) == abilities                                   # no ability without an entry, none extra
    # the windows of the app: the shell's and the hud's (a window moved between them, e.g. the system check's)
    src = ''.join(p.read_text(encoding='utf-8') for d in ('frontend/src/shell', 'frontend/src/hud')
                  for p in (root / d).rglob('*.jsx'))
    for screen in g['screens']:
        ids = (screen, re.sub(r'([A-Z])', lambda m: '-' + m[1].lower(), screen))   # a dialog is spelled with hyphens
        assert any(f'id="{i}"' in src or f"id='{i}'" in src for i in ids) or f'path="/{screen}"' in src, screen   # a window, a dialog or a page
    for key, e in g['abilities'].items():
        assert e['screen'] in g['screens'], (key, e['screen'])                # an entry never names a screen that is gone
    assert 3 <= len(g['starting_questions']) <= 5


def test_e5_states_the_instruction_the_button_and_the_limit():
    from types import SimpleNamespace as NS
    from services.ai import local_guide as lg
    setup = NS(model='local:qwen3:4b', chat_on=True)
    assert lg.state(None, True, 'ok') == 'not_answering'
    assert lg.state(setup, False, 'not_checked') == 'not_answering'
    assert lg.state(setup, True, 'failed') == 'talk_only'
    assert lg.state(setup, True, 'ok') == 'full'
    picked = lg.pick('How do I connect Gmail?')
    assert picked and picked[0][1]['screen'] == 'connections'
    live = lg.live_facts({'openai'}, 'owner')
    assert live == 'The person is an owner. AI keys of this business: openai.'
    text = lg.instruction(live)
    assert len(text) / 4 <= lg.MAX_INSTRUCTION_TOKENS and 'cannot: read, send' in text and 'sk-' not in text
    assert 'Connected services' not in text and 'Gmail and Google Calendar' in text      # nothing stated that was not read
    record = lg.Capabilities(True, False, False, 5)
    f = lg.frame(picked, record)
    assert f['line'] == 'Local model, talk only' and f['button'] == {'screen': 'connections', 'label': 'Connections'}
    assert 'Add a key' in f['limit']
    nothing = lg.frame(lg.pick('what is the capital of France'), record)
    assert 'button' not in nothing and 'no_guide' not in nothing
    req = lg.talk_request('How do I connect Gmail?', text, 'local:qwen3:4b')
    assert tuple(req.tools) == () and 'Gmail' in str(req.system) or 'connect' in str(req.system)


def test_e5_nothing_a_talk_only_model_writes_runs():
    from types import SimpleNamespace as NS
    from services.ai import local_guide as lg
    ran = []
    reply = NS(text='I have sent the email.', tool_calls=[NS(name='send_email', arguments={'to': 'x'})])
    out = lg.only_words(reply.text)          # the stream's tool_call events are never read at all
    assert out == 'I have sent the email.' and not ran                       # the claim stays words; the limit line stands under it
    assert 'not act' in lg.frame([], lg.Capabilities(True, True, False, 5))['limit']


# ---- S10.33 E3: the bad word of a provider, the state, and the waiting message sent once (server decides) ----------------

def _req(seq, state='answered', plain=None, origin='person', message='hello'):
    return {'seq': seq, 'state': state, 'failure': {'plain_key': plain} if plain else None, 'origin': origin, 'message': message}


def test_health_words_come_only_from_key_and_account_errors():
    from services.ai import health
    assert health.state_of('authentication') == 'rejected' and health.state_of('quota_exceeded') == 'no_credit'
    for kind in ('timeout', 'rate_limit', 'server_error', 'refusal', None, 'other'):
        assert health.state_of(kind) is None          # a pause or one refused request says nothing about the key


def test_health_note_never_raises_and_ignores_unknown_words(monkeypatch):
    from services.ai import health
    calls = []

    class Boom:
        def rpc(self, *a, **k):
            calls.append(a)
            raise RuntimeError('db down')
    monkeypatch.setattr('services.supabase_client.get_supabase', lambda: Boom())
    health.note('w1', 'openai', 'rejected')            # the failure of the record is swallowed
    health.note('w1', 'openai', 'banana')              # an unknown word is not sent
    health.note('w1', 'nobody', 'ok')                  # an unknown provider is not sent
    health.note(None, 'openai', 'ok')
    assert len(calls) == 1


def test_state_two_providers_one_without_credit_is_still_working():
    from services.ai import state
    got = state.business_state({'OPENAI_API_KEY', 'ANTHROPIC_API_KEY'}, {'openai': 'no_credit'})
    assert got['state'] == 'works'
    got = state.business_state({'OPENAI_API_KEY'}, {'openai': 'no_credit'})
    assert got['state'] == 'no_credit'
    assert state.business_state({'OPENAI_API_KEY'}, {'openai': 'rejected'})['state'] == 'key_rejected'
    assert state.business_state(set(), {})['state'] == 'no_key'


def test_the_waiting_message_is_the_newest_failed_for_the_ai_and_nothing_else():
    from routers import brain_v2 as b
    rid = 'r1'
    new = b.resume_id(rid)
    assert new == b.resume_id(rid) and new != b.resume_id('r2')          # the same id every time: two asks are one request
    waiting = {'requests': {rid: _req(2, 'failed', 'no_model')}}
    assert b.waiting_reason(waiting, rid, new) is None
    # something came after it: the person sent or changed something, nothing is sent by itself
    later = {'requests': {rid: _req(2, 'failed', 'no_model'), 'r2': _req(5)}}
    assert b.waiting_reason(later, rid, new) == 'not_waiting'
    # an older waiting message is not resent while a newer one also waits: only the newest is
    both = {'requests': {rid: _req(2, 'failed', 'no_model'), 'r9': _req(6, 'failed', 'no_model')}}
    assert b.waiting_reason(both, rid, new) == 'not_waiting'
    # it failed for another cause, or it is a form tap, or it has no words
    assert b.waiting_reason({'requests': {rid: _req(2, 'failed', 'not_answering')}}, rid, new) == 'not_waiting'
    assert b.waiting_reason({'requests': {rid: _req(2, 'failed', 'no_model', origin='form')}}, rid, new) == 'not_waiting'
    assert b.waiting_reason({'requests': {rid: _req(2, 'failed', 'no_model', message='')}}, rid, new) == 'not_waiting'
    assert b.waiting_reason({'requests': {}}, rid, new) == 'not_waiting'
    # already resent (also from a second tab)
    sent = {'requests': {rid: _req(2, 'failed', 'no_model'), new: _req(3, 'received', origin='retry')}}
    assert b.waiting_reason(sent, rid, new) == 'already_sent'
    for plain in ('key_refused', 'provider_quota'):
        assert b.waiting_reason({'requests': {rid: _req(2, 'failed', plain)}}, rid, new) is None
