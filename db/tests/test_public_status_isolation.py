"""Feature 12.1, test 3: a clean public health page.

A logged-out outsider calls /health and every other public route of the real backend (the list comes
from the app's own route inventory, so a public route added later is called too). The status routes
must answer with status and version only; no public route may answer with an error message, a file
path, a key or a workspace name. Before the calls, real errors are logged inside two named
businesses, so the error ring is full of exactly the lines that must not show.

Evidence: docs/evidence/s11/test-12.1-3-public-health.json (written when KALMEX_EVIDENCE_DIR is set).
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets

import pytest

from db.tests.s11_evidence import write

pytestmark = pytest.mark.isolation

STATUS_PATHS = {'/health', '/brain/health'}
PATH_SHAPES = [re.compile(p) for p in (r'[A-Za-z]:\\', r'(?<![\w.])/(?:home|app|usr|tmp|var|opt|Users)/',
                                       r'\.py\b', r'Traceback', r'File "')]
ERROR_WORDS = re.compile(r'\b(?:error|errors|exception|failed|traceback|last_errors)\b', re.I)


def _public_routes(app):
    from db.tools.route_inventory import inventory
    return [r for r in inventory(app) if r['kind'] == 'public' and r['method'] in ('GET', 'POST')]


def _fill(path: str) -> str:
    return re.sub(r'\{[^}]+\}', lambda m: 'x' + secrets.token_hex(4) if 'index' not in m.group(0) else '0', path)


def test_public_routes_say_status_and_version_only(app_stack):
    s = app_stack
    # two businesses with distinctive names, and real errors logged inside each of them
    names = [f'Bakery {secrets.token_hex(3)}', f'Padel {secrets.token_hex(3)}']
    owners = []
    for n in names:
        p, ws = s.owner_with_workspace(n)
        owners.append((p, ws))
    from services.error_ring import install, recent_errors
    from services.tenancy import workspace_context
    install()
    log = logging.getLogger('services.s11_planted')
    for (p, ws), n in zip(owners, names):
        with workspace_context(ws):
            log.error('planted failure for %s at C:\\work\\backend\\services\\x.py token sk-ant-api03-%s mail %s',
                      n, secrets.token_hex(8), p.email)
    assert len(recent_errors(50)) >= 2

    secrets_in_env = [v for k, v in os.environ.items()
                      if v and len(v) >= 12 and any(w in k for w in ('KEY', 'SECRET', 'TOKEN', 'PASSWORD'))]
    forbidden = names + [p.email for p, _ in owners] + [ws for _, ws in owners] + secrets_in_env

    report = []
    problems = []
    for r in _public_routes(s.main.app):
        path = _fill(r['path'])
        resp = s.client.request(r['method'], path, json={} if r['method'] == 'POST' else None)
        text = resp.text
        found = []
        for f in forbidden:
            if f and f in text:
                found.append('a key, workspace id, workspace name or e-mail')
        for shape in PATH_SHAPES:
            if shape.search(text):
                found.append(f'path or trace ({shape.pattern})')
        entry = {'method': r['method'], 'route': r['path'], 'status': resp.status_code}
        if r['path'] in STATUS_PATHS:
            body = resp.json()
            entry['keys'] = sorted(body)
            if resp.status_code != 200 or set(body) != {'status', 'version'}:
                found.append(f'answer is not status and version only: {sorted(body)}')
            if ERROR_WORDS.search(text):
                found.append('error words in a status answer')
        entry['problems'] = sorted(set(found))
        report.append(entry)
        if found:
            problems.append(entry)

    # the admin token still shows the details (so the operator keeps them)
    admin = s.client.get('/health', headers={'X-Admin-Token': s.admin_token}).json()
    assert 'errors_since_deploy' in admin and admin['status'] == 'ok'

    write('test-12.1-3-public-health.json', {
        'public_routes_called': len(report), 'status_routes': sorted(STATUS_PATHS),
        'routes': report, 'problems': len(problems), 'admin_details_still_available': True})
    called = {e['route'] for e in report}
    assert STATUS_PATHS <= called, called
    assert not problems, json.dumps(problems, indent=1)
