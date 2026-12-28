"""The worker clean-up of the count and the feedback for known and unknown addresses, on the local stack.

S87 - SECURITY-LAND removed the route's reservation, so nothing is given back any more: the give-back tests of the
lock branch went with it (an attempt is counted only where a password was really checked)."""
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import psycopg


def _prune(conn):
    return conn.execute('select public.kalmex_password_state(null, null, true)').fetchone()[0]


def test_worker_drain_has_a_hard_batch_size_and_leaves_sign_in_fast(app_stack):
    prefix, fresh = uuid.uuid4().hex, uuid.uuid4().hex * 2
    with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as conn:
        conn.execute("""insert into kalmex_private.password_attempts(account_hash, window_start, attempts)
                       select %s || md5(n::text), now()-interval '16 minutes', 1
                       from generate_series(1, 100000) n""", (prefix,))
        conn.execute("""insert into kalmex_private.password_proofs(account_hash, created_at)
                        select account_hash, now()-interval '16 minutes'
                        from kalmex_private.password_attempts where starts_with(account_hash,%s)""", (prefix,))
        draining = Event()

        def drain():
            with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as worker:
                drained = _prune(worker)
                draining.set()
                assert 0 < drained <= 100
                while removed := _prune(worker):
                    assert 0 < removed <= 100
                    drained += removed
                return drained

        with ThreadPoolExecutor(max_workers=1) as pool:
            work = pool.submit(drain)
            assert draining.wait(timeout=10)
            started = time.perf_counter()
            state = conn.execute("select public.kalmex_password_state(%s, 'route', false)", (fresh,)).fetchone()[0]
            assert state['tries_left'] == 9
            elapsed = time.perf_counter() - started
            assert work.result(timeout=180) >= 200000
        assert elapsed < 0.1, f'counted sign-in took {elapsed * 1000:.1f} ms during cleanup'
        assert not conn.execute('select 1 from kalmex_private.password_attempts where starts_with(account_hash,%s)',
                                (prefix,)).fetchone()

def test_gateway_failures_write_nothing_at_the_route(app_stack, monkeypatch):
    import json
    from types import SimpleNamespace

    import httpx
    from db.tests.appstack import PASSWORD
    from services import security_login

    stack = app_stack
    person, _ = stack.owner_with_workspace('Gateway failure')
    checked = 0

    def fail_after_check(request):
        nonlocal checked
        assert request.url.path == '/auth/v1/token'
        credentials = json.loads(request.content)
        assert credentials['email'] == person.email
        assert credentials['password'] != PASSWORD
        checked += 1
        return httpx.Response(502)

    fake_provider = SimpleNamespace(
        AsyncClient=lambda **kwargs: httpx.AsyncClient(transport=httpx.MockTransport(fail_after_check), **kwargs),
        ReadTimeout=httpx.ReadTimeout,
        HTTPError=httpx.HTTPError,
    )
    monkeypatch.setattr(security_login, 'httpx', fake_provider)
    for attempt in range(30):
        response = stack.call('POST', '/auth/password',
                              json={'email': person.email, 'password': 'Incorrect local test password'})
        assert (response.status_code, response.json()) == (503, {'error': 'auth_unavailable'})
    feedback = stack.call('POST', '/auth/password', json={'email': person.email, 'status_only': True})
    assert feedback.json()['tries_left'] == 10          # the route reserved nothing and gave nothing back
    assert checked == 30


def test_password_feedback_matches_for_known_and_unknown_addresses(app_stack):
    from db.tests.appstack import PASSWORD
    from services.security_login import account_key

    person, _ = app_stack.owner_with_workspace('Password feedback')
    missing = f'{uuid.uuid4().hex}@example.test'

    def status(email):
        return app_stack.call('POST', '/auth/password', json={'email': email, 'status_only': True})

    for attempt in range(1, 12):
        if attempt >= 10:
            # Match elapsed time for the two addresses independently of provider call duration.
            with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as conn:
                conn.execute("update kalmex_private.password_attempts set window_start=now()-interval '14 minutes' "
                             "where account_hash in (%s, %s)", (account_key(person.email), account_key(missing)))
        results = [app_stack.call('POST', '/auth/password', json={'email': email, 'password': 'Wrong password'})
                   for email in (person.email, missing)]
        expected_status = 401 if attempt <= 10 else 429
        assert [r.status_code for r in results] == [expected_status, expected_status]
        if attempt <= 10:
            assert [r.json()['tries_left'] for r in results] == [10 - attempt] * 2
        for result in results:
            if attempt >= 10:
                assert 0 < result.json()['retry_after_seconds'] <= 900
            else:
                assert result.json()['retry_after_seconds'] == 0
            if attempt == 11:
                assert int(result.headers['Retry-After']) == result.json()['retry_after_seconds']
        assert results[0].json().keys() == results[1].json().keys()
        for field in results[0].json().keys() - {'retry_after_seconds'}:
            assert results[0].json()[field] == results[1].json()[field]

        if attempt == 1:
            success = app_stack.call('POST', '/auth/password', json={'email': person.email, 'password': PASSWORD})
            assert success.status_code == 200
            assert status(person.email).json() == status(missing).json() == {
                'tries_left': 9, 'retry_after_seconds': 0,
            }

    # Put both addresses at the same point in their window to compare the exact public answers.
    with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as conn:
        conn.execute("update kalmex_private.password_attempts set window_start=now()-interval '14 minutes 55 seconds' "
                     "where account_hash in (%s, %s)", (account_key(person.email), account_key(missing)))
    responses = [app_stack.call('POST', '/auth/password', json={'email': email, 'password': 'Wrong password'})
                 for email in (person.email, missing)]
    assert [r.status_code for r in responses] == [429, 429]
    assert responses[0].json() == responses[1].json()
    with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as conn:
        assert conn.execute('select attempts from kalmex_private.password_attempts '
                            'where account_hash in (%s, %s)',
                            (account_key(person.email), account_key(missing))).fetchall() == [(10,), (10,)]
    assert 0 < responses[0].json()['retry_after_seconds'] <= 5
    for email in (person.email, missing):
        assert 0 < status(email).json()['retry_after_seconds'] <= 5

    with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as conn:
        conn.execute("update kalmex_private.password_attempts set window_start=now()-interval '15 minutes 1 second' "
                     "where account_hash in (%s, %s)", (account_key(person.email), account_key(missing)))
    assert status(person.email).json() == status(missing).json() == {'tries_left': 10, 'retry_after_seconds': 0}
