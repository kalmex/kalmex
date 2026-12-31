"""The basic local model against the real backend, PostgREST and a migration-built database (db/tests/appstack.py),
with a fake OpenAI-compatible server on 127.0.0.1 (backend/tests/local_model_fake.py) in place of a model on the
owner's computer. Nothing is downloaded and nothing leaves the machine.

1. an owner detects the server, saves the address and a model and tests it, streamed; the call is one row of the
   real usage ledger: provider 'local', the model, the feature, units, cost 0, basis measured. No kind of work runs
   on a local model through a job type (replies on a local model wait for Kalmex's format check), so Test is the one
   call a local model gets;
2. the ledger down (its reservation function refused): nothing is sent to the server;
3. without KALMEX_SELF_HOSTED_LOCAL_MODELS every local address is refused (detect, save, test, run) and the
   jobs table refuses the model; a public address is refused even with it; a cloud model is refused;
4. a member of the business can neither see nor change the block (403 on every local route, before the route)
   and the picker shows them no address;
5. another business: B's owner changing B's local model leaves A's settings untouched, and B naming A through the
   API is refused.
A computer serves only the person who set it up: 9. every other role, through the API
and straight on the database with their own token, cannot read, test, change or use the owner's local model, and
their requests run on the normal route as if no local model existed; 10. the new table's migration under the guard.
"""
from __future__ import annotations

import psycopg
import pytest

def LocalModelFake(**kw):
    from tests.local_model_fake import LocalModelFake as Fake     # backend/tests, on the path once the stack runs
    return Fake(**kw)

pytestmark = pytest.mark.isolation
# the routes only owners and admins reach (reading and removing one's own is every member's)
LOCAL_ROUTES = [('PUT', '/ai/local/key', {'key': 'k'}), ('PUT', '/ai/local', {'address': 'http://127.0.0.1:9/v1'}),
                ('POST', '/ai/local/detect', {'address': 'http://127.0.0.1:9/v1'}),
                ('POST', '/ai/local/test', None)]


@pytest.fixture
def self_hosted(monkeypatch):
    monkeypatch.setenv('KALMEX_SELF_HOSTED_LOCAL_MODELS', '1')


@pytest.fixture(scope='module')
def world(app_stack):
    s = app_stack
    owner_a, wa = s.owner_with_workspace('Local model business A')
    owner_b, wb = s.owner_with_workspace('Local model business B')
    member, admin2, outsider = s.sign_up(), s.sign_up(), s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s), (%s, %s, %s)',
                  (wa, member.user_id, 'member', wa, admin2.user_id, 'admin'))
    return {'s': s, 'a': owner_a, 'wa': wa, 'b': owner_b, 'wb': wb, 'member': member, 'admin2': admin2,
            'outsider': outsider}


def ledger_rows(s, ws) -> list[dict]:
    with psycopg.connect(s.stack.dsn()) as c:
        c.row_factory = psycopg.rows.dict_row
        return c.execute("select provider, model, feature, status, cost_usd, basis, units, optional "
                         "from public.kalmex_usage_ledger where user_id = %s and provider = 'local' order by reserved_at, id",
                         (ws,)).fetchall()


def local_rows(s, ws) -> list:
    """Every person's local model row of one business, read as the database owner (the test's own view)."""
    with psycopg.connect(s.stack.dsn()) as c:
        return [tuple(r) for r in c.execute('select person_id::text, address, model, jobs from public.kalmex_local_models '
                                            'where user_id = %s order by person_id', (ws,)).fetchall()]


def connections_of(s, ws) -> dict:
    with psycopg.connect(s.stack.dsn()) as c:
        row = c.execute('select connections from public.workspace_settings where user_id = %s', (ws,)).fetchone()
    return dict((row or [{}])[0] or {})


