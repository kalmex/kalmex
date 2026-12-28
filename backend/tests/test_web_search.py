"""S22 acceptance: real adapters and runtime, scripted providers/model, no paid calls."""
import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from services import connections, feature_flags, web_search, tenancy
from services.agent.connectors import ToolContext, ToolFailed, NotConnected
from services.usage import meter, ledger
from services.ai import router
from services.security_errors import UsageUnavailable

CASES = json.loads((Path(__file__).parent / 'fixtures/search/questions.json').read_text(encoding='utf-8'))
PLAIN = next(c for c in CASES if c['id'] == 'local-02')     # a sourced answer with no amount


def research_payload(data):
    assert data['p_request'], 'a record keeps the request it was made for (FORGET-F3 repair H1)'
    return {'p_query': data['p_query'], 'p_sources': data['p_sources'], 'p_answer': data['p_answer']}


@pytest.fixture
def rig(monkeypatch):
    settings = {'WEB_SEARCH_PROVIDER': 'tavily', 'WEB_SEARCH_FALLBACK': 'perplexity',
                'TAVILY_API_KEY': 'fake-key', 'PERPLEXITY_API_KEY': 'fake-key', 'ANTHROPIC_API_KEY': 'fake-key'}
    events, charges, requests = [], [], []
    statuses = {}
    web_search._cache.clear()
    web_search._no_credit.clear()
    monkeypatch.setattr(connections, 'connection', lambda name, *a, **k: settings.get(name))
    monkeypatch.setattr(feature_flags, 'flag_on', lambda key, ws: key == 'agent_web_search')
    monkeypatch.setenv('KALMEX_USAGE_METER', '1')

    def reserve(**kw):
        events.append('reserve')
        if settings.get('cap'):
            raise ledger.SpendingCapReached({})
        return SimpleNamespace(**kw)

    def settle(entry, **kw):
        events.append('settle')
        charges.append(kw)
        return {'outcome': 'settled'}

    async def transport(self, req):
        assert events[-1] == 'reserve'
        events.append('send')
        requests.append(req)
        provider = next(p for p in ('tavily', 'anthropic', 'perplexity') if p in req.url.host or p == 'perplexity')
        status = statuses.get(provider, 200)
        if status == 'timeout':
            raise httpx.ReadTimeout('fake', request=req)
        body = json.loads(req.content)
        if provider == 'anthropic':
            asked = json.dumps(body['messages'], ensure_ascii=False)
            case = next((c for c in CASES if json.dumps(c['question'], ensure_ascii=False)[1:-1] in asked), CASES[0])
            if status != 200:
                return httpx.Response(status, json={'type': 'error', 'error': {'type': 'authentication_error',
                                                                                'message': 'fake'}}, request=req)
            return anthropic_stream(case['results'], searched=statuses.get('anthropic_search', True), request=req)
        case = next((c for c in CASES if c['question'] == body['query']), CASES[0])
        rows = [{**r, 'content': r['snippet']} for r in case['results']]
        return httpx.Response(status, json={'results': rows}, request=req)

    logged = []
    # the model of a search is the one setting's (S10 - MODEL-SELECTOR-M3: services/ai/selection.py current); here
    # Kalmex's recommendation, or what a test sets on rig.choice
    from services.ai import selection
    choice = SimpleNamespace(value=selection.Choice('search', 'claude-sonnet-5-5', 'anthropic', 'low', 'kalmex'))
    monkeypatch.setattr(selection, 'current', lambda kind, **kw: choice.value)
    monkeypatch.setattr(router, 'record_sync', lambda ws, entry: logged.append(entry))
    monkeypatch.setattr(ledger, 'reserve', reserve)
    monkeypatch.setattr(ledger, 'settle', settle)
    monkeypatch.setattr(meter, '_original_async', transport)
    meter.install()
    return SimpleNamespace(settings=settings, events=events, charges=charges, requests=requests, statuses=statuses,
                           logged=logged, choice=choice)


def sse(events):
    return ''.join(f'event: {e["type"]}\ndata: {json.dumps(e)}\n\n' for e in events).encode()


def anthropic_stream(results, *, searched=True, request=None):
    """Anthropic's streamed answer with its server-side web search: the search call, the pages it returned, then
    the model's text, which quotes each page (citations), quotes a page the search never returned, and adds a
    figure of its own."""
    pages = [{'type': 'web_search_result', 'url': r['url'], 'title': r['title'], 'encrypted_content': 'opaque',
              'page_age': 'November 2, 2026'} for r in results]
    pages.append({'type': 'web_search_result', 'url': 'https://uncited.example.org/page', 'title': 'Never quoted',
                  'encrypted_content': 'opaque'})
    cites = [{'type': 'web_search_result_location', 'url': r['url'], 'title': r['title'], 'encrypted_index': 'x',
              'cited_text': r['snippet']} for r in results]
    cites.append({'type': 'web_search_result_location', 'url': 'https://not-returned.example.org/claim',
                  'title': 'Not returned', 'encrypted_index': 'x', 'cited_text': 'A price of 777 dollars.'})
    events = [{'type': 'message_start', 'message': {'id': 'msg_s', 'model': 'claude-opus-5-5', 'content': [],
                                                   'usage': {'input_tokens': 40, 'output_tokens': 1}}}]
    i = 0
    if searched:
        events += [
            {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'server_tool_use', 'id': 'srv_1',
                                                                          'name': 'web_search', 'input': {}}},
            {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'input_json_delta',
                                                                  'partial_json': '{"query": "q"}'}},
            {'type': 'content_block_stop', 'index': 0},
            {'type': 'content_block_start', 'index': 1, 'content_block': {'type': 'web_search_tool_result',
                                                                          'tool_use_id': 'srv_1', 'content': pages}},
            {'type': 'content_block_stop', 'index': 1}]
        i = 2
    events.append({'type': 'content_block_start', 'index': i, 'content_block': {'type': 'text', 'text': ''}})
    for cite in cites if searched else []:
        events.append({'type': 'content_block_delta', 'index': i, 'delta': {'type': 'citations_delta',
                                                                            'citation': cite}})
    events += [
        {'type': 'content_block_delta', 'index': i, 'delta': {'type': 'text_delta',
                                                              'text': 'The model says 424242 dollars.'}},
        {'type': 'content_block_stop', 'index': i},
        {'type': 'message_delta', 'delta': {'stop_reason': 'end_turn'},
         'usage': {'output_tokens': 30, 'server_tool_use': {'web_search_requests': 1 if searched else 0}}},
        {'type': 'message_stop'}]
    return httpx.Response(200, content=sse(events), headers={'content-type': 'text/event-stream'}, request=request)


