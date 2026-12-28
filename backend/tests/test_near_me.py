"""Locality belongs to the request. Record adapter payloads without calling a service."""
import asyncio
import json
from types import SimpleNamespace

import httpx
from tests.test_web_search import rig  # noqa: F401
import pytest

from services import tenancy, web_search as ws
from services.agent import connectors, work_read
from services.agent.tools import BY_NAME
from services.ai import arguments, router

TOWN = '\u05d7\u05d9\u05e4\u05d4'
LOCAL = '\u05d3\u05d1\u05e7'
PLACE = dict(town=TOWN, country='IL', aliases=['Haifa', 'Haifah'], wider='glue stores Haifa')


def context():
    return connectors.ToolContext('ws', 'author', 'chat', client=object(), question='Haifah',
                                  business=SimpleNamespace(city='Ulm', country='DE', name='Private Company'))


def run(ctx, place=PLACE, query=LOCAL, fresh=True):
    async def read():
        args = await arguments.accept('web_search', {'query': query, 'place': place}, question=ctx.question)
        assert args['place'] == place
        return await work_read.read(BY_NAME['web_search'], args, None, conn=connectors.LIVE, ctx=ctx, fresh=fresh)
    with tenancy.workspace_context('ws', person_id='author'):
        return asyncio.run(read())


@pytest.mark.parametrize('provider', ['anthropic', 'openai', 'google', 'tavily', 'perplexity'])
@pytest.mark.parametrize('first', [True, False])
def test_provider_payload_and_retry(rig, monkeypatch, provider, first):
    sent = []
    rig.settings.update(WEB_SEARCH_PROVIDER=provider, WEB_SEARCH_FALLBACK='', GOOGLE_API_KEY='fake', OPENAI_API_KEY='fake')
    choice = SimpleNamespace(model='test', provider=provider, effort=None, layer=None)
    monkeypatch.setattr(ws, 'search_choice', lambda: choice)
    monkeypatch.setattr(ws, 'google_search_enabled', lambda: True)

    def row():
        local = first or len(sent) == 2
        return dict(title='Supplier', url='https://shop.co.il' if local else 'https://shop.us',
                    snippet='Glue in Haifa' if local else 'Boston')

    async def capture(*args, **kw):
        sent.append(kw)
        item = row()
        if provider == 'google':
            data = dict(groundingChunks=[dict(web=dict(uri=item['url'], title=item['title']))],
                        groundingSupports=[dict(segment=dict(text=item['snippet']), groundingChunkIndices=[0])])
            return SimpleNamespace(response=SimpleNamespace(provider_data=data))
        if provider == 'openai':
            data = [dict(type='web_search_call', action=dict(sources=[item])),
                    dict(type='message', content=[dict(type='output_text', text=item['snippet'], annotations=[
                        dict(type='url_citation', url=item['url'], start_index=0, end_index=len(item['snippet']))])])]
        else:
            data = [dict(type='web_search_tool_result', content=[dict(type='web_search_result', **item)]),
                    dict(type='text', citations=[dict(type='web_search_result_location', url=item['url'],
                                                      cited_text=item['snippet'])])]
        return SimpleNamespace(response=SimpleNamespace(message=SimpleNamespace(native=SimpleNamespace(data=data))))

    async def post(self, url, **kw):
        sent.append(kw['json'])
        item = row()
        return httpx.Response(200, request=httpx.Request('POST', url), json={'results': [
            dict(**item, content=item['snippet'])]})

    monkeypatch.setattr(router, 'run', capture)
    monkeypatch.setattr(httpx.AsyncClient, 'post', post)
    ctx = context()
    result = run(ctx, fresh=first)
    assert len(sent) == (1 if first else 2)
    assert [r['url'] for r in result['results']] == ['https://shop.co.il']
    for i, body in enumerate(sent):
        text = json.dumps(body, ensure_ascii=False)
        assert TOWN in text and (LOCAL if not i else 'glue stores') in text
        assert all(s not in text for s in ('Private Company', 'Ulm', 'Haifah', 'author'))
        if provider == 'openai':
            assert body['provider_options']['openai']['tools'][0]['user_location']['country'] == 'IL'
        elif provider in ('anthropic', 'google'):
            assert 'israel' in body['prompt'] and 'user_location' not in text
        else:
            assert body['country'] == ('israel' if provider == 'tavily' else 'IL')
    if provider != 'google':
        assert len(ctx.research_results) == 1 and len(ctx.research_results[0]['search_proof']) == len(sent)


def scripted(monkeypatch, rows):
    calls = []

    async def fake(self, query, key):
        calls.append((query, ws._search_country.get()))
        return rows
    monkeypatch.setattr(ws.TavilySearch, 'search', fake)
    return calls


