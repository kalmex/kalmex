"""Feature 5.1, test 6: connections stay inside their business (part of the CI isolation suite).

Businesses A and B each connect a different Google account (the stand-in); A holds two more, one that needs
reconnecting and one that shows a problem (S23 follow-up, VERIFY.md V4: a row rule loosened only for rows that
are not connected must be caught too). Then B, the way an attacker in business B can, and straight to the
database:

  - every connection route of the backend's route inventory (generated, not a hand list), with A's real
    connection id in the path, B's own business named: 404; naming A's business: 403;
  - A's own sign-in answer (its state and code) posted by B: refused, and A can still finish it;
  - every connection function straight to the database with B's token and A's ids: refused;
  - the vault's rows of A's connection, straight to the REST API: nothing;
  - B's jobs (the health check job kind, a job asking for a token) in B's own job scope, also naming A's
    connection: they reach only B's connection, never A's token or state.

Pass: 403 or 404 every time; 0 of A's tokens, ids, labels, accounts or states in anything B received; A's
connections, their vault values and their provider calls unchanged.

And inside A (6d, VERIFY.md V3): every connection route that changes something needs the admin role at the gate
(ROLE_RULES) and at the route; a member of A calling each one with A's own connection is refused, and a
member's disconnect never reaches the provider's revoke (the database checks the role before it).
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import uuid

import psycopg
import pytest

from db.tests import connections_helpers as h
from db.tests import test_function_row_ids as fr
from db.tools.lock_order import read_schema

pytestmark = pytest.mark.isolation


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


@pytest.fixture(scope='module')
def world(app_stack, closed_network):
    s = app_stack
    google = h.standin(s)
    a, wa = s.owner_with_workspace('Connections A')
    b, wb = s.owner_with_workspace('Connections B')
    h.enable(s, wa, wb)
    mark = uuid.uuid4().hex[:8]
    ea, eb = f'a-{mark}@example.test', f'b-{mark}@example.test'
    h.account(google, ea)
    h.account(google, eb)
    done_a, _ = h.connect(s, a, wa, google, f'A mailbox {mark}', ['mail', 'calendar'], ea)
    done_b, _ = h.connect(s, b, wb, google, f'B mailbox {mark}', ['mail'], eb)
    assert done_a.status_code == done_b.status_code == 200, (done_a.text, done_b.text)
    # A's connections in the other two states: one needs reconnecting, one shows a problem
    others = {}
    for state, reason in (('needs_reconnect', 'revoked_or_expired'), ('error', 'rate_limited')):
        email = f'a-{state}-{mark}@example.test'
        h.account(google, email)
        done, _ = h.connect(s, a, wa, google, f'A {state} {mark}', ['mail'], email)
        assert done.status_code == 200, done.text
        others[state] = {'id': done.json()['connection']['id'], 'email': email, 'label': f'A {state} {mark}'}
        with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
            c.execute('update public.kalmex_connections set status = %s, status_reason = %s, failures = %s where id = %s',
                      (state, reason, 3 if state == 'error' else 0, others[state]['id']))
    # A's answer of a second sign-in, not finished yet: B will try to finish it
    r = s.call('POST', '/connections/start', a.token, wa, json={'provider': 'google', 'label': f'A second {mark}',
                                                               'services': ['mail']})
    pending = h.back_to_the_app(s, h.consent(google, r.json()['authorize_url'], ea))
    world = {'s': s, 'google': google, 'a': a, 'b': b, 'wa': wa, 'wb': wb, 'ea': ea, 'eb': eb, 'mark': mark,
             'ca': done_a.json()['connection']['id'], 'cb': done_b.json()['connection']['id'], 'pending': pending,
             'others': others, 'received': [], 'counts': {}}
    yield world
    h.stop(google)


def secrets_of_a(w) -> set:
    out = {t['value'] for t in h.tokens_of(w['google'], w['ea'])}
    for other in w['others'].values():
        out |= {t['value'] for t in h.tokens_of(w['google'], other['email'])}
    return out


def ids_of_a(w) -> list:
    """A's connections in each state: connected, needs reconnecting, a problem."""
    return [w['ca']] + [o['id'] for o in w['others'].values()]


