"""S87 - SECURITY-LAND: one wrong-password count per account, and the pause on every password door (DECISIONS 10).

Two modes, as a deployment's auth service has its hooks (the `mode` fixture sets the auth stand-in and the backend):
  hook   the password verification hook (kalmex_private.sign_in_try_hook) counts every password the auth service
         checks and refuses every password while paused; the route only reads the count
  route  no password hook: the route counts the wrong passwords it sees, and the custom access token hook
         (kalmex_private.sign_in_token_hook) refuses a password token while paused, whichever door asked; wrong
         passwords sent straight to the auth service are under its own limits only (the weaker mode)
Per address (the flood limit): services/security_rates.SIGN_IN, written by the password route only. The e-mail link
and the token refresh are the owner's way back during a pause: neither counted nor refused.
"""
import hashlib
import re
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient

from db.tests.appstack import PASSWORD

ROOT = Path(__file__).resolve().parents[2]
HTTP = httpx.Client(timeout=30)
ONE_COUNT = ROOT / 'supabase' / 'migrations' / '20261126180000_sign_in_one_count.sql'


def key_of(email):
    return hashlib.sha256(email.strip().lower().encode()).hexdigest()


@pytest.fixture(params=['hook', 'route'])
def mode(app_stack, request, monkeypatch):
    s = app_stack
    saved = s.stack.hooks, s.stack.token_hook
    s.stack.hooks, s.stack.token_hook = request.param == 'hook', request.param == 'route'
    monkeypatch.setenv('KALMEX_PASSWORD_COUNT', request.param)
    from services import security_rates
    monkeypatch.setattr(security_rates, '_edge_counts', OrderedDict())
    for kind in ('password', 'status'):       # one fixed minute, so no window turns during a test
        monkeypatch.setitem(security_rates.SIGN_IN, kind,
                            security_rates.AddressRate(per_address=60, total=6000, clock=lambda: 1000.0))
    try:
        yield request.param
    finally:
        s.stack.hooks, s.stack.token_hook = saved


def device(s, address, agent):
    """A browser on another machine: its own socket address and its own user agent, through the real backend."""
    app = s.main.app

    async def with_peer(scope, receive, send):
        await app(dict(scope, client=(address, 40000)), receive, send)

    client = TestClient(with_peer)
    client.headers['User-Agent'] = agent
    return client


def route(client, email, password=PASSWORD):
    return client.post('/auth/password', json={'email': email, 'password': password})


def status(client, email):
    return client.post('/auth/password', json={'email': email, 'status_only': True})


def straight(s, email, password, agent='Some app'):
    """A password sent straight to the auth service, as anyone can."""
    return HTTP.post(f'{s.stack.url}/auth/v1/token', params={'grant_type': 'password'},
                     json={'email': email, 'password': password},
                     headers={'apikey': s.stack.anon_key, 'User-Agent': agent})


def counts(s, email):
    """(the one count, rows of any other password count)."""
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        attempts = c.execute('select attempts from kalmex_private.password_attempts where account_hash=%s',
                             (key_of(email),)).fetchone()
        other = c.execute("select (select count(*) from kalmex_private.sign_in_failures where bucket like "
                          "'signin:password:%%') + (select count(*) from kalmex_private.sign_in_locks where bucket "
                          "like 'signin:password:%%') + (select count(*) from kalmex_private.password_proofs "
                          "where account_hash=%s)", (key_of(email),)).fetchone()[0]
    return (attempts[0] if attempts else 0), other


def address_counts(identity):
    from services import security_rates
    edge = {key: hits for key, (_window, hits) in security_rates._edge_counts.items() if key[1] == identity}
    return (security_rates.SIGN_IN['password'].addresses.get(identity, 0),
            security_rates.SIGN_IN['status'].addresses.get(identity, 0), edge)


