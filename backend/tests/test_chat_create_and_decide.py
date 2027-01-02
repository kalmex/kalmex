"""How a chat begins and how the person's yes or no on a card reaches it.

    POST /brain/v2/chats                   201 {"conversation_id"}: the one chat create (services/brain/record.py
                                           create_chat), with the person's own client
    POST /brain/v2/actions/{aid}/decide    the card's one decision (services/mind/actions.py decide): the person's own client,
                                           the chat's author only, and only for the card as it stood on the screen
    flow_on                                the plain signed-in dependency: no feature switch is read

A mini app with dependency overrides and a fake data client: no database, no model. The action done once on a database is
db/tests/test_mind_db.py.
"""
from __future__ import annotations

import asyncio
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

BACKEND = Path(__file__).resolve().parents[1]
WS = 'ws-1'
AUTHOR = 'person-author'


class FakeQuery:
    def __init__(self, client, table):
        self.client, self.table, self.filters, self.others, self.row = client, table, {}, {}, None

    def select(self, *_a, **_k):
        return self

    def eq(self, key, value):
        self.filters[key] = value
        return self

    def neq(self, key, value):
        self.others[key] = value
        return self

    def limit(self, _n):
        return self

    def insert(self, row):
        self.row = row
        return self

    def execute(self):
        if self.row is not None:
            self.client.inserts.append((self.table, dict(self.row)))
            return SimpleNamespace(data=[self.row])
        self.client.reads.append((self.table, dict(self.filters)))
        rows = [r for r in self.client.rows.get(self.table, [])
                if all(str(r.get(k)) == str(v) for k, v in self.filters.items())
                and not any(str(r.get(k)) == str(v) for k, v in self.others.items())]
        return SimpleNamespace(data=rows)


class FakeClient:
    """The person's own data client, as get_supabase() gives it inside a request."""

    def __init__(self, rows=None):
        self.rows, self.inserts, self.reads = rows or {}, [], []

    def table(self, name):
        return FakeQuery(self, name)


def _app(monkeypatch, client, *, me=AUTHOR, decided=None):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from routers import brain_v2
    from services import auth
    from services.mind import actions
    app = FastAPI()
    # the production handler: every refusal leaves as its code (services/refusals.py)
    from starlette.exceptions import HTTPException as StarletteHTTPException
    from services.refusals import refusal_response
    app.add_exception_handler(StarletteHTTPException, refusal_response)
    app.include_router(brain_v2.router)
    app.dependency_overrides[brain_v2.flow_on] = lambda: WS
    monkeypatch.setattr(brain_v2, 'get_supabase', lambda: client)
    monkeypatch.setattr(auth, 'principal', lambda: SimpleNamespace(person_id=me) if me else None)
    calls = []

    async def decide(c, ws, aid, approve, *, seen, always=False):
        calls.append({'client': c, 'ws': ws, 'aid': aid, 'approve': approve, 'seen': seen, 'always': always})
        if isinstance(decided, Exception):
            raise decided
        return {'action_id': aid, 'state': 'done'}
    monkeypatch.setattr(actions, 'decide', decide)
    return TestClient(app), calls


def _approval_world(author=AUTHOR):
    cid, aid = str(uuid.uuid4()), str(uuid.uuid4())
    client = FakeClient({'kalmex_chat_approvals': [{'id': aid, 'user_id': WS, 'conversation_id': cid}],
                         'kalmex_chat_directory': [{'id': cid, 'user_id': WS, 'author_id': author}]})
    return client, cid, aid


# ------------------------------------------------------------------ POST /brain/v2/chats

def test_create_answers_201_with_a_new_chat_id_inserted_for_the_signed_in_business(monkeypatch):
    client = FakeClient()
    api, _ = _app(monkeypatch, client)
    r = api.post('/brain/v2/chats')
    assert r.status_code == 201, r.text
    body = r.json()
    assert set(body) == {'conversation_id'}
    cid = str(uuid.UUID(body['conversation_id']))
    assert client.inserts == [('kalmex_chat_sessions', {'id': cid, 'user_id': WS})]
    again = api.post('/brain/v2/chats').json()['conversation_id']
    assert again != cid and len(client.inserts) == 2


def test_create_goes_through_the_moved_function_with_the_persons_client(monkeypatch):
    from services.brain import record
    client = FakeClient()
    api, _ = _app(monkeypatch, client)
    seen = []
    real = record.create_chat
    monkeypatch.setattr(record, 'create_chat', lambda c, user: seen.append((c, user)) or real(c, user))
    assert api.post('/brain/v2/chats').status_code == 201
    assert seen == [(client, WS)]