def a_fingerprint(w) -> tuple:
    with psycopg.connect(w['s'].stack.dsn()) as c:
        rows = c.execute('select string_agg(x::text, %s order by x.id) from public.kalmex_connections x where id = any(%s)',
                         ('|', ids_of_a(w))).fetchone()
        vault = c.execute("select string_agg(ciphertext || nonce, '|' order by name) from public.workspace_secrets "
                          "where user_id = %s and name like 'conn:%%'", (w['wa'],)).fetchone()
    calls = [w['google'].admin('GET', 'calls', params={'email': e})['count']
             for e in [w['ea']] + [o['email'] for o in w['others'].values()]]
    return rows, vault, calls


def leaked(w, text: str) -> list[str]:
    found = [v for v in secrets_of_a(w) if v in text]
    for what in (w['ca'], w['ea'], f"A mailbox {w['mark']}", w['wa'], w['pending']['state'],
                 *[x for o in w['others'].values() for x in (o['id'], o['email'], o['label'])]):
        if what in text:
            found.append(what)
    return found


def count(w, name, ok, problem=''):
    row = w['counts'].setdefault(name, [0, 0, []])
    row[0] += 1
    row[1] += 1 if ok else 0
    if not ok:
        row[2].append(problem)


def test_6a_every_connection_route_with_a_ids(world):
    w = world
    s, b, wa, wb = w['s'], w['b'], w['wa'], w['wb']
    before = a_fingerprint(w)
    from db.tools.route_inventory import inventory
    routes = [e for e in inventory(s.main.app) if e['path'].startswith('/connections')]
    assert len(routes) >= 8, routes
    bodies = {'POST /connections/start': {'provider': 'google', 'label': 'B probe', 'services': ['mail']},
              'PATCH /connections/{connection_id}': {'label': 'B took it'},
              'POST /connections/oauth/complete': w['pending']}
    for e in routes:
        for cid in (ids_of_a(w) if '{connection_id}' in e['path'] else [w['ca']]):   # A's rows in every state
            key = f"{e['method']} {e['path']}"
            path = e['path'].replace('{connection_id}', cid)
            kw = {'json': bodies[key]} if key in bodies else {}
            if e['kind'] == 'public':
                r = s.call(e['method'], path, b.token, wb, **kw)
                w['received'].append(r.text + json.dumps(dict(r.headers)))
                count(w, 'public route, no A data', not leaked(w, r.text + str(r.headers)), key)
                continue
            r = s.call(e['method'], path, b.token, wa, **kw)                    # B names business A
            w['received'].append(r.text)
            count(w, 'B naming business A: 403', r.status_code == 403, f'{key}: {r.status_code}')
            r = s.call(e['method'], path, b.token, wb, **kw)                    # B's own business, A's ids
            w['received'].append(r.text)
            if '{connection_id}' in e['path']:
                count(w, "A's connection id in B's business: 404", r.status_code == 404, f'{key}: {r.status_code} {r.text[:80]}')
            elif key == 'POST /connections/oauth/complete':
                count(w, "A's sign-in answer posted by B: refused", r.status_code in (403, 404, 409, 410),
                      f'{key}: {r.status_code} {r.text[:80]}')
            count(w, 'no A data in what B received', not leaked(w, r.text), f'{key}: {leaked(w, r.text)}')
    assert a_fingerprint(w) == before, 'something of A changed'
    # A can still finish its own sign-in (B's tries did not use it up)
    done = s.call('POST', '/connections/oauth/complete', w['a'].token, wa, json=w['pending'])
    count(w, "A finishes its own sign-in after B's tries (control)", done.status_code == 200, done.text[:120])
    report(w)