def run_search(query='test', ws='a', person='one'):
    with tenancy.workspace_context(ws):
        return asyncio.run(web_search.search(ToolContext(ws, person, 'chat'), query))


def test_cache_private_bounded_and_config_sensitive(rig, monkeypatch):
    assert not run_search()['cached']
    assert run_search()['cached']
    assert len(rig.requests) == 1
    assert not run_search(ws='b')['cached']
    assert not run_search(person='two')['cached']
    rig.settings['WEB_SEARCH_PROVIDER'] = 'perplexity'
    assert not run_search()['cached']
    monkeypatch.setattr(web_search, 'CACHE_SECONDS', -1)
    assert not run_search()['cached']


def test_exhausted_account_skipped_only_for_this_chat_and_key(rig, monkeypatch):
    rig.settings['WEB_SEARCH_PROVIDER'] = 'anthropic'
    rig.settings['WEB_SEARCH_FALLBACK'] = 'tavily'
    refused = []

    async def empty(query, key):
        refused.append(query)
        raise web_search.SearchFailed('search_failed', 'quota_exceeded')

    monkeypatch.setattr(web_search.PROVIDERS['anthropic'], 'search', empty)
    assert run_search('first')['provider'] == 'tavily'
    assert run_search('second')['provider'] == 'tavily'
    with tenancy.workspace_context('a'):
        asyncio.run(web_search.search(ToolContext('a', 'one', 'other'), 'another chat'))
    run_search('another business', ws='b')
    run_search('another person', person='two')
    rig.settings['ANTHROPIC_API_KEY'] = 'replacement'
    run_search('new key')
    assert refused == ['first', 'another chat', 'another business', 'another person', 'new key']
    monkeypatch.setattr(web_search, 'CREDIT_RECHECK_SECONDS', 0)
    run_search('after refill')
    assert refused[-1] == 'after refill'


def test_transient_rate_limit_does_not_disable_the_key(rig):
    rig.statuses['tavily'] = 429
    assert run_search('first')['provider'] == 'perplexity'
    rig.statuses.clear()
    assert run_search('next')['provider'] == 'tavily'


def test_search_service_quota_keeps_the_reason_without_another_paid_attempt(rig):
    rig.settings.clear()
    rig.settings['TAVILY_API_KEY'] = 'fake'
    rig.statuses['tavily'] = 432
    for query in ('first', 'second'):
        with pytest.raises(web_search.SearchUnavailable, match='reached its limit'):
            run_search(query)
    assert len(rig.requests) == 1


@pytest.mark.parametrize('failure', [401, 429, 500, 'timeout'])
def test_provider_outage_fallback_and_no_false_search(rig, failure):
    rig.settings.pop('ANTHROPIC_API_KEY')
    rig.statuses['tavily'] = failure
    start = time.monotonic()
    assert run_search()['provider'] == 'perplexity'
    assert time.monotonic() - start < 7
    assert len(rig.charges) == 2
    assert rig.charges[0]['cost'] == (0.008 if failure == 'timeout' else 0)
    web_search._cache.clear()
    rig.statuses['perplexity'] = 401
    start = time.monotonic()
    with pytest.raises(ToolFailed, match='search_unavailable'):
        run_search()
    assert time.monotonic() - start < 7


def test_cap_blocks_network_and_missing_key_never_searches(rig):
    rig.settings['cap'] = True
    with pytest.raises(ledger.SpendingCapReached):
        run_search()
    assert not rig.requests
    rig.settings.clear()
    with pytest.raises(NotConnected, match='Anthropic or OpenAI key'):
        run_search()
    assert not rig.requests


def test_unavailable_ledger_blocks_search_before_network(rig, monkeypatch):
    def unavailable(**kw):
        raise RuntimeError('offline')
    monkeypatch.setattr(ledger, 'reserve', unavailable)
    with pytest.raises(UsageUnavailable) as refused:
        run_search()
    assert refused.value.code == 'usage_reservation_unavailable'
    assert not rig.requests


def test_grounding_rejects_invented_links_figures_and_missing_citation():
    case = CASES[0]
    results = [{'results': case['results']}]
    assert not web_search.answer_problems(case['answer'], results)
    assert web_search.answer_problems(case['answer'] + ' https://invented.example.org', results)
    assert web_search.answer_problems(case['answer'] + ' Revenue grew 999999%.', results)
    assert web_search.answer_problems('A claim without a source.', results)


def test_source_filter_drops_unsafe_empty_and_duplicate_links():
    assert web_search.sources([{'url': 'javascript:alert(1)', 'snippet': 'x'},
                               {'url': 'ftp://example.org', 'snippet': ''}]) == []
    row = {'url': 'https://example.org', 'snippet': 'x'}
    assert len(web_search.sources([row, row])) == 1


def test_a_search_no_record_holds_gets_its_line():
    from services.agent.checks import unrecorded
    assert unrecorded('I searched the web for that.', set())
    assert not unrecorded('Search is unavailable.', set())