def test_the_chat_create_has_one_writer():
    hits = []
    for path in (BACKEND / 'services').rglob('*.py'):
        text = path.read_text(encoding='utf-8')
        if re.search(r"table\('kalmex_chat_sessions'\)\s*\.insert", text):
            hits.append(path.relative_to(BACKEND).as_posix())
    for path in (BACKEND / 'routers').rglob('*.py'):
        assert not re.search(r"table\('kalmex_chat_sessions'\)\s*\.insert", path.read_text(encoding='utf-8')), path
    assert hits == ['services/brain/record.py'], hits


def test_create_refused_by_the_database_is_the_routes_answer(monkeypatch):
    class Refused(Exception):
        code, hint, message = '42501', '', 'row rule'

    class Failing(FakeClient):
        def table(self, name):
            q = FakeQuery(self, name)
            q.execute = lambda: (_ for _ in ()).throw(Refused())
            return q
    api, _ = _app(monkeypatch, Failing())
    r = api.post('/brain/v2/chats')
    assert r.status_code == 404 and r.json()['detail'] == 'unavailable'


# ------------------------------------------------------------------ POST /brain/v2/actions/{aid}/decide

@pytest.mark.parametrize('body, asked', [
    ({'decision': 'approve', 'seen': 'mark'}, {'approve': True, 'seen': 'mark', 'always': False}),
    ({'decision': 'approve', 'seen': 'mark', 'always': True}, {'approve': True, 'seen': 'mark', 'always': True}),
    ({'decision': 'reject'}, {'approve': False, 'seen': '', 'always': False}),
])
def test_decide_passes_the_decision_through_with_the_persons_client(monkeypatch, body, asked):
    client, cid, aid = _approval_world()
    api, calls = _app(monkeypatch, client)
    r = api.post(f'/brain/v2/actions/{aid}/decide', json=body)
    assert r.status_code == 200, r.text
    assert r.json() == {'action_id': aid, 'state': 'done'}
    assert calls == [{'client': client, 'ws': WS, 'aid': aid, **asked}]
    # the card's chat was read with the person's own client, in the person's business
    assert ('kalmex_chat_approvals', {'user_id': WS, 'id': aid}) in client.reads
    assert ('kalmex_chat_directory', {'user_id': WS, 'id': cid}) in client.reads


@pytest.mark.parametrize('status, code, said', [(404, 'not_found', 'unavailable'), (409, 'expired', 'expired'), (409, 'card_changed', 'card_changed'),
                                                (403, 'needs_role', 'needs_role'), (422, 'not_allowed', 'not_allowed')])
def test_a_refused_decision_says_its_code_and_no_words(monkeypatch, status, code, said):
    from services.mind.actions import Refused
    client, _cid, aid = _approval_world()
    api, calls = _app(monkeypatch, client, decided=Refused(status, code))
    r = api.post(f'/brain/v2/actions/{aid}/decide', json={'decision': 'approve', 'seen': 'mark'})
    assert r.status_code == status and r.json()['detail'] == said and len(calls) == 1


def test_decide_refuses_a_card_the_person_cannot_read(monkeypatch):
    client, _cid, _aid = _approval_world()
    api, calls = _app(monkeypatch, client)
    r = api.post(f'/brain/v2/actions/{uuid.uuid4()}/decide', json={'decision': 'approve'})
    assert r.status_code == 404 and r.json()['detail'] == 'unavailable'
    assert calls == []


@pytest.mark.parametrize('what, body', [('decide', {'decision': 'approve'}), ('decide', {'decision': 'reject'}), ('change', {'key': 'due', 'value': '2026-12-30'}), ('undo', None)])
def test_nobody_but_the_chats_author_touches_a_card(monkeypatch, what, body):
    client, _cid, aid = _approval_world(author='someone-else')
    api, calls = _app(monkeypatch, client, me=AUTHOR)
    r = api.post(f'/brain/v2/actions/{aid}/{what}', **({'json': body} if body else {}))
    assert r.status_code == 403 and r.json()['detail'] == 'role_required', r.text
    assert calls == []


def test_a_malformed_decision_is_refused_and_decides_nothing(monkeypatch):
    client, _cid, aid = _approval_world()
    api, calls = _app(monkeypatch, client)
    for bad in ({}, {'decision': 'maybe'}, {'approve': True}, {'decision': 'approve', 'other': 1}, {'decision': 'approve', 'always': 'x'}):
        assert api.post(f'/brain/v2/actions/{aid}/decide', json=bad).status_code == 422, bad
    assert calls == []


