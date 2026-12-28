"""Feature 1.3 go / no-go tests 3 and 5: keys never leak; a lost or rotated master key.

Against the real backend, PostgREST and a migration-built database (db/tests/appstack.py):

3. Keys never leak. A business stores unique canary keys through the settings API. Then the keys are
   USED (an AI provider call with the business's own key, the bridge lookup), errors are triggered while
   they are in use (the outbound network is closed and the provider refuses the call, so it fails and logs), a careless log line and an exception that carry a
   key are written, every GET route of the backend is called as the owner, the error tracking ring
   is read, and the raw key table and every table of the database are dumped. Pass: the canary text
   appears 0 times in the captured logs (formatted the way the server formats them), the responses,
   the error reports, the PostgREST log, the raw key table and the whole database.
5. Lost or rotated master key. The start-up step of the app runs with a WRONG master key: it does not
   raise, and the business's keys are marked "needs_reentry" (they read as not set, nothing crashes,
   /health answers); with the right key back they open again. Then the master key is rotated on a
   business holding 10 keys: 10 of 10 re-encrypted under the new key and 10 of 10 still decrypt to the
   same values afterwards, also once the old master key is removed from the server.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import os
import secrets
import socket
import uuid
from types import SimpleNamespace

import psycopg
import pytest


@pytest.fixture(scope='module')
def closed_network():
    real = socket.socket.connect

    def connect(self, address):
        host = address[0] if isinstance(address, tuple) else address
        if host not in ('127.0.0.1', 'localhost', '::1'):
            raise ConnectionRefusedError(f'outbound network closed in this test ({host})')
        return real(self, address)
    socket.socket.connect = connect
    yield
    socket.socket.connect = real


@pytest.fixture
def captured_logs():
    """Every log record of the backend, formatted the way the server formats them (with the
    redaction that main.py installs on every formatter)."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] %(name)s: %(message)s'))
    handler.setLevel(logging.DEBUG)
    root = logging.getLogger()
    old_level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    yield stream
    root.removeHandler(handler)
    root.setLevel(old_level)


def _new_key() -> str:
    return base64.b64encode(secrets.token_bytes(32)).decode()