def test_1_detect_save_test_and_run_with_one_ledger_row_per_call(world, self_hosted):
    s, owner, ws = world['s'], world['a'], world['wa']
    with LocalModelFake() as fake:
        r = s.call('GET', '/ai/local', owner.token, ws)
        assert r.status_code == 200 and r.json()['default_address'] == 'http://127.0.0.1:11434/v1', r.text
        r = s.call('POST', '/ai/local/detect', owner.token, ws, json={'address': fake.base_url})
        found = r.json()
        assert r.status_code == 200 and found['state'] == 'found' and found['runtime'] == 'Ollama', r.text
        assert [m['id'] for m in found['models']] == ['local:mistral:latest', 'local:qwen3:8b']
        r = s.call('PUT', '/ai/local', owner.token, ws, json={'address': fake.base_url, 'model': 'local:qwen3:8b'})
        assert r.status_code == 200 and r.json()['model'] == 'local:qwen3:8b', r.text
        assert local_rows(s, ws) == [(owner.user_id, fake.base_url, 'qwen3:8b', [])]       # the owner's own row
        assert 'LOCAL_MODEL_URL' not in connections_of(s, ws) and fake.base_url not in str(connections_of(s, ws))
        r = s.call('POST', '/ai/local/test', owner.token, ws)
        assert r.status_code == 200, r.text
        assert r.json()['reply'] == 'Two plus two is four.' and r.json()['first_word_seconds'] >= 0
        view = s.call('GET', '/ai/models', owner.token, ws).json()
        assert [m['id'] for m in view['local_models']] == ['local:qwen3:8b']
        # no job type puts it to work any more: the old routes are gone
        sent = len(fake.chats)
        r = s.call('PUT', '/ai/job-types/writing', owner.token, ws, json={'model': 'local:qwen3:8b'})
        assert r.status_code in (404, 405), r.text
        r = s.call('POST', '/ai/run', owner.token, ws, json={'job_type': 'writing', 'prompt': 'Say hello.'})
        assert r.status_code in (404, 405), r.text
        assert len(fake.chats) == sent and all(c['stream'] for c in fake.chats)
        assert local_rows(s, ws)[0][3] == []
        # the one model setting's view: a local model is never a choice before Kalmex's check
        view = s.call('GET', '/models', owner.token, ws).json()
        assert all(not m['id'].startswith('local:') for m in view['models'])
        assert all(not m.startswith('local:') for k in view['kinds'] for m in k['rows'])
    rows = ledger_rows(s, ws)
    assert len(rows) == 1, rows                     # the test
    for row in rows:
        assert (row['provider'], row['model'], row['status'], float(row['cost_usd']), row['basis']) == (
            'local', 'qwen3:8b', 'settled', 0.0, 'measured'), row
        assert row['units']['input_tokens'] == 21 and row['units']['output_tokens'] == 7 and row['optional'] is False
    assert [r['feature'] for r in rows] == ['local_model_test']


def test_2_the_ledger_down_means_nothing_is_sent(world, self_hosted, monkeypatch):
    s, owner, ws = world['s'], world['a'], world['wa']
    from services.usage import ledger

    def down(name, params):
        if name == 'reserve_kalmex_usage':
            raise RuntimeError('the ledger is down')
        return original(name, params)
    original = ledger._rpc
    monkeypatch.setattr(ledger, '_rpc', down)
    before = len(ledger_rows(s, ws))
    with LocalModelFake() as fake:
        s.call('PUT', '/ai/local', owner.token, ws, json={'address': fake.base_url, 'model': 'local:qwen3:8b'})
        r = s.call('POST', '/ai/local/test', owner.token, ws)
        assert r.status_code == 503 and r.json()['code'] == 'ledger_unavailable', r.text
        assert fake.chats == []
    assert len(ledger_rows(s, ws)) == before


@pytest.mark.parametrize('address', ['http://127.0.0.1:11434/v1', 'http://localhost:11434/v1', 'http://10.0.0.5/v1',
                                     'http://192.168.1.20:8080/v1', 'http://[::1]:11434/v1'])
def test_3_without_the_self_hosted_setting_every_local_address_is_refused(world, address, monkeypatch):
    monkeypatch.delenv('KALMEX_SELF_HOSTED_LOCAL_MODELS', raising=False)
    s, owner, ws = world['s'], world['a'], world['wa']
    before = local_rows(s, ws)
    r = s.call('POST', '/ai/local/detect', owner.token, ws, json={'address': address})
    assert r.status_code == 200 and r.json()['state'] == 'refused' and r.json()['code'] == 'not_self_hosted', r.text
    r = s.call('PUT', '/ai/local', owner.token, ws, json={'address': address})
    assert r.status_code == 409 and r.json()['code'] == 'not_self_hosted', r.text
    r = s.call('POST', '/ai/local/test', owner.token, ws)            # a saved model is not used, and none may be saved
    assert r.status_code == 409 and r.json()['code'] in ('not_self_hosted', 'not_set_up'), r.text
    assert local_rows(s, ws) == before


def test_3b_public_and_cloud_are_refused(world, self_hosted):
    s, owner, ws = world['s'], world['a'], world['wa']
    for address in ('http://8.8.8.8/v1', 'http://169.254.169.254/v1', 'http://metadata.google.internal/v1'):
        r = s.call('PUT', '/ai/local', owner.token, ws, json={'address': address})
        assert r.status_code == 409, (address, r.text)
        r = s.call('POST', '/ai/local/detect', owner.token, ws, json={'address': address})
        assert r.json()['state'] == 'refused', (address, r.text)
    with LocalModelFake() as fake:
        r = s.call('PUT', '/ai/local', owner.token, ws, json={'address': fake.base_url, 'model': 'local:gpt-oss:120b-cloud'})
        assert r.status_code == 409 and r.json()['code'] == 'cloud', r.text
        r = s.call('PUT', '/ai/local', owner.token, ws, json={'address': fake.base_url, 'model': 'local:not-there:1b'})
        assert r.status_code == 409 and r.json()['code'] == 'not_on_this_computer', r.text
        assert fake.chats == []


