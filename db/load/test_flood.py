"""Feature 12.1, tests 2 and 6, STRICT: flooding one business for five minutes does not slow the others.

This is the full test, on a machine of its own: `python tools/check.py --only flood` locally and the CI job
"flood" (its own runner). It is not part of the whole check's shared steps: on a shared, busy machine other
work slows B by itself (VERIFY-2.md, item 4). The whole check runs the short version instead
(db/tests/test_rate_limits_isolation.py: B against its own baseline under the same load, many samples, and
every route over the limit).

The real backend runs as a server process (uvicorn, the production way) against the local stack, with
the business limit set low (KALMEX_RATE_BUSINESS_RPM) so a flood is ten times it. Business A floods for
KALMEX_FLOOD_SECONDS (300 by default here) while business B works normally; the counts live in the database
(kalmex_rate_hit), so they would hold across several server copies.

B's normal time is measured on the same machine load as the flood: the flood runs in rounds (20 seconds
of flood, then 6 quiet seconds) until it has flooded KALMEX_FLOOD_SECONDS, and B sends requests in both, so
B's baseline (the quiet seconds) and B under the flood (the flood seconds) are interleaved minute by minute.
B's time before the flood is reported too.

Pass: A gets 429; at least 95% of B's requests during the flood within 20% of B's interleaved normal time
(its p95 in the quiet seconds), and 0 errors. Also: B cannot count requests against A (the function's
guard), and the counters are not reachable through the REST API at all.

Report: docs/evidence/s11/test-12.1-2-flood.json (with KALMEX_EVIDENCE_DIR).
"""
from __future__ import annotations

import json
import os
import socket
import statistics
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from db.tests.s11_evidence import write
from db.tests.s11_fakes import BACKEND, worker_env

LIMIT = 120         # requests a minute for the business in this test
WARMUP_REQUESTS = 60  # one minute of normal traffic per business, spanning a rate window


def warm_up(get, a, wa, b, wb):
    """Prime both identities, pools and counters at 1 request/second each.

    Fixed count, independent of timings or outcomes. A full minute exercises a counter
    rollover while staying below LIMIT. No warm-up latency enters either reference.
    """
    for _ in range(WARMUP_REQUESTS):
        assert get(a, wa)[0] == 200, 'A warm-up request failed'
        assert get(b, wb)[0] == 200, 'B warm-up request failed'
        time.sleep(1.0)


def assert_flood_result(report, seconds):
    """The unchanged acceptance gates, also exercised with starved B samples."""
    assert report['a_answers'].get('429', 0) > 0, report
    assert report['b_errors'] == 0, report
    assert (report['b_requests_during_the_flood'] >= min(100, seconds * 0.8)
            and report['b_within_20_percent_of_interleaved_normal_percent'] >= 95.0), report
    assert report['b_counting_against_a'] >= 400 and report['counters_through_rest'] >= 400, report


def on_time(during, p95):
    within = sum(1 for st, took in during if st == 200 and took <= p95 * 1.2)
    return within, round(100.0 * within / max(1, len(during)), 1)


@pytest.fixture(scope='module')
def server(app_stack):
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        port = s.getsockname()[1]
    env = worker_env(KALMEX_RATE_LIMITS='1', KALMEX_RATE_BUSINESS_RPM=LIMIT, KALMEX_RATE_PERSON_RPM=LIMIT,
                     KALMEX_LOG_DIR='-')
    proc = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'main:app', '--host', '127.0.0.1', '--port', str(port),
                             '--no-access-log'], cwd=BACKEND, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f'http://127.0.0.1:{port}'
    end = time.time() + 90
    while time.time() < end:
        try:
            if httpx.get(url + '/health', timeout=2).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.5)
    yield url
    proc.terminate()
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()