def test_3_a_canary_key_never_leaks(app_stack, closed_network, captured_logs):
    s = app_stack
    owner, ws = s.owner_with_workspace('Canary business')
    canary = f'kalmex-canary-{uuid.uuid4().hex}{uuid.uuid4().hex}'
    bridge = f'kalmex-canary-bridge-{uuid.uuid4().hex}'
    r = s.call('PUT', '/workspace/connections', owner.token, ws, json={'values': {
        'TWILIO_AUTH_TOKEN': canary, 'SIGNATURE_NAME': '1001', 'LEADS_INGEST_TOKEN': bridge,
        'INSTAGRAM_ACCESS_TOKEN': canary + '-ig', 'INSTAGRAM_ACCOUNT_ID': '17800000000000000',
        'ANTHROPIC_API_KEY': canary + '-ai'}})
    assert r.status_code == 200, r.text
    responses = [r.text]
    # the key is used: a model request of the AI router goes out with the business's own canary key and
    # the provider refuses it (the router logs the failure; S111 retired the Telegram bot this leg used), the
    # bridge token finds its business by its keyed hash
    from db.tests.ai_router_fakes import FakeProviders
    from services import connections, error_ring, vault
    from services.ai import ProviderError, router
    from services.supabase_client import service_scope
    from services.tenancy import workspace_context
    error_ring.install()
    provider = FakeProviders()
    provider.fail['anthropic'] = 401
    with provider.installed():
        r = s.call('GET', '/ai/models', owner.token, ws)          # the model list, read with the canary key
        assert r.status_code == 200, r.text
        responses.append(r.text)
        with service_scope('job:test-canary'), workspace_context(ws):
            assert connections.connection('TWILIO_AUTH_TOKEN') == canary          # the server can use it
            try:
                asyncio.run(router.run('pictures', model='claude-sonnet-5-5', prompt='canary check', workspace_id=ws))
            except ProviderError:
                pass
            else:
                raise AssertionError('the refused provider call did not fail')
    sent_keys = [q.headers.get('x-api-key') for q in provider.requests if q.url.host == 'api.anthropic.com'
                 and q.method == 'POST']
    assert sent_keys and set(sent_keys) == {canary + '-ai'}, 'the provider call did not use the canary key'
    with service_scope('job:test-canary'), workspace_context(ws):
        assert connections.workspace_for_secret('LEADS_INGEST_TOKEN', bridge) == ws
        # a careless log line and an exception that carry the key
        logging.getLogger('services.careless').error('call failed with token %s', canary)
        try:
            raise RuntimeError(f'provider refused https://api.telegram.org/bot{canary}/sendMessage')
        except RuntimeError:
            logging.getLogger('services.careless').exception('provider error')
        reports = json.dumps(error_ring.recent_errors(50))
    # every GET route without path parameters, as the owner of the business (errors included)
    from db.tools.route_inventory import inventory
    from fastapi.testclient import TestClient as _Client
    sweep = _Client(s.main.app, raise_server_exceptions=False)     # a failing route answers 500, as in production
    called = 0
    for e in inventory(s.main.app):
        if e['method'] != 'GET' or '{' in e['path'] or e['kind'] not in ('workspace', 'account'):
            continue
        if e['path'] == '/brain/v2/live':
            # TestClient waits for EOF. Inspect the initial frame of this open stream.
            import httpx
            from db.tests import chat_fakes
            server = chat_fakes.serve(s.main.app)
            try:
                with httpx.stream('GET', server.url + e['path'], headers=s.headers(owner.token, ws), timeout=15) as r:
                    assert r.status_code == 200
                    body = ''
                    for piece in r.iter_text():
                        body += piece
                        if 'data:' in body and '\n\n' in body:
                            break
                    assert 'ready' in body
                    responses.append(body)
            finally:
                server.stop()
        else:
            r = sweep.get(e['path'], headers=s.headers(owner.token, ws))
            responses.append(r.text)
        called += 1
    # the bridge socket with the right token (accepted), the settings screens' reads
    for path in ('/workspace/connections', '/workspace/settings', '/me/preferences'):
        responses.append(s.call('GET', path, owner.token, ws).text)
    # a response that would carry the key is masked by the response guard (outermost layer)
    from starlette.applications import Starlette
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route
    from starlette.testclient import TestClient
    leaky = Starlette(routes=[Route('/leak', lambda request: PlainTextResponse(f'oops {canary} oops'))])

    async def signed_in(scope, receive, send):              # the auth gate names whose answer it is
        scope.setdefault('state', {})['principal'] = SimpleNamespace(workspace_id=ws)
        await leaky(scope, receive, send)
    guarded = TestClient(vault.SecretScrubber(signed_in))
    masked = guarded.get('/leak').text
    responses.append(masked)
    logs = captured_logs.getvalue()
    postgrest_log = ''
    try:
        postgrest_log = (s.stack.dir / 'postgrest.log').read_text(encoding='utf-8', errors='replace')
    except OSError:
        pass
    with psycopg.connect(s.stack.dsn()) as c:
        raw = json.dumps([r[0] for r in c.execute('select to_jsonb(s) from public.workspace_secrets s').fetchall()])
        tables = [r[0] for r in c.execute(
            "select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            "where n.nspname in ('public', 'auth', 'kalmex_private') and c.relkind = 'r'").fetchall()]
        in_database = []
        for t in tables:
            for schema in ('public', 'auth', 'kalmex_private'):
                try:
                    with c.transaction():
                        n = c.execute(f'select count(*) from {schema}.{t} x where x::text like %s',
                                      (f'%{canary[:40]}%',)).fetchone()[0]
                    if n:
                        in_database.append(f'{schema}.{t}')
                except psycopg.Error:
                    pass
    found = {
        'responses': sum(x.count(canary[:40]) + x.count(bridge) for x in responses),
        'logs': logs.count(canary[:40]) + logs.count(bridge),
        'error reports': reports.count(canary[:40]),
        'postgrest log': postgrest_log.count(canary[:40]) + postgrest_log.count(bridge),
        'raw key table': raw.count(canary[:40]) + raw.count(bridge),
        'whole database': len(in_database),
    }
    print(f'\n[canary] routes called: {called}; log lines: {len(logs.splitlines())}; error reports: '
          f'{len(json.loads(reports))}; key rows: {len(json.loads(raw))}; tables searched: {len(tables)}')
    print(f'[canary] canary found: {found}; masked response: {masked[:60]!r}')
    # the sweep reached the app's read routes (S111: 47 after the imported product's were cut; over 100 before)
    assert called >= 40
    assert 'REDACTED' in logs or '[REDACTED]' in reports, 'the careless log line was not seen at all'
    assert masked.startswith('oops ') and canary not in masked
    assert all(v == 0 for v in found.values()), (found, in_database)


def test_5_a_wrong_master_key_and_a_rotation(app_stack, monkeypatch):
    s = app_stack
    owner, ws = s.owner_with_workspace('Rotation business')
    from services import connections, vault
    from services.supabase_client import service_scope
    names = [n for n, f in connections.CATALOG.items() if f.secret and n not in connections.RETIRED][:10]
    values = {n: f'value-{n}-{secrets.token_hex(12)}' for n in names}
    r = s.call('PUT', '/workspace/connections', owner.token, ws, json={'values': values})
    assert r.status_code == 200, r.text
    right = os.environ['KALMEX_VAULT_KEYS']
    right_id = right.split(':', 1)[0]

    def statuses():
        with psycopg.connect(s.stack.dsn()) as c:
            return dict(c.execute('select name, status from public.workspace_secrets where user_id = %s', (ws,)).fetchall())

    def opened():
        vault.forget()
        with service_scope('job:test-rotation'):
            got = vault.load(ws, force=True)
        return sum(1 for n in names if got.get(n) == values[n])

    # ---- the app starts with a WRONG master key (same id, other bytes): no crash, keys need re-entry
    monkeypatch.setenv('KALMEX_VAULT_KEYS', f'{right_id}:{_new_key()}')
    import main
    asyncio.run(main._vault_startup())                       # the lifespan's own start-up step
    st = statuses()
    assert len(st) == 10 and set(st.values()) == {'needs_reentry'}, st
    assert opened() == 0
    r = s.call('GET', '/workspace/connections', owner.token, ws)
    shown = {c['name']: c['status'] for c in r.json()['connections'] if c['secret'] and c['set']}
    assert r.status_code == 200 and set(shown.values()) == {'needs_reentry'}, shown
    assert s.client.get('/health').status_code == 200
    with service_scope('job:test-rotation'):
        from services.tenancy import workspace_context
        with workspace_context(ws):
            assert connections.connection(names[0]) is None    # reads as not set, never raises
    print(f'\n[vault] wrong master key: app started, {len(st)} of 10 keys marked needs_reentry, /health 200')

    # ---- the right key is back: they open again
    monkeypatch.setenv('KALMEX_VAULT_KEYS', right)
    asyncio.run(main._vault_startup())
    assert set(statuses().values()) == {'ok'} and opened() == 10

    # ---- rotation: a new active key, the old one kept until the values are re-encrypted
    new = f'rotated-{secrets.token_hex(3)}:{_new_key()}'
    monkeypatch.setenv('KALMEX_VAULT_KEYS', f'{new},{right}')
    with service_scope('admin:POST /admin/vault/rotate'):
        counts = vault.rotate(ws)
    assert counts['rotated'] == 10, counts
    with psycopg.connect(s.stack.dsn()) as c:
        ids = {r[0] for r in c.execute('select key_id from public.workspace_secrets where user_id = %s', (ws,)).fetchall()}
    assert ids == {new.split(':', 1)[0]}, ids
    assert opened() == 10
    # the old master key removed from the server: still 10 of 10
    monkeypatch.setenv('KALMEX_VAULT_KEYS', new)
    assert opened() == 10
    assert set(statuses().values()) == {'ok'}
    print(f'[vault] rotation: {counts["rotated"]} of 10 re-encrypted under the new key; 10 of 10 decrypt, '
          f'also without the old key')
    # back under the stack's own key for the tests that follow
    monkeypatch.setenv('KALMEX_VAULT_KEYS', f'{right},{new}')
    with service_scope('admin:POST /admin/vault/rotate'):
        vault.rotate(ws)
    vault.forget()


def test_5b_no_write_is_lost_while_a_rotation_runs(app_stack, monkeypatch):
    """A rolling deploy: while one server rotates to the new master key, another one, still on the
    OLD active key, stores a new value for the very row being rotated. The rotation must not write the
    older value over it (S08 verification: 1 of 10 lost); the value written meanwhile is read again
    and rotated in the next pass."""
    s = app_stack
    owner, ws = s.owner_with_workspace('Rolling deploy business')
    from services import connections, vault
    from services.supabase_client import service_scope
    names = [n for n, f in connections.CATALOG.items() if f.secret and n not in connections.RETIRED][:10]
    values = {n: f'first-{n}-{secrets.token_hex(12)}' for n in names}
    r = s.call('PUT', '/workspace/connections', owner.token, ws, json={'values': values})
    assert r.status_code == 200, r.text
    old = os.environ['KALMEX_VAULT_KEYS']
    new = f'rolled-{secrets.token_hex(3)}:{_new_key()}'
    rotating = f'{new},{old}'
    monkeypatch.setenv('KALMEX_VAULT_KEYS', rotating)
    real_encrypt = vault.encrypt
    meanwhile: dict = {}
    target = names[3]

    def encrypt(workspace_id, name, value, key=None):
        if key is not None and name == target and not meanwhile and str(workspace_id) == ws:
            # the rotation has read this row and is about to replace it: the other server writes first
            meanwhile[name] = f'meanwhile-{name}-{secrets.token_hex(12)}'
            os.environ['KALMEX_VAULT_KEYS'] = old                # the other server's ring
            try:
                answer = s.call('PUT', '/workspace/connections', owner.token, ws, json={'values': {name: meanwhile[name]}})
                assert answer.status_code == 200, answer.text
            finally:
                os.environ['KALMEX_VAULT_KEYS'] = rotating
        return real_encrypt(workspace_id, name, value, key)

    monkeypatch.setattr(vault, 'encrypt', encrypt)
    with service_scope('admin:POST /admin/vault/rotate'):
        counts = vault.rotate(ws)
    monkeypatch.setattr(vault, 'encrypt', real_encrypt)
    assert meanwhile, 'the concurrent write did not happen'
    with psycopg.connect(s.stack.dsn()) as c:
        ids = {r[0] for r in c.execute('select key_id from public.workspace_secrets where user_id = %s', (ws,)).fetchall()}
    vault.forget()
    with service_scope('job:test-rotation'):
        got = vault.load(ws, force=True)
    expected = {**values, **meanwhile}
    kept = sum(1 for n in names if got.get(n) == expected[n])
    print(f'\n[vault] rotation during a write by a server on the old key: {counts}; '
          f'{kept} of 10 hold their latest value; key ids now {sorted(ids)}')
    assert kept == 10, {n: (got.get(n) or '')[:9] for n in names}
    assert counts['changed_meanwhile'] == 1 and counts['passes'] == 2 and counts['rotated'] == 10, counts
    assert ids == {new.split(':', 1)[0]}, ids
    # back under the stack's own key for the tests that follow
    monkeypatch.setenv('KALMEX_VAULT_KEYS', f'{old},{new}')
    with service_scope('admin:POST /admin/vault/rotate'):
        vault.rotate(ws)
    vault.forget()


def test_5c_a_malformed_master_key_is_named_and_the_import_keeps_stored_keys(app_stack, monkeypatch):
    """A malformed master key setting is reported as malformed (not as a missing key) and the stored
    keys show as needing re-entry, not as unset; the operator's import from the server environment
    never overwrites a key or setting the workspace already holds."""
    s = app_stack
    owner, ws = s.owner_with_workspace('Import and malformed key business')
    from services import connections, vault
    from services.supabase_client import service_scope
    secret_names = [n for n, f in connections.CATALOG.items() if f.secret and n not in connections.RETIRED]
    held, fresh = secret_names[0], secret_names[1]
    mine = f'mine-{secrets.token_hex(12)}'
    r = s.call('PUT', '/workspace/connections', owner.token, ws, json={'values': {held: mine}})
    assert r.status_code == 200, r.text
    # ---- the import: the held key stays, the new one comes in
    monkeypatch.setenv(held, f'environment-{secrets.token_hex(12)}')
    monkeypatch.setenv(fresh, f'environment-{secrets.token_hex(12)}')
    with service_scope('admin:POST /admin/connections/import'):
        result = connections.import_from_environment(ws)
    assert held in result['kept'] and held not in result['imported'] and fresh in result['imported'], result
    vault.forget()
    with service_scope('job:test-import'):
        got = vault.load(ws, force=True)
    assert got.get(held) == mine and got.get(fresh) == os.environ[fresh]
    monkeypatch.delenv(held)
    monkeypatch.delenv(fresh)
    # ---- a malformed master key setting
    right = os.environ['KALMEX_VAULT_KEYS']
    monkeypatch.setenv('KALMEX_VAULT_KEYS', 'k1:not-base64-at-all!')
    problem = vault.ring_problem()
    assert problem and 'malformed' in problem and 'not-base64' not in problem, problem
    import main
    asyncio.run(main._vault_startup())
    r = s.call('GET', '/workspace/connections', owner.token, ws)
    shown = {c['name']: (c['set'], c['status']) for c in r.json()['connections'] if c['secret']}
    assert shown[held] == (True, 'needs_reentry') and shown[fresh] == (True, 'needs_reentry'), shown
    r = s.call('PUT', '/workspace/connections', owner.token, ws, json={'values': {held: 'again-' + mine}})
    # 1ef4d74b: the write answers the registered refusal code, the cause (malformed) stays in ring_problem above
    assert r.status_code == 503 and r.json().get('code') == 'settings_keys_unavailable', r.text
    print(f'\n[vault] import kept {result["kept"]} and imported {result["imported"]}; malformed key: "{problem}"')
    monkeypatch.setenv('KALMEX_VAULT_KEYS', right)
    asyncio.run(main._vault_startup())
    vault.forget()