@pytest.mark.parametrize('rows', [[], [dict(url='https://store.us', snippet='Paris, Texas')],
                                  [dict(url='https://store.com', snippet='Paris, United States')],
                                  [dict(url='https://store.fr', snippet='Lyon')]])
def test_wrong_country_or_town_is_not_a_local_shop(rig, monkeypatch, rows):
    calls = scripted(monkeypatch, rows)
    result = run(context(), dict(town='Paris', country='FR', wider='hardware stores'), 'tools')
    assert calls == [('tools Paris', 'FR'), ('hardware stores Paris', 'FR')]
    assert result['status'] == 'no_results' and not result['results']
    assert 'Paris' in result['query'] and 'offer' in result['support_rule'].lower()


def test_delivery_is_not_a_store_and_moved_town_wins(rig, monkeypatch):
    calls = scripted(monkeypatch, [dict(url='https://shop.de', snippet='Nationwide shipping')])
    ctx = context()
    run(ctx, dict(PLACE, delivery=True))
    result = run(ctx, dict(town='Berlin', country='DE', wider='online glue', delivery=True))
    assert len(calls) == 3 and calls[-1] == (LOCAL + ' Berlin', 'DE')
    assert result['results'] and 'delivery' in result['support_rule']


def test_history_is_not_a_local_need(rig):
    with tenancy.workspace_context('ws', person_id='author'):
        asyncio.run(ws.search(context(), 'history of Haifa'))
    assert len(rig.requests) == 1 and json.loads(rig.requests[0].content)['query'] == 'history of Haifa'


def test_missing_ambiguous_or_private_town_never_sent(rig):
    for town, country in [('', 'IL'), ('Paris', ''), ('invalid/town', 'DE')]:
        assert run(context(), dict(town=town, country=country, wider='stores'))['status'] == 'clarify'
    assert not rig.requests


def test_maps_when_offered_keeps_card_separate_and_delivery_on_web(rig, monkeypatch):
    ctx = context()
    ctx.map_words = ('I need glue', 'Haifah')
    calls = scripted(monkeypatch, [dict(url='https://shop.co.il', snippet='Shipping')])
    result = run(ctx, dict(PLACE, physical=True))
    assert not calls and result['status'] == 'maps_lookup' and not ctx.research_results
    assert run(ctx, dict(PLACE, delivery=True))['results']
    assert len(calls) == 1


def test_contact_details_refused_at_release_and_at_search(rig):
    ctx = context()
    for field in ('town', 'wider'):
        place = {**PLACE, field: 'alex@example.org'}
        args = dict(query=LOCAL, place=place)
        assert asyncio.run(arguments.accept('web_search', args, question=ctx.question)) is None
        with tenancy.workspace_context('ws', person_id='author'):
            result = asyncio.run(ws.search(ctx, **args))
        assert result['status'] == ('clarify' if field == 'town' else 'private')
    assert not rig.requests


@pytest.mark.parametrize('private', ['Alex Example', 'Private Company'])
def test_both_queries_checked_before_any_send(rig, private):
    ctx = context()
    ctx.search_person = 'Alex Example'
    assert run(ctx, dict(PLACE, wider='glue for ' + private))['status'] == 'private'
    assert run(ctx, query='glue for ' + private)['status'] == 'private'
    assert not rig.requests


def test_no_local_quotes_does_not_hide_a_local_link(rig, monkeypatch):
    async def fake(self, query, key):
        return ws.sources([dict(url=f'https://shop{i}.us', snippet='Boston') for i in range(6)] +
                          [dict(url='https://store.co.il', title='Haifa')])
    monkeypatch.setattr(ws.TavilySearch, 'search', fake)
    ctx = context()
    result = run(ctx)
    assert result['status'] == 'pages_not_read'
    assert len(result['queries']) == 1 and result['results'][0]['read'] is False


def test_local_cache_separates_towns_and_keeps_both_attempts(rig, monkeypatch):
    calls = scripted(monkeypatch, [])
    ctx = context()
    assert not run(ctx, fresh=False)['cached']
    assert run(ctx, fresh=False)['cached']
    assert not run(ctx, dict(town='Haifa', country='IL', wider='tools'), fresh=False)['cached']
    assert len(calls) == 4 and len(ctx.research_results[1]['search_proof']) == 2


def test_unavailable_second_search_never_claims_no_match_or_restarts(rig, monkeypatch):
    calls = []

    async def fake(self, query, key):
        calls.append(query)
        if len(calls) > 1:
            raise asyncio.TimeoutError
        return []
    monkeypatch.setattr(ws.TavilySearch, 'search', fake)
    with tenancy.workspace_context('ws', person_id='author'), pytest.raises(connectors.ToolFailed):
        asyncio.run(ws.search(context(), LOCAL, place=PLACE))
    assert len(calls) == 2 and not rig.requests
