"""Feature 12.1, test 2, SHORT (the whole check): a flood of one business is refused on every route and does not
slow the other businesses, measured so that it holds on a shared, busy machine.

The strict five-minute flood needs a machine of its own (db/load/test_flood.py: `python tools/check.py --only
flood`, the CI job "flood"). This one runs in the whole check, beside other work, in about a minute:

  - the real backend as a server process (uvicorn, the production way), the business and person limits at
    LIMIT a minute, counted in the database (kalmex_rate_hit);
  - business A first uses up its minute, then floods at ten times the limit, rotating over EVERY workspace GET
    route of the route inventory (db/tools/route_inventory.py): each request after the limit must be refused
    with 429. A route that skips the limit answers something else and is named (VERIFY.md, V3);
  - the flood comes in short bursts (BURST seconds on, BURST off) while other businesses (B1 to B6, each under
    its own limit) send requests all the time: B's time with A flooding and B's time with A quiet are taken
    seconds apart, so other work on the machine slows both alike, and each has more than a hundred samples;
  - all of it inside one minute window of the counter, so no request of A is let through by a new window.

Pass: every request of A after its limit answered 429 on every route; 0 errors for B; B's median with A
flooding within 20% of B's median with A quiet (an absolute 2 ms of slack for medians of a few milliseconds).
The p90 of both is reported, not judged: on a saturated machine the tail is the scheduler's, not the flood's
(a run at 92% load: median 1.11 times, p90 1.69 times). The strict test judges the tail on its own machine.
Also: B cannot count requests against A (the function's guard), and the counters are
not reachable through the REST API at all.

Report: docs/evidence/s11/test-12.1-2c-short-flood.json (with KALMEX_EVIDENCE_DIR).
"""
from __future__ import annotations

import os
import socket
import statistics
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from db.tests.s11_evidence import write
from db.tests.s11_fakes import BACKEND, worker_env
from db.tools.route_inventory import fill_path

pytestmark = pytest.mark.isolation
LIMIT = 120          # requests a minute for each business and person in this test
OTHERS = 6           # businesses that work normally beside the flood (each about 80 requests a minute)
BURST = 2.0          # seconds of flood, then as many quiet
FLOOD_SECONDS = 40.0 # inside one minute window, after A used up its minute


@pytest.fixture(scope='module')
def server(app_stack):
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    env = worker_env(KALMEX_RATE_LIMITS='1', KALMEX_RATE_BUSINESS_RPM=LIMIT, KALMEX_RATE_PERSON_RPM=LIMIT,
                     KALMEX_LOG_DIR='-', ALLOWED_ORIGIN='http://localhost:5173')
    proc = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'main:app', '--host', '127.0.0.1', '--port', str(port),
                             '--no-access-log'], cwd=BACKEND, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f'http://127.0.0.1:{port}'
    end = time.time() + 90
    while time.time() < end:
        try:
            if httpx.get(url + '/health', timeout=2).status_code == 200:
                break
        except httpx.HTTPError:
            assert proc.poll() is None, 'the server ended at its start'
            time.sleep(0.5)
    yield url
    proc.terminate()
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()


def flood_routes(app) -> list[str]:
    """Every workspace GET route of the inventory, path ids filled with fresh ones (the limit comes first)."""
    from db.tools.route_inventory import inventory
    out = []
    for e in inventory(app):
        if e['kind'] != 'workspace' or e['method'] != 'GET':
            continue
        path = e['path']
        for p in e['path_params']:
            path = fill_path(path, p, str(uuid.uuid4()))
        out.append(path)
    return out


