"""Claude Opus 5.6 and Claude Sonnet 5.6 from the choice to the bill, on the real routes, the real loop, the real adapter and
the real ledger. The provider is a stand-in that refuses what the official pages say these models refuse (read 24 Dec 2026,
platform.claude.com/docs/en/models/opus-5-6/migration-guide and .../sonnet-5-6/migration-guide). No real AI answered."""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from decimal import Decimal

import httpx
import psycopg
import pytest

from db.tests import chat_fakes, chat_state
from db.tests.chat_stream_fakes import KEYS, recorded_list

OPUS, SONNET, UNKNOWN = 'claude-opus-5-6', 'claude-sonnet-5-6', 'claude-opus-9'
# US dollars per million tokens, typed from the two models' own pages: input, 5 minute write, 1 hour write, read, output
PAGE = {OPUS: (4, 5, 8, Decimal('0.20'), 20), SONNET: (2, Decimal('2.50'), 4, Decimal('0.10'), 10)}
USAGE = {'input_tokens': 1000, 'cache_creation_input_tokens': 3000, 'cache_read_input_tokens': 20000, 'output_tokens': 500,
         'cache_creation': {'ephemeral_5m_input_tokens': 1000, 'ephemeral_1h_input_tokens': 2000}}


def of_page(model):
    fresh, short, long, read, out = PAGE[model]
    return (1000 * fresh + 1000 * short + 2000 * long + 20000 * read + 500 * out) / Decimal(1_000_000)


def content_only(value):
    """What the API compares: `cache_control` marks do not count."""
    if isinstance(value, dict):
        return {k: content_only(v) for k, v in value.items() if k != 'cache_control'}
    return [content_only(v) for v in value] if isinstance(value, list) else value


class Claude56:
    """Two rounds with a tool each, every one opened by a thinking block without words, then the answer."""

    def __init__(self):
        self.asked, self.refused = [], []

    def __call__(self, request):
        if request.method == 'GET':
            page = json.loads(json.dumps(recorded_list('anthropic')[0]))
            page['data'] += [{**page['data'][0], 'id': m, 'display_name': m} for m in (OPUS, SONNET, UNKNOWN)]
            return httpx.Response(200, json=page)
        body = json.loads(request.content)
        if why := self.wrong(body):
            self.refused.append(why)
            return httpx.Response(400, json={'type': 'error', 'error': {'type': 'invalid_request_error', 'message': why}})
        self.asked.append(body)
        n = sum(m['role'] == 'assistant' and any(b['type'] == 'thinking' for b in m['content']) for m in body['messages'])
        sign = self.mark(body, len(body['messages']))
        blocks = [{'type': 'thinking', 'thinking': '', 'signature': sign}]
        tool = [('calculate', {'expression': '2 + 2'}), ('get_tasks', {})][n] if n < 2 else None
        blocks.append({'type': 'tool_use', 'id': f'toolu_{n}', 'name': tool[0], 'input': tool[1]} if tool
                      else {'type': 'text', 'text': 'All done: 4.'})
        return httpx.Response(200, content=b''.join(self.frames(body['model'], blocks, bool(tool))),
                              headers={'content-type': 'text/event-stream', 'request-id': 'req_' + uuid.uuid4().hex[:12]})

    @staticmethod
    def mark(body, upto) -> str:
        """The fingerprint of everything before a block: the instruction, the tools and the earlier messages."""
        before = [body.get('system'), body.get('tools'), body['messages'][:upto]]
        return hashlib.sha256(json.dumps(content_only(before), sort_keys=True).encode()).hexdigest()

    def wrong(self, body) -> str | None:
        if (body.get('thinking') or {'type': 'adaptive'})['type'] != 'adaptive':
            return f'"thinking.type.{body["thinking"]["type"]}" is not supported for this model.'
        if (body.get('tool_choice') or {'type': 'auto'})['type'] not in ('auto', 'none'):
            return 'tool_choice: type "tool" and "any" are not supported for this model.'
        if {'temperature', 'top_p', 'top_k'} & set(body) or body['messages'][-1]['role'] != 'user':
            return 'sampling parameters and prefill are not supported for this model.'
        for i, message in enumerate(body['messages']):
            for block in message['content'] if isinstance(message['content'], list) else ():
                if block['type'] == 'thinking' and block['signature'] != self.mark(body, i):
                    return 'The block is bound to a different conversation'
        return None

    @staticmethod
    def frames(model, blocks, more):
        def frame(kind, **data):
            return f'event: {kind}\ndata: {json.dumps({"type": kind, **data})}\n\n'.encode()
        yield frame('message_start', message={'id': 'msg_' + uuid.uuid4().hex[:12], 'type': 'message', 'role': 'assistant',
                                              'model': model, 'content': [], 'stop_reason': None, 'usage': {**USAGE, 'output_tokens': 1}})
        for i, b in enumerate(blocks):
            empty = {'thinking': {'thinking': '', 'signature': ''}, 'text': {'text': ''}, 'tool_use': {'input': {}}}[b['type']]
            yield frame('content_block_start', index=i, content_block={**b, **empty})
            delta = {'thinking': lambda: {'type': 'signature_delta', 'signature': b['signature']},
                     'text': lambda: {'type': 'text_delta', 'text': b['text']},
                     'tool_use': lambda: {'type': 'input_json_delta', 'partial_json': json.dumps(b['input'])}}[b['type']]()
            yield frame('content_block_delta', index=i, delta=delta)
            yield frame('content_block_stop', index=i)
        yield frame('message_delta', delta={'stop_reason': 'tool_use' if more else 'end_turn'}, usage=USAGE)
        yield frame('message_stop')


