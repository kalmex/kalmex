"""The backend never reads, with a person's own token, a table the signed-in role may not read: workspace_members and
workspaces among them. Who is somebody in the business, and its name, come from the guarded functions every member may
call (kalmex_workspace_members, kalmex_list_workspaces) with the person's token; for a server's client (a background
job's, no signed-in person) the table is read with the server's own client, never with the client handed in and never
while a person's request is served. The fakes below refuse the table to a person's token (42501).

The scan of the whole backend runs in db/tests/test_browser_role_rights.py, with the rights of the built database. Here
planted mistakes prove that each of its rules can fail.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from services import business_context, supabase_client
from services.stated_facts import store

WS, ADMIN, MEMBER = 'ws-1', 'p-admin', 'p-member'


class Refused(Exception):
    """PostgREST's answer to a table the role holds no SELECT on."""
    code = '42501'


class Query:
    def __init__(self, rows=None, error=None):
        self.rows, self.error = rows, error

    def __getattr__(self, name):
        return lambda *a, **k: self

    def execute(self):
        if self.error:
            raise self.error
        return SimpleNamespace(data=self.rows)


class PersonClient:
    """A person's own token: the guarded functions answer, the two tables refuse."""

    def __init__(self, members=(), businesses=()):
        self.members, self.businesses = list(members), list(businesses)
        self.tables: list = []

    def table(self, name):
        self.tables.append(name)
        if name in ('workspace_members', 'workspaces'):
            return Query(error=Refused(f'permission denied for table {name}'))
        return Query([])

    def rpc(self, fn, params):
        if fn == 'kalmex_workspace_members' and params.get('p_workspace') == WS:
            return Query(self.members)
        if fn == 'kalmex_list_workspaces':
            return Query(self.businesses)
        raise Refused(f'{fn} refused')


class ServerClient:
    """A background job's client: no signed-in person, so the person-only functions refuse or list nothing; the
    service role reads the tables."""

    def __init__(self, role='admin', name='Bike shop'):
        self.role, self.name = role, name
        self.tables: list = []

    def table(self, name):
        self.tables.append(name)
        if name == 'workspace_members':
            return Query([{'role': self.role}])
        if name == 'workspaces':
            return Query([{'name': self.name}])
        return Query([])

    def rpc(self, fn, params):
        if fn == 'kalmex_list_workspaces':
            return Query([])
        raise Refused('sign in first')


TEAM = [{'user_id': 'p-owner', 'role': 'owner'}, {'user_id': ADMIN, 'role': 'admin'},
        {'user_id': MEMBER, 'role': 'member'}]


def test_the_viewer_of_a_persons_token_gets_the_role_from_the_team_list_never_from_the_table():
    client = PersonClient(members=TEAM)
    viewer = store.viewer(client, WS, ADMIN)
    assert viewer.role == 'admin' and viewer.manager
    assert store.viewer(client, WS, MEMBER).role == 'member'
    assert 'workspace_members' not in client.tables


def test_a_person_who_is_not_in_the_team_list_gets_the_least_access():
    assert store.viewer(PersonClient(members=TEAM), WS, 'p-left').role == 'member'


@pytest.fixture
def server(monkeypatch):
    """The server's own client (get_supabase() outside a request): a job's bound client inside a job."""
    own = ServerClient(role='admin', name='Bike shop')
    monkeypatch.setattr(supabase_client, 'in_request', lambda: False)
    with supabase_client.using_database(own):
        yield own


def test_a_background_jobs_viewer_reads_the_membership_with_the_servers_own_client(server):
    handed = ServerClient(role='member')
    assert store.viewer(handed, WS, ADMIN).role == 'admin'
    assert server.tables == ['workspace_members'] and handed.tables == []


def test_while_a_person_is_served_a_refused_team_list_never_reaches_the_service_key(server, monkeypatch):
    monkeypatch.setattr(supabase_client, 'in_request', lambda: True)
    client = PersonClient(members=TEAM)
    assert store.viewer(client, 'ws-other', ADMIN).role == 'member'     # the team list refuses: least access
    assert server.tables == [] and client.tables == []
    # the business's name is read by the one business context now, its rules unchanged
    assert business_context.read(PersonClient(), 'ws-1').name is None
    assert server.tables == []


def test_the_business_profile_of_a_persons_token_names_the_business_from_its_own_list():
    client = PersonClient(businesses=[{'id': 'ws-other', 'name': 'Another'}, {'id': WS, 'name': 'Bike shop'}])
    assert business_context.read(client, WS).name == 'Bike shop'
    assert 'workspaces' not in client.tables


def test_the_business_profile_of_a_background_job_reads_the_name_with_the_servers_own_client(server):
    handed = ServerClient(name='Another')
    assert business_context.read(handed, WS).name == 'Bike shop'
    # the Region row and the business profile are read with the client handed in (the job's bound one); only the name
    # falls back to the server's
    assert server.tables == ['workspaces'] and handed.tables == ['workspace_settings', 'kalmex_business_profile']


# ------------------------------------------------------------------ the whole backend

ROOT = Path(__file__).resolve().parents[2]
NL = chr(10)