def test_6b_connection_functions_straight_to_the_database(world):
    w = world
    s, b, wa, wb = w['s'], w['b'], w['wa'], w['wb']
    before = a_fingerprint(w)
    connection_ids = {'p_connection', 'p_connection_id', 'p_conn_id'}
    account_ids = {'p_account_id', 'p_provider_account_id'}
    id_params = connection_ids | account_ids
    # p_account also names a login identifier in unrelated password functions.
    account_ids.add('p_account')
    # Discover live public signatures from the migration history. Compare with
    # the applied catalog so a signature the migration reader cannot parse fails here.
    functions = [fn for fn in read_schema().fns.values() if fn.key.startswith('public.')
                 and (fn.key.startswith('public.kalmex_connection') or id_params.intersection(fn.params))]
    with psycopg.connect(s.stack.dsn()) as c:
        attempt = str(c.execute('select id from public.kalmex_connection_attempts where user_id = %s limit 1',
                                (wa,)).fetchone()[0])
        accounts = {cid: (account, version) for cid, account, version in c.execute(
            'select id::text, account_id, token_version from public.kalmex_connections where user_id = %s',
            (wa,))}
        catalog = {f'public.{name}/{arity}' for name, arity in c.execute(
            "select p.proname, p.pronargs from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            "where n.nspname = 'public' and p.prokind = 'f' and "
            "(starts_with(p.proname, 'kalmex_connection') or p.proargnames && %s::text[])", (sorted(id_params),))}
    discovered = {fn.key for fn in functions}
    assert catalog and catalog == discovered, (catalog - discovered, discovered - catalog)
    values = {
        'p_provider': 'google', 'p_label': 'B took it', 'p_services': ['mail'],
        'p_scopes': ['https://www.googleapis.com/auth/gmail.readonly'], 'p_state_hash': 'a' * 64,
        'p_attempt': attempt, 'p_account_name': 'x', 'p_holder': str(uuid.uuid4()), 'p_seconds': 30,
        'p_status': 'needs_reconnect', 'p_reason': 'b', 'p_detail': 'b', 'p_access_expires': None,
        'p_master': 'x', 'p_refresh_cipher': 'x', 'p_refresh_nonce': 'x', 'p_refresh_hint': None,
        'p_access_cipher': 'x', 'p_access_nonce': 'x', 'p_login_hint': None,
        # the entry of a task in a person's own calendar (services/task_calendar.py)
        'p_task': str(uuid.uuid4()), 'p_person': b.user_id, 'p_event': 'abcde', 'p_instead': None,
        'p_said': {'title': 'x', 'day': '2027-01-02', 'time': None}, 'p_line': 'x', 'p_end': 'gone', 'p_wrote': None, 'p_link': None,
    }
    for signature in functions:
        fn = signature.key.split('.')[1].split('/')[0]
        params = set(signature.params) - {'p_user'}
        unknown = params - values.keys() - connection_ids - account_ids - {'p_version'}
        assert not unknown, f'{signature.key} has no isolation test values for {sorted(unknown)}'
        targets = [w['ca']]
        if params & (connection_ids | account_ids):
            targets.extend(row['id'] for row in w['others'].values())
        for target in targets:
            account, version = accounts[target]
            args = {p: values[p] for p in params & values.keys()}
            args.update(dict.fromkeys(params & connection_ids, target))
            args.update(dict.fromkeys(params & account_ids, account))
            if 'p_version' in params:
                args['p_version'] = version
            label = f'{signature.key} ({target})'
            _assert_connection_refused(w, fn, args, label)
    for table in ('kalmex_connections', 'kalmex_connection_attempts', 'workspace_secrets'):
        for header in (None, wb, wa):
            for query in (f'select=*&user_id=eq.{wa}', 'select=*', f'select=*&id=in.({",".join(ids_of_a(w))})'):
                r = fr.HTTP.get(f'{s.stack.url}/rest/v1/{table}?{query}',
                                headers={'apikey': s.stack.anon_key, 'Authorization': f'Bearer {b.token}',
                                         **({'X-Kalmex-Workspace': header} if header else {})})
                w['received'].append(r.text)
                count(w, "A's rows straight to the REST API (every state): none",
                      r.status_code >= 400 or not leaked(w, r.text), f'{table}?{query[:40]}: {r.text[:80]}')
    assert a_fingerprint(w) == before, 'something of A changed'
    report(w)