def _card(**changed):
    return {'id': str(uuid.uuid4()), 'conversation_id': str(uuid.uuid4()), 'turn_id': str(uuid.uuid4()), 'author_id': AUTHOR, 'kind': 'mind.act', 'title': 'Add a task',
            'status': 'pending', 'expires_at': '2099-01-01T00:00:00+00:00', 'created_at': '2026-12-30T08:00:00+00:00', 'decided_at': None, 'finished_at': None,
            'result': None, 'error': None, 'payload': {'tool': 'create_task', 'content': {'title': 'Order soap'}, 'zone': 'UTC'}, **changed}


class _Said:
    """A client that keeps what is said on the chat's stream."""

    def __init__(self, fails=False):
        self.events, self.fails = [], fails

    def rpc(self, name, params):
        if self.fails:
            raise RuntimeError('the stream is away')
        assert name == 'kalmex_mind_action_event'
        self.events.append(params)
        return SimpleNamespace(execute=lambda: None)


def test_a_yes_to_a_card_that_says_something_else_by_now_does_nothing_and_shows_the_card_as_it_stands(monkeypatch):
    from services import chat_approvals
    from services.mind import actions
    row, client, decided = _card(), _Said(), []
    seen = actions.view(row)['seen']
    row['payload'] = {**row['payload'], 'content': {'title': 'Order 500 soaps'}}

    async def decide(*a, **k):
        decided.append(k)
    monkeypatch.setattr(actions, 'one', lambda client, ws, action_id: row)
    monkeypatch.setattr(chat_approvals, 'decide', decide)
    with pytest.raises(actions.Refused) as caught:
        asyncio.run(actions.decide(client, WS, row['id'], True, seen=seen))
    assert (caught.value.status, caught.value.code) == (409, 'card_changed') and decided == []
    event, = client.events
    assert event['p_type'] == 'action.changed' and event['p_data']['fields'][0]['value'] == 'Order 500 soaps'


def test_the_card_as_it_stands_is_said_on_the_chats_stream_once_for_each_state():
    from services.mind import actions
    client, row = _Said(), _card(status='done', decided_at='2026-12-30T08:01:00+00:00', finished_at='2026-12-30T08:01:02+00:00',
                                 result={'receipt': {'task_id': 't-1'}, 'outcome': 'done'})
    actions.say(client, WS, row)
    actions.say(client, WS, row)
    first, second = client.events
    assert first['p_event_id'] == second['p_event_id'], 'the same state is the same event: the database keeps one'
    assert first['p_data']['state'] == 'done' and first['p_action'] == row['id'] and first['p_user'] == WS
    actions.say(client, WS, _card(id=row['id'], status='approved', decided_at=datetime.now(timezone.utc).isoformat()))
    assert len(client.events) == 2, 'while it is carried out nothing is said: its end comes in a moment'


def test_a_stream_that_is_away_never_breaks_the_decision():
    from services.mind import actions
    asyncio.run(actions._say(_Said(fails=True), WS, _card()))


# ------------------------------------------------------------------ no switch on /brain/v2

def test_flow_on_reads_no_switch(monkeypatch):
    from routers import brain_v2
    from services import feature_flags
    monkeypatch.setattr(feature_flags, 'flag_on', lambda *a: (_ for _ in ()).throw(AssertionError('a switch read')))
    assert brain_v2.flow_on(WS) == WS
    assert not hasattr(brain_v2, 'FLAG')


def test_no_v2_route_reads_a_switch_to_be_reachable():
    for name in ('brain_v2.py',):
        src = (BACKEND / 'routers' / name).read_text(encoding='utf-8')
        assert 'flag_on' not in src and "'brain_v2'" not in src and 'flow_off' not in src, name


def test_the_routes_have_their_rules():
    from services.auth import object_checks, route_rule
    assert route_rule('POST', '/brain/v2/chats') == {'kind': 'workspace'}
    aid = str(uuid.uuid4())
    for what in ('decide', 'change', 'undo'):
        assert route_rule('POST', f'/brain/v2/actions/{{aid}}/{what}') == {'kind': 'workspace'}
        assert object_checks(f'/brain/v2/actions/{{aid}}/{what}', {'aid': aid}) == [('kalmex_chat_approvals', aid)]
