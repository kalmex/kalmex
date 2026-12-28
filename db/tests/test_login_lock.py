"""S87 login lock, release A: the shared password count per account, on the full local stack with fakes only.

S87 - SECURITY-LAND: the route tests run in both password count modes (`counting`): "hook" (the auth stand-in runs
Kalmex's password verification hook, the one writer) and "route" (no password hook: the route counts and the
stand-in runs Kalmex's custom access token hook, which refuses a password token while paused). The tests that call
kalmex_password_attempt and kalmex_password_admit hold the live release's functions until the contract step.
"""
import hashlib
import uuid

import httpx
import psycopg
import pytest

from db.tests.appstack import PASSWORD

HTTP = httpx.Client(timeout=30)
WRONG = {'error': 'invalid_credentials'}
NEW_TABLES = ('session_activity', 'password_attempts', 'password_proofs', 'password_sessions')


def key_of(email):
    return hashlib.sha256(email.strip().lower().encode()).hexdigest()


def sign_in(s, email, password=PASSWORD):
    return s.call('POST', '/auth/password', json={'email': email, 'password': password})


def move_window(s, email, minutes):
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('update kalmex_private.password_attempts set window_start=window_start-make_interval(mins=>%s) '
                  'where account_hash=%s', (minutes, key_of(email)))


@pytest.fixture(params=['hook', 'route'])
def counting(app_stack, request, monkeypatch):
    """The auth service's hooks as a deployment has them, and the backend's KALMEX_PASSWORD_COUNT to match."""
    saved = app_stack.stack.hooks, app_stack.stack.token_hook
    app_stack.stack.hooks, app_stack.stack.token_hook = request.param == 'hook', request.param == 'route'
    monkeypatch.setenv('KALMEX_PASSWORD_COUNT', request.param)
    try:
        yield app_stack
    finally:
        app_stack.stack.hooks, app_stack.stack.token_hook = saved


def test_ten_wrong_then_the_right_password_is_refused_until_the_window_ends(counting):
    s = counting
    person, ws = s.owner_with_workspace('Login lock')
    for n in range(10):
        r = sign_in(s, person.email, f'wrong password {n}')
        assert (r.status_code, r.json()['error'], r.json()['tries_left']) == (401, 'invalid_credentials', 9 - n)
        assert (r.json()['retry_after_seconds'] > 0) == (n == 9)
    r = sign_in(s, person.email)
    assert r.status_code == 429 and r.json()['error'] == 'sign_in_paused', r.text
    assert 0 < r.json()['retry_after_seconds'] <= 900
    assert r.headers['Retry-After'] == str(r.json()['retry_after_seconds'])
    move_window(s, person.email, 14)
    assert sign_in(s, person.email).status_code == 429          # 14 minutes later: still paused
    move_window(s, person.email, 2)
    r = sign_in(s, person.email)                                # 16 minutes after the window began
    assert r.status_code == 200, r.text
    assert s.call('GET', '/workspaces', r.json()['access_token'], ws).status_code == 200


def test_the_count_is_per_account_ignores_case_and_spaces_and_lives_in_the_database(counting):
    s = counting
    a, _ = s.owner_with_workspace('Count A')
    b, _ = s.owner_with_workspace('Count B')
    variants = (f'  {a.email.upper()}  ', a.email.title(), a.email)
    for n in range(10):
        assert sign_in(s, variants[n % 3], 'wrong').status_code == 401
    assert sign_in(s, a.email).status_code == 429
    assert sign_in(s, f' {a.email.upper()}').status_code == 429
    assert sign_in(s, b.email).status_code == 200                # another account is not paused
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        rows = c.execute('select account_hash,attempts from kalmex_private.password_attempts where account_hash=any(%s)',
                         ([key_of(a.email), hashlib.sha256(variants[0].encode()).hexdigest()],)).fetchall()
    assert rows == [(key_of(a.email), 10)], rows