def test_every_door_counts_a_try_once_and_the_pause_holds_on_every_device(app_stack, mode):
    s = app_stack
    person = s.sign_up()
    laptop, tablet = device(s, '198.18.0.10', 'Laptop browser'), device(s, '198.18.0.30', 'Tablet browser')
    # the password route, from the laptop: each wrong password counted once per account and once per address
    for n in range(4):
        r = route(laptop, person.email, f'wrong {n}')
        assert (r.status_code, r.json()['tries_left']) == (401, 9 - n), r.text
    assert counts(s, person.email) == (4, 0)
    assert address_counts('198.18.0.10') == (4, 0, {})
    # status reads read the count and write nothing to it; counted per address in their own entry
    for _ in range(5):
        assert status(tablet, person.email).json()['tries_left'] == 6
    assert counts(s, person.email) == (4, 0)
    assert address_counts('198.18.0.30') == (0, 5, {})
    # passwords straight at the auth service: the same count in mode hook; its own limits only in mode route
    for n in range(3):
        assert straight(s, person.email, f'straight {n}').status_code == 400
    assert counts(s, person.email) == ((7 if mode == 'hook' else 4), 0)
    # the e-mail link and the token refresh: neither counted
    assert s.auth('otp', {'email': person.email, 'create_user': False}).status_code == 200
    link = [m for m in s.stack.mailbox if m['to'] == person.email and m['kind'] == 'magiclink'][-1]
    linked = s.auth('verify', {'type': 'email', 'token_hash': link['token_hash']})
    assert linked.status_code == 200, linked.text
    refreshed = s.auth('token', {'refresh_token': linked.json()['refresh_token']}, params={'grant_type': 'refresh_token'})
    assert refreshed.status_code == 200, refreshed.text
    # wrong passwords from another device reach the pause: ten in all
    desk = device(s, '198.18.0.40', 'Desk browser')
    while counts(s, person.email)[0] < 10:
        assert route(desk, person.email, 'desk guess').status_code == 401
    assert counts(s, person.email) == (10, 0)

    # the pause holds on every device and every password door, the right password too, with one countdown
    paused = route(device(s, '198.18.0.50', 'New browser'), person.email)
    assert (paused.status_code, paused.json()['error']) == (429, 'sign_in_paused'), paused.text
    assert 0 < paused.json()['retry_after_seconds'] <= 900
    assert straight(s, person.email, PASSWORD, 'Another app').status_code == 429
    left = status(device(s, '198.18.0.60', 'Other tablet'), person.email).json()
    assert left['tries_left'] == 0 and abs(left['retry_after_seconds'] - paused.json()['retry_after_seconds']) <= 2
    assert counts(s, person.email) == (10, 0)
    # the owner's way back still works during the pause and changes nothing
    assert s.auth('otp', {'email': person.email, 'create_user': False}).status_code == 200
    link = [m for m in s.stack.mailbox if m['to'] == person.email and m['kind'] == 'magiclink'][-1]
    assert s.auth('verify', {'type': 'email', 'token_hash': link['token_hash']}).status_code == 200
    assert s.auth('token', {'refresh_token': refreshed.json()['refresh_token']},
                  params={'grant_type': 'refresh_token'}).status_code == 200
    assert counts(s, person.email) == (10, 0)
    from services import security_rates
    assert not [key for key in security_rates._edge_counts if key[1].startswith('198.18.')]


def test_parallel_tries_from_many_devices_never_pass_the_limit_or_the_pause(app_stack, mode):
    """The check's High 1: many requests at once, through both doors, against one account."""
    s = app_stack
    person = s.sign_up()

    def one(n):
        if n % 2 and mode == 'hook':
            return straight(s, person.email, f'parallel {n}', f'App {n}').status_code
        return route(device(s, f'198.19.{n // 250}.{n % 250 + 1}', f'Browser {n}'), person.email,
                     f'parallel {n}').status_code
    with ThreadPoolExecutor(max_workers=12) as pool:
        answers = list(pool.map(one, range(40)))
    assert counts(s, person.email) == (10, 0), answers
    assert set(answers) <= {400, 401, 429}
    with ThreadPoolExecutor(max_workers=8) as pool:
        right = list(pool.map(lambda n: (route(device(s, f'198.20.0.{n + 1}', 'Owner'), person.email).status_code
                                         if n % 2 else straight(s, person.email, PASSWORD).status_code), range(8)))
    assert right == [429] * 8, right                       # no door hands out a session during the pause
    assert counts(s, person.email) == (10, 0)


def test_a_made_up_address_gets_the_same_numbers(app_stack, mode):
    s = app_stack
    person, missing = s.sign_up(), f'nobody-{uuid.uuid4().hex[:8]}@example.test'
    laptop = device(s, '198.18.2.10', 'Laptop browser')
    for n in range(3):
        real, unknown = route(laptop, person.email, 'wrong'), route(laptop, missing, 'wrong')
        assert (real.status_code, real.json()) == (unknown.status_code, unknown.json()) == (
            401, {'error': 'invalid_credentials', 'tries_left': 9 - n, 'retry_after_seconds': 0})


