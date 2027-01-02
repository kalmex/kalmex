"""The search adapters receive only the country belonging to this request or business."""
import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from services import tenancy, web_search
from services.agent.connectors import ToolContext
from services.ai import router
from tests.test_web_search import rig  # noqa: F401 - the fixture


def context():
    return ToolContext('ws', 'author', 'chat', business=SimpleNamespace(country='IL'))


@pytest.mark.parametrize('provider', ['perplexity', 'tavily', 'anthropic'])
def test_each_provider_gets_the_request_country(rig, provider):
    rig.settings['WEB_SEARCH_PROVIDER'] = provider
    with tenancy.workspace_context('ws', person_id='author', country='US'):
        result = asyncio.run(web_search.search(context(), 'Local business hours'))
    assert result['provider'] == provider
    [request] = rig.requests
    body = json.loads(request.content)
    if provider == 'anthropic':
        # the country travels in words: the provider's location field refuses the whole search for some countries
        assert 'user_location' not in json.dumps(body)
        assert 'united states' in json.dumps(body['messages']) and 'Business location' in json.dumps(body['messages'])
    else:
        assert body['country'] == ('united states' if provider == 'tavily' else 'US')


@pytest.mark.parametrize('workspace,person,country', [
    ('other', 'author', 'US'), ('ws', 'someone-else', 'US'), ('ws', 'author', 'XX'), (None, None, None),
])
def test_search_uses_saved_country_without_location_of_its_own(workspace, person, country):
    with tenancy.workspace_context(workspace, person_id=person, country=country):
        assert web_search.search_country(context()) == 'IL'


def test_repeating_a_query_after_a_move_reads_the_new_country(rig):
    ctx = context()
    for country, cached in [('US', False), ('US', True), ('IL', False), ('US', True)]:
        with tenancy.workspace_context('ws', person_id='author', country=country):
            assert asyncio.run(web_search.search(ctx, 'Local business hours'))['cached'] is cached
    assert [json.loads(req.content)['country'] for req in rig.requests] == ['united states', 'israel']


@pytest.mark.parametrize('provider', ['anthropic', 'openai', 'google', 'tavily', 'perplexity'])
def test_a_search_carries_the_question_and_the_country_and_nothing_else_of_the_business(rig, monkeypatch, provider):
    sent = []
    rig.settings.update(WEB_SEARCH_PROVIDER=provider, WEB_SEARCH_FALLBACK='', GOOGLE_API_KEY='fake', OPENAI_API_KEY='fake')
    choice = SimpleNamespace(model='test', provider=provider, effort=None, layer=None)
    monkeypatch.setattr(web_search, 'search_choice', lambda: choice)
    monkeypatch.setattr(web_search, 'google_search_enabled', lambda: True)
    page = {'title': 'Supplier', 'url': 'https://shop.example/', 'snippet': 'Glue'}

    async def model(*args, **kw):
        sent.append(kw)
        if provider == 'google':
            data = {'groundingChunks': [{'web': {'uri': page['url'], 'title': page['title']}}],
                    'groundingSupports': [{'segment': {'text': 'Glue'}, 'groundingChunkIndices': [0]}]}
            return SimpleNamespace(response=SimpleNamespace(provider_data=data))
        data = ([{'type': 'web_search_call', 'action': {'sources': [page]}},
                 {'type': 'message', 'content': [{'type': 'output_text', 'text': 'Glue', 'annotations': [
                     {'type': 'url_citation', 'url': page['url'], 'start_index': 0, 'end_index': 4}]}]}] if provider == 'openai' else
                [{'type': 'web_search_tool_result', 'content': [{'type': 'web_search_result', **page}]},
                 {'type': 'text', 'citations': [{'type': 'web_search_result_location', 'url': page['url'], 'cited_text': 'Glue'}]}])
        return SimpleNamespace(response=SimpleNamespace(message=SimpleNamespace(native=SimpleNamespace(data=data))))

    async def post(self, url, **kw):
        sent.append(kw['json'])
        return httpx.Response(200, request=httpx.Request('POST', url), json={'results': [{**page, 'content': 'Glue'}]})
    monkeypatch.setattr(router, 'run', model)
    monkeypatch.setattr(httpx.AsyncClient, 'post', post)
    ctx = ToolContext('ws', 'author', 'chat', business=SimpleNamespace(city='Ulm', country='DE', name='Private Company'))
    with tenancy.workspace_context('ws', person_id='author'):
        result = asyncio.run(web_search.search(ctx, 'glue suppliers'))
    assert [r['url'] for r in result['results']] == ['https://shop.example/']
    body, = sent
    text = json.dumps(body, ensure_ascii=False, default=str)
    assert 'glue suppliers' in text and not [s for s in ('Private Company', 'Ulm', 'author') if s in text]
    assert body['country'] == ('germany' if provider == 'tavily' else 'DE') if provider in ('tavily', 'perplexity') else 'germany' in body['prompt']
