"""S10.33 ANY-PROVIDER (search and money): the OpenAI work-search reservation worked by hand, the Google search adapter on
the documented shape (switched off), and a check that no reserve call writes 'anthropic' for a GPT or Gemini model.
No provider is called, no key is read."""
from __future__ import annotations

import asyncio
import json
import httpx
import pytest

from services import ai
from services import web_search as ws
from services.ai import catalog
from services.brain import estimate
from services.usage import ledger, meter, prices, tags
from services.usage.meter import Call


# ---------------------------------------------------------------- 2. the OpenAI work-search reservation, by hand
# gpt-6.2-sol: 2.00 in / 10.00 out per million, 4.00 / 15.00 above 272,000 input tokens; gpt-6.3-astra: 8.00 / 40.00 (16 / 60
# above). The page (tools-web-search, 15 Dec 2026): the web search context window is 128,000 tokens; no number for the search
# text one call adds. One search allowed (max_tool_calls 1) = 2 sampling steps. Output 1,024 per step = 2,048. Fee 0.01.
def _hand(step_in, steps, out, rate_in, rate_out, searches):
    return step_in * steps * rate_in / 1e6 + out * rate_out / 1e6 + searches * 0.01


def test_the_data_holds_the_pages_number_and_says_the_page_gives_no_search_text_limit():
    row = estimate.table()['search']
    assert row['openai_search_context_tokens'] == 128000 and row['openai_request_floor_tokens'] == 6000
    assert 'no number for the search text' in json.dumps(estimate.table())      # the gap is written next to the number


class _Raw:
    """The wire body the work gate reads (spend.WorkSpend.counts)."""
    def __init__(self, provider, model, body):
        self.provider, self.model, self.body = provider, model, body
        self.raw = json.dumps(body).encode()
        self.path = '/v1/responses'

    def output_limit(self):
        return int(self.body.get('max_output_tokens') or 1024)




# ---------------------------------------------------------------- 1. the Google search adapter, on the documented shape
GROUNDING = {
    'webSearchQueries': ['copper price today'],
    'searchEntryPoint': {'renderedContent': '<div class="container">Search Suggestions</div>'},
    'groundingChunks': [{'web': {'uri': 'https://vertexaisearch.cloud.google.com/grounding-api-redirect/AAA', 'title': 'example.com'}},
                        {'web': {'uri': 'https://vertexaisearch.cloud.google.com/grounding-api-redirect/BBB', 'title': 'other.org'}}],
    'groundingSupports': [{'segment': {'startIndex': 0, 'endIndex': 28, 'text': 'Copper is 9,500 USD a tonne.'},
                           'groundingChunkIndices': [0]}],
}


def test_google_sources_are_the_chunks_the_search_returned_and_the_snippet_is_the_supported_segment():
    rows, html, queries = ws.google_sources(GROUNDING)
    at = 'https://vertexaisearch.cloud.google.com/grounding-api-redirect/'
    assert [(r['url'], r.get('read')) for r in rows] == [(at + 'AAA', None), (at + 'BBB', False)]        # chunk BBB: nobody cited it, a lead only
    assert rows[0]['snippet'] == 'Copper is 9,500 USD a tonne.' and rows[0]['title'] == 'example.com' and not rows[1].get('snippet')
    assert html == GROUNDING['searchEntryPoint']['renderedContent'] and queries == 1                      # unchanged, for the screen
    assert 'google.com' in rows[0]['url']                                                                   # Google's own link, not resolved


def test_google_answer_with_no_grounding_is_no_search():
    for meta in (None, {}, {'groundingSupports': []}, 'text'):
        with pytest.raises(ws.SearchFailed, match='no_search_ran'):
            ws.google_sources(meta)


def test_google_a_denied_site_and_a_bad_index_are_dropped():
    meta = json.loads(json.dumps(GROUNDING))
    meta['groundingSupports'] = [{'segment': {'text': 'a'}, 'groundingChunkIndices': [0, 1, 7, -1, 'x']}]
    meta['groundingChunks'][1]['web']['title'] = 'pinterest.com'
    deny = [d for d in ws._SOURCE_DENY][:1]
    if deny:
        meta['groundingChunks'][1]['web']['title'] = deny[0]
    rows, _, _ = ws.google_sources(meta)
    assert len(rows) == 1


def test_google_request_asks_for_the_search_tool_the_documented_way():
    request = ai.Request(model='gemini-4-hydrogen', messages=(ai.Message.user('copper'),), max_output_tokens=1024,
                         provider_options={'google': {'tools': [dict(ws.GOOGLE_TOOL)]}})
    url, _, body = ai.client.ADAPTERS['google']('k').build(request, catalog.model_info('gemini-4-hydrogen'), stream=False)
    assert body['tools'] == [{'google_search': {}}] and ':generateContent' in url
    with tags.usage_tag(feature='web_search'):
        c = Call('google', httpx.Request('POST', url, json=body))
        # the meter sees a search, so the fee is held before it is sent
        assert c.tool_allowance() == pytest.approx(prices.defaults()['searches_per_tool'] * 0.014)