MIGRATION_FOLDERS = (ROOT / 'supabase' / 'migrations', ROOT / 'supabase' / 'review',
                     ROOT / 'docs' / 'evidence' / 'security-land' / 'next-release')
# every allowed writer of a sign-in count, in every migration: (file, function, verb)
ALLOWED_WRITERS = {
    'kalmex_private.password_attempts': {
        # the live release's reservation; dropped by the contract step (next-release/20261203120000_...)
        ('20261116140500_security_password_lockout.sql', 'public.kalmex_password_attempt', 'insert'),
        ('20261116140500_security_password_lockout.sql', 'public.kalmex_password_attempt', 'update'),
        ('20261116140500_security_password_lockout.sql', 'public.kalmex_password_attempt', 'delete'),
        ('20261116140500_security_password_lockout.sql', 'public.kalmex_password_admit', 'update'),
        # THE writer, and the clean-up of ended windows
        (ONE_COUNT.name, 'kalmex_private.password_try', 'insert'),
        (ONE_COUNT.name, 'public.kalmex_password_state', 'delete'),
    },
    'kalmex_private.gate_attempts': {
        (ONE_COUNT.name, 'public.kalmex_gate_try', 'insert'),
        (ONE_COUNT.name, 'public.kalmex_password_state', 'delete'),
    },
}


def all_writers():
    from db.tools.sql_writers import writes_to
    found = {table: set() for table in ALLOWED_WRITERS}
    for folder in MIGRATION_FOLDERS:
        for f in sorted(folder.glob('*.sql')):
            text = f.read_text(encoding='utf-8')
            for table in ALLOWED_WRITERS:
                found[table] |= {(f.name, fn, verb) for fn, verb in writes_to(text, table)}
    return found


def test_only_the_listed_functions_write_a_sign_in_count():
    """The finished database (the start file and what follows it), read as PostgreSQL's lexer reads it, and the code."""
    from db.tools import final_schema
    from db.tools.sql_writers import tokens, writes_to
    for table, allowed in ALLOWED_WRITERS.items():
        assert set(writes_to(final_schema.text(), table)) == {(fn, verb) for _, fn, verb in allowed}, table
    body = lambda text: re.search(r'(\$\w*\$)(.*)\1', text, re.S)[2]                              # noqa: E731
    callers = {name for name, defs in final_schema.functions().items() if name != 'kalmex_private.password_try'
               and 'password_try' in [v for k, v in tokens(body(defs[-1])) if k == 'word']}
    assert callers == {'kalmex_private.sign_in_try_hook', 'public.kalmex_password_state'}, callers
    import subprocess
    names = subprocess.run(['git', 'grep', '-l', '-i', '-E', r'kalmex_password_attempt|kalmex_password_admit|password_try"?\(',
                            '--', 'backend', 'frontend/src', 'frontend/middleware.js', 'tools', 'db/smoke', 'deploy'],
                           cwd=ROOT, capture_output=True, text=True).stdout.split()
    assert names == [], names


@pytest.mark.needs_source('supabase/migrations/20261126180000_sign_in_one_count.sql')
def test_one_writer_of_the_password_count():
    """Fix round 2 of the check (Low 1): SQL read as PostgreSQL's lexer reads it (quoted names, comments, function
    bodies and EXECUTE strings) in every migration, the review folder and the contract steps: only the listed
    functions write a sign-in count; besides the hook and the state read nothing reaches password_try."""
    assert all_writers() == ALLOWED_WRITERS
    from db.tools.sql_writers import tokens
    callers = set()
    for folder in MIGRATION_FOLDERS:
        for f in sorted(folder.glob('*.sql')):
            text = f.read_text(encoding='utf-8')
            for name, body in re.findall(r'create (?:or replace )?function ([\w."]+)\(.*?\$(?:\w*)\$(.*?)\$(?:\w*)\$',
                                         text, re.S | re.I):
                words = [v for k, v in tokens(body) if k == 'word']
                if 'password_try' in words and name.replace('"', '').lower() != 'kalmex_private.password_try':
                    callers.add(name.replace('"', '').lower())
    assert callers == {'kalmex_private.sign_in_try_hook', 'public.kalmex_password_state'}, callers