def test_answers_do_not_show_whether_an_address_has_an_account(counting):
    s = counting
    real, _ = s.owner_with_workspace('Enumeration')
    unknown = f'nobody-{uuid.uuid4().hex[:8]}@example.com'
    for n in range(9):
        r1, r2 = sign_in(s, real.email, 'wrong'), sign_in(s, unknown, 'wrong')
        assert (r1.status_code, r1.json()) == (r2.status_code, r2.json()) == (
            401, {**WRONG, 'tries_left': 9 - n, 'retry_after_seconds': 0},
        )


def test_the_email_sign_in_link_works_during_the_lock(counting):
    s = counting
    person, ws = s.owner_with_workspace('Link during lock')
    for _ in range(10):
        sign_in(s, person.email, 'wrong')
    assert sign_in(s, person.email).status_code == 429
    assert s.auth('otp', {'email': person.email, 'create_user': False}).status_code == 200
    link = [m for m in s.stack.mailbox if m['to'] == person.email and m['kind'] == 'magiclink'][-1]
    r = s.auth('verify', {'type': 'email', 'token_hash': link['token_hash']})
    assert r.status_code == 200, r.text
    assert s.call('GET', '/workspaces', r.json()['access_token'], ws).status_code == 200


def test_the_auth_service_lockout_is_also_a_pause_at_the_route(app_stack, monkeypatch):
    # S87 - SECURITY-LAND: the auth service's hook now counts in the route's own count, so the route knows the time
    # left and sends it (ruling F0 of the lock's fix round 1: "if the route's own lock knows the time left it sends
    # that number"); before, the hook's separate count left the route without it
    s = app_stack
    monkeypatch.setenv('KALMEX_PASSWORD_COUNT', 'hook')
    person, _ = s.owner_with_workspace('Provider lockout')
    for _ in range(10):
        s.auth('token', {'email': person.email, 'password': 'incorrect'}, params={'grant_type': 'password'})
    r = sign_in(s, person.email)
    assert (r.status_code, r.json()['error']) == (429, 'sign_in_paused'), r.text
    assert 0 < r.json()['retry_after_seconds'] <= 900 and r.headers['Retry-After'] == str(r.json()['retry_after_seconds'])


def test_the_count_is_server_only(app_stack):
    s = app_stack
    person, ws = s.owner_with_workspace('Server only count')
    account = uuid.uuid4().hex + uuid.uuid4().hex
    url = f'{s.stack.url}/rest/v1/rpc/kalmex_password_attempt'
    anon = {'apikey': s.stack.anon_key}
    member = {**anon, 'Authorization': f'Bearer {person.token}'}
    state = f'{s.stack.url}/rest/v1/rpc/kalmex_password_state'      # S87 - SECURITY-LAND: the one read of the count
    for headers in (anon, member, {**member, 'X-Kalmex-Workspace': ws}):
        for address, args in ((url, {'p_account': account}),
                              (state, {'p_account': account, 'p_wrong': 'route', 'p_prune': False})):
            r = HTTP.post(address, headers=headers, json=args)
            assert r.status_code in (401, 403) and 'permission denied' in r.text, (headers.keys(), r.status_code, r.text)
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for role in ('anon', 'authenticated'):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with c.transaction():
                    c.execute('set local role ' + role)
                    c.execute('select public.kalmex_password_attempt(%s)', (account,))
        assert c.execute('select count(*) from kalmex_private.password_attempts where account_hash=%s',
                         (account,)).fetchone()[0] == 0
    server = {'apikey': s.stack.service_key, 'Authorization': f'Bearer {s.stack.service_key}'}
    r = HTTP.post(url, headers={**server, 'X-Kalmex-Workspace': ws}, json={'p_account': account})
    assert r.status_code >= 400 and 'workspace access denied' in r.text, r.text
    r = HTTP.post(state, headers={**server, 'X-Kalmex-Workspace': ws},
                  json={'p_account': account, 'p_wrong': None, 'p_prune': False})
    assert r.status_code >= 400 and 'workspace access denied' in r.text, r.text
    r = HTTP.post(url, headers=server, json={'p_account': account})
    assert r.status_code == 200 and uuid.UUID(r.json()), r.text