@pytest.fixture(scope='module')
def shop(app_stack, request):
    s = app_stack
    owner, ws = s.owner_with_workspace('Newest models')
    claude = Claude56()
    from services import provider_http
    real, provider_http.get = provider_http.get, lambda **_: httpx.AsyncClient(transport=httpx.MockTransport(claude))
    server = chat_fakes.serve(s.main.app)

    def stop():
        provider_http.get = real
        server.stop()
    request.addfinalizer(stop)
    assert s.call('PUT', '/workspace/connections', owner.token, ws, json={'values': KEYS}).status_code == 200
    api = httpx.Client(base_url=server.url, timeout=60, headers={'Authorization': f'Bearer {owner.token}', 'X-Kalmex-Workspace': ws})
    listed = {m['id']: m for m in api.get('/ai/models').json()['models']}
    return {'s': s, 'api': api, 'ws': ws, 'claude': claude, 'listed': listed}


def test_a_model_without_a_row_is_still_new_and_can_not_be_chosen(shop):
    assert shop['listed'][UNKNOWN]['state'] == 'new' and shop['listed'][UNKNOWN]['selectable'] is False
    assert shop['api'].put('/models/mine/conversation', json={'model': UNKNOWN}).status_code == 409
    for model in (OPUS, SONNET):
        assert shop['listed'][model]['state'] == 'current' and shop['listed'][model]['selectable'] is True


@pytest.mark.parametrize('model', [OPUS, SONNET])
def test_it_is_chosen_answers_with_tools_and_costs_what_its_page_says(shop, model):
    api, claude = shop['api'], shop['claude']
    got = api.put('/models/mine/conversation', json={'model': model})
    assert got.status_code == 200, got.text
    cid, rid, before = api.post('/brain/v2/chats').json()['conversation_id'], str(uuid.uuid4()), len(claude.asked)
    assert api.post(f'/brain/v2/chats/{cid}/requests', json={'id': rid, 'message': 'What is 2 + 2, and what is on my list?'}).status_code == 202
    for _ in range(150):
        request = chat_state.of(api.headers, cid)['requests'][rid]
        if request['state'] != 'received':
            break
        time.sleep(0.1)
    assert claude.refused == [] and request['state'] == 'answered', (claude.refused, request)
    asked = claude.asked[before:]
    from services.mind import loop
    assert [b['model'] for b in asked] == [model] * 3, 'two rounds with tools and the answer, no other model took over'
    assert {b['thinking']['type'] for b in asked} == {'adaptive'} and {b['output_config']['effort'] for b in asked} == {'low'}
    with psycopg.connect(shop['s'].stack.dsn(), autocommit=True) as c:
        for _ in range(50):
            rows = c.execute("select provider, status, basis, cost_usd, estimate_usd from public.kalmex_usage_ledger "
                             "where user_id = %s and model = %s", (shop['ws'], model)).fetchall()
            if len(rows) == 3 and all(r[1] == 'settled' for r in rows):
                break
            time.sleep(0.1)
    assert [r[:3] for r in rows] == [('anthropic', 'settled', 'measured')] * 3
    assert {r[3] for r in rows} == {of_page(model)}, 'to the cent what the page says for these tokens'
    out = PAGE[model][4]
    assert all(r[4] > Decimal(loop.MAX_TOKENS * out) / 1_000_000 for r in rows), 'held: the whole answer it may write, and what was sent'


def test_the_stand_in_refuses_what_the_pages_say_is_refused():
    claude, first = Claude56(), {'model': SONNET, 'system': 'a', 'messages': [{'role': 'user', 'content': 'Hi'}]}
    assert claude.wrong(first) is None
    sign = claude.mark(first, 1)
    after = [*first['messages'], {'role': 'assistant', 'content': [{'type': 'thinking', 'thinking': '', 'signature': sign}]},
             {'role': 'user', 'content': 'And?'}]
    assert claude.wrong({**first, 'messages': after}) is None
    assert 'different conversation' in claude.wrong({**first, 'system': 'b', 'messages': after})
    assert 'between_tools' in claude.wrong({**first, 'thinking': {'type': 'between_tools'}})
    assert 'tool_choice' in claude.wrong({**first, 'tool_choice': {'type': 'any'}})
