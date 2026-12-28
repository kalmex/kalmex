"""S118 LOCAL-MODEL-CHECK on the real stack (the migrations, PostgREST, the real backend, the real usage ledger and
vault): the check of a person's own model through its routes, the sealed pass, the switch locked until the pass, and a
chat reply written by the person's own model through the whole writer, leaving one usage row at 0 USD with provider
local. The model is a fake Ollama (backend/tests/ollama_fake.py) unless KALMEX_LOCAL_PROOF_REAL=1 names the real one:
then the address is KALMEX_LOCAL_PROOF_ADDRESS (default http://127.0.0.1:11434/v1) and the model KALMEX_LOCAL_PROOF_MODEL
(default qwen3.5:2b), the pass is forced (the real check is run by tools of the evidence folder), and the answer is the
model's own.

  1  the check runs in the background (progress n of 30), stores a sealed result bound to the model and its digest,
     writes no chat, request or work, and a model that fails the bar cannot be switched on
  2  with a pass in place and the switch on, a message is answered by the own model: the routing names it, the usage
     ledger holds provider local at 0, no cloud call is made
  3  another member of the business never gets it; a hosted server (no self-hosting switch) goes the normal road
"""
from __future__ import annotations

import os
import time
import uuid

import httpx
import psycopg
import pytest

from db.tests import chat_fakes
from db.tests.chat_stream_fakes import business_with_a_key
from db.tests.chat_stream_helpers import ended, headers, new_chat, read, send
from db.tests.test_staging_grants import apply_staging_rights

REAL = os.environ.get('KALMEX_LOCAL_PROOF_REAL') == '1'
MODEL_NAME = os.environ.get('KALMEX_LOCAL_PROOF_MODEL', 'qwen3.5:2b')
MODEL = 'local:' + MODEL_NAME

pytestmark = pytest.mark.isolation


class Split(httpx.AsyncBaseTransport):
    """The backend's provider client: the person's own computer is reached for real, the cloud is the stack's fake."""

    def __init__(self, cloud):
        self.cloud, self.local, self.cloud_calls = cloud, httpx.AsyncHTTPTransport(), 0

    async def handle_async_request(self, request):
        if request.url.host in ('127.0.0.1', 'localhost'):
            return await self.local.handle_async_request(request)
        self.cloud_calls += 1
        return await self.cloud.handle_async_request(request)


@pytest.fixture(scope='module')
def world(app_stack, request):
    s = app_stack
    owner, ws = business_with_a_key(s, 'Local chat business')
    member = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        apply_staging_rights(c)
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')",
                  (ws, member.user_id))
    from db.tests.test_b5_conversation_acceptance import B5Model
    from services import provider_http
    from db.tests.chat_stream_helpers import ANSWER, front_answer
    fake = B5Model()
    fake.first_token = 0.05
    fake.front = front_answer
    installed = fake.installed()
    installed.__enter__()
    request.addfinalizer(lambda: installed.__exit__(None, None, None))
    cloud_get = provider_http.get
    splits = []

    def get(**kw):
        split = Split(cloud_get(**kw)._transport)
        splits.append(split)
        return httpx.AsyncClient(transport=split)
    provider_http.get = get
    request.addfinalizer(lambda: setattr(provider_http, 'get', cloud_get))
    server = chat_fakes.serve(s.main.app)
    request.addfinalizer(server.stop)
    api = httpx.Client(base_url=server.url, timeout=120)
    return {'s': s, 'api': api, 'ws': ws, 'owner': owner, 'member': member, 'splits': splits, 'answer': ANSWER}


@pytest.fixture
def self_hosted(monkeypatch):
    monkeypatch.setenv('KALMEX_SELF_HOSTED_LOCAL_MODELS', '1')


@pytest.fixture
def ollama():
    if REAL:
        yield None
        return
    from tests.ollama_fake import OllamaFake
    with OllamaFake([{'thinking': 'think', 'say': 'Two plus two is four.'}], models={MODEL_NAME: 'sha256:fake1'},
                    think_models=(MODEL_NAME,)) as fake:
        yield fake