def test_4_a_member_can_neither_see_nor_change_the_block(world, self_hosted):
    s, member, ws = world['s'], world['member'], world['wa']
    before = local_rows(s, ws)
    with LocalModelFake() as fake:
        for method, path, body in LOCAL_ROUTES:
            if body and 'address' in body:
                body = {**body, 'address': fake.base_url}
            r = s.call(method, path, member.token, ws, **({'json': body} if body else {}))
            assert r.status_code == 403, (method, path, r.status_code, r.text[:200])
        assert fake.chats == [] and fake.gets == []
    view = s.call('GET', '/ai/models', member.token, ws).json()
    assert view['can_change'] is False and 'LOCAL_MODEL_URL' not in str(view) and '127.0.0.1' not in str(view)
    assert view['local_saved'] is False                     # the block stays hidden for a member without a row
    own = s.call('GET', '/ai/local', member.token, ws)      # their own, empty: never anyone else's
    assert own.status_code == 200 and own.json()['saved'] is False and own.json()['address'] == '', own.text
    assert local_rows(s, ws) == before


def test_5_another_business_is_untouched(world, self_hosted):
    s, wa, wb = world['s'], world['wa'], world['wb']
    a_before = local_rows(s, wa)
    with LocalModelFake(models=['mistral:latest']) as fake:
        r = s.call('PUT', '/ai/local', world['b'].token, wb, json={'address': fake.base_url, 'model': 'local:mistral:latest'})
        assert r.status_code == 200, r.text
        for method, path, body in LOCAL_ROUTES:          # B's owner naming A's business
            r = s.call(method, path, world['b'].token, wa, **({'json': body} if body else {}))
            assert r.status_code in (403, 404), (method, path, r.status_code)
    assert local_rows(s, wa) == a_before
    assert [r[2] for r in local_rows(s, wb)] == ['mistral:latest']
    b_view = s.call('GET', '/ai/local', world['b'].token, wb).json()
    assert b_view['model'] == 'local:mistral:latest' and b_view['address'] == fake.base_url
    a_view = s.call('GET', '/ai/local', world['a'].token, wa).json()
    assert a_view['model'] == 'local:qwen3:8b'


# ------------------------------------------------------------------ model settings and the card

@pytest.mark.needs_source('tools/release/migration_guard.py')
@pytest.mark.parametrize('released', [False, True])
def test_8_the_migration_guard_on_the_request_log_widening(cluster, monkeypatch, released):
    """Before the first release: an advisory baseline finding. After it: a review-kind finding ("only adds allowed
    text choices"), held for the owner because the list of releases names the file; the repository check passes it, a
    deploy refuses it until the file carries its reviewed mark."""
    import uuid
    from pathlib import Path
    from tools.release import migration_guard as guard
    folder = Path(__file__).resolve().parents[2] / 'supabase' / 'migrations'
    mine = folder / '20261122140000_request_log_local_provider.sql'
    before = sorted(p for p in folder.glob('*.sql') if p.name < mine.name)
    monkeypatch.setattr(guard.first_release, 'read', lambda: {'migrations': {}} if released else None)
    name = 'guard_' + uuid.uuid4().hex[:10]
    cluster.create_db(name)
    try:
        results = guard.check_sequence(cluster.dsn(name), before, [mine])
    finally:
        cluster.drop_db(name)
    res = results[0]
    assert not res.failed, res.problems
    assert [p for p in res.problems if 'only adds allowed text choices' in p], res.problems
    assert all(p.startswith(guard.REVIEW) for p in res.problems), res.problems     # nothing removed or narrowed
    assert res.held and not res.reviewed
    lines = []
    assert guard.report(results, log=lines.append, held_ok=True)
    assert guard.report(results, log=lambda *_: None, held_ok=False) is (not released)   # a deploy refuses it after
    assert any('BASELINE' in line for line in lines) is (not released)


# ------------------------------------------------------------------ a computer serves only the person who set it up

def rest(s, method, path, token=None, **kw):
    """PostgREST straight, with a person's own token (or none: signed out)."""
    import httpx
    headers = {'apikey': s.stack.anon_key, 'Content-Type': 'application/json', 'Prefer': 'return=representation'}
    if token:
        headers['Authorization'] = f'Bearer {token}'
    return httpx.request(method, f'{s.stack.url}/rest/v1/{path}', headers=headers, timeout=30, **kw)