def test_the_guard_sees_the_shape_of_the_metrics_fault(tmp_path):
    """Planted in a copy: a table of sources names workspace_members, and a person's request reads
    it through get_supabase() with the table taken from that table (not written at the read)."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from db.tools import person_reads
    from services.auth import route_rule
    (tmp_path / 'routers').mkdir()
    (tmp_path / 'services').mkdir()
    (tmp_path / 'services' / 'counts.py').write_text(NL.join([
        'from services.supabase_client import get_supabase',
        "SOURCES = {'team': 'workspace_members', 'chats': 'kalmex_chat_directory'}",
        'def read(metric, ws):',
        '    table = SOURCES[metric]',
        '    try:',
        "        return get_supabase().table(table).select('user_id', count='exact').execute().count",
        '    except Exception:',
        '        return None', '']), encoding='utf-8')
    (tmp_path / 'routers' / 'counts.py').write_text(NL.join([
        'from fastapi import APIRouter',
        'from services.counts import read',
        "router = APIRouter(prefix='/metrics')",
        "@router.get('/{metric_id}')",
        'def metric_value(metric_id: str):',
        "    return read(metric_id, 'ws')", '']), encoding='utf-8')
    limited, tables = {'workspace_members': set()}, {'workspace_members', 'kalmex_chat_directory'}
    reads, found = person_reads.scan(tmp_path, limited, tables, lambda m, p: route_rule(m, p)['kind'])
    assert [r.verdict for r in reads] == ['person'] and len(found) == 1 and 'workspace_members' in found[0], found


def _scan_planted(tmp_path, source):
    """person_reads over a one-file backend whose function `read(client)` is handed a client from a request."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from db.tools import person_reads
    from services.auth import route_rule
    (tmp_path / 'services').mkdir(parents=True)
    (tmp_path / 'services' / 'probe.py').write_text(NL.join(source + ['']), encoding='utf-8')
    limited, tables = {'workspace_members': set()}, {'workspace_members'}
    return person_reads.scan(tmp_path, limited, tables, lambda m, p: route_rule(m, p)['kind'])


def test_a_read_in_the_workers_own_client_branch_is_proven_and_a_persons_client_calling_it_is_not(tmp_path):
    """The scan decides from the code's own client test. A read that runs only where the client is
    the worker's WorkspaceBoundClient (an `if isinstance(...)` body, an early return on `not` that test, a function
    that is only that test) is the server's. The same read with the test removed (the planted fault: a person's
    client reaches it) is a finding, and so is a test on another name or a client assigned again after the test."""
    head = ['from services.background.job_client import WorkspaceBoundClient', 'def worker_scope(c):',
            '    return isinstance(c, WorkspaceBoundClient)']
    read = "client.table('workspace_members').select('role').execute()"
    proven = {
        'if': head + ['def read(client):', '    if isinstance(client, WorkspaceBoundClient):', f'        return {read}'],
        'predicate': head + ['def read(client):', '    if worker_scope(client):', f'        return {read}'],
        'early return': head + ['def read(client, own):', '    if not own or not isinstance(client, WorkspaceBoundClient):',
                                '        return own', f'    return {read}'],
        'else': head + ['def read(client):', '    if not worker_scope(client):', '        return None', '    else:',
                        f'        return {read}'],
    }
    for name, source in proven.items():
        reads, found = _scan_planted(tmp_path / name, source)
        assert [r.verdict for r in reads] == ['server'] and not found, (name, found)
    planted = {
        'test removed': head + ['def read(client):', f'    return {read}'],
        'other name': head + ['def read(client, other):', '    if isinstance(other, WorkspaceBoundClient):',
                              f'        return {read}'],
        'wrong branch': head + ['def read(client):', '    if isinstance(client, WorkspaceBoundClient):',
                                '        return None', f'    return {read}'],
        'assigned again': head + ['from services.supabase_client import get_supabase', 'def read(client):',
                                  '    if isinstance(client, WorkspaceBoundClient):', '        client = get_supabase()',
                                  f'        return {read}'],
    }
    for name, source in planted.items():
        reads, found = _scan_planted(tmp_path / ('p ' + name), source)
        assert [r.verdict for r in reads] == ['person'] and len(found) == 1, (name, found)


def test_the_dispatchers_demand_probe_refuses_a_persons_request():
    """Workspaces_with_due_chats reads kalmex_chat_trash across businesses for the dispatcher. Inside a
    person's request it raises before any read, so the scan's proof (`if in_request(): raise` before get_supabase())
    is a fact at run time, not a comment."""
    import asyncio
    from services import chat_memory
    token = supabase_client._request_access.set(SimpleNamespace(client=lambda: pytest.fail('a client was made')))
    try:
        with pytest.raises(RuntimeError, match="dispatcher's"):
            asyncio.run(chat_memory.workspaces_with_due_chats(['ws-1']))
    finally:
        supabase_client._request_access.reset(token)


def test_the_no_request_proof_follows_a_client_held_in_a_name(tmp_path):
    """`db = get_supabase()` after `if in_request(): raise` is the server's; the same read without the
    refusal, or with the refusal after the read, is a finding."""
    head = ['from services.supabase_client import get_supabase, in_request']
    read = "    return db.table('workspace_members').select('role').execute()"
    guard = ['    if in_request():', '        raise RuntimeError("no")']
    cases = {
        'guarded': (head + ['def read():'] + guard + ['    db = get_supabase()', read], 'server'),
        'no refusal': (head + ['def read():', '    db = get_supabase()', read], 'person'),
        'refusal after': (head + ['def read():', '    db = get_supabase()', read] + guard, 'person'),
        'name from elsewhere': (head + ['def read(db):'] + guard + [read], 'person'),
    }
    for name, (source, verdict) in cases.items():
        reads, found = _scan_planted(tmp_path / name, source)
        assert [r.verdict for r in reads] == [verdict] and bool(found) == (verdict == 'person'), (name, found)