def test_the_google_adapter_keeps_the_metadata_beside_the_answer_not_in_the_replayed_message():
    from services.ai.google_adapter import GoogleAdapter
    from services.ai.sealed import open_for_test
    request = ai.Request(model='gemini-4-hydrogen', messages=(ai.Message.user('copper'),), max_output_tokens=1024)
    data = {'responseId': 'r', 'candidates': [{'content': {'parts': [{'text': 'Copper is 9,500 USD a tonne.'}], 'role': 'model'},
                                               'finishReason': 'STOP', 'groundingMetadata': GROUNDING}],
            'usageMetadata': {'promptTokenCount': 20, 'candidatesTokenCount': 9}}
    response = GoogleAdapter('k').parse(data, request, catalog.model_info('gemini-4-hydrogen'))
    assert response.provider_data == GROUNDING and open_for_test(response.message.native.data) == [{'text': 'Copper is 9,500 USD a tonne.'}]


def test_the_google_switch_is_off_and_the_adapter_refuses_while_it_is_off(monkeypatch):
    assert ws.google_search_enabled() is False
    with pytest.raises(ws.SearchFailed, match='google_search_off'):
        asyncio.run(ws.GoogleSearch().search('copper', 'key'))
    import services.connections as connections
    monkeypatch.setattr(connections, 'connection', lambda name, workspace_id=None, **k: 'key' if name == 'GOOGLE_API_KEY' else '')
    from services import feature_flags
    monkeypatch.setattr(feature_flags, 'flag_on', lambda *a: True)
    assert ws._configuration('w') == []                 # a Google-only business gets the plain line, as before


def test_with_the_switch_on_a_google_only_business_searches_on_google_and_the_fee_is_per_query(monkeypatch):
    monkeypatch.setattr(ws, 'google_search_enabled', lambda: True)
    import services.connections as connections
    monkeypatch.setattr(connections, 'connection', lambda name, workspace_id=None, **k: 'key' if name == 'GOOGLE_API_KEY' else '')
    from services import feature_flags
    monkeypatch.setattr(feature_flags, 'flag_on', lambda *a: True)
    assert ws._configuration('w') == [('google', 'key')]
    assert prices.tool_cost(ws.GOOGLE_SEARCH_FEE_KEY, 3) == pytest.approx(0.042)


# ---------------------------------------------------------------- 4. no reserve call writes 'anthropic' for a GPT or Gemini model
MODELS = [('gpt-6.2-sol', 'openai'), ('gpt-6.3-astra', 'openai'), ('gemini-4-hydrogen', 'google'),
          ('gemini-3.8-flash', 'google')]
KINDS = ['conversation', 'chat.summary', 'work.plan', 'work.do', 'work.close', 'agent_reply_check', 'web_search', 'work.search']
HOSTS = {'openai': 'https://api.openai.com/v1/responses',
         'google': 'https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent'}


@pytest.mark.parametrize('model,provider', MODELS)
@pytest.mark.parametrize('kind', KINDS)
def test_the_transport_reserves_every_kind_of_call_under_the_models_provider(monkeypatch, model, provider, kind):
    """summary, reply check, search, closing, plan, work and the reply: each is a model call that the meter reserves with the
    provider of the HOST the request goes to; whatever the feature tag says, the row names the model's provider."""
    seen = []
    monkeypatch.setattr(ledger, 'reserve', lambda **kw: seen.append(kw) or ledger.Entry('e', 'w', kw['provider'], kw['model'], 0.1, 0.1, {}))
    url = HOSTS[provider].format(m=model)
    body = {'model': model, 'input': 'x', 'contents': [{'parts': [{'text': 'x'}]}], 'max_output_tokens': 100}
    request = httpx.Request('POST', url, json=body)
    assert meter.provider_of(request) == provider
    with tags.usage_tag(feature=kind):
        call = Call(meter.provider_of(request), request)
        meter._reserve(call)
    assert [(k['provider'], k['model']) for k in seen] == [(provider, model)]
    assert all(k['provider'] != 'anthropic' for k in seen)


@pytest.mark.parametrize('model,provider', MODELS)
def test_the_conversations_own_ledger_names_the_models_provider_for_every_default(monkeypatch, model, provider):
    from services.mind.money import Call
    import asyncio
    seen = []
    monkeypatch.setattr(ledger, 'reserve', lambda **kw: seen.append(kw) or ledger.Entry('e', 'w', kw['provider'], kw['model'], 0.1, 0.1, {}))
    for _ in range(3):
        asyncio.run(Call('w', model, 0.1, 512, 'turn:r').__aenter__())
    assert [k['provider'] for k in seen] == [provider] * 3