def test_9_only_the_person_who_set_it_up(world, self_hosted):
    """The rule for every other role: the second admin, a member, the owner of another business, a person of no
    business and a signed-out caller. Through the API and straight on the database with their own token."""
    from db.tests.ai_router_fakes import FakeProviders
    s, owner, ws = world['s'], world['a'], world['wa']
    keys = {'ANTHROPIC_API_KEY': 'fake-anthropic-key-for-tests'}
    assert s.call('PUT', '/workspace/connections', owner.token, ws, json={'values': keys}).status_code == 200
    providers = FakeProviders()
    with LocalModelFake() as fake, providers.installed():
        r = s.call('PUT', '/ai/local', owner.token, ws, json={'address': fake.base_url, 'model': 'local:qwen3:8b'})
        assert r.status_code == 200, r.text
        owner_row = [x for x in local_rows(s, ws) if x[0] == owner.user_id]
        assert owner_row == [(owner.user_id, fake.base_url, 'qwen3:8b', [])], owner_row

        # the owner's own Test runs on their computer
        n = len(fake.chats)
        r = s.call('POST', '/ai/local/test', owner.token, ws)
        assert r.status_code == 200 and len(fake.chats) == n + 1, r.text

        for name in ('admin2', 'member'):
            who = world[name]
            n = len(fake.chats)
            view = s.call('GET', '/ai/models', who.token, ws)
            assert view.status_code == 200 and fake.base_url not in view.text, name
            assert view.json()['local_models'] == [], name
            mode = s.call('GET', '/models', who.token, ws)
            assert mode.status_code == 200 and fake.base_url not in mode.text and 'local:' not in mode.text, name
            assert len(fake.chats) == n, (name, 'served by the computer of the owner')

        # the second admin: their own empty block, no Test of the owner's model, cannot overwrite it
        admin2 = world['admin2']
        r = s.call('GET', '/ai/local', admin2.token, ws)
        assert r.status_code == 200 and r.json()['address'] == '' and r.json()['model'] == '', r.text
        assert fake.base_url not in r.text
        n = len(fake.chats)
        r = s.call('POST', '/ai/local/test', admin2.token, ws)
        assert r.status_code == 409 and r.json()['code'] == 'not_set_up' and len(fake.chats) == n, r.text
        r = s.call('PUT', '/ai/local', admin2.token, ws, json={'address': fake.base_url, 'model': 'local:mistral:latest'})
        assert r.status_code == 200, r.text                     # their own row, beside the owner's
        rows = {x[0]: x[1:] for x in local_rows(s, ws)}
        assert rows[owner.user_id] == (fake.base_url, 'qwen3:8b', [])
        assert rows[admin2.user_id] == (fake.base_url, 'mistral:latest', [])

        # the member: 403 on every local route, before the route
        for method, path, body in LOCAL_ROUTES:
            r = s.call(method, path, world['member'].token, ws, **({'json': body} if body else {}))
            assert r.status_code == 403, (method, path, r.status_code)
        # the owner of another business and a person of no business, naming A; then signed out
        for name in ('b', 'outsider'):
            for method, path, body in LOCAL_ROUTES:
                r = s.call(method, path, world[name].token, ws, **({'json': body} if body else {}))
                assert r.status_code in (403, 404), (name, method, path, r.status_code)
        for method, path, body in LOCAL_ROUTES:
            r = s.call(method, path, None, ws, **({'json': body} if body else {}))
            assert r.status_code == 401, (method, path, r.status_code)

    # straight on the database, each with their own token
    q = f'kalmex_local_models?select=person_id,address,model,jobs&user_id=eq.{ws}'
    r = rest(s, 'GET', q, owner.token)
    assert r.status_code == 200 and [x['person_id'] for x in r.json()] == [owner.user_id], r.text
    target = f'kalmex_local_models?user_id=eq.{ws}&person_id=eq.{owner.user_id}'
    for name in ('admin2', 'member', 'b', 'outsider'):
        token = world[name].token
        r = rest(s, 'GET', q, token)
        seen = [x['person_id'] for x in r.json()] if r.status_code == 200 else []
        assert owner.user_id not in seen and 'qwen3:8b' not in r.text, (name, r.status_code, r.text[:200])
        r = rest(s, 'PATCH', target, token, json={'address': 'http://10.9.9.9:1/v1', 'model': 'evil:1b'})
        assert r.status_code >= 400 or r.json() == [], (name, 'changed the row of the owner', r.text[:200])
        r = rest(s, 'DELETE', target, token)
        assert r.status_code >= 400 or r.json() == [], (name, 'removed the row of the owner', r.text[:200])
        r = rest(s, 'POST', 'kalmex_local_models', token,
                 json={'user_id': ws, 'person_id': owner.user_id, 'address': 'http://10.9.9.9:1/v1', 'model': 'evil:1b'})
        assert r.status_code >= 400, (name, 'wrote a row for the owner', r.text[:200])
    r = rest(s, 'POST', 'kalmex_local_models', world['member'].token,
             json={'user_id': ws, 'person_id': world['member'].user_id, 'address': 'http://10.9.9.9:1/v1'})
    assert r.status_code >= 400, ('a member set up a local model', r.text[:200])
    for method in ('GET', 'PATCH', 'DELETE'):
        r = rest(s, method, q if method == 'GET' else target, None,
                 **({'json': {'model': 'evil:1b'}} if method == 'PATCH' else {}))
        assert r.status_code >= 400 or r.json() == [], (method, 'signed out', r.text[:200])
    rows = {x[0]: x[1:] for x in local_rows(s, ws)}
    assert rows[owner.user_id] == (fake.base_url, 'qwen3:8b', [])
    assert world['member'].user_id not in rows


@pytest.mark.needs_source('tools/release/migration_guard.py')
@pytest.mark.parametrize('released', [False, True])
def test_10_the_migration_guard_on_the_new_table(cluster, monkeypatch, released):
    """A new table only: an expand step that passes the guard before and after the first release."""
    import uuid
    from pathlib import Path
    from tools.release import migration_guard as guard
    folder = Path(__file__).resolve().parents[2] / 'supabase' / 'migrations'
    mine = folder / '20261122140100_person_local_models.sql'
    before = sorted(p for p in folder.glob('*.sql') if p.name < mine.name)
    monkeypatch.setattr(guard.first_release, 'read', lambda: {'migrations': {}} if released else None)
    name = 'guard_' + uuid.uuid4().hex[:10]
    cluster.create_db(name)
    try:
        results = guard.check_sequence(cluster.dsn(name), before, [mine])
    finally:
        cluster.drop_db(name)
    res = results[0]
    assert not res.failed and res.ok and not res.problems, res.problems
    assert guard.report(results, log=lambda *_: None, held_ok=False)


