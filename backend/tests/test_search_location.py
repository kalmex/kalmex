"""The search adapters receive only the country belonging to this request or business."""
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from services import tenancy, web_search
from services.agent.connectors import ToolContext
from tests.test_web_search import rig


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


@pytest.mark.parametrize('allow_selection', [True, False])
def test_evaluation_uses_the_speakers_selected_model_and_committed_request(monkeypatch, allow_selection):
    import httpx
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools' / 'measure'))
    import search_acceptance
    from services import web_search

    expected = 'claude-test-model'
    for key, value in {'KALMEX_SEARCH_BACKEND_URL': 'https://app.test', 'KALMEX_SEARCH_PERSON_TOKEN': 'person-token',
                       'KALMEX_SEARCH_WORKSPACE_ID': 'test-workspace', 'KALMEX_SEARCH_ANTHROPIC_MODEL': expected,
                       'SUPABASE_URL': 'https://data.test', 'SUPABASE_ANON_KEY': 'test-anon'}.items():
        monkeypatch.setenv(key, value)

    requests = {}
    selected = set()

    def server(request):
        assert request.headers['authorization'] == 'Bearer person-token'
        path = request.url.path
        if path == '/brain/v2/chats':
            return httpx.Response(201, json={'conversation_id': f'chat-{len(requests)}'})
        if path.startswith('/models/chats/'):
            assert json.loads(request.content) == {'model': expected}
            if not allow_selection:
                return httpx.Response(403)
            selected.add(path.split('/')[3])
            return httpx.Response(200, json={'model': expected, 'saved': True})
        if path.endswith('/requests'):
            cid = path.split('/')[4]
            assert cid in selected
            request_id = json.loads(request.content)['id']
            requests[cid] = request_id
            return httpx.Response(202, json={'request_id': request_id})
        if path.endswith('/state'):
            rid = requests[path.split('/')[4]]
            return httpx.Response(200, json={'requests': {rid: {'answer': {'text': 'A sourced answer.'}}}})
        if path.endswith('/charge'):
            assert path.split('/')[4] in requests.values()
            return httpx.Response(200, json={'recorded': True, 'models': [{'model': expected}]})
        assert path == '/rest/v1/rpc/kalmex_chat_research_for_model'
        assert request.url.params['conversation_id'][3:] in requests
        return httpx.Response(200, json=[{'result': {'query': 'evaluation'}}])

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: original(**kw, transport=httpx.MockTransport(server)))
    def check(text, results, question):
        assert text == 'A sourced answer.' and results == [{'query': 'evaluation'}] and question
        return []
    monkeypatch.setattr(web_search, 'answer_problems', check)
    if allow_selection:
        result = asyncio.run(search_acceptance.live_search())
        assert result['passed'] == result['total'] == len(requests) and requests
    else:
        with pytest.raises(httpx.HTTPStatusError):
            asyncio.run(search_acceptance.live_search())
        assert not requests
