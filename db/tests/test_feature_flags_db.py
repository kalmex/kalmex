"""The switches on a real database: only the service key reads or changes one, and the line of docs/self-host/SETTINGS.md changes one
for the whole installation, as the page and the program see it.

Needs PostgREST (KALMEX_POSTGREST_BIN); pending without it unless KALMEX_DB_TESTS_REQUIRED=1.
"""
import re
from pathlib import Path

import httpx
import psycopg

ROOT = Path(__file__).resolve().parents[2]


def rest(stack, method, path, key, workspace=None, body=None):
    headers = {'apikey': stack.anon_key, 'Authorization': f'Bearer {key}', 'Prefer': 'return=representation'}
    if workspace:
        headers['X-Kalmex-Workspace'] = workspace
    return httpx.request(method, f'{stack.url}/rest/v1/{path}', json=body, headers=headers, timeout=30)


def rows(stack):
    with psycopg.connect(stack.dsn()) as c:
        return c.execute('select key, enabled, everyone from public.kalmex_feature_flags order by key').fetchall()


def test_nobody_but_the_service_key_reads_or_changes_a_switch(app_stack):
    stack = app_stack.stack
    person, ws = app_stack.owner_with_workspace('Switches')
    before = rows(stack)
    assert before, 'a new database holds the switches that are on'
    for key, workspace in ((person.token, ws), (stack.anon_key, None)):
        for method, path, body in (('GET', 'kalmex_feature_flags?select=*', None), ('POST', 'kalmex_feature_flags', {'key': 'mine', 'everyone': True}),
                                   ('PATCH', 'kalmex_feature_flags?key=eq.soft_delete', {'enabled': False}),
                                   ('DELETE', 'kalmex_feature_flags?key=eq.soft_delete', None), ('POST', 'rpc/kalmex_flags_snapshot', {})):
            r = rest(stack, method, path, key, workspace, body)
            assert r.status_code >= 400, (method, path, r.status_code, r.text[:120])
    assert rows(stack) == before
    answer = rest(stack, 'POST', 'rpc/kalmex_flags_snapshot', stack.service_key, body={}).json()
    assert [(f['key'], f['enabled'], f['everyone']) for f in answer['flags']] == before and answer['read_at']


def test_the_line_of_the_settings_page_switches_one_on_and_off(app_stack):
    from services import feature_flags
    feature_flags.store.reset(feature_flags.load_from_database)
    person, ws = app_stack.owner_with_workspace('Switch lines')
    lines = re.findall(r'-c "(insert into kalmex_feature_flags .*)"', (ROOT / 'docs/self-host/SETTINGS.md').read_text(encoding='utf-8'))
    assert len(lines) == 2
    seen = []
    try:
        for line in (*lines, *lines):
            with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as c:
                c.execute(line)
            assert feature_flags.store.refresh_now(10)
            seen.append(app_stack.call('GET', '/flags', person.token, ws).json()['flags'].get('advanced_settings'))
        assert seen == ['on', None, 'on', None]
    finally:
        with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as c:
            c.execute("delete from public.kalmex_feature_flags where key = 'advanced_settings'")