# ------------------------------------------------------------------ The role on every request, the key

def set_role(s, ws, person, role):
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('update public.workspace_members set role = %s where workspace_id = %s and user_id = %s',
                  (role, ws, person.user_id))


def test_11_a_demoted_person_keeps_the_row_and_it_serves_nothing(world, self_hosted):
    """The role is checked on every request where the local route is decided."""
    from db.tests.ai_router_fakes import FakeProviders
    s, ws, admin2 = world['s'], world['wa'], world['admin2']
    with LocalModelFake() as fake, FakeProviders().installed():
        r = s.call('PUT', '/ai/local', admin2.token, ws, json={'address': fake.base_url, 'model': 'local:mistral:latest'})
        assert r.status_code == 200, r.text
        n = len(fake.chats)
        r = s.call('POST', '/ai/local/test', admin2.token, ws)
        assert r.status_code == 200 and len(fake.chats) == n + 1, r.text

        set_role(s, ws, admin2, 'member')                  # demoted: the row stays, it serves nothing
        n = len(fake.chats)
        state = s.call('GET', '/ai/local', admin2.token, ws).json()
        assert state['saved'] is True and state['allowed'] is False, state
        view = s.call('GET', '/ai/models', admin2.token, ws).json()
        assert view['local_saved'] is True and view['local_models'] == [] and view['can_change'] is False
        assert s.call('PUT', '/ai/local', admin2.token, ws, json={'address': fake.base_url}).status_code == 403
        assert s.call('POST', '/ai/local/test', admin2.token, ws).status_code == 403
        r = rest(s, 'PATCH', f'kalmex_local_models?user_id=eq.{ws}&person_id=eq.{admin2.user_id}', admin2.token,
                 json={'model': 'qwen3:8b'})
        assert r.status_code >= 400 or r.json() == [], r.text           # the database refuses a change too

        assert len(fake.chats) == n

        set_role(s, ws, admin2, 'admin')                   # promoted back: it works again
        n = len(fake.chats)
        r = s.call('POST', '/ai/local/test', admin2.token, ws)
        assert r.status_code == 200 and len(fake.chats) == n + 1, r.text

        set_role(s, ws, admin2, 'member')                  # demoted again: Remove still works
        r = s.call('DELETE', '/ai/local', admin2.token, ws)
        assert r.status_code == 200 and r.json()['saved'] is False, r.text
    assert admin2.user_id not in {x[0] for x in local_rows(s, ws)}
    assert s.call('GET', '/ai/models', admin2.token, ws).json()['local_saved'] is False
    set_role(s, ws, admin2, 'admin')


CANARY = 'kx-canary-local-key-7d1f0c9a5e2b4d68a3f1'


