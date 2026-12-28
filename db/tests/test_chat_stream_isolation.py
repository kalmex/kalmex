"""A private request remains private during writing, on replay and after commitment."""
from __future__ import annotations

import uuid

import httpx
import psycopg
import pytest

from db.tests import chat_fakes
from db.tests.chat_stream_fakes import business_with_a_key


@pytest.fixture(scope='module')
def world(app_stack, request):
    s = app_stack
    owner, ws = business_with_a_key(s, 'Stream privacy')
    people = {'owner': owner}
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for name in ('x', 'y'):
            p = s.sign_up()
            c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')",
                      (ws, p.user_id))
            people[name] = p
    server = chat_fakes.serve(s.main.app)
    request.addfinalizer(server.stop)
    api = httpx.Client(base_url=server.url, timeout=60)

    def h(p):
        return {'Authorization': f'Bearer {p.token}', 'X-Kalmex-Workspace': ws}
    threads = {k: api.post('/brain/v2/chats', headers=h(p)).json()['conversation_id'] for k, p in people.items()}
    return {'s': s, 'api': api, 'h': h, 'ws': ws, 'people': people, 'threads': threads}


def saved_request(w, *, complete=False):
    from db.tests.test_request_record import begin, call

    person, cid, ws = w['people']['y'], w['threads']['y'], w['ws']
    text = 'Private fixture ' + uuid.uuid4().hex
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as c:
        rid, _ = begin(c, person, ws, cid, message='A private question')
        call(c, 'kalmex_request_live', ws, rid, 'answer', text, 'conversation')
        if complete:
            call(c, 'kalmex_request_outcome', ws, rid, {'outcome': 'answer', 'answer': {'text': text}})
    return rid, text


def check_readers(w, rid, marker):
    y_chat = w['threads']['y']
    for who in ('x', 'owner'):
        own = w['threads'][who]
        headers = w['h'](w['people'][who])
        for chat in (own, y_chat):
            response = w['api'].post(f'/brain/v2/chats/{chat}/requests', headers=headers,
                                     json={'id': rid, 'message': 'hello'})
            assert response.status_code in (403, 404, 409) and marker not in response.text
            assert not any(word in response.text.lower() for word in ('someone else', 'another reply', 'in progress')), response.text
        state = w['api'].get(f'/brain/v2/chats/{own}/state', headers=headers)
        assert state.status_code == 200 and rid not in state.text and marker not in state.text
        with w['api'].stream('GET', f'/brain/v2/chats/{y_chat}/stream', headers=headers) as follow:
            assert follow.status_code in (403, 404)
            assert marker not in follow.read().decode()


def test_x_cannot_follow_y_live_answer(world):
    from db.tests.test_request_record import call

    w = world
    y, cid = w['people']['y'], w['threads']['y']
    rid, marker = saved_request(w)
    check_readers(w, rid, marker)
    url = f'/brain/v2/chats/{cid}'
    assert marker in w['api'].get(url + '/state', headers=w['h'](y)).text
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as c:
        call(c, 'kalmex_request_outcome', w['ws'], rid, {'outcome': 'answer', 'answer': {'text': marker}})
    replay = w['api'].post(url + '/requests', headers=w['h'](y), json={'id': rid, 'message': 'A private question'})
    assert replay.status_code == 202, replay.text
    check_readers(w, rid, marker)
    assert marker in w['api'].get(url + '/state', headers=w['h'](y)).text


def test_a_message_id_of_another_thread_is_never_answered_with_its_text(world):
    w = world
    y = w['people']['y']
    rid, marker = saved_request(w, complete=True)
    other = w['api'].post('/brain/v2/chats', headers=w['h'](y)).json()['conversation_id']
    response = w['api'].post(f'/brain/v2/chats/{other}/requests', headers=w['h'](y),
                             json={'id': rid, 'message': 'hello'})
    assert response.status_code in (404, 409) and marker not in response.text
