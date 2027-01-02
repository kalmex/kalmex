"""The server part of a chat: the month cap, what a send may name and the statistics route. No network, no paid call."""
from __future__ import annotations

import asyncio
import uuid
from datetime import date
from pathlib import Path

import pytest

from services.brain.record import RecordRefused

BACKEND = Path(__file__).resolve().parents[1]


# ------------------------------------------------------------------ amounts, refusals, the month cap and dates

@pytest.mark.parametrize('usd', ['missing', 0, -1, float('nan'), float('inf'), '1', True])
def test_call_json_requires_usd(usd, monkeypatch):
    """A call with no positive finite amount is refused before any RPC."""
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


def test_reservation_hint_is_retry():
    """55000 with hint reservation is class retry (the route's 503 try_again); any other
    55000 stays state (409); the ledger's unavailable hint is its own final class (503 usage_unavailable)."""
    from routers import brain_v2
    from services.brain.record import fault_class

    class E(Exception):
        def __init__(self, code, hint):
            self.code, self.hint = code, hint
    assert fault_class(E('55000', 'reservation')) == 'retry' and brain_v2.ANSWERS['retry'] == (503, 'try_again')
    assert fault_class(E('55000', 'lease')) == 'state' and fault_class(E('55000', '')) == 'state'
    # the ledger's own "cannot count" reason (503 usage_unavailable, final) has its own class, with its screen_answers row;
    # such a refusal answers 503 like every class the route's table does not name
    assert brain_v2._refused(RecordRefused('usage_unavailable', 'x')).status_code == 503


@pytest.mark.parametrize('value,want', [(None, 150.0), ('77', 77.0), ('100000', 100000.0), ('inf', None),
                                        ('nan', None), ('0', None), ('-5', None), ('abc', None), ('100001', None)])
def test_default_cap_strict(value, want, monkeypatch):
    """Unset is 150; a value must be finite, above 0, at most 100000; else ValueError."""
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


def test_a_bad_cap_stops_the_backend_and_the_worker(monkeypatch):
    """Main's lifespan and the worker's start call check_settings: a bad value stops them before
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
def test_send_body_names_no_person(key, monkeypatch):
    """A send body that names a person is 422 and no trip; the writer's person is always the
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
    # no `model` (the model of a reply is the one setting's, never the caller's)
    assert set(brain_v2.NewRequest.model_fields) == {'id', 'message', 'origin', 'origin_ref',
                                                     'pictures', 'ask_reply', 'opened'}
    answer = {'question': str(uuid.uuid4()), 'rows': ['height'], 'pick': True, key: str(uuid.uuid4())}
    r = client.post(f'/brain/v2/chats/{uuid.uuid4()}/requests',
                    json={'id': str(uuid.uuid4()), 'message': 'Height', 'ask_reply': answer})
    assert r.status_code == 422 and trips == []


@pytest.mark.parametrize('day_from,day_to,ok', [
    ('2026-11-01', '2026-11-30', True), ('20261101', '2026-11-30', False), ('2026-11-1', '2026-11-30', False),
    ('2026-02-30', '2026-03-01', False), ('1999-12-31', '2000-01-01', False), ('2100-12-31', '2101-01-01', False),
    ('', '2026-11-30', False), ('infinity', '2026-11-30', False), ('2026-11-01', '２０２６-11-30', False)])
def test_stats_route_parses_dates(day_from, day_to, ok, monkeypatch):
    """Exactly YYYY-MM-DD, a real date, 2000 to 2100: `read` gets two date objects; anything
    else is 422 bad_range and no read."""
    got = []
    client = _mini_app(monkeypatch, read=lambda ws, a, b, client=None: got.append((a, b)) or {'rows': []})
    r = client.get('/brain/v2/stats', params={'from': day_from, 'to': day_to})
    if ok:
        assert r.status_code == 200 and got == [(date(2026, 11, 1), date(2026, 11, 30))]
        assert all(type(x) is date for x in got[0])
    else:
        assert r.status_code == 422 and r.json()['detail'] == 'bad_range' and got == []


def test_stats_route_database_22008_is_bad_range(monkeypatch):
    """The database's out-of-range date (22008) answers 422, never 500."""
    import services.brain.stats as stats_mod

    def read(ws, a, b, client=None):
        raise stats_mod.StatsRefused('bad_range')
    client = _mini_app(monkeypatch, read=read)
    assert client.get('/brain/v2/stats', params={'from': '2026-11-01', 'to': '2026-11-30'}).status_code == 422