def test_history_followup_uses_persons_earlier_answer_without_new_search(rig):
    ws = "workspace-a"
    filters = []
    case = PLAIN
    class Query:
        def select(self, *args): return self
        def eq(self, *args): filters.append(args); return self
        def ilike(self, *args): return self
        def order(self, *args, **kw): return self
        def range(self, *args): return self
        def execute(self):
            return SimpleNamespace(data=[{'id': 'record', 'query': case['question'],
                                         'answer': case['answer'], 'result': {'results': case['results']}}])
    def research_list(name, params):
        assert name == 'kalmex_chat_research_for_model' and params == {'p_user': ws}
        return Query()

    client = SimpleNamespace(rpc=research_list)
    result = web_search.history(ToolContext(ws, 'owner', 'chat', client=client), query='coworking')
    assert result['items'][0]['answer'] == case['answer'] and not rig.requests
    assert ('user_id', ws) in filters and ('author_id', 'owner') in filters


REWORDED = [
    'A pass comes to 35 dollars; checking all 10 gives a total of 350 dollars.',
    'The annual attendance was 35000, with growth of 12%.',
    'The annual attendance was 35,000, with growth of 12 percent.',
    'The annual attendance was 35 000.',
    'The annual attendance was 35\u202f000.',
    'Checked on 2 November 2026: a pass is 35 dollars.',
    'Publication date: September 17, 2025; a pass is 35 dollars.',
    'As of 2026-11-02, there are 35000 annual visitors.',
    'For the 10 passes you asked about, the total cost is 350 dollars.',
    'הבדיקה בוצעה ב-2 בנובמבר 2026. עלות 10 כרטיסים היא 350 דולר.',
    'Attendance reached 35000. Last checked in 2026.',
    'The report was published in 2025 and describes 35000 visitors.',
]
INVENTED = [
    'The price is 999 dollars.', 'Growth reached 99%.', 'There were 35001 visitors.',
    'The total cost is 351 dollars.', 'A pass is 2026 dollars.', 'Growth was 2026%.',
    'The price is 2025 dollars.', 'Growth was 2025 percent.', 'There are 123 staff.',
    'The total cost is 9999 dollars.', 'https://invented.example.org/offer',
    'המחיר הוא 999 דולר.', 'הצמיחה הייתה 99%.',
]
REALISTIC = [{'query': 'How much for 10 passes?', 'checked_at': '2026-11-02T12:00:00Z',
              'results': [{'title': 'Fictional venue report', 'url': 'https://example.org/report',
                           'snippet': 'Single admission: 35 dollars. Annual visitors: 35,000. Growth: 12%.',
                           'published_at': '2025-09-17'}]}]


@pytest.mark.parametrize('answer', REWORDED)
def test_reworded_answers_accept_question_dates_and_number_format(answer):
    assert not web_search.answer_problems(answer + ' https://example.org/report', REALISTIC,
                                          'How much for 10 passes?')


@pytest.mark.parametrize('answer', INVENTED)
def test_reworded_answers_still_reject_invented_figures_and_links(answer):
    assert web_search.answer_problems(answer + ' https://example.org/report', REALISTIC,
                                      'How much for 10 passes?')


def test_model_search_query_cannot_authorize_its_own_invented_price():
    result = {**REALISTIC[0], 'query': 'Find an admission price of 999 dollars'}
    assert web_search.answer_problems('A pass costs 999 dollars. https://example.org/report',
                                      [result], 'How much does admission cost?')


@pytest.mark.parametrize('failure', ['outage', 'missing_key', 'budget'])
def test_a_failed_search_says_so_and_sends_nothing_it_may_not(rig, failure):
    rig.settings.pop('ANTHROPIC_API_KEY')
    if failure == 'outage':
        rig.statuses.update(tavily=503, perplexity=503)
    elif failure == 'missing_key':
        rig.settings.clear()
    else:
        rig.settings['cap'] = True
    with pytest.raises((ToolFailed, NotConnected, ledger.SpendingCapReached)):
        run_search('Is the venue open?')
    if failure != 'outage':
        assert not rig.requests


def test_two_hanging_providers_finish_within_their_budgets(rig, monkeypatch):
    attempts = []
    class Hanging:
        async def search(self, query, key):
            attempts.append(time.monotonic())
            await asyncio.sleep(60)
    monkeypatch.setattr(web_search, 'PROVIDERS', {'tavily': Hanging(), 'perplexity': Hanging()})
    start = time.monotonic()
    with pytest.raises(ToolFailed, match='search_unavailable'):
        run_search()
    assert len(attempts) == 2                      # a slow attempt is never repeated
    assert attempts[1] - attempts[0] < web_search.PRIMARY_SECONDS + 0.2
    assert time.monotonic() - start < web_search.PRIMARY_SECONDS + web_search.DEFAULT_ATTEMPT_SECONDS + 0.5


def test_vault_reads_leave_event_loop_free(rig, monkeypatch):
    ticks = []
    original = connections.connection
    def slow(*args, **kwargs):
        time.sleep(0.05)
        return original(*args, **kwargs)
    monkeypatch.setattr(connections, 'connection', slow)
    async def empty(query, key):
        return []
    monkeypatch.setattr(web_search.PROVIDERS['tavily'], 'search', empty)
    async def exercise():
        task = asyncio.create_task(web_search.search(ToolContext('a', 'one', 'chat'), 'test'))
        while not task.done():
            ticks.append(time.monotonic())
            await asyncio.sleep(0.01)
        await task
    with tenancy.workspace_context('a'):
        asyncio.run(exercise())
    assert len(ticks) >= 10
    assert max(b - a for a, b in zip(ticks, ticks[1:])) < 0.1


def test_key_rotation_invalidates_cache(rig):
    run_search()
    assert run_search()['cached']
    rig.settings['TAVILY_API_KEY'] = 'rotated-fake-key'
    assert not run_search()['cached']
    assert len(rig.requests) == 2