def test_2_a_flood_of_a_does_not_slow_b(app_stack, server):
    s = app_stack
    a, wa = s.owner_with_workspace('Flood A')
    b, wb = s.owner_with_workspace('Flood B')
    seconds = float(os.getenv('KALMEX_FLOOD_SECONDS') or 300)
    client = httpx.Client(timeout=30, limits=httpx.Limits(max_connections=60))

    def get(person, ws, path='/background/settings'):
        t0 = time.perf_counter()
        r = client.get(server + path, headers={'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws})
        return r.status_code, time.perf_counter() - t0
    warm_up(get, a, wa, b, wb)
    # B's time before the flood (reported; the pass uses the interleaved one below)
    before = []
    for _ in range(40):
        before.append(get(b, wb)[1])
        time.sleep(1.0 if len(before) % 10 == 0 else 0.05)
    # the limit counts one-minute windows: start the flood in a fresh one, so B's warm-up does not count
    time.sleep(60 - time.time() % 60 + 0.5)
    flooding = threading.Event()
    stop = threading.Event()
    a_status: dict = {}
    lock = threading.Lock()
    ON, OFF = 20.0, 6.0

    def one_of_a():
        status, _ = get(a, wa)
        with lock:
            a_status[status] = a_status.get(status, 0) + 1

    def flood():
        rate = LIMIT * 10 / 60.0                       # ten times the limit, evenly, while flooding
        flooded = 0.0
        with ThreadPoolExecutor(24) as pool:
            while flooded < seconds and not stop.is_set():
                span = min(ON, seconds - flooded)
                flooding.set()
                started, n = time.time(), 0
                while time.time() - started < span:
                    pool.submit(one_of_a)
                    n += 1
                    time.sleep(max(0.0, started + n / rate - time.time()))
                flooded += span
                flooding.clear()
                if flooded < seconds:
                    time.sleep(OFF)
        stop.set()
    t = threading.Thread(target=flood)
    t.start()
    during, quiet = [], []
    while not stop.is_set():
        on = flooding.is_set()
        status, took = get(b, wb)
        if flooding.is_set() == on:          # a request that spans a switch counts in neither
            (during if on else quiet).append((status, took))
        time.sleep(1.0 if on else 0.4)
    t.join()
    quiet_times = [x for st, x in quiet if st == 200]
    p95 = statistics.quantiles(quiet_times, n=20)[18]
    p95_before = statistics.quantiles(before, n=20)[18]
    within, share = on_time(during, p95)
    within_before = sum(1 for st, took in during if st == 200 and took <= p95_before * 1.2)
    errors = sum(1 for st, _ in during + quiet if st != 200)
    report = {'limit_per_minute': LIMIT, 'flood_per_minute': LIMIT * 10, 'flood_seconds': seconds,
              'warmup_requests_per_business': WARMUP_REQUESTS,
              'rounds': f'{ON:.0f} s of flood, then {OFF:.0f} quiet seconds',
              'a_answers': {str(k): v for k, v in sorted(a_status.items())},
              'b_requests_during_the_flood': len(during), 'b_requests_in_the_quiet_seconds': len(quiet),
              'b_errors': errors,
              'b_interleaved_normal_p50_ms': round(statistics.median(quiet_times) * 1000, 1),
              'b_interleaved_normal_p95_ms': round(p95 * 1000, 1),
              'b_during_flood_p50_ms': round(statistics.median([x for _, x in during]) * 1000, 1),
              'b_during_flood_p95_ms': round(statistics.quantiles([x for _, x in during], n=20)[18] * 1000, 1),
              'b_within_20_percent_of_interleaved_normal': within,
              'b_within_20_percent_of_interleaved_normal_percent': share,
              'b_before_the_flood_p50_ms': round(statistics.median(before) * 1000, 1),
              'b_before_the_flood_p95_ms': round(p95_before * 1000, 1),
              'b_within_20_percent_of_the_time_before_the_flood': within_before,
              'b_within_20_percent_of_the_time_before_the_flood_percent': round(100.0 * within_before / max(1, len(during)), 1),
              'counted_in': 'the database (kalmex_private.rate_counts through kalmex_rate_hit), not one server'}
    # B cannot count against A, and the counters are not reachable through the REST API
    h = {'apikey': s.stack.anon_key, 'Authorization': f'Bearer {b.token}', 'X-Kalmex-Workspace': wb}
    r = httpx.post(f'{s.stack.url}/rest/v1/rpc/kalmex_rate_hit', headers=h, json={'p_user': wa})
    report['b_counting_against_a'] = r.status_code
    r2 = httpx.get(f'{s.stack.url}/rest/v1/rate_counts', headers=h)
    report['counters_through_rest'] = r2.status_code
    write('test-12.1-2-flood.json', report)
    assert_flood_result(report, seconds)