def test_the_route_uses_the_server_role_for_the_count_only(counting):
    from services import supabase_client as db
    s = counting
    person, _ = s.owner_with_workspace('Count scope')
    db.reset_service_key_uses()
    assert sign_in(s, person.email).status_code == 200
    uses = {k: v for k, v in db.service_key_uses().items() if k != 'job:socket_access_events'}
    assert uses == {'login:kalmex_password_state': 1}, uses       # one read; no reservation


def test_rows_outside_the_window_are_removed(app_stack):
    s = app_stack
    old = [uuid.uuid4().hex + uuid.uuid4().hex for _ in range(300)]
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        with c.cursor() as cur:
            cur.executemany("insert into kalmex_private.password_attempts values (%s, now()-interval '16 minutes', 5)",
                            [(k,) for k in old])
            cur.executemany("insert into kalmex_private.password_proofs(account_hash,created_at) "
                            "values (%s, now()-interval '16 minutes')", [(k,) for k in old])
        account = uuid.uuid4().hex + uuid.uuid4().hex
        for _ in range(30):
            c.execute('select public.kalmex_password_attempt(%s)', (account,))
        assert c.execute('select count(*) from kalmex_private.password_attempts where account_hash=any(%s)',
                         (old,)).fetchone()[0] == 0
        assert c.execute('select count(*) from kalmex_private.password_proofs where account_hash=any(%s)',
                         (old,)).fetchone()[0] == 0
        # one account keeps one count and at most ten live proofs, however often it is tried
        assert c.execute('select count(*), max(attempts) from kalmex_private.password_attempts where account_hash=%s',
                         (account,)).fetchone() == (1, 30)
        assert c.execute('select count(*) from kalmex_private.password_proofs where account_hash=%s',
                         (account,)).fetchone()[0] == 10


def test_the_count_reaches_ten_and_starts_again_after_the_window(app_stack):
    with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as c:
        account, other = uuid.uuid4().hex * 2, uuid.uuid4().hex * 2
        for _ in range(10):
            assert c.execute('select public.kalmex_password_attempt(%s)', (account,)).fetchone()[0]
        assert not c.execute('select public.kalmex_password_attempt(%s)', (account,)).fetchone()[0]
        assert c.execute('select public.kalmex_password_attempt(%s)', (other,)).fetchone()[0]
        c.execute("update kalmex_private.password_attempts set window_start=now()-interval '16 minutes' "
                  "where account_hash=%s", (account,))
        assert c.execute('select public.kalmex_password_attempt(%s)', (account,)).fetchone()[0]


def test_the_admission_proof_is_bound_to_the_account_and_used_once(app_stack):
    s = app_stack
    a, _ = s.owner_with_workspace('Proof A')
    b, _ = s.owner_with_workspace('Proof B')
    raw = s.auth('token', {'email': a.email, 'password': PASSWORD}, params={'grant_type': 'password'}).json()

    def proof(email):
        with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
            return str(c.execute('select public.kalmex_password_attempt(%s)', (key_of(email),)).fetchone()[0])

    def admit(value):
        return HTTP.post(f'{s.stack.url}/rest/v1/rpc/kalmex_password_admit', json={'p_proof': value},
                         headers={'apikey': s.stack.anon_key, 'Authorization': 'Bearer ' + raw['access_token']})
    own = proof(a.email)                   # A's count exists, so only the binding can refuse B's proof
    assert admit(proof(b.email)).status_code >= 400
    assert admit(own).status_code == 200
    assert admit(own).status_code >= 400
    cached = proof(a.email)
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for _ in range(10):
            c.execute('select public.kalmex_password_attempt(%s)', (key_of(a.email),))
    assert admit(cached).status_code >= 400
    r = HTTP.post(f'{s.stack.url}/rest/v1/rpc/kalmex_password_admit', json={'p_proof': own},
                  headers={'apikey': s.stack.anon_key})
    assert r.status_code in (401, 403), r.text