def test_empty_success_is_no_results_without_fallback(rig, monkeypatch):
    async def empty(query, key):
        return []
    monkeypatch.setattr(web_search.PROVIDERS['tavily'], 'search', empty)
    result = run_search()
    assert result['status'] == 'no_results' and result['searched'] and result['results'] == []
    assert not rig.requests


WEATHER_REGION = {'name': 'Mumbai', 'country': 'IN', 'timezone': 'Asia/Kolkata', 'id': 1}
WEATHER_PARIS = {'name': 'Paris', 'country': 'FR', 'timezone': 'Europe/Paris', 'id': 2}


def _weather_turn(monkeypatch, args, region_city):
    """One weather turn through the live connector with fake settings, city search and forecast (the owner's rule:
    a named city is answered; no city named, the Region city answers and is named; a question only when no city is
    known). Answers the trace and the forecasts fetched."""
    from services.agent.connectors import LiveConnectors
    from services.agent import weather
    fetched = []

    async def search(city, country):
        assert city == 'Paris', 'only a named city is looked up'
        return [WEATHER_PARIS]

    async def forecast(city, country, zone, *, city_id):
        fetched.append((city, country, zone, city_id))
        return {'status': 'ok', 'location': {'city': city, 'country': country}, 'days': [], 'sources': []}

    monkeypatch.setattr(weather, 'search_cities', search)
    monkeypatch.setattr(weather, 'forecast', forecast)
    ctx = ToolContext('ws', 'owner', 'chat', client=object(), business=SimpleNamespace(region_city=region_city))
    result = asyncio.run(LiveConnectors().call('get_weather', args, ctx))
    return str(result), fetched


@pytest.mark.parametrize('blank', ['', '   '])
def test_weather_blank_city_is_no_city_and_answers_for_the_region_city(rig, monkeypatch, blank):
    trace, fetched = _weather_turn(monkeypatch, {'city': blank}, WEATHER_REGION)
    assert fetched == [('Mumbai', 'IN', 'Asia/Kolkata', 1)]
    assert "'city': 'Mumbai'" in trace or '"city": "Mumbai"' in trace, 'the answer names the Region city'
    assert 'other_city_not_supported' not in trace and 'location_unavailable' not in trace


@pytest.mark.parametrize('blank', ['', '   '])
def test_weather_blank_city_with_no_region_city_asks_the_question(rig, monkeypatch, blank):
    trace, fetched = _weather_turn(monkeypatch, {'city': blank}, None)
    assert fetched == []
    assert 'Which city should I use for the weather?' in trace
    assert 'other_city_not_supported' not in trace and 'location_unavailable' not in trace


def test_weather_undeclared_days_argument_never_refuses_the_named_city(rig, monkeypatch):
    trace, fetched = _weather_turn(monkeypatch, {'city': 'Paris', 'days': 1}, WEATHER_REGION)
    assert 'other_city_not_supported' not in trace
    assert fetched == [('Paris', 'FR', 'Europe/Paris', 2)]


def test_weather_answers_for_explicit_city_without_web_search(rig, monkeypatch):
    from services.agent.tools import BY_NAME
    trace, fetched = _weather_turn(monkeypatch, {'city': 'Paris'}, WEATHER_REGION)
    assert 'city' in BY_NAME['get_weather'].params['properties']
    assert 'Paris' in trace and fetched == [('Paris', 'FR', 'Europe/Paris', 2)] and not rig.requests


def test_source_filter_uses_local_domain_classification():
    assert web_search.source_trust('https://news.openai.com/update') == 'trusted'
    assert web_search.source_trust('https://example.org/report') == 'unknown'
    assert web_search.source_trust('https://m.youtube.com/watch') == 'deny'
    rows = [{'url': url, 'snippet': 'A source fact.'} for url in
            ['https://m.youtube.com/watch', 'https://example.org/report']]
    assert [r['url'] for r in web_search.sources(rows)] == ['https://example.org/report']


# ------------------------------------------------------------------ text written before a search (F3)

# ------------------------------------------------------------------ Anthropic's own web search (the default)

def anthropic_only(rig):
    rig.settings.clear()
    rig.settings['ANTHROPIC_API_KEY'] = 'fake-key'


def test_anthropic_is_the_default_without_a_search_key(rig):
    anthropic_only(rig)
    case = CASES[0]
    result = run_search(case['question'])
    assert result['provider'] == 'anthropic' and result['searched'] and result['status'] == 'ok'
    sent = json.loads(rig.requests[0].content)
    assert rig.requests[0].url.host == 'api.anthropic.com' and sent['model'].startswith('claude-')
    assert sent['tools'] == [web_search.ANTHROPIC_TOOL] and sent['stream'] is True
    assert rig.events == ['reserve', 'send', 'settle'] and rig.charges[0]['units']['web_searches'] == 1
    assert rig.logged and rig.logged[0]['feature'] == 'web_search'


def test_anthropic_results_carry_links_and_only_quoted_page_text(rig):
    anthropic_only(rig)
    case = CASES[1]
    rows = run_search(case['question'])['results']
    assert [r['url'] for r in rows[:-1]] == [r['url'] for r in case['results']]
    assert [r['snippet'] for r in rows[:-1]] == [r['snippet'] for r in case['results']]
    assert rows[-1]['url'] == 'https://uncited.example.org/page'
    assert rows[-1]['read'] is False and rows[-1]['snippet'] == ''
    assert all(r['url'].startswith('https://') and r['title'] for r in rows)
    assert '424242' not in json.dumps(rows) and 'not-returned' not in json.dumps(rows)
    assert 'opaque' not in json.dumps(rows)
    assert web_search.answer_problems('It costs 424242 dollars. ' + rows[0]['url'], [{'results': rows}])
    assert web_search.answer_problems(case['answer'] + ' https://not-returned.example.org/claim',
                                      [{'results': rows}])