def address(fake):
    return os.environ.get('KALMEX_LOCAL_PROOF_ADDRESS', 'http://127.0.0.1:11434/v1') if fake is None else fake.base_url + '/v1'


def db(w):
    return psycopg.connect(w['s'].stack.dsn(), autocommit=True)


def local_rows(w):
    with psycopg.connect(w['s'].stack.dsn()) as c:
        c.row_factory = psycopg.rows.dict_row
        return c.execute("select provider, model, feature, status, cost_usd, basis, optional "
                         "from public.kalmex_usage_ledger where user_id = %s and provider = 'local' order by reserved_at, id",
                         (w['ws'],)).fetchall()


def save_model(w, fake):
    s, owner, ws = w['s'], w['owner'], w['ws']
    r = s.call('PUT', '/ai/local', owner.token, ws, json={'address': address(fake), 'model': MODEL})
    assert r.status_code == 200, r.text
    return r.json()


def force_pass(w, fake, *, passed=True):
    """A pass the way the server stores one (sealed with the vault), bound to this model, its digest and the case set."""
    from services.ai import local_check, local_models
    seen = local_models.facts(address(fake), refresh=True)
    assert seen.reachable and seen.lists(MODEL), 'the model server is not reachable'
    record = {'version': local_check.cases_version(), 'model': MODEL, 'address': address(fake), 'passed': passed,
              'digest': seen.digest(MODEL), 'thinking': bool(local_models.Ready(
                  local_models.Setup(address(fake), MODEL), seen).thinking),
              'date': '2026-12-13T00:00:00+00:00', 'summary': {'passed': passed, 'labelled': 30, 'total': 30}, 'cases': []}
    sealed = local_models.seal_pass(w['ws'], w['owner'].user_id, record)
    import json
    with db(w) as c:
        c.execute('update public.kalmex_local_models set check_pass = %s::jsonb where user_id = %s and person_id = %s',
                  (json.dumps(sealed), w['ws'], w['owner'].user_id))


def switch_on(w, value=True):
    with db(w) as c:
        c.execute('update public.kalmex_local_models set chat_on = %s where user_id = %s and person_id = %s',
                  (value, w['ws'], w['owner'].user_id))


@pytest.mark.skipif(REAL, reason='the real model is checked by the evidence run, not by this test')
def test_1_the_check_runs_in_the_background_stores_a_sealed_result_and_a_failed_model_may_still_be_used(
        world, self_hosted, ollama):
    s, owner, ws = world['s'], world['owner'], world['ws']
    save_model(world, ollama)
    with db(world) as c:
        chats_before = c.execute('select count(*) from public.kalmex_chat_requests where user_id = %s', (ws,)).fetchone()[0]
    r = s.call('POST', '/ai/local/check', owner.token, ws)
    assert r.status_code == 200, r.text
    twice = s.call('POST', '/ai/local/check', owner.token, ws)          # a second tab: the same run, not another
    assert twice.status_code == 200
    end = time.time() + 150
    state = r.json()['check']
    while state['state'] == 'running' and time.time() < end:
        time.sleep(0.5)
        state = s.call('GET', '/ai/local', owner.token, ws).json()['check']
    assert state['state'] != 'running', 'the check did not end'
    view = s.call('GET', '/ai/local', owner.token, ws).json()
    result = view['check']['result']
    from services.ai import local_check
    run = local_check.last(ws, owner.user_id)
    with db(world) as c:
        raw = c.execute('select check_pass is not null from public.kalmex_local_models where user_id = %s', (ws,)).fetchone()
    assert result, (view['check'], run and (run.state, run.reason, run.n), raw)
    assert result['summary']['total'] == 30 and result['passed'] is False        # a scripted reply fails the bar
    assert view['chat_on'] is False
    assert len(ollama.chats) >= 30
    with db(world) as c:
        assert c.execute('select count(*) from public.kalmex_chat_requests where user_id = %s', (ws,)).fetchone()[0] == chats_before
        stored = c.execute('select check_pass from public.kalmex_local_models where user_id = %s', (ws,)).fetchone()[0]
    assert 'ciphertext' in stored and 'passed' not in stored            # sealed: the column holds no readable result
    r = s.call('PUT', '/ai/local/switch', owner.token, ws, json={'chat_on': True})
    assert r.status_code == 200, r.text                                 # the result is advice: the person decides
    rows = local_rows(world)
    assert rows and all(row['provider'] == 'local' and float(row['cost_usd']) == 0 for row in rows)
    assert {row['feature'] for row in rows} == {'local_model_check'}


