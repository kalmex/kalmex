"""Feature 5.1, test 5: the backend killed between the provider's callback and the token save, 3 times.

A real backend process (db/tests/connections_backend.py: uvicorn, the full lifespan) on the test stack, the
Google stand-in, one business. Each time the person connects and the backend is killed (TerminateProcess /
SIGKILL, no clean shutdown) at another point after the provider sent the person back:

  1  while the code exchange is in flight (the stand-in holds the token answer)
  2  after the exchange, just before the one database transaction that saves the connection and its tokens
  3  inside that transaction (the attempt's row is held by the test, so the save waits in the database)

After each kill: the connection is connected (both vault values) or absent (no row, no vault value), never
half saved. Then the backend starts again and the person connects again: Connected at the first try. The
backend's own log (its access log included) is scanned for every token and code the stand-in issued: 0.
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import httpx
import psycopg
import pytest

from db.tests import connections_helpers as h

ROOT = Path(__file__).resolve().parents[2]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class Backend:
    def __init__(self, env: dict, port: int, log: Path):
        self.env, self.port, self.log = env, port, log
        self.url = f'http://127.0.0.1:{port}'
        self.proc = None

    def start(self, pause_file: str = ''):
        args = [sys.executable, str(ROOT / 'db' / 'tests' / 'connections_backend.py'), '--port', str(self.port)]
        if pause_file:
            args += ['--pause-file', pause_file]
        self.out = open(self.log, 'ab')
        self.proc = subprocess.Popen(args, cwd=ROOT, env=self.env, stdout=self.out, stderr=subprocess.STDOUT)
        end = time.time() + 120
        while time.time() < end:
            if self.proc.poll() is not None:
                raise RuntimeError(f'the backend exited ({self.proc.returncode})')
            try:
                if httpx.get(f'{self.url}/health', timeout=2).status_code == 200:
                    return
            except httpx.HTTPError:
                time.sleep(0.3)
        raise RuntimeError('the backend did not start')

    def kill(self):
        self.proc.kill()                 # TerminateProcess on Windows, SIGKILL elsewhere: no clean shutdown
        self.proc.wait(30)
        self.out.close()

    def call(self, method, path, person, ws, **kw):
        return httpx.request(method, f'{self.url}{path}', timeout=60, headers={
            'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws}, **kw)


@pytest.fixture(scope='module')
def crash(app_stack):
    s = app_stack
    port = free_port()
    from tools.oauth_standin.google import GoogleStandIn, serve
    secret = 'standin-' + uuid.uuid4().hex
    google = serve(GoogleStandIn(h.CLIENT_ID, secret, [f'http://127.0.0.1:{port}/connections/oauth/return']))
    work = Path(tempfile.mkdtemp(prefix='kalmex-crash-'))
    env = {**os.environ, 'GOOGLE_OAUTH_CLIENT_ID': h.CLIENT_ID, 'GOOGLE_OAUTH_CLIENT_SECRET': secret,
           'KALMEX_BACKEND_URL': f'http://127.0.0.1:{port}', 'KALMEX_GOOGLE_BASE': google.url,
           'KALMEX_APP_URL': h.APP_URL, 'ALLOWED_ORIGIN': h.APP_URL, 'KALMEX_OPERATOR_ID': 'crash-test', 'PYTHONIOENCODING': 'utf-8', 'PYTHONUNBUFFERED': '1'}
    backend = Backend(env, port, work / 'backend.log')
    yield s, google, backend, work
    if backend.proc and backend.proc.poll() is None:
        backend.kill()
    google.stop()
    import shutil
    shutil.rmtree(work, ignore_errors=True)


def state_of(s, ws) -> dict:
    with psycopg.connect(s.stack.dsn()) as c:
        rows = c.execute('select id::text, status from public.kalmex_connections where user_id = %s', (ws,)).fetchall()
        names = [r[0] for r in c.execute("select name from public.workspace_secrets where user_id = %s and name like 'conn:%%'",
                                         (ws,)).fetchall()]
        attempts = c.execute('select count(*), count(claimed_at), count(finished_at) from public.kalmex_connection_attempts '
                             'where user_id = %s', (ws,)).fetchone()
    by_conn = {cid: sorted(n.rsplit(':', 1)[1] for n in names if n.startswith(f'conn:{cid}:')) for cid, _ in rows}
    orphans = [n for n in names if not any(n.startswith(f'conn:{cid}:') for cid, _ in rows)]
    whole = all(st == 'connected' and by_conn[cid] == ['access', 'refresh'] for cid, st in rows) and not orphans
    return {'connections': [{'status': st, 'vault_values': by_conn[cid]} for cid, st in rows],
            'orphan_vault_values': len(orphans), 'connected_or_absent': whole,
            'attempts': {'started': attempts[0], 'claimed': attempts[1], 'finished': attempts[2]}}


def to_the_app(backend, location) -> dict:
    parts = urlsplit(location)
    assert parts.netloc == f'127.0.0.1:{backend.port}', location
    r = httpx.get(location, follow_redirects=False, timeout=20)
    assert r.status_code == 303, r.text
    return dict(parse_qsl(r.headers['location'].split('#', 1)[1]))


def begin(backend, google, person, ws, email, label) -> dict:
    r = backend.call('POST', '/connections/start', person, ws, json={'provider': 'google', 'label': label, 'services': ['mail']})
    assert r.status_code == 200, r.text
    return to_the_app(backend, h.consent(google, r.json()['authorize_url'], email))


def test_5_crash_between_callback_and_save(crash):
    s, google, backend, work = crash
    person, ws = s.owner_with_workspace('Crash')
    h.enable(s, ws)
    email = f'crash-{uuid.uuid4().hex[:6]}@example.test'
    h.account(google, email)
    kills = []

    def complete_in_background(answer, box):
        try:
            box['response'] = backend.call('POST', '/connections/oauth/complete', person, ws, json=answer).status_code
        except httpx.HTTPError as exc:
            box['response'] = type(exc).__name__

    # kill 1: the code exchange in flight
    backend.start()
    answer = begin(backend, google, person, ws, email, 'Crash mailbox 1')
    google.admin('POST', 'hold', json={'on': True})
    box = {}
    t = threading.Thread(target=complete_in_background, args=(answer, box))
    t.start()
    for _ in range(300):
        if google.admin('GET', 'held')['held']:
            break
        time.sleep(0.05)
    assert google.admin('GET', 'held')['held'], 'the exchange never reached the provider'
    backend.kill()
    google.admin('POST', 'hold', json={'on': False})
    t.join(30)
    kills.append({'kill': 1, 'where': 'the code exchange in flight at the provider', 'browser_saw': box.get('response'),
                  **state_of(s, ws)})

    # kill 2: after the exchange, just before the save
    pause = work / 'paused.txt'
    backend.start(pause_file=str(pause))
    answer = begin(backend, google, person, ws, email, 'Crash mailbox 2')
    box = {}
    t = threading.Thread(target=complete_in_background, args=(answer, box))
    t.start()
    for _ in range(600):
        if pause.exists():
            break
        time.sleep(0.05)
    assert pause.exists(), 'the backend never reached the save'
    backend.kill()
    t.join(30)
    pause.unlink()
    kills.append({'kill': 2, 'where': 'after the code exchange, before the saving transaction', 'browser_saw': box.get('response'),
                  **state_of(s, ws)})

    # kill 3: inside the saving transaction: it has taken the attempt and waits to write the connection row,
    # which the test keeps locked (a share row exclusive lock lets every read through and holds every write)
    backend.start()
    answer = begin(backend, google, person, ws, email, 'Crash mailbox 3')
    holder = psycopg.connect(s.stack.dsn())
    with holder.transaction():
        holder.execute('lock table public.kalmex_connections in share row exclusive mode')
        box = {}
        t = threading.Thread(target=complete_in_background, args=(answer, box))
        t.start()
        waiting = False
        with psycopg.connect(s.stack.dsn(), autocommit=True) as watch:
            for _ in range(400):
                waiting = bool(watch.execute("select count(*) from pg_stat_activity where wait_event_type = 'Lock' "
                                             "and query like %s", ('%kalmex_connection_complete%',)).fetchone()[0])
                if waiting:
                    break
                time.sleep(0.05)
        assert waiting, 'the save never waited inside the database'
        backend.kill()
    holder.close()
    t.join(30)
    time.sleep(1.0)                      # whatever the database does with the dropped request has happened
    kills.append({'kill': 3, 'where': 'inside the saving transaction (waiting in the database)', 'browser_saw': box.get('response'),
                  **state_of(s, ws)})

    # the retry, on a fresh start: connected at the first try
    backend.start()
    answer = begin(backend, google, person, ws, email, 'Crash mailbox 4')
    r = backend.call('POST', '/connections/oauth/complete', person, ws, json=answer)
    retry = {'status_code': r.status_code, 'outcome': r.json().get('outcome'), **state_of(s, ws)}
    log_text = backend.log.read_text(encoding='utf-8', errors='replace')
    backend.kill()
    issued = {t['value'] for t in h.tokens_of(google, email)} | set(google.standin.codes)
    log_hits = sum(1 for v in issued if v in log_text)
    report = {'kills': kills, 'retry': retry, 'backend_log_lines': log_text.count('\n'),
              'tokens_and_codes_in_the_backend_log': log_hits,
              # S11's request lines (services/logs.py, kalmex.requests) carry the route, never the query string;
              # an access line that does carry it must show the code and the state redacted
              'return_route_lines': len(re.findall(r'GET /connections/oauth/return(?=[?\s])', log_text)),
              'return_route_lines_with_a_query': len(re.findall(r'GET /connections/oauth/return\?', log_text)),
              'return_route_lines_redacted': len(re.findall(r'GET /connections/oauth/return\?(?=\S*code=\[REDACTED\])'
                                                            r'(?=\S*state=\[REDACTED\])', log_text))}
    print('\n[connections] test 5:', json.dumps(report, default=str))
    h.evidence('test-5-crash-during-connect.json', {
        'what': 'test 5: the backend process killed 3 times between the provider callback and the token save, then a retry',
        'report': report, 'pass': True})
    assert all(k['connected_or_absent'] for k in kills), kills
    assert r.status_code == 200 and retry['outcome'] == 'connected' and retry['connected_or_absent'], retry
    assert len(retry['connections']) == 1
    assert log_hits == 0 and report['return_route_lines'] == 4, report
    assert report['return_route_lines_with_a_query'] == report['return_route_lines_redacted'], report
