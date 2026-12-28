from __future__ import annotations

import json
from pathlib import Path

import pytest

from services.registry import look, reads

ROOT = Path(__file__).resolve().parents[2]


def test_deck_catalog_tracks_registry_metadata(monkeypatch):
    from copy import deepcopy
    from services.metrics_catalog import catalog

    stores = deepcopy(look.registry())
    monkeypatch.setattr(look, 'registry', lambda: stores)
    before = {row['id']: row for row in catalog()}
    assert before['jobs.finished'] == {
        'id': 'jobs.finished', 'source': 'jobs', 'record': 'work.items', 'live': True,
        'states': stores['items']['work.items']['states']['finished'],
    }
    assert before['messages.today']['record'] == 'chats.requests' and before['messages.today']['live']
    assert before['connections.connected']['record'] == 'connections.accounts'
    assert not before['connections.connected']['live']
    assert before['calendar.count']['record'] is None

    stores['items']['work.items']['states']['finished'] = ['done']
    del stores['items']['work.items']['live']
    connection = stores['items'].pop('connections.accounts')
    connection['live'] = {'audience': 'person'}
    stores['items']['connections.changed'] = connection
    after = {row['id']: row for row in catalog()}
    assert after['jobs.finished']['states'] == ['done'] and not after['jobs.finished']['live']
    assert after['connections.connected']['record'] == 'connections.changed'
    assert after['connections.connected']['live']


# ------------------------------------------------------------------ the route

def test_the_background_route_is_the_one_read_of_work_with_the_person(monkeypatch):
    import asyncio
    from routers import background
    from services import auth
    seen = {}

    def fake(client, ws, op, **kw):
        seen.update(client=client, ws=ws, op=op, **kw)
        return {'items': [], 'running': 0, 'cut': False, 'scope': 'readable'}
    monkeypatch.setattr(reads, 'work_items', fake)
    monkeypatch.setattr(background, 'get_supabase', lambda: 'the-persons-client')
    monkeypatch.setattr(background, 'principal', lambda: auth.Principal(person_id='p-9', access_token='t'))
    got = asyncio.run(background.jobs(user_id='ws-9'))
    assert got['running'] == 0 and seen == {'client': 'the-persons-client', 'ws': 'ws-9', 'op': 'screen',
                                            'person': 'p-9'}


# ------------------------------------------------------------------ the guards of the work department

@pytest.mark.needs_source('tools/guards/old-code.json')
def test_the_work_departments_guards_pass_on_the_repository():
    """G2 (and its routes), G3, G4 (with `not_read`), G6, G10 and G15 on the repository: a planted mistake of the
    slice's list fails one of them here (db/tools/registry_work_mutations.py)."""
    from services.registry import guard
    r = guard.load()
    assert guard.g2(r) + guard.g2_routes(r) + guard.g3(r) + guard.g4(r) + guard.g6() + guard.g10(r) + guard.g15(r) == []
def test_replayed_work_answer_keeps_only_ledger_amounts_visible():
    from services.brain.record import _public_work_answer

    legacy = {'written_by': 'work', 'kind': 'stopped', 'cost_usd': 0.49,
              'text': 'Cancelled. Nothing ran. Planning cost 0.49 USD.',
              'notes': [{'key': 'work.answer.plan_cancelled', 'usd': 0.49, 'hours': 24}]}
    settled = {**legacy, 'cost_usd': 0.25, 'text': 'Cancelled. Nothing ran. Planning cost 0.25 USD.',
               'notes': [{**legacy['notes'][0], 'usd': 0.25, 'source': 'settled_ledger'}]}
    public = _public_work_answer(legacy)
    assert public['text'] == 'Cancelled. Nothing ran.'
    assert public['notes'] == [{'key': 'work.answer.plan_cancelled', 'hours': 24}]
    assert 'cost_usd' not in public
    public = _public_work_answer(settled)
    assert public['text'] == settled['text'] and public['notes'] == settled['notes']
    assert 'cost_usd' not in public


def test_deck_instagram_describes_an_unoffered_source():
    from services.metrics_catalog import read

    got = read('ig.followers.daily', 'workspace')
    assert got['state'] == 'not_connected' and got['offered'] is False
    assert 'value' not in got


