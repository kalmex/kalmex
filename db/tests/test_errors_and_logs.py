"""Feature 12.1, tests 1, 5 and 6: an error shows its business; the logs answer "what did A do" fast; both
on a clean self-hosted install with no paid service.

  1  an error in a request of business A reaches the error tracker (a local Sentry-compatible collector)
     within 60 seconds with its business, person and request id, and 0 secrets or e-mail text in the event;
     with no tracker configured (Core 0, no paid account) the same error is in the local log with the same
     fields (test 6).
  5  everything A did in the last hour in one search of the local logs (tools/logs/search.py) in under a
     minute; every line has time, business and request id; none of B's lines come back.

Reports: docs/evidence/s11/test-12.1-1-error-shows-its-workspace.json, test-12.1-5-logs-search.json.
"""
from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from db.tests.s11_evidence import write
from db.tests.s11_fakes import ROOT, Collector


@pytest.fixture
def logs(tmp_path):
    """The real log set-up (services/logs.configure) pointed at a scratch folder, restored afterwards."""
    from services import logs as L
    saved = {k: os.environ.get(k) for k in ('KALMEX_LOG_DIR', 'KALMEX_ERROR_DSN', 'SENTRY_DSN')}

    def configure(dsn=None):
        os.environ['KALMEX_LOG_DIR'] = str(tmp_path)
        os.environ.pop('SENTRY_DSN', None)
        if dsn:
            os.environ['KALMEX_ERROR_DSN'] = dsn
        else:
            os.environ.pop('KALMEX_ERROR_DSN', None)
        L.configure(process='web', force=True)
        return tmp_path
    yield configure
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    os.environ['KALMEX_LOG_DIR'] = '-'
    L.configure(process='web', force=True)


def lines(folder: Path) -> list[dict]:
    out = []
    for f in sorted(folder.glob('kalmex-*.jsonl*')):
        for ln in f.read_text(encoding='utf-8', errors='replace').splitlines():
            if ln.strip():
                out.append(json.loads(ln))
    return out


def planted_failure(secret, email):
    def boom(*_a, **_k):
        raise RuntimeError(f'ledger read failed with key sk-ant-api03-{secret} for {email} at C:\\work\\x.py')
    return boom


def test_1_and_6_an_error_shows_its_workspace_and_nothing_secret(app_stack, logs):
    s = app_stack
    person, ws = s.owner_with_workspace('Error business')
    secret = secrets.token_hex(24)
    collector = Collector()
    report = {}
    try:
        # with an error tracker (a Sentry-compatible collector on this machine)
        folder = logs(collector.dsn)
        t0 = time.time()
        with patch('services.usage.ledger.summary', planted_failure(secret, person.email)):
            r = s.call('GET', '/usage', person.token, ws)
        rid = r.headers.get('x-request-id')
        end = time.time() + 60
        while time.time() < end and not collector.events:
            time.sleep(0.2)
        assert r.status_code == 500 and r.json() == {
            'detail': 'service_unavailable', 'code': 'service_unavailable', 'request_id': rid}, r.text
        assert collector.events, 'no event reached the collector within 60 s'
        ev, raw = collector.events[-1], collector.headers[-1]['raw']
        report['tracker'] = {
            'seconds_to_the_collector': round(collector.received_at[-1] - t0, 2),
            'workspace_tag': ev['tags'].get('workspace') == ws, 'request_id_tag': ev['tags'].get('request_id') == rid,
            'user': (ev.get('user') or {}).get('id') == person.user_id,
            'secret_in_event': secret in raw, 'email_in_event': person.email in raw or '@example.com' in raw,
            'path_in_event': 'C:\\\\work' in raw or 'C:\\work' in raw,
            'message': ev['message']['formatted'], 'exception': ev['exception']['values'][0]['value']}
        logged = [ln for ln in lines(folder) if ln.get('request_id') == rid and ln['level'] == 'ERROR']
        assert logged, 'the error is not in the local log'
        assert logged[0]['workspace'] == ws and logged[0]['person'] == person.user_id
        # Core 0 with no tracker at all (test 6): the local log alone has it, with the same fields
        logs(None)
        with patch('services.usage.ledger.summary', planted_failure(secret, person.email)):
            r2 = s.call('GET', '/usage', person.token, ws)
        rid2 = r2.headers.get('x-request-id')
        local = [ln for ln in lines(folder) if ln.get('request_id') == rid2 and ln['level'] == 'ERROR']
        text = json.dumps(local)
        report['local_log_only'] = {'lines': len(local), 'workspace': bool(local) and local[0]['workspace'] == ws,
                                    'person': bool(local) and local[0]['person'] == person.user_id,
                                    'request_id': bool(local), 'secret_in_line': secret in text,
                                    'email_in_line': person.email in text, 'events_sent': len(collector.events) - 1}
    finally:
        collector.stop()
    write('test-12.1-1-error-shows-its-workspace.json', report)
    t = report['tracker']
    assert t['seconds_to_the_collector'] <= 60 and t['workspace_tag'] and t['request_id_tag'] and t['user'], t
    assert not t['secret_in_event'] and not t['email_in_event'] and not t['path_in_event'], t
    loc = report['local_log_only']
    assert loc['lines'] >= 1 and loc['workspace'] and loc['person'] and not loc['secret_in_line'] and not loc['email_in_line'], loc
    assert loc['events_sent'] == 0, loc