@pytest.mark.parametrize('spelling', [
    'update "kalmex_private"."password_attempts" set attempts = 0;',
    'UPDATE  kalmex_private . password_attempts SET attempts = 0;',
    "do $$ begin execute 'delete from kalmex_private.password_attempts'; end $$;",
    'create function public.sneaky() returns void language sql as $f$ insert into password_attempts values (1) $f$;',
    'merge into kalmex_private."password_attempts" a using x on true when matched then delete;',
    'truncate table only kalmex_private.password_attempts;',
    # the delta check's Low 1: after an allowed writer in the same file, and in a procedure
    'create function kalmex_private.password_try() returns void language sql as $$ select 1 $$;\n'
    'insert into "kalmex_private"."password_attempts" values (1);',
    'create function public.kalmex_password_state() returns void language sql as $$ select 1 $$;\n'
    'create procedure public.sneaky() language sql as $$ delete from kalmex_private.password_attempts $$;',
])
def test_the_writer_guard_reads_every_spelling(spelling):
    from db.tools.sql_writers import writes_to
    found = writes_to(spelling, 'kalmex_private.password_attempts')
    assert found and not {f for f, _ in found} & {'kalmex_private.password_try', 'public.kalmex_password_state'}, found
    assert not writes_to('-- update kalmex_private.password_attempts\nselect 1 for update;',
                         'kalmex_private.password_attempts')


def test_the_new_hooks_belong_to_the_auth_service_only(app_stack):
    with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as c:
        for fn in ('kalmex_private.sign_in_try_hook(jsonb)', 'kalmex_private.sign_in_token_hook(jsonb)',
                   'kalmex_private.password_try(text, boolean)'):
            for role in ('anon', 'authenticated', 'service_role'):
                assert not c.execute('select has_function_privilege(%s, %s, %s)', (role, fn, 'EXECUTE')).fetchone()[0], (role, fn)
        for role in ('anon', 'authenticated'):
            assert not c.execute("select has_function_privilege(%s, 'public.kalmex_password_state(text, text, boolean)', "
                                 "'EXECUTE')", (role,)).fetchone()[0], role


def test_one_path_no_caller_of_the_old_hook_is_left():
    # rule 5 and DESIGN-EXPAND: the old hook stays in the database for the live release only; no tracked file calls it
    # except its own migration, the migration that replaces it, its S07 test, the docs and the contract tests;
    # the baseline is the migrations joined in one generated file
    import subprocess
    names = subprocess.run(['git', 'grep', '-l', 'sign_in_attempt_hook', '--', '.'], cwd=ROOT, capture_output=True,
                           text=True).stdout.split()
    allowed = {'supabase/migrations/20261027000000_account_security.sql', 'db/tests/test_sign_in_lock.py',
               'docs/ACCOUNT-SECURITY.md', 'db/tests/test_sign_in_one_count.py',
               'db/tests/test_security_storage_contract.py', 'db/tests/test_account_function_grants.py', 'tools/release/test_security_auth.py',
               'db/tools/old_steps.json'}
    left = [n for n in names if n not in allowed and not n.startswith(('docs/evidence/', 'supabase/baseline/'))]
    assert left == []


# ------------------------------------------------------------------ fix round 2 of the check (Medium 2 and 3)

def test_the_writer_is_one_statement_a_clean_up_cannot_split(app_stack):
    """Medium 3: the row is created or renewed and the try decided in one SQL statement; prunes racing writers on a
    row whose window ended never lose a try and never report a success without a row."""
    from db.tools.sql_writers import tokens
    s = app_stack
    account = uuid.uuid4().hex * 2
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        lang, body = c.execute("select l.lanname, p.prosrc from pg_proc p join pg_language l on l.oid = p.prolang "
                               "join pg_namespace n on n.oid = p.pronamespace "
                               "where n.nspname = 'kalmex_private' and p.proname = 'password_try'").fetchone()
        statements = [v for k, v in tokens(body) if k == 'punct' and v == ';']
        assert lang == 'sql' and len(statements) == 0, (lang, body)
        c.execute("insert into kalmex_private.password_attempts values (%s, now() - interval '16 minutes', 7)",
                  (account,))

    def write(_):
        with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
            return c.execute('select kalmex_private.password_try(%s, false)', (account,)).fetchone()[0]

    def prune(_):
        with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
            for _ in range(5):
                c.execute('select public.kalmex_password_state(null, null, true)')
    with ThreadPoolExecutor(max_workers=12) as pool:
        cleaners = [pool.submit(prune, n) for n in range(4)]
        answers = list(pool.map(write, range(8)))
        [f.result() for f in cleaners]
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        attempts = c.execute('select attempts from kalmex_private.password_attempts where account_hash=%s',
                             (account,)).fetchone()
    assert answers == [True] * 8 and attempts == (8,), (answers, attempts)