def test_configuration_alone_swaps_away_from_and_back_to_anthropic(rig):
    anthropic_only(rig)
    rig.settings['TAVILY_API_KEY'] = 'fake-key'
    assert run_search('a')['provider'] == 'tavily'           # a search key the business holds comes first
    rig.settings['WEB_SEARCH_PROVIDER'] = 'anthropic'
    assert run_search('b')['provider'] == 'anthropic'
    rig.settings['WEB_SEARCH_PROVIDER'] = 'perplexity'       # chosen without its key: the companies whose key is there
    assert run_search('c')['provider'] == 'tavily'
    rig.settings.clear()
    with pytest.raises(NotConnected, match='Anthropic or OpenAI key'):
        run_search('d')
    assert [r.url.host for r in rig.requests] == ['api.tavily.com', 'api.anthropic.com', 'api.tavily.com']


def test_anthropic_answer_without_a_search_is_never_a_search(rig):
    anthropic_only(rig)
    rig.statuses['anthropic_search'] = False
    with pytest.raises(ToolFailed, match='search_unavailable'):
        run_search()
    rig.settings['WEB_SEARCH_FALLBACK'] = 'tavily'
    rig.settings['TAVILY_API_KEY'] = 'fake-key'
    rig.settings['WEB_SEARCH_PROVIDER'] = 'anthropic'
    assert run_search()['provider'] == 'tavily'


@pytest.mark.parametrize('failure', [401, 'timeout'])
def test_anthropic_outage_says_unavailable_and_charges_what_left(rig, failure):
    anthropic_only(rig)
    rig.statuses['anthropic'] = failure
    start = time.monotonic()
    with pytest.raises(ToolFailed, match='search_unavailable'):
        run_search()
    assert time.monotonic() - start < 7
    assert rig.events[:2] == ['reserve', 'send'] and rig.charges


def test_anthropic_search_respects_the_cap_and_never_runs_unmetered(rig, monkeypatch):
    anthropic_only(rig)
    rig.settings['cap'] = True
    with pytest.raises(ledger.SpendingCapReached):
        run_search()
    assert not rig.requests
    def unavailable(**kw):
        raise RuntimeError('offline')
    monkeypatch.setattr(ledger, 'reserve', unavailable)
    with pytest.raises(UsageUnavailable) as refused:
        run_search()
    assert refused.value.code == 'usage_reservation_unavailable'
    assert not rig.requests


def test_anthropic_alone_is_capped_by_its_own_budget(rig, monkeypatch):
    anthropic_only(rig)
    calls = []
    class Hanging:
        async def search(self, query, key):
            calls.append(1)
            await asyncio.sleep(60)
    monkeypatch.setattr(web_search, 'PROVIDERS', {**web_search.PROVIDERS, 'anthropic': Hanging()})
    monkeypatch.setattr(web_search, 'ATTEMPT_SECONDS', {'anthropic': 1.5})
    start = time.monotonic()
    with pytest.raises(ToolFailed, match='search_unavailable'):
        run_search()
    assert time.monotonic() - start < 2.5 and len(calls) == 1


# ------------------------------------------------------------------ the 40-request staging check (fault 2)
# #12, 13, 14 and 17 failed with service_error in one minute while #15 and 16 worked: Anthropic's own search took
# about 5.5 s when it worked and the failing ones ended at the old 6.8 s cap of the whole search.


@pytest.mark.parametrize('question', ["What's the weather in Tel Aviv today?",
                                      'Search the web: what is the current minimum wage in Israel per hour?',
                                      'Find recent news about wheat flour prices this year, with links.',
                                      'חפש ברשת: מה שעות הפתיחה של השוק העירוני?'])
def test_a_seven_second_anthropic_search_is_not_cut_off(rig, monkeypatch, question):
    anthropic_only(rig)
    class Slow:
        async def search(self, query, key):
            await asyncio.sleep(7.2)
            return [{'title': 'A page', 'url': 'https://example.org/page', 'snippet': 'Some text.',
                     'published_at': None}]
    monkeypatch.setattr(web_search, 'PROVIDERS', {**web_search.PROVIDERS, 'anthropic': Slow()})
    result = run_search(question)
    assert result['provider'] == 'anthropic' and result['status'] == 'ok'


class Flaky:
    """A plain search API that fails `failures` times with `status`, then answers."""
    def __init__(self, failures, status):
        self.failures, self.status, self.calls = failures, status, 0

    async def search(self, query, key):
        self.calls += 1
        req = httpx.Request('POST', 'https://api.tavily.com/search')
        if self.calls <= self.failures:
            if self.status == 'connect':
                raise httpx.ConnectError('fake', request=req)
            raise httpx.HTTPStatusError('fake', request=req, response=httpx.Response(self.status, request=req))
        return [{'title': 'A page', 'url': 'https://example.org/page', 'snippet': 'Some text.', 'published_at': None}]


@pytest.mark.parametrize('status', [429, 500, 503, 529, 'connect'])
def test_transient_failure_of_the_last_provider_is_retried_with_backoff(rig, monkeypatch, status):
    for name in ('ANTHROPIC_API_KEY', 'PERPLEXITY_API_KEY', 'WEB_SEARCH_FALLBACK'):
        rig.settings.pop(name)
    flaky = Flaky(2, status)
    monkeypatch.setattr(web_search, 'PROVIDERS', {**web_search.PROVIDERS, 'tavily': flaky})
    slept = []
    real_sleep = asyncio.sleep

    async def sleep(s):
        slept.append(s)
        await real_sleep(0)
    monkeypatch.setattr(web_search.asyncio, 'sleep', sleep)
    assert run_search()['provider'] == 'tavily'
    assert flaky.calls == 3 and slept == list(web_search.BACKOFF_SECONDS)


