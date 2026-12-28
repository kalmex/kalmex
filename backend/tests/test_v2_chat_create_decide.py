"""Chat screen slice 1 (checks/design-chat-screen/DESIGN.md Part 5, acceptance 1 and 12): the two routes the one chat
screen calls instead of the old /brain/conversation/... routes, and the end of the brain_v2 switch on /brain/v2.

    POST /brain/v2/chats                   201 {"conversation_id"}: the one chat create (services/brain/record.py
                                           create_chat), with the person's own client, without the old rollout gate
    POST /brain/v2/approvals/{aid}/decide  the old decide route's body and answers: the chat_approvals check, the
                                           person's own client, the author-only rule, services/chat_approvals.decide
    flow_on                                the plain signed-in dependency: no feature switch is read

A mini app with dependency overrides (as test_b5_p3b.py `_mini_app`) and a fake data client: no database, no model.
The rights on a database are db/tests/test_v2_decide_rights.py.
"""
from __future__ import annotations

import re
import uuid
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


def _app(monkeypatch, client, *, me=AUTHOR, approvals=True, decided=None):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from routers import brain_v2
    from services import auth, chat_approvals
    app = FastAPI()
    # the production handler: every refusal leaves as its code (services/refusals.py)
    from starlette.exceptions import HTTPException as StarletteHTTPException
    from services.refusals import refusal_response
    app.add_exception_handler(StarletteHTTPException, refusal_response)
    app.include_router(brain_v2.router)
    app.dependency_overrides[brain_v2.flow_on] = lambda: WS
    monkeypatch.setattr(brain_v2, 'get_supabase', lambda: client)
    monkeypatch.setattr(auth, 'principal', lambda: SimpleNamespace(person_id=me) if me else None)
    monkeypatch.setattr(chat_approvals, 'enabled', lambda ws: approvals)
    calls = []

    async def decide(c, ws, cid, aid, *, approve, click=None):
        calls.append({'client': c, 'ws': ws, 'cid': cid, 'aid': aid, 'approve': approve, 'click': click})
        if isinstance(decided, Exception):
            raise decided
        return decided if decided is not None else {'id': aid, 'state': 'done', 'outcome': 'approved'}
    monkeypatch.setattr(chat_approvals, 'decide', decide)
    return TestClient(app), calls


def _approval_world(author=AUTHOR):
    cid, aid = str(uuid.uuid4()), str(uuid.uuid4())
    client = FakeClient({'kalmex_chat_approvals': [{'id': aid, 'user_id': WS, 'conversation_id': cid}],
                         'kalmex_chat_directory': [{'id': cid, 'user_id': WS, 'author_id': author}]})
    return client, cid, aid


# ------------------------------------------------------------------ POST /brain/v2/chats

def test_create_answers_201_with_a_new_chat_id_inserted_for_the_signed_in_business(monkeypatch):
    monkeypatch.delenv('KALMEX_CONVERSATION_ROLLOUT', raising=False)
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


# ------------------------------------------------------------------ POST /brain/v2/approvals/{aid}/decide

@pytest.mark.parametrize('body', [{'approve': True}, {'approve': False}, {'approve': True, 'click': None}])
def test_decide_passes_the_decision_through_with_the_persons_client(monkeypatch, body):
    client, cid, aid = _approval_world()
    api, calls = _app(monkeypatch, client)
    click = str(uuid.uuid4())
    sent = {**body, **({'click': click} if 'click' not in body else {})}
    r = api.post(f'/brain/v2/approvals/{aid}/decide', json=sent)
    assert r.status_code == 200, r.text
    assert r.json() == {'id': aid, 'state': 'done', 'outcome': 'approved'}
    assert calls == [{'client': client, 'ws': WS, 'cid': cid, 'aid': aid, 'approve': body['approve'],
                      'click': sent['click']}]
    # the approval's chat was read with the person's own client, in the person's business
    assert ('kalmex_chat_approvals', {'user_id': WS, 'id': aid}) in client.reads
    assert ('kalmex_chat_directory', {'user_id': WS, 'id': cid}) in client.reads


@pytest.mark.parametrize('code,status', [('not_found', 404), ('expired', 409), ('already_decided', 409),
                                         ('failed', 409)])
def test_decide_says_an_approval_error_as_the_old_route(monkeypatch, code, status):
    from services.chat_approvals import ApprovalError
    client, _cid, aid = _approval_world()
    shown = {'id': aid, 'state': 'approved'} if code in ('expired', 'already_decided') else None
    api, calls = _app(monkeypatch, client, decided=ApprovalError(code, f'words of {code}', status, shown))
    r = api.post(f'/brain/v2/approvals/{aid}/decide', json={'approve': True})
    assert r.status_code == status
    # the code only: the route's words stay in the log (services/refusals.py)
    assert r.json() == {'detail': code, 'code': code, **({'approval': shown} if shown else {})}
    assert len(calls) == 1


def test_decide_refuses_an_approval_the_person_cannot_read(monkeypatch):
    client, _cid, _aid = _approval_world()
    api, calls = _app(monkeypatch, client)
    r = api.post(f'/brain/v2/approvals/{uuid.uuid4()}/decide', json={'approve': True})
    assert r.status_code == 404 and r.json()['detail'] == 'unavailable'
    assert calls == []


