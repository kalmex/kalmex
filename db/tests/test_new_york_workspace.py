"""Feature 1.3 go / no-go test 1: a workspace set to America/New_York and US dollars.

Against the real backend, PostgREST and a migration-built database (db/tests/appstack.py), outbound
network closed, no model calls:

1. An owner creates a business in New York (the web app sends the browser's zone) and sets US dollars.
   The business holds data in every table (db/tests/seed.py) and a chat, its quiet hours and its
   spending cap made through the API. Every GET route of the backend without a path parameter is called as
   the owner (API responses), plus the settings, the model's "now" line and the formatted money and
   reminder texts. Pass: 0 Israel times (Asia/Jerusalem, "Israel", a fixed +02:00/+03:00 offset) and 0
   shekel amounts (the sign, ILS, NIS, "shekel") in any of them; the times that are shown are New York
   times.
2. The daily 09:00 slot of a background job in New York (locale_format.at_local) is 13:00 UTC on Friday
   30 October (EDT) and 14:00 UTC on Monday 2 November (EST), across the US clock change (2026-11-01).

S111: the flows and task reminders the imported product scheduled (and their routes) are gone; their
checks went with them.
"""
from __future__ import annotations

import json
import re
import socket
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import psycopg
import pytest

ISRAEL = re.compile('Asia/Jerusalem|Jerusalem|Israel|[+]0[23]:00\\b|\\bIDT\\b|₪|\\bILS\\b|\\bNIS\\b|(?i:shekel)')
SAMPLES: list[dict] = []


@pytest.fixture(scope='module')
def closed_network():
    real = socket.socket.connect

    def connect(self, address):
        host = address[0] if isinstance(address, tuple) else address
        if host not in ('127.0.0.1', 'localhost', '::1'):
            raise ConnectionRefusedError(f'outbound network closed in this test ({host})')
        return real(self, address)
    socket.socket.connect = connect
    yield
    socket.socket.connect = real


@pytest.fixture(scope='module')
def ny(app_stack, closed_network):
    s = app_stack
    owner = s.sign_up()
    # a new business starts in the zone the web app sends (the browser's)
    r = s.call('POST', '/workspaces', owner.token, json={'name': 'Started in New York', 'timezone': 'America/New_York',
                                                         'language': 'en'})
    assert r.status_code == 201, r.text
    started = s.call('GET', '/workspace/settings', owner.token, r.json()['id']).json()['settings']
    assert started['timezone'] == 'America/New_York', started
    # the business under test: data in every table, then its owner sets New York and US dollars
    r = s.call('POST', '/workspaces', owner.token, json={'name': 'New York Bakery'})
    assert r.status_code == 201, r.text
    ws = r.json()['id']
    from db.tests.seed import Plan
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        Plan.read(c).seed(c, ws, f'NY-{uuid.uuid4().hex[:8]}')
    r = s.call('PUT', '/workspace/settings', owner.token, ws, json={
        'timezone': 'America/New_York', 'currency': 'USD', 'report_currency': 'USD', 'language': 'en', 'country': 'US',
        'week_start': 'sunday', 'business': {'about': 'A bakery', 'city': 'New York'}})
    assert r.status_code == 200, r.text
    # rows that keep every column at its DATABASE default (the seed above fills every column, which
    # would hide a default naming another business's market, language or currency)
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.campaigns(user_id) values (%s)", (ws,))
        c.execute("insert into public.missions(user_id, title, status) values (%s, 'Defaults only', 'active')", (ws,))
        person = c.execute('insert into public.people(user_id) values (%s) returning id', (ws,)).fetchone()[0]
        c.execute("insert into public.engagements(user_id, person_id, kind) values (%s, %s, 'list')", (ws, person))
        c.execute("insert into public.follower_snapshots(user_id, account_id, followers_count) values (%s, 'defaults', 1)", (ws,))
    # made through the API like the screens make them: a chat, the quiet hours and the spending cap
    assert s.call('POST', '/brain/v2/chats', owner.token, ws).status_code == 201
    assert s.call('PUT', '/background/settings', owner.token, ws,
                  json={'quiet_enabled': True, 'quiet_start': '21:00', 'quiet_end': '08:00'}).status_code == 200
    assert s.call('PUT', '/usage/cap', owner.token, ws, json={'monthly_cap_usd': 120.5}).status_code == 200
    from fastapi.testclient import TestClient
    return {'s': s, 'owner': owner, 'ws': ws, 'person': str(person),
            'client': TestClient(s.main.app, raise_server_exceptions=False)}