def test_2_with_a_pass_and_the_switch_on_the_reply_is_written_by_the_own_model_at_zero_usd(world, self_hosted, ollama):
    s, owner, ws = world['s'], world['owner'], world['ws']
    save_model(world, ollama)
    force_pass(world, ollama)
    switch_on(world)
    before = len(local_rows(world))
    cloud_before = sum(sp.cloud_calls for sp in world['splits'])
    cid = new_chat(world)
    rid, r, _ = send(world, cid, 'What is two plus two?')
    assert r.status_code == 202, r.text
    frames = read(world, cid, until=ended(rid))
    states = [f['data']['state'] for f in frames if f.get('type') == 'request.state' and f.get('request_id') == rid]
    assert states[-1] in ('answered', 'done'), states
    # an answer made in 0.02 s can be stored before this connection saw its words come: then they come with the stored answer
    text = ''.join(f.get('text', '') for f in frames if f.get('type') == 'text' and f.get('request_id') == rid) or next(
        (f['data'].get('text') or '' for f in frames if f.get('type') == 'answer.committed' and f.get('request_id') == rid), '')
    assert text.strip(), 'no words came'
    routing = next(f['data']['routing'] for f in frames if f.get('type') == 'request.outcome' and f.get('request_id') == rid)
    assert str(routing.get('conversation', '')).startswith(MODEL), routing
    rows = local_rows(world)[before:]
    assert rows and all((x['provider'], x['model'], float(x['cost_usd']), x['optional']) == ('local', MODEL, 0.0, False)
                        and x['status'] == 'settled' for x in rows), rows
    assert [x['feature'] for x in rows][0] == 'conversation'
    if ollama is not None:
        assert ollama.chats and ollama.chats[-1]['options']['num_ctx'] == 32768 and '/api/chat' in ollama.paths
        assert sum(sp.cloud_calls for sp in world['splits']) == cloud_before, 'a cloud call was made for a local reply'
    if REAL:
        print('REAL MODEL ANSWER:', text.strip()[:400])
        print('LEDGER ROWS:', rows)
        print('ROUTING:', routing)


@pytest.mark.skipif(REAL, reason='fake only')
def test_3_hosted_never_uses_it_and_another_member_never_gets_it(world, self_hosted, monkeypatch, ollama):
    s, ws = world['s'], world['ws']
    save_model(world, ollama)            # the save itself needs self-hosting: set for it, then removed for the request
    force_pass(world, ollama)
    switch_on(world)
    monkeypatch.delenv('KALMEX_SELF_HOSTED_LOCAL_MODELS', raising=False)
    chats = len(ollama.chats)
    cid = new_chat(world)
    rid, r, _ = send(world, cid, 'Hello from a hosted server')
    assert r.status_code == 202
    read(world, cid, until=ended(rid))
    assert len(ollama.chats) == chats
    monkeypatch.setenv('KALMEX_SELF_HOSTED_LOCAL_MODELS', '1')
    member = world['member']
    cid2 = new_chat(world, member)
    rid2, r2, _ = send(world, cid2, 'Hello from a member', person=member)
    assert r2.status_code == 202
    read(world, cid2, until=ended(rid2), person=member)
    assert len(ollama.chats) == chats, 'a member used the owner\'s model'