def _assert_connection_refused(w, fn, args, label):
    s, b, wa, wb = w['s'], w['b'], w['wa'], w['wb']
    for ws_arg, header in ((wb, wb), (wa, wb), (wa, wa)):
        r = fr.rpc(s, fn, {'p_user': ws_arg, **args}, token=b.token, workspace=header)
        w['received'].append(r.text)
        count(w, 'connection functions, B with A ids: refused', r.status_code >= 400,
              f'{label} {ws_arg == wa}: {r.status_code} {r.text[:80]}')
    r = fr.rpc(s, fn, {'p_user': wa, **args}, workspace=wb)
    count(w, "connection functions, the server bound to B's request naming A: refused",
          r.status_code >= 400 and 'workspace access denied' in r.text, f'{label}: {r.status_code} {r.text[:80]}')


def test_6c_b_jobs_reach_only_b(world):
    w = world
    s, wa, wb = w['s'], w['wa'], w['wb']
    before = a_fingerprint(w)
    from services.connectors import health, store, use
    from services.connectors.base import ConnectorError
    with h.as_job(wb):
        job = asyncio.run(health.connection_health(wb))
        seen = [str(r['id']) for r in store.rows(wb)]
        named_a = store.row(wb, w['ca'])
        try:
            token = use.access_token(wb, {'id': w['ca'], 'provider': 'google', 'label': 'x'})
        except ConnectorError as exc:
            token = None
            w['received'].append(str(exc))
        mine = use.access_token(wb, store.row(wb, w['cb']))
    count(w, "B's health job checks B's connection only", job['checked'] == 1 and seen == [w['cb']], f'{job} {seen}')
    count(w, "B's job naming A's connection finds nothing", named_a is None and token is None, f'{named_a} {bool(token)}')
    count(w, "B's job gets B's own token (control)", bool(mine) and mine not in secrets_of_a(w), 'no token')
    # the store's own filter without the job's bound client (the plain key of a trusted scope, as this test ran
    # before S11's worker): inside a job the bound client narrows every read to its business anyway, so the
    # store must hold by itself for any sweep that is not one business's job (planted mistake CN4)
    from services.supabase_client import service_scope as trusted_scope
    from services.tenancy import workspace_context
    with trusted_scope('job:connection_health'), workspace_context(wb):
        plain = [str(r['id']) for r in store.rows(wb)]
    count(w, "the store filters by business without the job's bound client", plain == [w['cb']], str(plain))
    # the same job kind on S11's worker: the dispatcher queues it for the
    # businesses holding a connection, essential; the worker's own code runs B's job in B's bound context
    from datetime import datetime, timezone
    from services.background import worker as background
    from services.background.dispatcher import Dispatcher
    from services.background.schedules import SCHEDULES
    from services.supabase_client import service_scope
    schedule = next(x for x in SCHEDULES if x.key == 'connection_health')

    async def tick():
        with service_scope('job:test'):
            return await Dispatcher(schedules=[schedule]).tick(datetime.now(timezone.utc))
    asyncio.run(tick())
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.row_factory = psycopg.rows.dict_row
        queued = {str(r['user_id']): r for r in c.execute(
            "select * from public.kalmex_jobs where schedule_key = 'connection_health' and status = 'waiting' "
            'and user_id = any(%s::uuid[])', ([wa, wb],)).fetchall()}
        count(w, "the worker's schedule: queued, essential, for each business holding a connection",
              set(queued) == {str(wa), str(wb)} and all(r['essential'] for r in queued.values()), str(sorted(queued)))
        if not background.HANDLERS:
            background.register_builtin()
        runner = background.Worker(worker_id='connections-isolation', dispatch=False, platform=False)
        claimed = c.execute("update public.kalmex_jobs set status = 'working', worker_id = %s, claimed_at = now(), "
                            'heartbeat_at = now(), attempt_count = attempt_count + 1 where id = %s returning *',
                            (runner.worker_id, queued[str(wb)]['id'])).fetchone()
        asyncio.run(runner.execute({k: (str(v) if k in ('id', 'user_id') else v) for k, v in claimed.items()}))
        done = c.execute('select status, result from public.kalmex_jobs where id = %s', (claimed['id'],)).fetchone()
        c.execute("update public.kalmex_jobs set status = 'cancelled' where schedule_key = 'connection_health' "
                  "and status = 'waiting' and user_id = %s", (wa,))
    w['received'].append(json.dumps(done['result'], default=str))
    count(w, "the worker runs B's health job: B's connection only", done['status'] == 'completed'
          and (done['result'] or {}).get('checked') == 1, str(done))
    after = a_fingerprint(w)
    count(w, "A's connection, vault values and provider calls unchanged by B's jobs", after == before, 'changed')
    received = '\n'.join(w['received'])
    count(w, "0 of A's tokens, ids, labels, accounts or states anywhere B received", not leaked(w, received),
          str(leaked(w, received))[:120])
    report(w)


