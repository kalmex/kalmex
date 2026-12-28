"""Go / no-go test 1 (backend part): the backend runs on a database built only from migrations.

Create a business, send one request to the conversation role with a fake provider, and reopen its saved answer.

Needs PostgREST (KALMEX_POSTGREST_BIN or `postgrest` on PATH); without it the test is skipped and
reported as pending.
"""
import json
import uuid

import psycopg

import httpx

from db.tests import chat_fakes
from db.tests.chat_stream_fakes import KEYS
from db.tests.planner_fakes import wait_for
from db.tests.test_b5_conversation_acceptance import B5Model, outcome_block

MOCK_REPLY = 'Hello from the mocked model. Kalmex is running on a fresh database.'


def test_health_check(app_stack):
    r = app_stack.call('GET', '/health')
    assert r.status_code == 200, r.text
    # feature 12.1: the public answer is status and version only
    assert r.json()['status'] == 'ok' and set(r.json()) == {'status', 'version'}


def test_sign_up_and_one_chat_with_a_mocked_ai(app_stack):
    # sign-up through the Supabase Auth API shape, then the first business
    person = app_stack.sign_up()
    r = app_stack.call('POST', '/auth/verify', json={'token': person.token})
    assert r.status_code == 200 and r.json() == {'valid': True, 'user_id': person.user_id}, r.text
    ws = app_stack.new_workspace(person, 'Smoke test business')

    # the business's own AI key, as the owner adds it in Settings (the chat runs on the business's own keys)
    r = app_stack.call('PUT', '/workspace/connections', person.token, ws, json={'values': KEYS})
    assert r.status_code == 200, r.text

    r = app_stack.call('POST', '/brain/v2/chats', person.token, ws)
    assert r.status_code == 201, r.text
    cid = r.json()['conversation_id']

    words = 'Hello, can you hear me?'
    model = B5Model()
    model.front = lambda _: outcome_block('answer', say=MOCK_REPLY)
    rid = str(uuid.uuid4())
    headers = {'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws}
    # The server's event loop continues the writer after the accepted response.
    server = chat_fakes.serve(app_stack.main.app)
    try:
        with model.installed(), httpx.Client(base_url=server.url, headers=headers, timeout=30) as client:
            response = client.post(f'/brain/v2/chats/{cid}/requests', json={'id': rid, 'message': words})
            assert response.status_code == 202, response.text
            def answer_saved():
                with psycopg.connect(app_stack.stack.dsn()) as c:
                    return c.execute('select 1 from public.kalmex_request_answers where request_id = %s',
                                     (rid,)).fetchone()
            assert wait_for(answer_saved, 30), 'the accepted request did not produce a saved answer'
            assert model.front_calls
    finally:
        server.stop()

    # the turn and the reply were stored by the database functions, under the workspace
    with psycopg.connect(app_stack.stack.dsn()) as c:
        turns = c.execute('select count(*) from public.kalmex_chat_turns where user_id=%s', (ws,)).fetchone()[0]
        sessions = c.execute('select count(*) from public.kalmex_chat_sessions where user_id=%s', (ws,)).fetchone()[0]
    assert turns == 1 and sessions == 1
    snap = app_stack.call('GET', f'/brain/v2/chats/{cid}/state', person.token, ws)
    assert snap.status_code == 200 and MOCK_REPLY in json.dumps(snap.json())