@pytest.mark.parametrize('status', [400, 401, 403])
def test_a_rejected_request_is_never_retried(rig, monkeypatch, status):
    for name in ('ANTHROPIC_API_KEY', 'PERPLEXITY_API_KEY', 'WEB_SEARCH_FALLBACK'):
        rig.settings.pop(name)
    flaky = Flaky(1, status)
    monkeypatch.setattr(web_search, 'PROVIDERS', {**web_search.PROVIDERS, 'tavily': flaky})
    with pytest.raises(ToolFailed, match='search_unavailable'):
        run_search()
    assert flaky.calls == 1


def test_retries_are_bounded(rig, monkeypatch):
    for name in ('ANTHROPIC_API_KEY', 'PERPLEXITY_API_KEY', 'WEB_SEARCH_FALLBACK'):
        rig.settings.pop(name)
    flaky = Flaky(99, 503)
    monkeypatch.setattr(web_search, 'PROVIDERS', {**web_search.PROVIDERS, 'tavily': flaky})
    monkeypatch.setattr(web_search, 'BACKOFF_SECONDS', (0.01, 0.01))
    with pytest.raises(ToolFailed, match='search_unavailable'):
        run_search()
    assert flaky.calls == 1 + web_search.RETRIES


@pytest.mark.parametrize('status,said', [(402, 'the Tavily account has reached its limit'), (429, 'Tavily gets too many requests')])
def test_the_next_companys_key_searches_and_when_none_can_the_cause_is_said(rig, status, said):
    rig.settings.pop('WEB_SEARCH_FALLBACK')
    rig.settings.pop('PERPLEXITY_API_KEY')
    rig.statuses['tavily'] = status
    assert run_search('a')['provider'] == 'anthropic'
    rig.statuses['anthropic'] = 401
    with pytest.raises(ToolFailed, match=f'{said}.*; Anthropic refused the key'):
        run_search('b')


def test_a_primary_with_a_fallback_is_not_retried(rig, monkeypatch):
    flaky = Flaky(1, 429)
    monkeypatch.setattr(web_search, 'PROVIDERS', {**web_search.PROVIDERS, 'tavily': flaky})
    assert run_search()['provider'] == 'perplexity' and flaky.calls == 1


def test_anthropic_cache_is_per_business_and_follows_the_key(rig):
    anthropic_only(rig)
    assert not run_search(ws='a')['cached']
    assert run_search(ws='a')['cached']
    assert not run_search(ws='b')['cached']
    rig.settings['ANTHROPIC_API_KEY'] = 'rotated-fake-key'
    assert not run_search(ws='a')['cached']
    assert len(rig.requests) == 3


def test_anthropic_search_runs_on_the_one_settings_model_and_never_on_another_providers(rig):
    """S10 - MODEL-SELECTOR-M3: the search model is the one setting's (kind search); one that is not Anthropic's (its
    search tool is Anthropic's) is no search, never another model."""
    from services.ai import selection
    anthropic_only(rig)
    rig.choice.value = selection.Choice('search', 'claude-haiku-5-5', 'anthropic', 'low', 'person')
    run_search('a')
    assert [json.loads(r.content)['model'] for r in rig.requests] == ['claude-haiku-5-5']
    assert rig.logged[-1]['chosen_by'] == 'request' and rig.logged[-1]['job_type'] == 'search'
    rig.choice.value = selection.Choice('search', 'gpt-6.1-sol', 'openai', 'low', 'person')
    with pytest.raises(ToolFailed, match='search_unavailable'):
        run_search('b')
    rig.choice.value = selection.Choice('search', None)
    with pytest.raises(ToolFailed, match='search_unavailable'):
        run_search('c')
    assert len(rig.requests) == 1, 'a search went out on another model'


def test_one_openai_search_looks_as_often_as_it_needs_and_keeps_cited_text(rig, monkeypatch):
    from services.ai import selection
    rig.choice.value = selection.decide('search', {'role': 'owner', 'keys': ['OPENAI_API_KEY']})
    url = 'https://shop.example/hours'

    async def run(kind, **options):
        assert kind == 'search' and options['model'] == rig.choice.value.model
        assert options['provider_options']['openai']['max_tool_calls'] == web_search.LOOKS
        output = [{'type': 'web_search_call', 'action': {'sources': [{'url': url}]}},
                  {'type': 'message', 'content': [{'type': 'output_text', 'text': 'Open at nine.',
                   'annotations': [{'type': 'url_citation', 'url': url, 'start_index': 0, 'end_index': 13}]}]}]
        return SimpleNamespace(response=SimpleNamespace(message=SimpleNamespace(native=SimpleNamespace(data=output))))

    monkeypatch.setattr(router, 'run', run)
    result = asyncio.run(web_search.OpenAISearch().search('hours', 'fake'))
    assert [(r['url'], r['snippet']) for r in result] == [(url, 'Open at nine.')]


def test_each_real_search_attempt_is_reserved_in_the_turns_spending(rig, monkeypatch):
    from services.agent.turn_budget import SEARCH_USD, TurnBudget
    flaky = Flaky(1, 429)
    monkeypatch.setattr(web_search, 'PROVIDERS', {**web_search.PROVIDERS, 'tavily': flaky})
    budget = TurnBudget(1.0, 20)
    with tenancy.workspace_context('a'):
        found = asyncio.run(web_search.search(ToolContext('a', 'one', 'chat', budget=budget), 'budget test'))
    assert found['provider'] == 'perplexity' and budget.calls == 2, 'the failed attempt and the fallback both counted'
    assert round(budget.spent_usd, 3) == SEARCH_USD and budget.held_usd == 0, 'only the attempt that answered costs money'