def test_12_the_key_is_the_persons_and_is_never_read_back(world, self_hosted, caplog, capsys):
    import logging
    from db.tests.ai_router_fakes import FakeProviders
    caplog.set_level(logging.DEBUG)
    s, owner, ws = world['s'], world['a'], world['wa']
    seen = []
    with LocalModelFake() as fake, FakeProviders().installed():
        r = s.call('PUT', '/ai/local', owner.token, ws, json={'address': fake.base_url, 'model': 'local:qwen3:8b'})
        assert r.status_code == 200, r.text
        r = s.call('PUT', '/ai/local/key', owner.token, ws, json={'key': CANARY})
        seen.append(r.text)
        assert r.status_code == 200 and r.json()['key_set'] is True, r.text
        n = len(fake.chats)
        r = s.call('POST', '/ai/local/test', owner.token, ws)
        seen.append(r.text)
        assert r.status_code == 200 and len(fake.chats) == n + 1, r.text
        assert fake.headers[-1].get('authorization') == f'Bearer {CANARY}'         # used for the owner's own call
        for path in ('/ai/local', '/ai/models', '/ai/requests?limit=50', '/models'):
            seen.append(s.call('GET', path, owner.token, ws).text)
        # a too long or wrongly typed key is refused with a code only, never echoed
        for bad in ({'key': CANARY * 200}, {'key': {'nested': CANARY}}, {'key': [CANARY]}):
            r = s.call('PUT', '/ai/local/key', owner.token, ws, json=bad)
            seen.append(r.text)
            assert r.status_code in (409, 422), r.text
        # a refused key that was never stored is not known to the response guard either: the answer itself must not
        # carry it (the first layer, not only the scrubber)
        fresh = 'kx-fresh-never-stored-key-5e8a1c'
        for bad in ({'key': fresh * 300}, {'key': {'nested': fresh}}, {'key': [fresh]}, {'key': 12345678901}):
            r = s.call('PUT', '/ai/local/key', owner.token, ws, json=bad)
            assert r.status_code == 422 and fresh not in r.text and '12345678901' not in r.text, r.text

        # every other role: nobody sets, reads, tests with or uses the owner's key
        for name in ('admin2', 'member'):
            who = world[name]
            n = len(fake.chats)
            r = s.call('POST', '/ai/local/test', who.token, ws)
            seen.append(r.text)
            assert len(fake.chats) == n, name
            for path in ('/ai/local', '/ai/models'):
                seen.append(s.call('GET', path, who.token, ws).text)
            state = s.call('GET', '/ai/local', who.token, ws).json()
            assert state['key_set'] is False, (name, state)
        r = s.call('PUT', '/ai/local/key', world['member'].token, ws, json={'key': 'member-key-123'})
        assert r.status_code == 403, r.text
        for name in ('b', 'outsider'):
            r = s.call('PUT', '/ai/local/key', world[name].token, ws, json={'key': 'other-key-123'})
            assert r.status_code in (403, 404), (name, r.status_code)
        assert s.call('PUT', '/ai/local/key', None, ws, json={'key': 'anon-key-123'}).status_code == 401

    # straight on the database, each with their own token: the owner sees only their own sealed row (it opens only
    # with the server's master key), nobody else sees it at all
    sealed_cols = 'kalmex_local_model_keys?select=person_id,ciphertext,nonce,key_id&user_id=eq.' + ws
    r = rest(s, 'GET', sealed_cols, owner.token)
    seen.append(r.text)
    assert r.status_code == 200 and [x['person_id'] for x in r.json()] == [owner.user_id], r.text
    assert r.json()[0]['ciphertext']
    for name in ('admin2', 'member', 'b', 'outsider'):
        token = world[name].token
        r = rest(s, 'GET', sealed_cols, token)
        seen.append(r.text)
        assert r.status_code >= 400 or owner.user_id not in r.text, (name, r.text[:200])
        target = f'kalmex_local_model_keys?user_id=eq.{ws}&person_id=eq.{owner.user_id}'
        r = rest(s, 'PATCH', target, token, json={'ciphertext': 'x', 'nonce': 'x', 'key_id': 'x'})
        assert r.status_code >= 400 or r.json() == [], (name, r.text[:200])
        r = rest(s, 'DELETE', target, token)
        assert r.status_code >= 400 or r.json() == [], (name, r.text[:200])
    r = rest(s, 'GET', sealed_cols, None)
    assert r.status_code >= 400 or r.json() == [], r.text
    with psycopg.connect(s.stack.dsn()) as c:
        stored = str(c.execute('select k.*::text from public.kalmex_local_model_keys k where user_id = %s', (ws,)).fetchall())
        ledger = str(c.execute('select l.*::text from public.kalmex_usage_ledger l where user_id = %s', (ws,)).fetchall())
        log = str(c.execute('select r.*::text from public.ai_request_log r where user_id = %s', (ws,)).fetchall())
    assert CANARY not in stored and CANARY not in ledger and CANARY not in log
    for text in seen:
        assert CANARY not in text, text[:300]
    out = capsys.readouterr()
    assert CANARY not in caplog.text and CANARY not in out.out and CANARY not in out.err

    # Remove: the key goes, the model stays
    r = s.call('DELETE', '/ai/local/key', owner.token, ws)
    assert r.status_code == 200 and r.json()['key_set'] is False and r.json()['saved'] is True, r.text


@pytest.mark.needs_source('tools/release/migration_guard.py')
@pytest.mark.parametrize('released', [False, True])
def test_13_the_migration_guard_on_the_key_table(cluster, monkeypatch, released):
    import uuid
    from pathlib import Path
    from tools.release import migration_guard as guard
    folder = Path(__file__).resolve().parents[2] / 'supabase' / 'migrations'
    mine = [folder / '20261122140200_local_model_keys.sql']
    before = sorted(p for p in folder.glob('*.sql') if p.name < mine[0].name)
    monkeypatch.setattr(guard.first_release, 'read', lambda: {'migrations': {}} if released else None)
    name = 'guard_' + uuid.uuid4().hex[:10]
    cluster.create_db(name)
    try:
        results = guard.check_sequence(cluster.dsn(name), before, mine)
    finally:
        cluster.drop_db(name)
    for res in results:
        assert not res.failed and res.ok and not res.problems, (res.name, res.problems)
    assert guard.report(results, log=lambda *_: None, held_ok=False)


# ------------------------------------------------------------------ The rows go with their person and model

def new_admin(world):
    """A fresh admin of business A (each test below its own person, so no test leans on another's rows)."""
    s, ws = world['s'], world['wa']
    who = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                  (ws, who.user_id, 'admin'))
    return who


def key_rows(s, ws, person=None) -> list:
    with psycopg.connect(s.stack.dsn()) as c:
        return [r[0] for r in c.execute('select person_id::text from public.kalmex_local_model_keys where user_id = %s '
                                        'and (%s::uuid is null or person_id = %s::uuid)', (ws, person, person)).fetchall()]