def test_5_the_logs_answer_what_a_did_in_one_search(app_stack, logs):
    s = app_stack
    a, wa = s.owner_with_workspace('Logs A')
    b, wb = s.owner_with_workspace('Logs B')
    folder = logs(None)
    import logging
    calls = {}
    for person, ws, name in ((a, wa, 'A'), (b, wb, 'B')):
        ids = []
        for method, path in (('GET', '/background/settings'), ('GET', '/usage'), ('GET', '/background/jobs'),
                             ('GET', '/background/schedules'), ('GET', '/history/threads')):
            r = s.call(method, path, person.token, ws)
            assert r.status_code == 200, (path, r.status_code)     # a removed route is no request of the business
            ids.append(r.headers.get('x-request-id'))
        calls[name] = ids
    # a job of A writes to the same log (the worker writes kalmex-worker.jsonl the same way)
    from services.background.context import job_run
    from services.tenancy import workspace_context
    with workspace_context(wa), job_run({'id': 'job-logs-test', 'kind': 'test:logs', 'user_id': wa}, 'w'):
        logging.getLogger('kalmex.test').warning('a job of business A did something')
    t0 = time.time()
    out = subprocess.run([sys.executable, 'tools/logs/search.py', '--dir', str(folder), '--workspace', wa,
                          '--since', '1h'], cwd=ROOT, capture_output=True, text=True, encoding='utf-8', timeout=60)
    took = time.time() - t0
    printed = out.stdout.strip().splitlines()
    summary = json.loads(printed[-1])
    every = lines(folder)
    missing = [ln for ln in every if not all(k in ln for k in ('time', 'workspace', 'request_id'))]
    request_lines = [ln for ln in every if ln.get('workspace') and not ln.get('request_id')]
    found_b = [p for p in printed[:-1] if wb in p]
    a_ids = {i for i in calls['A'] if i}
    seen_ids = {p.split()[3] for p in printed[:-1] if len(p.split()) > 3}
    report = {'search_seconds': round(took, 3), 'lines_found_for_a': summary['lines'], 'requests_found': summary['requests'],
              'a_requests_made': len(a_ids), 'a_requests_found': len(a_ids & seen_ids),
              'job_line_found': any('job:job-logs-test' in p for p in printed),
              'lines_of_b_returned': len(found_b), 'lines_in_the_log': len(every),
              'lines_without_time_workspace_or_request_id': len(missing),
              'business_lines_without_a_request_or_job_id': len(request_lines)}
    # an hour of a busy server: 300,000 lines of 20 businesses in the rotated files, A's among them
    import random
    rng = random.Random(7)
    others = [f'00000000-0000-4000-8000-{i:012d}' for i in range(19)]
    with open(folder / 'kalmex-web.jsonl.1', 'w', encoding='utf-8', newline='\n') as f:
        for i in range(300000):
            ws = wa if i % 20 == 0 else rng.choice(others)
            f.write(json.dumps({'time': f'2026-10-25T{(i // 6000) % 24:02d}:00:00.000Z', 'level': 'INFO',
                                'logger': 'kalmex.requests', 'msg': f'GET /background/jobs 200 {rng.randint(5, 90)} ms',
                                'process': 'web', 'workspace': ws, 'person': None,
                                'request_id': f'{i:032x}'}) + '\n')
    t1 = time.time()
    big = subprocess.run([sys.executable, 'tools/logs/search.py', '--dir', str(folder), '--workspace', wa, '--since',
                          '2026-10-25T00:00:00+00:00', '--json'], cwd=ROOT, capture_output=True, text=True,
                         encoding='utf-8', timeout=60)
    report['busy_log'] = {'lines_in_the_files': 300000 + len(every), 'megabytes': round(
        sum(f.stat().st_size for f in folder.glob('kalmex-*')) / 1e6, 1), 'seconds': round(time.time() - t1, 2),
        'lines_found_for_a': json.loads(big.stdout.strip().splitlines()[-1])['lines']}
    write('test-12.1-5-logs-search.json', report)
    assert took < 60 and report['busy_log']['seconds'] < 60, report
    assert report['busy_log']['lines_found_for_a'] >= 15000, report
    assert report['a_requests_found'] == len(a_ids) and report['job_line_found'], report
    assert not found_b, found_b[:3]
    assert not missing and not request_lines, (missing[:3], request_lines[:3])