def test_a_search_over_the_turns_limit_is_never_sent(rig, monkeypatch):
    from services.agent.connectors import ToolFailed
    from services.agent.turn_budget import TurnBudget
    with tenancy.workspace_context('a'), pytest.raises(ToolFailed):
        asyncio.run(web_search.search(ToolContext('a', 'one', 'chat', budget=TurnBudget(0.001, 20)), 'over the limit'))
    assert not rig.requests


def test_anthropic_search_settles_at_its_real_cost(rig, monkeypatch):
    from types import SimpleNamespace as NS
    from unittest.mock import AsyncMock
    from services.agent.turn_budget import TurnBudget
    from services.ai import router
    from services.ai import selection
    monkeypatch.setattr(selection, 'current', lambda kind, **kw: selection.Choice(kind, 'claude-sonnet-5-5',
                                                                                  'anthropic', 'low', 'kalmex'))
    monkeypatch.setattr(web_search, 'anthropic_sources', lambda native: [])
    answer = NS(cost_usd=0.043, response=NS(message=NS(native=None)))
    monkeypatch.setattr(router, 'run', AsyncMock(return_value=answer))
    budget = TurnBudget(1.0, 20)

    async def go():
        return await web_search._paid(budget, 'anthropic', asyncio.wait_for, web_search.AnthropicSearch().search('q', 'k'), 5)
    asyncio.run(go())
    assert round(budget.spent_usd, 3) == 0.043 and budget.held_usd == 0
    answer.cost_usd = None
    budget = TurnBudget(1.0, 20)
    asyncio.run(go())
    assert budget.spent_usd == web_search.ANTHROPIC_SEARCH_USD, 'no usage: the stated conservative estimate'

PRIVATE_MAIL = {
    'message': {
        'from': 'Dana Moreno <dana.moreno@example.test>',
        'subject': 'Aluminium sheet',
        'body': 'Phone: 03-1234567\nShipping address: 24 Cedar Lane\n'
                'Order number: PO-84527\nThe total is $1,250.00.',
    },
}


async def privacy_read_and_search(ctx, query, *, work, reader='read_email', data=None):
    from services.agent import connectors, work_read
    from services.agent.tools import BY_NAME

    class Reads(connectors.LiveConnectors):
        async def call(self, name, args, context):
            if name == 'web_search':
                return await super().call(name, args, context)
            return PRIVATE_MAIL if data is None else data

    conn = Reads()
    await work_read.read(BY_NAME[reader], {}, None, conn=conn, ctx=ctx, work=work)
    return await work_read.read(BY_NAME['web_search'], {'query': query}, None, conn=conn, ctx=ctx,
                                work=work, fresh=work)


def privacy_context(*rows):
    class OwnMessages:
        def table(self, name):
            assert name == 'kalmex_requests'
            return self

        def select(self, fields):
            return self

        def eq(self, key, value):
            assert value == {'user_id': 'a', 'conversation_id': 'chat', 'author_id': 'one', 'origin': 'person'}[key]
            return self

        def order(self, key):
            return self

        def range(self, lo, hi):
            return self

        def execute(self):
            return SimpleNamespace(data=list(rows))

    return ToolContext('a', 'one', 'chat', client=OwnMessages())


@pytest.mark.parametrize('value', [
    'Dana Moreno', 'D A N A M O R E N O', 'Dana.Moreno @ Example . Test', '03-1234567', '0 3 1 2 3 4 5 6 7',
    '\u0660\u0663-\u0661\u0662\u0663\u0664\u0665\u0666\u0667', '\u200f03 \u200e1234567', '24 Cedar Lane', '24 CE DAR LANE',
    'PO 84 527', '1 250'])
def test_a_private_value_in_an_address_stops_the_page(value):
    """The address of a page reaches the owner of its site: a value from a mail never leaves in one, however it is spelled."""
    from urllib.parse import quote
    from services.agent import search_privacy, work_read
    ctx = privacy_context()
    search_privacy.record(ctx, 'read_email', PRIVATE_MAIL)
    for address in (f'https://example.org/?q={quote(value)}', f'https://example.org/{quote(value)}/x'):
        with pytest.raises(work_read.PrivateSearchRefused) as denied:
            asyncio.run(search_privacy.check_address(ctx, address))
        assert 'I did not open this page' in work_read.told(denied.value)


def test_private_phone_person_wrote_in_this_chat(rig):
    query = 'search for the phone 03-1234567'
    ctx = privacy_context({'message': query, 'author_id': 'one', 'origin': 'person'})
    with tenancy.workspace_context('a'):
        result = asyncio.run(privacy_read_and_search(ctx, query, work=True))
    assert result['query'] == json.loads(rig.requests[-1].content)['query'] == query


def test_private_public_fact_remains_searchable(rig):
    from services.agent import search_privacy

    ctx = privacy_context()
    search_privacy.record(ctx, 'browse_page', PRIVATE_MAIL)
    search_privacy.record(ctx, 'web_search', PRIVATE_MAIL)
    query = 'supplier price for order PO-84527 and Dana Moreno'
    with tenancy.workspace_context('a'):
        result = asyncio.run(web_search.search(ctx, query))
    assert result['query'] == json.loads(rig.requests[-1].content)['query'] == query


def test_private_ordinary_searches_keep_query_and_charge_count(rig):
    before = [f'Where to buy aluminium sheet model {number}?' for number in range(20)]
    ctx = privacy_context()
    with tenancy.workspace_context('a'):
        for query in before:
            assert asyncio.run(web_search.search(ctx, query))['query'] == query
    assert [json.loads(call.content)['query'] for call in rig.requests] == before
    assert len(rig.charges) == 20

def test_private_calendar_room_label_is_not_a_street_address(rig):
    with tenancy.workspace_context('a'):
        result = asyncio.run(privacy_read_and_search(
            privacy_context(), 'office furniture suppliers', work=True, reader='get_calendar',
            data={'events': [{'location': 'Office'}]}))
    assert result['query'] == 'office furniture suppliers'