def set_up_with_key(s, ws, who, fake, key):
    r = s.call('PUT', '/ai/local', who.token, ws, json={'address': fake.base_url, 'model': 'local:qwen3:8b'})
    assert r.status_code == 200, r.text
    r = s.call('PUT', '/ai/local/key', who.token, ws, json={'key': key})
    assert r.status_code == 200 and r.json()['key_set'] is True, r.text


def test_14_a_person_who_leaves_the_business_loses_the_row_and_the_key(world, self_hosted):
    """The local model row hangs on the membership; leaving the business takes the row and its key."""
    s, ws = world['s'], world['wa']
    who = new_admin(world)
    with LocalModelFake() as fake:
        set_up_with_key(s, ws, who, fake, 'kx-leaver-key-31b7')
    assert who.user_id in {x[0] for x in local_rows(s, ws)} and key_rows(s, ws, who.user_id) == [who.user_id]
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('delete from public.workspace_members where workspace_id = %s and user_id = %s', (ws, who.user_id))
    assert who.user_id not in {x[0] for x in local_rows(s, ws)}
    assert key_rows(s, ws, who.user_id) == []


def test_15_removing_the_model_removes_its_key(world, self_hosted):
    """Remove takes the key with the model (no key row left behind)."""
    s, ws = world['s'], world['wa']
    who = new_admin(world)
    with LocalModelFake() as fake:
        set_up_with_key(s, ws, who, fake, 'kx-removed-key-82c4')
        r = s.call('DELETE', '/ai/local', who.token, ws)
        assert r.status_code == 200 and r.json()['saved'] is False and r.json()['key_set'] is False, r.text
    assert who.user_id not in {x[0] for x in local_rows(s, ws)}
    assert key_rows(s, ws, who.user_id) == []


def test_15b_another_address_never_gets_the_key_of_the_first_and_only_a_server_that_wants_one_asks(world, self_hosted):
    """A key was given for one server. With another address it is gone before the first call goes there: not when the models are
    looked up, not at Test, not later. A server that wants its own key says so, and gets that one alone."""
    from services.ai import local_models
    s, ws, who = world['s'], world['wa'], new_admin(world)
    first_key, second_key = 'kx-first-server-7d1e', 'kx-second-server-9a40'

    def call(method, path, **body):
        r = s.call(method, path, who.token, ws, **({'json': body} if body else {}))
        assert first_key not in r.text and second_key not in r.text, r.text
        return r
    with LocalModelFake(key=first_key) as first, LocalModelFake() as open_one, LocalModelFake(key=second_key, lists_openly=False, ollama=False) as locked:
        # the first server lists its models to everybody and answers nobody without its key: Test says so
        call('PUT', '/ai/local', address=first.base_url, model='local:qwen3:8b')
        assert (r := call('POST', '/ai/local/test')).status_code == 409 and r.json()['code'] == 'key_wanted', r.text
        assert call('PUT', '/ai/local/key', key=first_key).json()['key_set'] is True
        assert call('POST', '/ai/local/test').status_code == 200
        # the same address again keeps it
        assert call('PUT', '/ai/local', address=first.base_url, model='local:mistral:latest').json()['key_set'] is True

        assert call('POST', '/ai/local/detect', address=open_one.base_url).json()['state'] == 'found'
        r = call('PUT', '/ai/local', address=open_one.base_url, model='local:qwen3:8b')
        assert r.status_code == 200 and r.json()['key_set'] is False and key_rows(s, ws, who.user_id) == [], r.text
        assert call('POST', '/ai/local/test').status_code == 200 and open_one.chats and open_one.keys == []

        # a server that does not even list its models: "found nothing" was said of it, though it answers
        assert call('POST', '/ai/local/detect', address=locked.base_url).json()['code'] == 'key_wanted'
        assert call('PUT', '/ai/local', address=locked.base_url, model='local:qwen3:8b').json()['code'] == 'key_wanted'
        assert call('POST', '/ai/local/detect', address=locked.base_url, key='wrong').json()['code'] == 'key_wrong'
        assert call('GET', '/ai/local').json()['address'] == open_one.base_url                # nothing was changed until it opened
        assert call('POST', '/ai/local/detect', address=locked.base_url, key=second_key).json()['state'] == 'found'
        r = call('PUT', '/ai/local', address=locked.base_url, model='local:qwen3:8b', key=second_key)
        assert r.status_code == 200 and r.json()['key_set'] is True, r.text
        local_models.forget_facts()
        assert call('POST', '/ai/local/test').status_code == 200 and call('PUT', '/ai/local/switch', chat_on=True).status_code == 200
        assert first_key not in str(open_one.keys + locked.keys) and second_key not in str(first.keys + open_one.keys)
        # back to the first: its key is asked for again
        assert call('PUT', '/ai/local', address=first.base_url, model='local:qwen3:8b').json()['key_set'] is False
        assert call('POST', '/ai/local/test').json()['code'] == 'key_wanted' and second_key not in str(first.keys)


