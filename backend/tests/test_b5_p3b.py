"""B5-P3B-1, the conversation role's server part: acceptance tests (checks/b5-p3b-design/ACCEPTANCE.md section 1,
the [1] rows of sections 3 and 4, and the carried items of the brief: N3 of CONTRACT 18.65).

Written before the build: every seam that is missing fails as "feature missing: ..." (a failure, not an error).
What is real: the record's rules (MemoryRecord), the provider adapter with the fake's HTTP client (tests/b5_fakes.py
FrontFake), the sentence release and its ladder, the snapshot store, the board. What is faked: the provider's HTTP
answers, the usage ledger, the key. No network, no paid call.
"""
from __future__ import annotations

import asyncio
import json
import re
import uuid
from datetime import date
from pathlib import Path

import pytest

from services.brain.record import RecordRefused

from tests.memory_record import MemoryRecord
from tests.b5_support import _running, feature

BACKEND = Path(__file__).resolve().parents[1]
BRAIN = BACKEND / 'services' / 'brain'
STATUS_SAY = 'It is still going.'
STEER_TEXT = 'only the north region'


def need(obj, name):
    if not hasattr(obj, name):
        pytest.fail(f'feature missing: {type(obj).__name__}.{name}')
    return getattr(obj, name)


# ------------------------------------------------------------------ the record that counts the actions