def test_an_app_request_records_the_sessions_activity_and_a_socket_recheck_does_not(app_stack):
    import asyncio
    from services import auth
    s = app_stack
    person, ws = s.owner_with_workspace('Activity')
    signed_in = s.log_in(person.email)
    sid = signed_in.claims['session_id']
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('delete from kalmex_private.session_activity where session_id=%s', (sid,))
        asyncio.run(auth.authenticate_passive(signed_in.token, ws))
        assert c.execute('select count(*) from kalmex_private.session_activity where session_id=%s',
                         (sid,)).fetchone()[0] == 0
        assert s.call('GET', '/workspaces', signed_in.token, ws).status_code == 200
        assert c.execute('select count(*) from kalmex_private.session_activity where session_id=%s',
                         (sid,)).fetchone()[0] == 1
        # S87 - SECURITY-LAND: no admission any more; the pause is enforced at the auth service itself
        assert c.execute('select count(*) from kalmex_private.password_sessions where session_id=%s',
                         (sid,)).fetchone()[0] == 0


def test_no_member_business_or_signed_out_caller_reads_the_new_tables(app_stack):
    import json
    s = app_stack
    a, wa = s.owner_with_workspace('Tables A')
    b, wb = s.owner_with_workspace('Tables B')
    assert sign_in(s, a.email, 'wrong').status_code == 401      # a live proof stays behind
    a = s.log_in(a.email)
    assert s.call('GET', '/workspaces', a.token, wa).status_code == 200
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for table in NEW_TABLES:
            assert c.execute(f'select count(*) from kalmex_private.{table}').fetchone()[0] > 0, table
        for role, who, ws in (('anon', None, None), ('authenticated', b, wb), ('authenticated', a, wa)):
            for table in NEW_TABLES:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with c.transaction():
                        c.execute('set local role ' + role)
                        if who:
                            c.execute("select set_config('request.jwt.claims',%s,true)", (json.dumps(who.claims),))
                            c.execute("select set_config('request.headers',%s,true)",
                                      (json.dumps({'x-kalmex-workspace': ws}),))
                        c.execute(f'select * from kalmex_private.{table}')
    for token, ws in ((None, None), (b.token, wb), (a.token, wa)):
        headers = {'apikey': s.stack.anon_key, **({'Authorization': f'Bearer {token}', 'X-Kalmex-Workspace': ws}
                                                  if token else {})}
        for table in NEW_TABLES:
            r = HTTP.get(f'{s.stack.url}/rest/v1/{table}', headers=headers)
            assert r.status_code >= 400 and a.email not in r.text, (table, r.status_code)
    r = HTTP.post(f'{s.stack.url}/rest/v1/rpc/kalmex_session_touch', json={}, headers={'apikey': s.stack.anon_key})
    assert r.status_code in (401, 403), r.text


# ------------------------------------------------------------------ fix round 1 (independent check M2, L1, L2, L4, CK2)

def attempts_of(s, email):
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        row = c.execute('select attempts from kalmex_private.password_attempts where account_hash=%s',
                        (key_of(email),)).fetchone()
    return row[0] if row else None


def test_only_wrong_passwords_count(counting):
    """L2: eleven right passwords in a row all sign in and count nothing; earlier wrong ones stay counted, so the
    lock after ten wrong ones in the window still holds."""
    s = counting
    person, _ = s.owner_with_workspace('Right passwords')
    for n in range(11):
        r = sign_in(s, person.email)
        assert r.status_code == 200, (n, r.text)
    assert (attempts_of(s, person.email) or 0) == 0
    for n in range(9):
        assert sign_in(s, person.email, f'wrong {n}').status_code == 401
    assert sign_in(s, person.email).status_code == 200
    assert attempts_of(s, person.email) == 9                    # left as it was, not cleared
    assert sign_in(s, person.email, 'wrong 9').status_code == 401
    assert sign_in(s, person.email).status_code == 429           # ten wrong in the window: paused
    move_window(s, person.email, 16)
    assert sign_in(s, person.email).status_code == 200