def test_start_config_and_refusal(monkeypatch, tmp_path):
    from routers import saved_decks as route
    from services import saved_decks
    import json

    saved_decks.start.cache_clear()
    try:
        monkeypatch.setattr(saved_decks, '__file__', str(tmp_path / 'saved_decks.py'))
        (tmp_path / 'deck_start.json').write_text(json.dumps({'schema': 0, 'widgets': []}), encoding='utf-8')
        with pytest.raises(ValueError, match='deck_shape'):
            saved_decks.start()
    finally:
        saved_decks.start.cache_clear()

    refusal = route.Refused(503, 'deck_unavailable', '')

    def fail(name, args):
        if name == 'kalmex_deck_open':
            return {'revision': 0, 'id': 'deck'}
        raise refusal

    monkeypatch.setattr(route, 'rpc', fail)
    monkeypatch.setattr(route, 'start', lambda: {'schema': 1, 'widgets': []})
    with pytest.raises(route.Refused) as rejected:
        route.open_main('workspace')
    assert rejected.value is refusal


def test_saved_open_never_reads_or_saves_the_starter(monkeypatch):
    from routers import saved_decks as route

    saved = {'revision': 12, 'id': 'deck', 'layout': {'schema': 1, 'widgets': []}}

    def open_only(name, args):
        assert name == 'kalmex_deck_open'
        assert args == {'p_user': 'workspace'}
        return saved

    def unexpected_start():
        pytest.fail('A saved deck must never attempt seeding')

    monkeypatch.setattr(route, 'rpc', open_only)
    monkeypatch.setattr(route, 'start', unexpected_start)
    assert route.open_main('workspace') == {**saved, 'sizes': route.sizes(), 'grid': route.grid()}


def test_deck_sizes_one_table_for_the_editor_and_every_save():
    """Fix round 2: a size the table does not offer (the card's actions row would not fit beside its least content) is
    refused on save, every size it offers is accepted, the starting deck obeys it, and the deck answers carry it."""
    from routers import saved_decks as route
    from services import saved_decks

    table = saved_decks.sizes()
    assert tuple(table) == saved_decks.KINDS
    card = {'id': 'a', 'metric': 'jobs.waiting', 'x': 0, 'y': 0, 'tone': 'default'}
    offered = refused = 0
    for kind in saved_decks.KINDS:
        for h in range(1, 13):
            least = saved_decks.narrowest(kind, h)
            for w in range(1, 13):
                layout = {'schema': 1, 'widgets': [{**card, 'kind': kind, 'w': w, 'h': h}]}
                if least is not None and w >= least:
                    assert saved_decks.validate(layout) is layout
                    offered += 1
                else:
                    with pytest.raises(ValueError, match='deck_size'):
                        saved_decks.validate(layout)
                    refused += 1
    assert offered and refused
    for w in saved_decks.start()['widgets']:
        assert w['w'] >= saved_decks.narrowest(w['kind'], w['h'])
    assert route.answer({'id': 'deck'}) == {'id': 'deck', 'sizes': table, 'grid': saved_decks.grid()}


def test_deck_sizes_table_is_refused_when_broken(monkeypatch, tmp_path):
    from services import saved_decks
    import json

    good = {'twelve_from': 1200, 'column': 296}
    kinds = {k: {'2': 2} for k in saved_decks.KINDS}
    saved_decks.table.cache_clear()
    try:
        monkeypatch.setattr(saved_decks, '__file__', str(tmp_path / 'saved_decks.py'))
        for broken in ({'schema': 1, 'grid': good, 'kinds': {'number': {'1': 2}}},
                       {'schema': 1, 'grid': good, 'kinds': {k: {'0': 1} for k in saved_decks.KINDS}},
                       {'schema': 1, 'grid': good, 'kinds': {k: {'1': 13} for k in saved_decks.KINDS}},
                       {'schema': 1, 'grid': good, 'kinds': {k: {} for k in saved_decks.KINDS}},
                       {'schema': 1, 'kinds': kinds},
                       {'schema': 1, 'grid': {'twelve_from': 1200}, 'kinds': kinds},
                       {'schema': 1, 'grid': {'twelve_from': 100, 'column': 296}, 'kinds': kinds},
                       {'schema': 1, 'grid': {'twelve_from': 1200, 'column': 90}, 'kinds': kinds},
                       {'schema': 1, 'grid': {'twelve_from': '1200', 'column': 296}, 'kinds': kinds}):
            (tmp_path / 'deck_sizes.json').write_text(json.dumps(broken), encoding='utf-8')
            saved_decks.table.cache_clear()
            with pytest.raises(ValueError, match='deck_sizes'):
                saved_decks.sizes()
    finally:
        saved_decks.table.cache_clear()