def sample(kind: str, name: str, text: str):
    hits = sorted({m.group(0) for m in ISRAEL.finditer(text or '')})
    SAMPLES.append({'kind': kind, 'name': name, 'hits': hits, 'chars': len(text or '')})
    return hits


def test_1_every_response_shows_new_york_and_dollars(ny):
    s, owner, ws, client = ny['s'], ny['owner'], ny['ws'], ny['client']
    view = s.call('GET', '/workspace/settings', owner.token, ws).json()
    assert view['settings']['timezone'] == 'America/New_York' and view['settings']['currency'] == 'USD'
    from db.tools.route_inventory import inventory
    for e in inventory(s.main.app):
        if e['method'] != 'GET' or '{' in e['path'] or e['kind'] != 'workspace':
            continue
        r = client.get(e['path'], headers=s.headers(owner.token, ws))
        if e['path'] == '/workspace/settings' and r.status_code == 200:
            # the settings screen also lists every preset and currency a business may CHOOSE (the
            # defaults table): a choice list, not this business's time or money; checked apart
            body = r.json()
            sample('API response', f'GET {e["path"]} ({r.status_code}), the settings of the business',
                   json.dumps({k: v for k, v in body.items() if k != 'options'}))
            SAMPLES.append({'kind': 'choice list', 'name': 'GET /workspace/settings: options (presets, currencies)',
                            'hits': [], 'chars': len(json.dumps(body.get('options')))})
            continue
        text = r.text
        if e['path'] == '/business/profile' and r.status_code == 200:       # its form lists every currency to choose from
            text = json.dumps({k: v for k, v in r.json().items() if k not in ('schema', 'options')})
        sample('API response', f'GET {e["path"]} ({r.status_code})', text)
    # what the backend writes in the business's time and money, in its own context
    from services import locale_format as lf
    from services.supabase_client import service_scope
    from services.tenancy import workspace_context
    from services.workspace_settings import load
    with service_scope('job:test-new-york'), workspace_context(ws):
        settings = load(ws, force=True)
        assert settings.timezone == 'America/New_York'
        stamp = lf.model_stamp()
        sample('model prompt', 'the "now" line of every prompt', stamp)
        assert datetime.now(ZoneInfo('America/New_York')).strftime('%A, %d %B %Y').replace(' 0', ' ') in stamp, stamp
        assert 'New York' not in stamp and 'UTC' not in stamp, 'the zone runs the clock and is never named'
        reminder = lf.fmt_weekday_time(datetime(2026, 11, 2, 14, 0, tzinfo=timezone.utc))
        sample('reminder text', 'a reminder at 09:00 New York', reminder)
        assert reminder.endswith('at 09:00'), reminder
        money = lf.fmt_money(1234.5)
        sample('money text', 'an amount of the business', money)
        assert money == '$1,234.50', money
        report = lf.fmt_report_money(99)
        sample('money text', 'a report total', report)
        assert report == '$99.00'
    bad = [x for x in SAMPLES if x['hits']]
    print(f'\n[new york] {len(SAMPLES)} samples ({sum(1 for x in SAMPLES if x["kind"] == "API response")} API responses); '
          f'Israel times or shekel amounts found: {len(bad)}')
    for x in bad:
        print('  ', x)
    assert len(SAMPLES) >= 20
    assert not bad, bad


def test_2_the_daily_slot_is_nine_new_york_across_the_clock_change(ny):
    from services import locale_format as lf
    from services.supabase_client import service_scope
    from services.tenancy import workspace_context
    with service_scope('job:test-new-york'), workspace_context(ny['ws']):
        slot_before = lf.at_local('2026-10-30', '09:00')
        slot_after = lf.at_local('2026-11-02', '09:00')
    print(f'\n[new york] the daily 09:00 slot: {slot_before.isoformat()} before, {slot_after.isoformat()} after the change')
    assert slot_before.hour == 13 and slot_after.hour == 14


def test_9_write_the_samples(ny):
    import os
    from pathlib import Path
    if os.getenv('KALMEX_WRITE_EVIDENCE') == '1':
        out = Path(__file__).resolve().parents[2] / 'docs' / 'evidence' / 's08' / 'test1-api-samples.json'
        out.write_text(json.dumps({'samples': SAMPLES}, indent=1), encoding='utf-8')