def test_2_a_flood_is_refused_on_every_route_and_does_not_slow_the_others(app_stack, server):
    s = app_stack
    a, wa = s.owner_with_workspace('Flood A')
    others = [s.owner_with_workspace(f'Flood B{i + 1}') for i in range(OTHERS)]
    routes = flood_routes(s.main.app)
    client = httpx.Client(timeout=15, limits=httpx.Limits(max_connections=80))

    def get(person, ws, path='/background/settings'):
        t0 = time.perf_counter()
        try:
            r = client.get(server + path, headers={'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws})
            return r.status_code, time.perf_counter() - t0
        except httpx.HTTPError as exc:
            return type(exc).__name__, time.perf_counter() - t0
    for person, ws in others:                          # warm the server and each business's caches
        get(person, ws)
    # one minute window of the counter: start just after it opens
    time.sleep(60 - time.time() % 60 + 0.5)
    window_end = time.time() - time.time() % 60 + 60
    used = 0
    while used <= LIMIT + 5:                           # A uses up its minute on one cheap route
        used += 1
        if get(a, wa)[0] == 429:
            break
    a_answers: dict = {}
    non_429: list = []
    lock = threading.Lock()
    flooding, stop = threading.Event(), threading.Event()

    def one_of_a(path):
        status, _ = get(a, wa, path)
        with lock:
            a_answers[str(status)] = a_answers.get(str(status), 0) + 1
            if status != 429:
                non_429.append(f'GET {path}: {status}')

    def flood():
        rate = LIMIT * 10 / 60.0                       # ten times the limit while a burst lasts
        start, n, i = time.time(), 0, 0
        with ThreadPoolExecutor(24) as pool:
            while time.time() - start < FLOOD_SECONDS and time.time() < window_end - 2:
                flooding.set()
                burst_start, k = time.time(), 0
                while time.time() - burst_start < BURST:
                    pool.submit(one_of_a, routes[i % len(routes)])
                    i, k = i + 1, k + 1
                    time.sleep(max(0.0, burst_start + k / rate - time.time()))
                flooding.clear()
                time.sleep(BURST)
                n += 1
        stop.set()
    samples = {'flood': [], 'quiet': []}
    errors = []

    def one_other(person, ws):
        gap = 60.0 / (LIMIT * 0.7)                     # about 70% of its own limit
        while not stop.is_set():
            on = flooding.is_set()
            status, took = get(person, ws)
            if status != 200:
                errors.append(f'{ws[:8]}: {status}')
            elif flooding.is_set() == on:              # a request across a switch counts in neither
                with lock:
                    samples['flood' if on else 'quiet'].append(took)
            time.sleep(gap)
    t = threading.Thread(target=flood)
    workers = [threading.Thread(target=one_other, args=pair) for pair in others]
    t.start()
    for w in workers:
        w.start()
    t.join()
    for w in workers:
        w.join()

    def q(values, p):
        return round(statistics.quantiles(values, n=100)[p - 1] * 1000, 1) if len(values) >= 10 else None
    med_on, med_off = (round(statistics.median(samples[k]) * 1000, 2) if samples[k] else None for k in ('flood', 'quiet'))
    p90_on, p90_off = q(samples['flood'], 90), q(samples['quiet'], 90)
    report = {'limit_per_minute': LIMIT, 'flood_per_minute': LIMIT * 10, 'bursts': f'{BURST:.0f} s on, {BURST:.0f} s off',
              'routes_in_the_rotation': len(routes), 'a_used_its_minute_in': used, 'a_answers_after_the_limit': a_answers,
              'routes_that_let_a_through': sorted(set(non_429))[:20], 'other_businesses': OTHERS,
              'samples_with_a_flooding': len(samples['flood']), 'samples_with_a_quiet': len(samples['quiet']),
              'median_ms_flooding': med_on, 'median_ms_quiet': med_off, 'p90_ms_flooding': p90_on, 'p90_ms_quiet': p90_off,
              'median_ratio': round(med_on / med_off, 3) if med_on and med_off else None,
              'p90_ratio': round(p90_on / p90_off, 3) if p90_on and p90_off else None, 'errors_of_the_others': errors[:20],
              'counted_in': 'the database (kalmex_private.rate_counts through kalmex_rate_hit), not one server'}
    # B cannot count against A, and the counters are not reachable through the REST API
    b, wb = others[0]
    h = {'apikey': s.stack.anon_key, 'Authorization': f'Bearer {b.token}', 'X-Kalmex-Workspace': wb}
    report['b_counting_against_a'] = httpx.post(f'{s.stack.url}/rest/v1/rpc/kalmex_rate_hit', headers=h,
                                                json={'p_user': wa}).status_code
    report['counters_through_rest'] = httpx.get(f'{s.stack.url}/rest/v1/rate_counts', headers=h).status_code
    write('test-12.1-2c-short-flood.json', report)
    assert sum(a_answers.values()) >= 300 and a_answers.get('429', 0) > 0, report
    assert not non_429, report['routes_that_let_a_through']
    assert not errors, report
    assert len(samples['flood']) >= 100 and len(samples['quiet']) >= 100, report
    assert med_on <= max(med_off * 1.2, med_off + 2.0), report
    assert report['b_counting_against_a'] >= 400 and report['counters_through_rest'] >= 400, report
