"""Database test fixtures: one throwaway PostgreSQL cluster per test session.

Without PostgreSQL binaries the database tests are skipped and reported as pending. Set
KALMEX_DB_TESTS_REQUIRED=1 (CI) to turn a missing database into a failure instead.

Every test has a time limit (KALMEX_TEST_TIMEOUT seconds, default 1200; 0 turns it off), so a check
that waits for an answer that never comes cannot hang a run under load: when the limit passes, the name
of the test and the stack of every thread are printed, the database stack of the run is stopped and the
run ends with exit code 3. On Windows the socket pair behind every new event
loop gets a time limit too (it was seen waiting for ever under load).
"""
import faulthandler
import os
import sys
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from db.cluster import Cluster  # noqa: E402

TEST_TIMEOUT = float(os.getenv('KALMEX_TEST_TIMEOUT', '1200') or 0)
_STOPPERS: list = []          # what this run started (stopped when a test runs out of time)
_SHARED_DB_DSN = pytest.StashKey[str]()


def pytest_configure(config):
    config.addinivalue_line('markers', 'needs_source(*paths): skipped in a copy of the source without these files')


def pytest_runtest_setup(item):
    for mark in item.iter_markers('needs_source'):
        absent = [path for path in mark.args if not (ROOT / path).exists()]
        if absent:
            pytest.skip(f'not part of this copy of the source: {", ".join(absent)}')


def _socketpair_with_a_time_limit():
    """Windows only. Every new event loop (each test client, each WebSocket the suites open) makes a
    socket pair through a local listening socket; under load its accept() was seen waiting for ever,
    which hung the negative suite (S13 fix round 1, W9). The same pair, with a 10 s limit on the
    accept and up to five tries; other kinds of pair go to the original."""
    import socket as sockets
    original = sockets.socketpair

    def socketpair(family=sockets.AF_INET, type=sockets.SOCK_STREAM, proto=0):
        if family != sockets.AF_INET or type != sockets.SOCK_STREAM or proto != 0:
            return original(family, type, proto)
        for _ in range(5):
            lsock = sockets.socket(family, type, proto)
            csock = None
            try:
                lsock.bind(('127.0.0.1', 0))
                lsock.listen()
                lsock.settimeout(10)
                csock = sockets.socket(family, type, proto)
                csock.setblocking(False)
                try:
                    csock.connect(lsock.getsockname()[:2])
                except (BlockingIOError, InterruptedError):
                    pass
                csock.setblocking(True)
                ssock, _ = lsock.accept()
                ssock.setblocking(True)
                if ssock.getsockname() == csock.getpeername() and csock.getsockname() == ssock.getpeername():
                    return ssock, csock
                ssock.close()                       # someone else's connection: try again
                csock.close()
            except (TimeoutError, OSError):
                if csock is not None:
                    csock.close()
            finally:
                lsock.close()
        return original(family, type, proto)

    sockets.socketpair = socketpair


if os.name == 'nt':
    _socketpair_with_a_time_limit()


def _out_of_time(item) -> None:
    captured = ''
    capman = item.config.pluginmanager.getplugin('capturemanager')
    if capman is not None:               # write to the real terminal, with what the test printed so far
        try:
            capman.suspend_global_capture(in_=True)
            out, err = capman.read_global_capture()
            captured = (out or '')[-4000:] + (err or '')[-4000:]
        except Exception:
            pass
    sys.stderr.write(captured + f'\n[timeout] {item.nodeid} ran longer than {TEST_TIMEOUT:g} s (KALMEX_TEST_TIMEOUT); '
                     'the stack of every thread follows\n')
    sys.stderr.flush()
    faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
    for stop in reversed(_STOPPERS):
        try:
            stop()
        except Exception:
            pass
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(3)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    timer = None
    if TEST_TIMEOUT > 0:
        timer = threading.Timer(TEST_TIMEOUT, _out_of_time, args=(item,))
        timer.daemon = True
        timer.start()
    try:
        yield
    finally:
        if timer is not None:
            timer.cancel()


@pytest.fixture(scope='session')
def cluster():
    try:
        c = Cluster().start()
    except RuntimeError as exc:
        if os.getenv('KALMEX_DB_TESTS_REQUIRED') == '1':
            raise
        pytest.skip(f'pending: needs a local database ({exc})')
    print(f'\n[db] {c.version()} at port {c.port}')
    _STOPPERS.append(c.stop)
    yield c
    c.stop()


@pytest.fixture(scope='session')
def app_stack(cluster, request):
    """The real backend behind PostgREST and the auth stand-in on one migration-built database
    (db/tests/appstack.py). Needs PostgREST (KALMEX_POSTGREST_BIN); pending without it."""
    from db.tests import appstack
    # the route and isolation suites send hundreds of requests a minute as one person: the rate limits
    #  would answer 429 before the checks they are about; the rate-limit tests switch them on
    os.environ.setdefault('KALMEX_RATE_LIMITS', '0')
    app = appstack.start(cluster)
    if app is None:
        if os.getenv('KALMEX_DB_TESTS_REQUIRED') == '1':
            pytest.fail('PostgREST not found (set KALMEX_POSTGREST_BIN)')
        pytest.skip('pending: needs PostgREST (set KALMEX_POSTGREST_BIN)')
    _STOPPERS.append(app.stop)
    request.config.stash[_SHARED_DB_DSN] = app.stack.dsn()
    yield app
    app.stop()