def test_private_page_stops_before_network(rig, monkeypatch):
    from services import page_reader
    from services.agent import search_privacy, work_read

    ctx = privacy_context()
    search_privacy.record(ctx, 'recall', {'value': 'Please contact Marinda'})
    monkeypatch.setattr(page_reader, '_get', lambda *a: pytest.fail('sent a private address'))
    with tenancy.workspace_context('a'), pytest.raises(work_read.PrivateSearchRefused):
        asyncio.run(page_reader.read(ctx, 'https://example.org/marinda'))
    with pytest.raises(work_read.PrivateSearchRefused):
        asyncio.run(search_privacy.check_address(ctx, 'https://example.org/mar%69nda'))


def test_private_redirect_is_checked_at_each_hop(monkeypatch):
    from services import page_reader
    from services.agent import search_privacy, work_read
    from tests.test_work_handoff_s2_fix import _web

    hits = _web(monkeypatch, {('example.org', '/start'): (302, '/Marinda')})
    ctx = privacy_context()
    search_privacy.record(ctx, 'read_document', {'text': 'We met Marinda'})
    with tenancy.workspace_context('a'), pytest.raises(work_read.PrivateSearchRefused):
        asyncio.run(page_reader.read(ctx, 'https://example.org/start'))
    assert hits == [('example.org', '/start')]


def test_a_quick_work_keeps_its_research_with_the_servers_own_call():
    """S18.354: a quick work runs inside the person's request, whose token may not write research; the write goes as the
    work's own server call, for the request's business only."""
    from services.supabase_client import ScopedClient, ServerFunctionRequest, ServiceKeyInRequest
    client = ScopedClient('https://db.example.test', 'anon', access_token='person', workspace_id='a')
    call = client.rpc('kalmex_research_keep', {'p_user': 'a', 'p_query': 'steel'})
    assert isinstance(call, ServerFunctionRequest) and call.category == 'work'
    with pytest.raises(ServiceKeyInRequest):
        client.rpc('kalmex_research_keep', {'p_user': 'b', 'p_query': 'steel'})


def test_a_failed_search_is_logged_by_its_code_never_with_the_query_or_a_body(rig, monkeypatch, caplog):
    """S10.33 fourth run: the log of a failed search names our own code (or the kind of error), so a failure can be found,
    and never the query, a provider's body or a key."""
    import logging

    async def attempts(*_a, **_k):
        raise web_search.SearchFailed('openai_search_failed (RouterError)')
    monkeypatch.setattr(web_search, '_attempts', attempts)
    with caplog.at_level(logging.WARNING, logger='services.web_search'):
        try:
            run_search(query='Zorblax private question 4711')
        except Exception:  # noqa: BLE001 - what the caller gets is another test's question
            pass
    lines = [r.getMessage() for r in caplog.records if r.name == 'services.web_search']
    assert any('openai_search_failed (RouterError)' in line for line in lines), lines
    assert 'Zorblax' not in ' '.join(lines)


def test_pages_found_without_text_are_never_called_nothing(rig, monkeypatch):
    """Owner, 16 Dec: a search found pages, the search model quoted none of them, and the answer said "no results"."""
    native = [{'type': 'web_search_tool_result', 'content': [
        {'type': 'web_search_result', 'title': 'Dana Moreno, engineer', 'url': 'https://example.com/dana', 'page_age': None},
        {'type': 'web_search_result', 'title': 'A team page', 'url': 'https://example.org/team', 'page_age': None}]},
        {'type': 'text', 'text': 'I found no clear match.'}]
    rows = web_search.anthropic_sources(native)
    assert [r['url'] for r in rows] == ['https://example.com/dana', 'https://example.org/team']
    assert all(r['read'] is False and r['snippet'] == '' for r in rows)

    async def provider(query, key):
        return rows
    monkeypatch.setattr(web_search.PROVIDERS['tavily'], 'search', provider)
    result = run_search()
    assert result['status'] == 'pages_not_read' and len(result['results']) == 2
    assert result['support_rule'].startswith(web_search.PAGES_NOT_READ)
    from services.agent.trusted_links import search_links
    assert search_links(result) == ['https://example.com/dana', 'https://example.org/team'], 'the pages may be opened'


def test_chat_can_open_an_unread_hit_without_counting_it_as_evidence(rig, monkeypatch):
    from services.mind import context, tools
    rows = web_search.sources([
        {'url': 'https://example.org/more', 'title': 'Unverified price 777'},
        {'url': 'https://example.org/offer', 'snippet': 'Price 50'},
    ])

    async def lookup(*args):
        return {'results': rows, 'searched': True}

    monkeypatch.setattr(tools, '_connector', lookup)
    ctx = context.Ctx('a', 'one', 'chat')
    data = asyncio.run(tools.run('web_search', {'query': 'price'}, ctx))
    read, unread = json.loads(context.fitted(data))['results']
    assert read['snippet'] == 'Price 50'
    assert unread['read'] is False and 'snippet' not in unread
    assert ctx.links.source_of(unread['url'])
    assert [s['url'] for s in ctx.sources] == [read['url']]
    assert any(who == unread['url'] and '777' in text for who, text in ctx.outside)
    assert web_search.answer_problems('Price 777 ' + read['url'], [{'results': rows}])


@pytest.mark.parametrize('query', ['Dana Moreno company', 'where to buy steel sheet Haifa', 'who owns 03-1234567'])
def test_a_search_carries_what_was_read_before(rig, query):
    """Owner, 16 Dec: looking a name up on the web is an everyday request; only an address opened can carry data out."""
    with tenancy.workspace_context('a'):
        result = asyncio.run(privacy_read_and_search(privacy_context(), query, work=True))
    assert result['query'] == json.loads(rig.requests[-1].content)['query'] == query