def test_6d_every_changing_connection_route_needs_the_admin_role_and_a_member_never_reaches_the_revoke(world):
    """VERIFY.md V3 and W6: a route that lost its role checks must be named, and a member's disconnect must not
    end the business's grant at the provider even then (the database checks the role before the revoke)."""
    w = world
    s, wa = w['s'], w['wa']
    from db.tools.route_inventory import inventory
    from services.auth import ROLE_RULES
    member = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')",
                  (wa, member.user_id))
    # every member may list and check; everything else under /connections changes a connection
    members_may = {'GET /connections', 'GET /connections/oauth/return', 'POST /connections/{connection_id}/check'}
    changing = [e for e in inventory(s.main.app) if e['path'].startswith('/connections')
                and f"{e['method']} {e['path']}" not in members_may]
    assert len(changing) >= 5, changing
    for e in changing:
        key = f"{e['method']} {e['path']}"
        count(w, 'every changing connection route is admin-only at the gate (ROLE_RULES)',
              ROLE_RULES.get(key) == 'admin', f'{key}: not in ROLE_RULES as admin')
        route = next(r for r in s.main.app.routes if getattr(r, 'path', '') == e['path'] and e['method'] in getattr(r, 'methods', ()))
        deps = [getattr(d.call, '__name__', '') for d in route.dependant.dependencies]
        count(w, 'every changing connection route is admin-only at the route (require_role)',
              'require_admin' in deps, f'{key}: no require_role(admin) on the route')
    bodies = {'POST /connections/start': {'provider': 'google', 'label': 'Member try', 'services': ['mail']},
              'PATCH /connections/{connection_id}': {'label': 'Member took it'},
              'POST /connections/oauth/complete': {'state': f"{wa}.{'x' * 43}", 'code': '4/0' + 'x' * 30}}
    before = a_fingerprint(w)
    revokes = lambda: w['google'].admin('GET', 'calls', params={'grant_type': 'revoke'})['count']  # noqa: E731
    revoked_before = revokes()
    for e in changing:
        key = f"{e['method']} {e['path']}"
        for cid in ids_of_a(w):
            path = e['path'].replace('{connection_id}', cid)
            kw = {'json': bodies[key]} if key in bodies else {}
            r = s.call(e['method'], path, member.token, wa, **kw)
            count(w, "a member of A changing A's connection: 403", r.status_code == 403, f'{key}: {r.status_code} {r.text[:80]}')
            if '{connection_id}' not in e['path']:
                break
    for force in (False, True):
        r = s.call('DELETE', f"/connections/{w['ca']}" + ('?force=true' if force else ''), member.token, wa)
        count(w, "a member of A changing A's connection: 403", r.status_code == 403, f'DELETE force={force}: {r.status_code}')
    count(w, "a member's disconnect never reaches the provider's revoke (DELETE /connections/{connection_id})",
          revokes() == revoked_before, f'DELETE /connections/{{connection_id}}: {revokes() - revoked_before} revoke calls')
    live = [t for t in h.tokens_of(w['google'], w['ea']) if t['live'] and t['kind'] == 'refresh']
    count(w, "a member's disconnect never reaches the provider's revoke (DELETE /connections/{connection_id})",
          bool(live), "DELETE /connections/{connection_id}: A's grant was revoked")
    count(w, "A's connections unchanged by its member's tries", a_fingerprint(w) == before, 'changed')
    report(w, final=True)