def test_decide_refuses_everyone_but_the_chats_author(monkeypatch):
    client, _cid, aid = _approval_world(author='someone-else')
    api, calls = _app(monkeypatch, client, me=AUTHOR)
    for approve in (True, False):
        r = api.post(f'/brain/v2/approvals/{aid}/decide', json={'approve': approve})
        assert r.status_code == 403, r.text
        assert r.json()['detail'] == 'role_required'
    assert calls == []


def test_decide_answers_404_while_approvals_are_off(monkeypatch):
    client, _cid, aid = _approval_world()
    api, calls = _app(monkeypatch, client, approvals=False)
    r = api.post(f'/brain/v2/approvals/{aid}/decide', json={'approve': True})
    assert r.status_code == 404 and r.json()['detail'] == 'not_found'
    assert calls == []


def test_decide_body_is_the_old_routes_body(monkeypatch):
    """`always` is S18.332's. The old Decision named approve and click and ignored any other field (pydantic's default); the new body does the
    same. A missing or malformed approve, or a click that is not a uuid, is 422 and decides nothing."""
    from routers import brain_v2
    assert set(brain_v2.Decision.model_fields) == {'approve', 'click', 'always'}
    assert brain_v2.Decision.model_config.get('extra') is None
    client, _cid, aid = _approval_world()
    api, calls = _app(monkeypatch, client)
    assert api.post(f'/brain/v2/approvals/{aid}/decide', json={'approve': True, 'other': 1}).status_code == 200
    for bad in ({}, {'approve': 'maybe'}, {'approve': True, 'click': 'not-a-uuid'}):
        assert api.post(f'/brain/v2/approvals/{aid}/decide', json=bad).status_code == 422, bad
    assert len(calls) == 1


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


def test_the_two_routes_have_their_rules():
    from services.auth import ROUTE_RULES, object_checks
    assert ROUTE_RULES['POST /brain/v2/chats'] == {'kind': 'workspace'}
    assert ROUTE_RULES['POST /brain/v2/approvals/{aid}/decide'] == {'kind': 'workspace'}
    aid = str(uuid.uuid4())
    assert object_checks('/brain/v2/approvals/{aid}/decide', {'aid': aid}) == [('kalmex_chat_approvals', aid)]


@pytest.mark.parametrize('outcome', ['approved', 'rejected', 'repeat', 'already_decided', 'expired', 'failed', 'not_found'])
def test_decide_says_the_decision_that_stands_on_the_chats_stream(monkeypatch, outcome):
    """Chat screen slice 1: the call that makes the decision (approved, rejected, or expired now) writes
    `approval.decided` under the request the approval was asked in, so the screen's approval card closes; a repeat (the
    same click again, or 409 already_decided from a second tab) writes nothing again (fix G1: once); a decision that
    was not saved (failed, not found) says nothing."""
    from routers import brain_v2
    from services.chat_approvals import ApprovalError
    client, cid, aid = _approval_world()
    if outcome in ('approved', 'rejected', 'repeat'):
        decided = {'id': aid, 'state': 'done', 'outcome': outcome}
    else:
        decided = ApprovalError(outcome, 'w', 404 if outcome == 'not_found' else 409)
    api, _calls = _app(monkeypatch, client, decided=decided)
    said = []
    monkeypatch.setattr(brain_v2, '_say_decided', lambda user, c, a: said.append((user, c, a)))
    api.post(f'/brain/v2/approvals/{aid}/decide', json={'approve': True})
    assert said == ([(WS, cid, aid)] if outcome in ('approved', 'rejected', 'expired') else [])


def test_the_decision_line_is_written_with_the_persons_record_and_never_breaks_the_decision(monkeypatch):
    from routers import brain_v2
    rid, cid, aid = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    client = FakeClient({'kalmex_chat_approvals': [{'id': aid, 'user_id': WS, 'turn_id': rid, 'status': 'approved'}]})
    monkeypatch.setattr(brain_v2, 'get_supabase', lambda: client)
    events = []

    class Rec:
        def event(self, request_id, type_, data):
            events.append((request_id, type_, data))
    monkeypatch.setattr(brain_v2, '_record', lambda user, c: Rec() if (user, c) == (WS, cid) else None)
    brain_v2._say_decided(WS, cid, aid)
    assert events == [(rid, 'approval.decided', {'approval_id': aid, 'state': 'approved'})]

    from services.chat_approvals import ACTION_ERRORS
    client.rows['kalmex_chat_approvals'][0].update(status='failed', error=ACTION_ERRORS['action_not_started'])
    brain_v2._say_decided(WS, cid, aid)
    assert events[-1] == (rid, 'approval.decided', {'approval_id': aid, 'state': 'failed',
                                                   'action_outcome': 'failed', 'error_code': 'action_not_started'})

    class Refuses:
        def event(self, *a):
            raise RuntimeError('not a runtime request')
    monkeypatch.setattr(brain_v2, '_record', lambda user, c: Refuses())
    brain_v2._say_decided(WS, cid, aid)              # no exception: the decision stands as saved
    client.rows['kalmex_chat_approvals'][0]['status'] = 'pending'
    events.clear()
    monkeypatch.setattr(brain_v2, '_record', lambda user, c: Rec())
    brain_v2._say_decided(WS, cid, aid)
    assert events == []                               # nothing decided yet: nothing said