def test_a_given_back_attempt_does_not_count(app_stack):
    """The route gives back an attempt that tested no password (M2) with its own proof, for its own account."""
    with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as c:
        account, other = uuid.uuid4().hex * 2, uuid.uuid4().hex * 2

        def take(who):
            return c.execute('select public.kalmex_password_attempt(%s)', (who,)).fetchone()[0]

        def give(who, proof):
            assert c.execute('select public.kalmex_password_attempt(%s,%s)', (who, proof)).fetchone()[0] is None

        def count(who):
            return c.execute('select attempts from kalmex_private.password_attempts where account_hash=%s',
                             (who,)).fetchone()[0]
        proofs = [take(account) for _ in range(10)]
        assert all(proofs) and not take(account)                 # paused at eleven
        give(account, proofs[0])
        assert count(account) == 10
        foreign = take(other)
        give(account, foreign)                                   # another account's proof gives nothing back
        give(account, uuid.uuid4())                              # nor does an unknown one
        give(account, proofs[0])                                 # nor the same proof twice
        assert count(account) == 10 and count(other) == 1
        c.execute('update kalmex_private.password_attempts set attempts=1,window_start=now() where account_hash=%s',
                  (account,))
        give(account, proofs[1])                                 # made in the window before: the new one keeps 1
        assert count(account) == 1
        give(account, take(account))                             # made in this window: given back
        assert count(account) == 1


def test_an_aged_proof_does_not_admit(app_stack):
    """Plant CK2: a proof older than fifteen minutes is refused even when nothing cleaned it up yet."""
    s = app_stack
    person, _ = s.owner_with_workspace('Aged proof')
    raw = s.auth('token', {'email': person.email, 'password': PASSWORD}, params={'grant_type': 'password'}).json()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        aged = c.execute('select public.kalmex_password_attempt(%s)', (key_of(person.email),)).fetchone()[0]
        fresh = c.execute('select public.kalmex_password_attempt(%s)', (key_of(person.email),)).fetchone()[0]
        c.execute("update kalmex_private.password_proofs set created_at=now()-interval '16 minutes' where proof=%s",
                  (aged,))

    def admit(value):
        return HTTP.post(f'{s.stack.url}/rest/v1/rpc/kalmex_password_admit', json={'p_proof': str(value)},
                         headers={'apikey': s.stack.anon_key, 'Authorization': 'Bearer ' + raw['access_token']})
    r = admit(aged)
    assert r.status_code >= 400 and 'invalid admission proof' in r.text, r.text
    assert admit(fresh).status_code == 200


def test_one_call_cleans_up_a_bounded_number_of_expired_rows(app_stack):
    """L4: after a flood, one sign-in removes at most 100 expired proofs and 100 expired counts."""
    with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as c:
        for _ in range(50):                                      # earlier tests' leftovers first
            c.execute('select public.kalmex_password_attempt(%s)', (uuid.uuid4().hex * 2,))
        old = [uuid.uuid4().hex + uuid.uuid4().hex for _ in range(250)]
        with c.cursor() as cur:
            cur.executemany("insert into kalmex_private.password_attempts values (%s, now()-interval '16 minutes', 5)",
                            [(k,) for k in old])
            cur.executemany("insert into kalmex_private.password_proofs(account_hash,created_at) "
                            "values (%s, now()-interval '16 minutes')", [(k,) for k in old])

        def left():
            return (c.execute('select count(*) from kalmex_private.password_proofs where account_hash=any(%s)',
                              (old,)).fetchone()[0],
                    c.execute('select count(*) from kalmex_private.password_attempts where account_hash=any(%s)',
                              (old,)).fetchone()[0])
        c.execute('select public.kalmex_password_attempt(%s)', (uuid.uuid4().hex * 2,))
        proofs, counts = left()
        assert proofs >= 150 and counts >= 150, (proofs, counts)
        for _ in range(3):
            c.execute('select public.kalmex_password_attempt(%s)', (uuid.uuid4().hex * 2,))
        assert left() == (0, 0)
