"""Feature 12.1, test 4 (the part that runs without staging): the uptime check passes on a healthy
/health, fails after every try fails, never pages on one lost answer, and alerts a webhook without
printing it. The scheduled run against staging (.github/workflows/uptime.yml) is pending: there is no
staging server yet.

Report: docs/evidence/s11/test-12.1-4-uptime-check.json (with KALMEX_EVIDENCE_DIR).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from db.tests.s11_evidence import write
from db.tests.s11_fakes import ROOT


class Health:
    def __init__(self, answers):
        self.answers, self.alerts = list(answers), []
        me = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                code, body = me.answers.pop(0) if len(me.answers) > 1 else me.answers[0]
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header('content-type', 'application/json')
                self.send_header('content-length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                me.alerts.append(json.loads(self.rfile.read(int(self.headers.get('content-length') or 0))))
                self.send_response(200)
                self.send_header('content-length', '0')
                self.end_headers()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), H)
        self.url = f'http://127.0.0.1:{self.server.server_port}'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


def run(url, hook=None):
    env = dict(os.environ, PYTHONIOENCODING='utf-8')
    env.pop('KALMEX_UPTIME_URL', None)
    if hook:
        env['KALMEX_UPTIME_WEBHOOK'] = hook
    return subprocess.run([sys.executable, 'tools/uptime/check.py', '--url', url, '--tries', '3', '--wait', '0.1',
                           '--timeout', '3'], cwd=ROOT, env=env, capture_output=True, text=True, encoding='utf-8')


@pytest.mark.needs_source('tools/uptime/check.py')
def test_4_uptime_check_without_staging():
    up = Health([(200, {'status': 'ok', 'version': 'abc123'})])
    flaky = Health([(503, {}), (200, {'status': 'ok', 'version': 'abc123'})])
    down = Health([(503, {'status': 'degraded'})])
    hook = Health([(200, {})])
    r_up, r_flaky = run(up.url + '/health'), run(flaky.url + '/health')
    r_down = run(down.url + '/health', hook=hook.url + '/alert')
    r_none = run('http://127.0.0.1:9/health')
    report = {'healthy': r_up.returncode, 'one_lost_answer_then_up': r_flaky.returncode,
              'down_three_times': r_down.returncode, 'alerts_sent': len(hook.alerts),
              'webhook_printed': hook.url in r_down.stdout + r_down.stderr,
              'nothing_listening': r_none.returncode,
              'staging_schedule': 'pending: .github/workflows/uptime.yml runs hourly once KALMEX_UPTIME_URL is set'}
    write('test-12.1-4-uptime-check.json', report)
    for h in (up, flaky, down, hook):
        h.server.shutdown()
    assert r_up.returncode == 0 and r_flaky.returncode == 0, report
    assert r_down.returncode == 1 and r_none.returncode == 1, report
    assert len(hook.alerts) == 1 and 'down' in hook.alerts[0]['text'] and not report['webhook_printed'], report