@pytest.fixture(autouse=True)
def separate_edge_counters(request, monkeypatch):
    """Give each case a fresh edge window while its requests still share the real limiter."""
    if 'app_stack' in request.fixturenames:
        request.getfixturevalue('app_stack')
        from services import security_rates
        monkeypatch.setattr(security_rates, '_edge_counts', OrderedDict())


@pytest.fixture
def new_db(cluster):
    """A new, empty database. Returns (name, dsn)."""
    name = 'kalmex_' + uuid.uuid4().hex[:10]
    cluster.create_db(name)
    yield name, cluster.dsn(name)
    cluster.drop_db(name)


def _broken_foreign_keys(c):
    from psycopg import sql

    # Fetch ordered column pairs and the actual parent-to-child equality operator for each pair.
    keys = c.execute("""
        select child_ns.nspname, child.relname, f.conname, parent_ns.nspname, parent.relname,
               f.confmatchtype, array_agg(ca.attname order by k.pos), array_agg(pa.attname order by k.pos),
               array_agg(op_ns.nspname order by k.pos), array_agg(op.oprname order by k.pos)
        from pg_constraint f
        join pg_class child on child.oid = f.conrelid
        join pg_namespace child_ns on child_ns.oid = child.relnamespace
        join pg_class parent on parent.oid = f.confrelid
        join pg_namespace parent_ns on parent_ns.oid = parent.relnamespace
        cross join lateral unnest(f.conkey, f.confkey, f.conpfeqop) with ordinality
            as k(child_col, parent_col, eq_op, pos)
        join pg_attribute ca on ca.attrelid = child.oid and ca.attnum = k.child_col
        join pg_attribute pa on pa.attrelid = parent.oid and pa.attnum = k.parent_col
        join pg_operator op on op.oid = k.eq_op
        join pg_namespace op_ns on op_ns.oid = op.oprnamespace
        where f.contype = 'f' and f.conparentid = 0
        group by f.oid, f.conname, f.confmatchtype, child_ns.nspname, child.relname, parent_ns.nspname, parent.relname
        order by child_ns.nspname, child.relname, f.conname
    """).fetchall()
    for schema, child, name, parent_schema, parent, match, cols, refs, namespaces, operators in keys:
        child_cols = [sql.Identifier('child', col) for col in cols]
        all_present = sql.SQL(' and ').join(sql.SQL('{} is not null').format(col) for col in child_cols)
        equal = sql.SQL(' and ').join(
            sql.SQL('{} operator({}.{}) {}').format(
                sql.Identifier('parent', ref), sql.Identifier(namespace), sql.SQL(operator), col)
            for col, ref, namespace, operator in zip(child_cols, refs, namespaces, operators)
        )
        missing = sql.SQL('({}) and not exists (select 1 from {} parent where {})').format(
            all_present, sql.Identifier(parent_schema, parent), equal)
        if match == 'f':
            # MATCH FULL accepts all-null keys, but rejects mixed null and non-null columns.
            some_present = sql.SQL(' or ').join(sql.SQL('{} is not null').format(col) for col in child_cols)
            missing = sql.SQL('({}) or (({}) and not ({}))').format(missing, some_present, all_present)
        query = sql.SQL('select exists (select 1 from {} child where {})').format(
            sql.Identifier(schema, child), missing)
        if c.execute(query).fetchone()[0]:
            yield f'{schema}.{child}.{name}'


@pytest.fixture(scope='module', autouse=True)
def check_shared_foreign_keys(request):
    """Check committed rows after the file's fixtures have cleaned up."""
    yield
    dsn = request.config.stash.get(_SHARED_DB_DSN, None)
    if dsn is None:
        return
    import psycopg

    started = time.perf_counter()
    path = request.node.nodeid
    with psycopg.connect(dsn, connect_timeout=5, options='-c statement_timeout=5000') as c:
        broken = list(_broken_foreign_keys(c))
    print(f'\n[db foreign keys] {path}: {time.perf_counter() - started:.3f} s')
    if broken:
        message = f'{path} left broken foreign keys in the shared database: {", ".join(broken)}'
        request.session.shouldfail = message
        pytest.fail(message, pytrace=False)


@pytest.fixture(autouse=True)
def fresh_password_route_quotas(request, monkeypatch):
    """Tests share a backend process and socket peer, with a fresh quota for each test."""
    if 'app_stack' in request.fixturenames:
        request.getfixturevalue('app_stack')
        from services import security_rates
        for kind in security_rates.SIGN_IN:
            monkeypatch.setitem(security_rates.SIGN_IN, kind, security_rates.AddressRate(per_address=60, total=6000))