# HOME-SCREEN M4: the backend half of "one table for the editor and every save" proven on fixed answers. The cases are
# written by hand (tests/fixtures/deck_size_cases.json) and the editor's test reads the same file, so a rule that
# drifts on either side (a narrowest width that ignores the height, an off-by-one) fails here or there.
DECK_SIZE_CASES = json.loads((Path(__file__).parent / 'fixtures' / 'deck_size_cases.json').read_text(encoding='utf-8'))['cases']


def deck_card(kind, w, h):
    return {'schema': 1, 'widgets': [{'id': 'a', 'kind': kind, 'metric': 'jobs.waiting', 'x': 0, 'y': 0, 'w': w, 'h': h,
                                      'tone': 'default'}]}


def test_deck_sizes_fixed_answers_for_every_save():
    from services import saved_decks

    assert len(DECK_SIZE_CASES) >= 100 and {c[0] for c in DECK_SIZE_CASES} == set(saved_decks.KINDS)
    assert any(c[3] for c in DECK_SIZE_CASES) and any(not c[3] for c in DECK_SIZE_CASES)
    for kind, w, h, offered in DECK_SIZE_CASES:
        layout = deck_card(kind, w, h)
        if offered:
            assert saved_decks.validate(layout) is layout, (kind, w, h)
        else:
            with pytest.raises(ValueError, match='deck_size'):
                saved_decks.validate(layout)


class DeckRows:
    """The person's own client over one deck: its row and its versions (what the route reads before a restore or an undo)."""

    def __init__(self, revision, head, versions):
        self.deck = {'id': 'deck', 'revision': revision, 'head': head}
        self.versions = versions

    def table(self, name):
        rows = [self.deck] if name == 'kalmex_decks' else [{'number': n, **v} for n, v in self.versions.items()]
        return DeckQuery(rows)


class DeckQuery:
    def __init__(self, rows):
        self.rows = rows

    def select(self, *_):
        return self

    def eq(self, column, value):
        if column in ('user_id', 'deck_id', 'id'):
            return self
        return DeckQuery([r for r in self.rows if r.get(column) == value])

    def execute(self):
        return type('Answer', (), {'data': self.rows})()