def test_16_a_sealed_key_opens_only_for_its_own_person(world, self_hosted):
    """The sealed key is bound to its person: a copy of one person's sealed row under another person of the same
    business does not open, so the second person's call never carries the first person's key."""
    s, ws = world['s'], world['wa']
    first, second = new_admin(world), new_admin(world)
    key = 'kx-bound' + '-key-4f19a7'      # built from two parts: a fake value, never a real one (the secret scan)
    with LocalModelFake() as fake:
        set_up_with_key(s, ws, first, fake, key)
        r = s.call('PUT', '/ai/local', second.token, ws, json={'address': fake.base_url, 'model': 'local:qwen3:8b'})
        assert r.status_code == 200, r.text
        r = s.call('POST', '/ai/local/test', first.token, ws)
        assert r.status_code == 200 and fake.headers[-1].get('authorization') == f'Bearer {key}', r.text
        with psycopg.connect(s.stack.dsn(), autocommit=True) as c:     # the first person's sealed value, copied
            c.execute('insert into public.kalmex_local_model_keys (user_id, person_id, ciphertext, nonce, key_id) '
                      'select user_id, %s, ciphertext, nonce, key_id from public.kalmex_local_model_keys '
                      'where user_id = %s and person_id = %s', (second.user_id, ws, first.user_id))
        n = len(fake.chats)
        r = s.call('POST', '/ai/local/test', second.token, ws)
        assert r.status_code == 200 and len(fake.chats) == n + 1, r.text
        assert key not in str(fake.headers[-1]), 'the second person\'s call carried the first person\'s key'
        assert key not in r.text


def test_17_only_owners_and_admins_may_write_a_key_row(world, self_hosted):
    """The key insert rule is not open to every member. A demoted person keeps their model row, and the
    database still refuses them a new key row (straight on PostgREST with their own token)."""
    s, ws = world['s'], world['wa']
    who = new_admin(world)
    with LocalModelFake() as fake:
        r = s.call('PUT', '/ai/local', who.token, ws, json={'address': fake.base_url, 'model': 'local:qwen3:8b'})
        assert r.status_code == 200, r.text
    set_role(s, ws, who, 'member')
    row = {'user_id': ws, 'person_id': who.user_id, 'ciphertext': 'x', 'nonce': 'x', 'key_id': 'x'}
    r = rest(s, 'POST', 'kalmex_local_model_keys', who.token, json=row)
    assert r.status_code >= 400, ('a member wrote a key row', r.text[:200])
    for name in ('member',):
        r = rest(s, 'POST', 'kalmex_local_model_keys', world[name].token,
                 json={**row, 'person_id': world[name].user_id})
        assert r.status_code >= 400, (name, r.text[:200])
    assert key_rows(s, ws, who.user_id) == []
    r = s.call('PUT', '/ai/local/key', who.token, ws, json={'key': 'kx-member-key-9a'})
    assert r.status_code == 403, r.text
    assert key_rows(s, ws, who.user_id) == []


def test_11_the_running_check_column_is_the_persons_own_and_only_a_small_object(world):
    """Migration 20261215230000: check_run says which check is running. Only the owner of the row writes it,
    and only a small JSON object; nobody else reads or changes it, and signed out nothing."""
    s, ws, owner = world['s'], world['wa'], world['a']
    mine = f'kalmex_local_models?user_id=eq.{ws}&person_id=eq.{owner.user_id}'
    rest(s, 'POST', 'kalmex_local_models', owner.token,
         json={'user_id': ws, 'person_id': owner.user_id, 'address': 'http://127.0.0.1:11434', 'model': 'qwen3:8b'})
    run = {'state': 'running', 'model': 'qwen3:8b', 'started': '2026-12-15T10:00:00+00:00'}
    r = rest(s, 'PATCH', mine, owner.token, json={'check_run': run})
    assert r.status_code < 300 and r.json()[0]['check_run'] == run, r.text
    for bad in ([1, 2], 'running', 5, {'state': 'x' * 3000}):
        r = rest(s, 'PATCH', mine, owner.token, json={'check_run': bad})
        assert r.status_code >= 400, ('a column value that is not a small object was stored', bad if not isinstance(bad, dict) else 'big', r.text[:150])
    for name in ('admin2', 'member', 'b', 'outsider'):
        token = world[name].token
        r = rest(s, 'GET', f'kalmex_local_models?select=check_run&user_id=eq.{ws}', token)
        assert 'qwen3:8b' not in r.text, (name, 'read the running check of the owner', r.text[:150])
        r = rest(s, 'PATCH', mine, token, json={'check_run': None})
        assert r.status_code >= 400 or r.json() == [], (name, 'cleared the running check of the owner', r.text[:150])
    r = rest(s, 'POST', 'kalmex_local_models', world['member'].token,
             json={'user_id': ws, 'person_id': world['member'].user_id, 'address': 'http://x:1', 'check_run': run})
    assert r.status_code >= 400, ('a member wrote a row with a running check', r.text[:150])
    r = rest(s, 'PATCH', mine, None, json={'check_run': None})
    assert r.status_code >= 400 or r.json() == [], ('signed out', r.text[:150])
    with psycopg.connect(s.stack.dsn()) as c:
        got = c.execute('select check_run from public.kalmex_local_models where user_id = %s and person_id = %s',
                        (ws, owner.user_id)).fetchone()[0]
    assert got == run                      # every refused write left it as the owner wrote it