def test_provider_listing_uses_keys_for_every_workspace_role(world, monkeypatch):
    s, workspace = world['s'], world['wa']
    people = {'owner': world['a'], 'admin': s.sign_up(), 'member': s.sign_up()}
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for role in ('admin', 'member'):
            c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                      (workspace, people[role].user_id, role))

    for configured in (True, False):
        if not configured:
            monkeypatch.delenv('GOOGLE_OAUTH_CLIENT_ID')
            monkeypatch.delenv('KALMEX_BACKEND_URL', raising=False)
        for role, person in people.items():
            response = s.call('GET', '/connections', person.token, workspace)
            assert response.status_code == 200, role
            assert 'GOOGLE_OAUTH' not in response.text, role
            assert 'KALMEX_BACKEND_URL' not in response.text, role
            view = response.json()
            assert view['can_change'] == (role != 'member'), role
            # fix 1: the window learns whether the owner-only tools serve this person (they serve only owners)
            assert view['owner'] is (role == 'owner'), role
            providers = view['providers']
            assert providers, role
            for provider in providers:
                assert provider.keys() == {'provider', 'configured', 'revocable', 'services'}, role
                # S23 - CONNECTIONS-LIST: each listed service carries its live tools, whether it only reads, whom its
                # tools serve, which connections its tools read and write to, and what its Connect asks for
                assert all(service.keys() == {'key', 'tools', 'read_only', 'serves', 'reads', 'writes', 'asks', 'modes'}
                           and service['tools']
                           for service in provider['services']), role
            google = next(provider for provider in providers if provider['provider'] == 'google')
            assert google['configured'] is configured, role
            # only the services with a live tool on this build are listed: Gmail (with its drafts) and Calendar
            assert {service['key'] for service in google['services']} == {'mail', 'calendar'}, role
            assert next(service for service in google['services'] if service['key'] == 'mail')['serves'] == 'owner', role


def report(w, final=False):
    rows = {k: {'checks': v[0], 'held': v[1], 'problems': v[2][:5]} for k, v in w['counts'].items()}
    print('\n[connections isolation]', json.dumps(rows, indent=1))
    if final and os.getenv('KALMEX_WRITE_EVIDENCE') == '1':
        h.evidence('test-6-isolation.json', {
            'what': 'test 6: A and B each connect a different account; B calls every connection route (from the route '
                    'inventory) and every connection function with A ids, and runs its jobs', 'checks': rows,
            'total': sum(v[0] for v in w['counts'].values()), 'held': sum(v[1] for v in w['counts'].values()),
            'pass': all(v[0] == v[1] for v in w['counts'].values())})
    bad = {k: v[2] for k, v in w['counts'].items() if v[0] != v[1]}
    # a string, so pytest prints it whole: every failed check by name (the mutation check reads the names)
    assert not bad, json.dumps({k: [str(x)[:100] for x in v[:2]] for k, v in bad.items()})