@pytest.mark.needs_source('backend/services/site_gate.py')
def test_the_gate_count_is_shared_by_two_processes_and_kept_over_a_restart(app_stack, monkeypatch):
    """Medium 2: the gate's count lives in the database: five tries in another backend process and five here pause
    the visitor for both, and a newly started process still finds the pause."""
    import hashlib
    import json
    import os
    import subprocess
    import sys
    s = app_stack
    monkeypatch.setenv('KALMEX_STAGING_GATE_TOKEN', hashlib.sha256(b'kalmex-staging-gate:site words').hexdigest())
    monkeypatch.setenv('KALMEX_GATE_SECRET', 'edge-secret')
    visitor = f'203.0.113.{uuid.uuid4().int % 200 + 1}'
    wrong = hashlib.sha256(b'kalmex-staging-gate:guess').hexdigest()
    right = os.environ['KALMEX_STAGING_GATE_TOKEN']
    probe = ('import json,sys\nfrom services import site_gate\n'
             'h=[(b"x-kalmex-gate-secret",b"edge-secret"),(b"x-kalmex-visitor",sys.argv[1].encode())]\n'
             'out=[site_gate.check(site_gate.GateCheck(token=sys.argv[2]),{"headers":h}).status_code '
             'for _ in range(int(sys.argv[3]))]\nprint(json.dumps(out))')

    def other_process(token, times):
        done = subprocess.run([sys.executable, '-c', probe, visitor, token, str(times)], cwd=ROOT / 'backend',
                              env=dict(os.environ, PYTHONPATH=str(ROOT / 'backend')), capture_output=True, text=True,
                              timeout=120)
        assert done.returncode == 0, done.stderr[-2000:]
        return json.loads(done.stdout.strip().splitlines()[-1])
    from services import site_gate

    def here(token):
        headers = [(b'x-kalmex-gate-secret', b'edge-secret'), (b'x-kalmex-visitor', visitor.encode())]
        return site_gate.check(site_gate.GateCheck(token=token), {'headers': headers}).status_code
    assert other_process(wrong, 5) == [200] * 5
    assert [here(wrong) for _ in range(5)] == [200] * 5
    assert here(right) == 429                                  # ten in all, from two processes
    assert other_process(right, 1) == [429]                    # a process started after the pause sees it


def test_the_clean_up_keeps_every_live_window_and_removes_the_ended_ones(app_stack):
    """The delta check's Low 2: one deterministic run for both counts."""
    s = app_stack
    live_pw, ended_pw = [uuid.uuid4().hex * 2 for _ in range(3)], [uuid.uuid4().hex * 2 for _ in range(3)]
    live_gate, ended_gate = [f'198.51.100.{n}' for n in range(1, 4)], [f'198.51.100.{n}' for n in range(11, 14)]
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for key in live_pw + ended_pw:
            c.execute('insert into kalmex_private.password_attempts values (%s, now() - %s::interval, 10)',
                      (key, '14 minutes' if key in live_pw else '16 minutes'))
        for key in live_gate + ended_gate:
            c.execute('insert into kalmex_private.gate_attempts values (%s, now() - %s::interval, 10) '
                      'on conflict (address_key) do update set window_start = excluded.window_start, attempts = 10',
                      (key, '14 minutes' if key in live_gate else '16 minutes'))
        while c.execute('select public.kalmex_password_state(null, null, true)').fetchone()[0]:
            pass
        left_pw = {r[0] for r in c.execute('select account_hash from kalmex_private.password_attempts '
                                           'where account_hash = any(%s)', (live_pw + ended_pw,)).fetchall()}
        left_gate = {r[0] for r in c.execute('select address_key from kalmex_private.gate_attempts '
                                             'where address_key = any(%s)', (live_gate + ended_gate,)).fetchall()}
    assert (left_pw, left_gate) == (set(live_pw), set(live_gate))


def test_a_release_proof_spends_no_gate_try(app_stack):
    """The delta check's Low 6: the right password reads the pause only."""
    s = app_stack
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for _ in range(12):
            assert c.execute("select public.kalmex_gate_try('192.0.2.10', false)").fetchone()[0]['admitted'] is True
        assert not c.execute("select 1 from kalmex_private.gate_attempts where address_key = '192.0.2.10'").fetchone()
        for n in range(10):
            assert c.execute("select public.kalmex_gate_try('192.0.2.11', true)").fetchone()[0]['admitted'] is True
        assert c.execute("select public.kalmex_gate_try('192.0.2.11', false)").fetchone()[0]['admitted'] is False