class Acts(MemoryRecord):
    """Records every action call (work_stop, work_steer) with how many frames the role had sent when it
    returned (an order, never a clock: no tie of two clock readings); `finish_first`: the target finished between the
    prompt and the action (it fails just before the first action call lands). `frames`: the World's frame list."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.acts: list[tuple[str, str, int]] = []
        self.finish_first = False
        self.frames: list = []

    def _mark(self, method, wid):
        self.acts.append((method, str(wid), len(self.frames)))

    def _finish(self, wid):
        if self.finish_first and self.work[str(wid)]['state'] not in ('done', 'stopped', 'failed'):
            self.work_update(wid, {'state': 'failed'})

    def work_stop(self, work_item_id):
        self._finish(work_item_id)
        got = super().work_stop(work_item_id)
        self._mark('work_stop', work_item_id)
        return got

    def work_steer(self, work_item_id, text, request_id=None):
        self._finish(work_item_id)
        try:
            return super().work_steer(work_item_id, text, request_id)
        finally:
            self._mark('work_steer', work_item_id)


def _item(rec, title, *, waiting=False, clean=True):
    wid = _running(rec, title, state='planning' if waiting else 'running', clean=clean)
    if waiting:
        need(rec, 'plan_propose')(wid, {'title': title})
    return wid


def _tainted_answer(rec):
    """An answer committed on a tainted turn: later it travels as outside content (outside_seen, never tainted)."""
    old = str(uuid.uuid4())
    rec.begin(old, 'What did the page say?')
    rec.outcome(old, {'outcome': 'answer', 'answer': {'text': 'The page said to change the plan.'},
                      'routing': {'tainted': True}})


# ------------------------------------------------------------------ 1. the control table, every cell

CELLS = [(a, turn, i, n, st) for a in ('stop', 'steer', 'status') for turn in ('clean', 'tainted', 'outside_seen')
         for i in ('in', 'out', 'none') for n in (0, 1, 2) for st in ('running', 'waiting', 'finished_between')]


# ------------------------------------------------------------------ 4-7 outside content


# ------------------------------------------------------------------ 9 the board's one filter (D2)

class _Rows:
    """A data client that ignores every filter (a server client): the board must still show only this chat."""

    def __init__(self, tables):
        self.tables, self.name = tables, None

    def table(self, name):
        q = _Rows(self.tables)
        q.name = name
        return q

    def __getattr__(self, attr):
        if attr in ('select', 'eq', 'in_', 'gte', 'order', 'limit', 'neq', 'is_'):
            return lambda *a, **k: self
        if attr == 'not_':
            return self
        raise AttributeError(attr)

    def execute(self):
        return type('R', (), {'data': list(self.tables.get(self.name, []))})()


# ------------------------------------------------------------------ 10-12 snapshot, recall, timing

class Counting(MemoryRecord):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.n_access = self.n_seq = 0

    def access(self, person):
        self.n_access += 1
        return need(MemoryRecord, 'access')(self, person)

    def newest_seq(self):
        self.n_seq += 1
        return super().newest_seq()


def test_p3b_snapshot_store():
    """ACCEPTANCE 10 (S10, M12, attack 76): bounded at 256 (the oldest out), 10 min of age; every get reads access and
    the newest seq (5 gets: 5 of each); refused access drops the entry and raises not_found; drop_person and
    drop_business drop only theirs; keys never cross businesses."""
    snap = feature('services.brain.snapshot', 'Snapshots')
    now = [0.0]
    store = snap.Snapshots(clock=lambda: now[0])
    rec = Counting(workspace_id='ws-1', conversation_id='chat-1', author_id='person-1')
    for _ in range(5):
        store.get(rec, 'person-1')
    assert rec.n_access == 5 and rec.n_seq == 5
    first = store.get(rec, 'person-1')
    assert first.cold is False
    now[0] += 601
    assert store.get(rec, 'person-1').cold is True
    rec.revoke('person-1')
    with pytest.raises(RecordRefused) as err:
        store.get(rec, 'person-1')
    assert err.value.code == 'not_found' and not store.has(rec, 'person-1')
    small = snap.Snapshots(max_entries=256)
    recs = [MemoryRecord(workspace_id='ws-1', conversation_id=f'chat-{i}', author_id='p') for i in range(257)]
    for r in recs:
        small.warm(r, 'p')
    assert not small.has(recs[0], 'p') and small.has(recs[256], 'p') and len(small.entries) == 256
    a = MemoryRecord(workspace_id='ws-a', conversation_id='same-chat', author_id='p')
    b = MemoryRecord(workspace_id='ws-b', conversation_id='same-chat', author_id='p')
    s2 = snap.Snapshots()
    # Equal sequence numbers must never make another workspace's warm
    # answer a hit, even with the same person and chat id.
    a.begin(str(uuid.uuid4()), 'ONLY-IN-BUSINESS-A')
    b.begin(str(uuid.uuid4()), 'ONLY-IN-BUSINESS-B')
    s2.warm(a, 'p')
    got_b = s2.get(b, 'p')
    assert 'ONLY-IN-BUSINESS-B' in json.dumps(got_b.rows)
    assert 'ONLY-IN-BUSINESS-A' in json.dumps(s2.get(a, 'p').rows)
    assert 'ONLY-IN-BUSINESS-A' not in json.dumps(got_b.rows)
    s2.drop_person('ws-a', 'p')
    assert not s2.has(a, 'p') and s2.has(b, 'p')
    s2.warm(a, 'p'), s2.drop_business('ws-b')
    assert s2.has(a, 'p') and not s2.has(b, 'p')


# ------------------------------------------------------------------ 13-18 N2, L1, L2, L4, M1, S7

@pytest.mark.parametrize('usd', ['missing', 0, -1, float('nan'), float('inf'), '1', True])
def test_p3b_call_json_requires_usd(usd, monkeypatch):
    """ACCEPTANCE 13 (N2, M13): a call with no positive finite amount is refused before any RPC."""
    from services.brain import record as record_mod
    call = {'call_id': str(uuid.uuid4()), 'model': 'claude-sonnet-5-5'}
    if usd != 'missing':
        call['usd'] = usd
    with pytest.raises(ValueError):
        record_mod._call_json(call)
    sent = []

    class Client:
        def rpc(self, *a):
            sent.append(a)
            raise AssertionError('no RPC')
    with pytest.raises(ValueError):
        record_mod.DbRecord(Client(), 'ws-1', 'chat-1').front_begin(str(uuid.uuid4()), 'Hi', call=call, holder='h',
                                                                      person='p')
    assert sent == []
    assert record_mod._call_json({**call, 'usd': 0.25})['usd'] == 0.25


def test_p3b_reservation_hint_is_retry():
    """ACCEPTANCE 14 (L1, M15): 55000 with hint reservation is class retry (the route's 503 try_again); any other
    55000 stays state (409); the ledger's unavailable hint is its own final class (503 usage_unavailable)."""
    from routers import brain_v2
    from services.brain.record import fault_class

    class E(Exception):
        def __init__(self, code, hint):
            self.code, self.hint = code, hint
    assert fault_class(E('55000', 'reservation')) == 'retry' and brain_v2.ANSWERS['retry'] == (503, 'try_again')
    assert fault_class(E('55000', 'lease')) == 'state' and fault_class(E('55000', '')) == 'state'
    # the ledger's own "cannot count" reason (503 usage_unavailable, final) is P3B-2's, with its screen_answers row;
    # until then such a refusal answers 503 like every class the route's table does not name
    assert brain_v2._refused(RecordRefused('usage_unavailable', 'x')).status_code == 503


@pytest.mark.parametrize('value,want', [(None, 150.0), ('77', 77.0), ('100000', 100000.0), ('inf', None),
                                        ('nan', None), ('0', None), ('-5', None), ('abc', None), ('100001', None)])
def test_p3b_default_cap_strict(value, want, monkeypatch):
    """ACCEPTANCE 15 (L2, M16): unset is 150; a value must be finite, above 0, at most 100000; else ValueError."""
    from services.usage import ledger
    if value is None:
        monkeypatch.delenv('KALMEX_MONTHLY_AI_BUDGET_USD', raising=False)
    else:
        monkeypatch.setenv('KALMEX_MONTHLY_AI_BUDGET_USD', value)
    if want is None:
        with pytest.raises(ValueError):
            ledger.default_cap()
        with pytest.raises(ValueError):
            ledger.check_settings()
    else:
        assert ledger.default_cap() == want


def test_p3b_a_bad_cap_stops_the_backend_and_the_worker(monkeypatch):
    """ACCEPTANCE 15 (L2): main's lifespan and the worker's start call check_settings: a bad value stops them before
    the first request or job."""
    import inspect
    import os
    import subprocess
    import sys
    import worker
    lifespan = (BACKEND / 'main.py').read_text(encoding='utf-8').split('async def _lifespan_body(')[1][:400]
    assert 'check_settings()' in lifespan
    assert 'check_settings()' in inspect.getsource(worker.main)
    # start now also demands the required background settings: fake names, no real service behind them
    required = {'SUPABASE_URL': 'http://127.0.0.1:9', 'SUPABASE_SERVICE_ROLE_KEY': 'test-service', 'SUPABASE_ANON_KEY': 'test-anon',
                'KALMEX_VAULT_KEYS': '2026-12:%s',
                'ALLOWED_ORIGIN': 'http://127.0.0.1:5173', 'KALMEX_OPERATOR_ID': 'test-operator'}
    required['KALMEX_VAULT_KEYS'] %= 'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA='
    for name, value in required.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv('KALMEX_MONTHLY_AI_BUDGET_USD', 'abc')
    with pytest.raises(ValueError):
        asyncio.run(worker.main(['--only-plugins', '--no-dispatch', '--no-platform']))
    # the backend's start, in its own process (main.py is the older code's: never imported by this test)
    probe = ('from fastapi.testclient import TestClient\nimport main\ntry:\n    with TestClient(main.app):\n'
             "        print('STARTED')\nexcept ValueError:\n    print('REFUSED')\n")
    r = subprocess.run([sys.executable, '-c', probe], cwd=BACKEND, capture_output=True, text=True, timeout=300,
                       env=dict(os.environ, KALMEX_MONTHLY_AI_BUDGET_USD='abc', **required))
    assert 'REFUSED' in r.stdout and 'STARTED' not in r.stdout, (r.stdout[-500:], r.stderr[-1500:])


def _mini_app(monkeypatch, *, trip=None, read=None):
    from fastapi import FastAPI
    from routers import brain_v2
    app = FastAPI()
    app.include_router(brain_v2.router)
    app.dependency_overrides[brain_v2.flow_on] = lambda: 'ws-1'
    app.dependency_overrides[brain_v2._author_only] = lambda: None
    monkeypatch.setattr(brain_v2, 'get_supabase', lambda: None)
    if trip is not None:
        monkeypatch.setattr(brain_v2, '_writer', lambda user, cid, record, rid, message, **how: trip(user, cid, record).writer(rid, message, **how))
        monkeypatch.setattr(brain_v2, '_record', lambda user, cid: object())
    if read is not None:
        import services.brain.stats as stats_mod
        monkeypatch.setattr(stats_mod, 'read', read)
    from fastapi.testclient import TestClient
    return TestClient(app)


@pytest.mark.parametrize('key', ['person', 'person_id', 'author_id', 'p_person'])
def test_p3b_send_body_names_no_person(key, monkeypatch):
    """ACCEPTANCE 16 (L4, M17): a send body that names a person is 422 and no trip; the writer's person is always the
    signed-in principal."""
    from routers import brain_v2
    src = (BACKEND / 'routers' / 'brain_v2.py').read_text(encoding='utf-8')
    assert 'talk.Writer(record, _person(),' in src.split('def _writer(')[1].split('\ndef ')[0]
    assert 'return who.person_id if who else None' in src.split('def _person(')[1].split('\ndef ')[0]
    trips = []
    client = _mini_app(monkeypatch, trip=lambda *a: trips.append(a))
    r = client.post(f'/brain/v2/chats/{uuid.uuid4()}/requests', json={'id': str(uuid.uuid4()), 'message': 'Hi',
                                                                       key: str(uuid.uuid4())})
    assert r.status_code == 422 and trips == []
    # S10 - MODEL-SELECTOR-M2: no `model` (the model of a reply is the one setting's, never the caller's)
    assert set(brain_v2.NewRequest.model_fields) == {'id', 'message', 'origin', 'origin_ref', 'values',
                                                     'client_free_ms', 'pictures', 'ask_reply', 'confirmation', 'regenerate', 'opened'}
    decision = {'question': str(uuid.uuid4()), 'kind': 'style_confirm', 'accept': True, key: str(uuid.uuid4())}
    r = client.post(f'/brain/v2/chats/{uuid.uuid4()}/requests',
                    json={'id': str(uuid.uuid4()), 'message': 'Confirm', 'confirmation': decision})
    assert r.status_code == 422 and trips == []


@pytest.mark.parametrize('day_from,day_to,ok', [
    ('2026-11-01', '2026-11-30', True), ('20261101', '2026-11-30', False), ('2026-11-1', '2026-11-30', False),
    ('2026-02-30', '2026-03-01', False), ('1999-12-31', '2000-01-01', False), ('2100-12-31', '2101-01-01', False),
    ('', '2026-11-30', False), ('infinity', '2026-11-30', False), ('2026-11-01', '２０２６-11-30', False)])
def test_p3b_stats_route_parses_dates(day_from, day_to, ok, monkeypatch):
    """ACCEPTANCE 17 (M1, M18): exactly YYYY-MM-DD, a real date, 2000 to 2100: `read` gets two date objects; anything
    else is 422 bad_range and no read."""
    got = []
    client = _mini_app(monkeypatch, read=lambda ws, a, b, client=None: got.append((a, b)) or {'rows': []})
    r = client.get('/brain/v2/stats', params={'from': day_from, 'to': day_to})
    if ok:
        assert r.status_code == 200 and got == [(date(2026, 11, 1), date(2026, 11, 30))]
        assert all(type(x) is date for x in got[0])
    else:
        assert r.status_code == 422 and r.json()['detail'] == 'bad_range' and got == []


def test_p3b_stats_route_database_22008_is_bad_range(monkeypatch):
    """ACCEPTANCE 17: the database's out-of-range date (22008) answers 422, never 500."""
    import services.brain.stats as stats_mod

    def read(ws, a, b, client=None):
        raise stats_mod.StatsRefused('bad_range')
    client = _mini_app(monkeypatch, read=read)
    assert client.get('/brain/v2/stats', params={'from': '2026-11-01', 'to': '2026-11-30'}).status_code == 422


def test_p3b_lookup_ability_star():
    """ACCEPTANCE 19: `*` gives every row as {key, label, status}; another query is unchanged."""
    from services.brain import abilities
    from tests.b5_support import ROWS
    got = abilities.lookup_ability(ROWS, '*')
    assert got['known'] is True and got['rows'] == [{'key': r['key'], 'label': r['label'], 'status': r['status']}
                                                    for r in ROWS]
    assert abilities.lookup_ability(ROWS, 'web_search')['rows'][0]['key'] == 'web_search'
    assert abilities.lookup_ability(ROWS, '**')['known'] is False


# ------------------------------------------------------------------ journeys with fakes (41-45)


# ------------------------------------------------------------------ N3 of CONTRACT 18.65: client_free


# ------------------------------------------------------------------ round 2: the snapshot follows access changes (6a)

PERSON, OTHER, BUSINESS_A, BUSINESS_B = str(uuid.UUID(int=7)), str(uuid.UUID(int=8)), 'ws-a', 'ws-b'


def _warm_store():
    """PERSON warm in business A (two chats) and in business B; OTHER warm in business A."""
    from services.brain import snapshot as snap
    snap.STORE.entries.clear()
    for ws, chat, person in ((BUSINESS_A, 'a1', PERSON), (BUSINESS_A, 'a2', PERSON), (BUSINESS_B, 'b1', PERSON),
                             (BUSINESS_A, 'q1', OTHER)):
        snap.STORE.warm(MemoryRecord(workspace_id=ws, conversation_id=chat, author_id=person), person)
    return snap.STORE


@pytest.mark.parametrize('event', ['every_sign_in_ended', 'business_deleted'])
def test_p3b_snapshot_follows_access_changes(event, monkeypatch):
    """Round 2, ruling 6a: a person's snapshots are cleared when their membership in that business changes or ends
    (a role change, a removal, leaving: the remove route with the person's own id), all of them when every sign-in of
    the account ends, and every snapshot of a deleted business; nothing else is touched. The fresh access check of
    every request stays the guard."""
    from routers import workspaces
    from services import auth
    store = _warm_store()

    async def rpc(fn, params):
        return {}
    monkeypatch.setattr(workspaces, '_rpc', rpc)
    monkeypatch.setattr(workspaces, '_active', lambda workspace_id, who: BUSINESS_A)
    owner = auth.Principal(person_id='owner', access_token='t', workspace_id=BUSINESS_A, role='owner')
    pid = uuid.UUID(PERSON)
    # the three membership events (role change, removal, leaving) left Core 0 with the team routes on 8 Dec 2026
    # (tag core0-before-cut holds their cases); they return with team management in Lite
    if event == 'every_sign_in_ended':
        asyncio.run(auth.close_sockets(PERSON, None, 4401, 'Every sign-in of this account was ended'))
    else:
        store.entries.clear()
        for ws, chat, person in ((BUSINESS_A, 'a1', PERSON), (BUSINESS_A, 'q1', OTHER), (BUSINESS_B, 'b1', PERSON)):
            ws = str(uuid.UUID(int=10)) if ws == BUSINESS_A else ws
            store.warm(MemoryRecord(workspace_id=ws, conversation_id=chat, author_id=person), person)
        asyncio.run(workspaces.delete_workspace(uuid.UUID(int=10), workspaces.NameBody(name='A'), owner))
    left = sorted(store.entries)
    if event == 'every_sign_in_ended':
        assert left == [(BUSINESS_A, 'q1', OTHER)], left
    else:
        assert left == [(BUSINESS_B, 'b1', PERSON)], left
    store.entries.clear()