@pytest.fixture
def deck_route(monkeypatch):
    """The deck routes as the app serves them (the refusal bodies included), with the database stand-ins given."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from starlette.exceptions import HTTPException as StarletteHTTPException
    from routers import saved_decks as route
    from services.refusals import refusal_response

    app = FastAPI()
    app.add_exception_handler(StarletteHTTPException, refusal_response)
    app.include_router(route.router)
    app.dependency_overrides[route.current_user] = lambda: 'workspace'
    calls = []

    def rpc(name, args):
        calls.append((name, args))
        return {'id': 'deck', 'revision': args['p_expected'] + 1, 'head': 9, 'layout': args['p_layout']}

    monkeypatch.setattr(route, 'rpc', rpc)

    def given(client):
        monkeypatch.setattr(route, 'get_supabase', lambda: client)
    return TestClient(app), calls, given


def test_deck_save_route_refuses_every_size_the_table_does_not_offer(deck_route):
    client, calls, _ = deck_route
    for kind, w, h, offered in DECK_SIZE_CASES:
        r = client.post('/decks/deck/changes', json={'operation': 'save', 'expected_revision': 3, 'layout': deck_card(kind, w, h)})
        if offered:
            assert r.status_code == 200 and r.json()['layout'] == deck_card(kind, w, h), (kind, w, h, r.text)
        else:
            assert r.status_code == 422 and r.json()['code'] == 'request_invalid', (kind, w, h, r.text)
    assert len(calls) == sum(1 for c in DECK_SIZE_CASES if c[3])


def test_deck_restore_and_undo_go_through_the_same_table(deck_route):
    """HOME-SCREEN M3: a version saved before the table (or before it changed) never comes back through a restore or an
    undo: the route refuses it plainly (deck_version_size) and the database is not asked; a version the table offers
    comes back; a stale revision is refused before anything is read as the version to bring back."""
    client, calls, given = deck_route
    undersized, fine = deck_card('number', 2, 1), deck_card('number', 4, 1)
    given(DeckRows(revision=5, head=4, versions={2: {'parent': None, 'layout': undersized}, 3: {'parent': 2, 'layout': fine},
                                                 4: {'parent': 2, 'layout': fine}}))
    r = client.post('/decks/deck/changes', json={'operation': 'restore', 'expected_revision': 5, 'version': 2})
    assert r.status_code == 422 and r.json()['code'] == 'deck_version_size', r.text
    r = client.post('/decks/deck/changes', json={'operation': 'undo', 'expected_revision': 5})
    assert r.status_code == 422 and r.json()['code'] == 'deck_version_size', r.text
    assert calls == []
    r = client.post('/decks/deck/changes', json={'operation': 'restore', 'expected_revision': 5, 'version': 3})
    assert r.status_code == 200 and calls[-1][1]['p_operation'] == 'restore' and calls[-1][1]['p_version'] == 3
    r = client.post('/decks/deck/changes', json={'operation': 'restore', 'expected_revision': 4, 'version': 3})
    assert r.status_code == 409 and r.json()['code'] == 'request_conflict', r.text
    # nothing to bring back (no such version, nothing to undo): the database says why, as before
    given(DeckRows(revision=1, head=0, versions={0: {'parent': None, 'layout': fine}}))
    r = client.post('/decks/deck/changes', json={'operation': 'undo', 'expected_revision': 1})
    assert r.status_code == 200 and calls[-1][1]['p_operation'] == 'undo'
    assert len(calls) == 2


@pytest.mark.parametrize('sqlstate,message,status,code', [
    ('PT404', 'deck_disabled', 404, 'deck_disabled'),
    ('PT422', 'deck_version_size', 422, 'deck_version_size'),
    ('PT404', 'deck_not_found', 404, 'not_found'),
    ('PT422', 'deck_size', 422, 'request_invalid'),
    ('PT409', 'deck_conflict', 409, 'request_conflict'),
    ('42501', 'permission denied', 403, 'role_required'),
    ('XX000', 'internal error', 503, 'deck_unavailable'),
])
def test_deck_rpc_only_preserves_known_refusal_codes(monkeypatch, sqlstate, message, status, code):
    from routers import saved_decks as route

    class FailedRPC:
        def rpc(self, name, args):
            return self

        def execute(self):
            raise route.APIError({'code': sqlstate, 'message': message})

    monkeypatch.setattr(route, 'get_supabase', FailedRPC)
    with pytest.raises(route.Refused) as refused:
        route.rpc('kalmex_deck_change', {})
    assert (refused.value.status_code, refused.value.code) == (status, code)


def test_job_list_and_counts_share_the_person_and_cost(monkeypatch):
    from services import auth
    from services.mind import jobs
    from types import SimpleNamespace
    monkeypatch.setattr(auth, 'principal', lambda: SimpleNamespace(person_id='mine'))

    def on_screen(client, workspace, person, states, limit):
        assert (client, workspace, person) == ('client', 'business', 'mine')
        return {'counts': {'waiting_approval': 1, 'running': 50, 'done': 2},
                'rows': [{'job': 'card', 'state': 'waiting_approval', 'cost_usd': 0.25}] if limit else []}

    monkeypatch.setattr(jobs, 'on_screen', on_screen)
    got = reads.work_items('client', 'business', 'screen', person='mine')
    assert got['running'] == 51 and got['waiting_approval'] == 1 and got['cut']
    assert got['items'][0]['cost_usd'] == 0.25
    for group, count in [('working', 50), ('waiting', 1), ('finished', 2)]:
        assert reads.work_items('client', 'business', 'total', filter={'state': group})['count'] == count


def test_work_screen_never_reports_zero_when_the_database_is_away(monkeypatch):
    import httpx
    from services.mind import jobs

    def unavailable(*args, **kwargs):
        raise httpx.ReadTimeout('offline')

    monkeypatch.setattr(jobs, 'on_screen', unavailable)
    assert reads.work_items(None, 'business', 'screen', person='mine') == {'unavailable': ['items']}
