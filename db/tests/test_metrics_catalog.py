"""S27 acceptance against the authenticated API and independent SQL counts."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path

from zoneinfo import ZoneInfo

import psycopg
import pytest
from db.tests import deck_helpers as decks


def report(name, data):
    if os.getenv('KALMEX_WRITE_EVIDENCE') == '1':
        path = Path(__file__).resolve().parents[2] / 'docs/evidence/s27' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')


# The metrics the backend reads through the person's own list of businesses (services/metrics_catalog.LIST): the
# signed-in role cannot read these tables on the hosted database, so the independent SQL count reads them here as the
# database owner.
ORACLE = {'team.members': 'workspace_members', 'business.current': 'workspaces'}


def test_accuracy(app_stack):
    s = app_stack
    a, ws = s.owner_with_workspace('Metrics accuracy')
    from services.metrics_catalog import SOURCES
    from uuid import uuid4
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        cid = uuid4()
        c.execute("insert into public.kalmex_chat_sessions(id,user_id,author_id) values(%s,%s,%s)", (cid, ws, a.user_id))
        c.execute("insert into public.kalmex_chat_turns(id,user_id,conversation_id,author_id,message,reply,status) values(%s,%s,%s,%s,'Question','Answer','done')", (uuid4(), ws, cid, a.user_id))
        for status in ('waiting', 'working', 'failed'):
            c.execute("insert into public.kalmex_jobs(id,user_id,kind,request,status) values(%s,%s,'metric_test','Test',%s)", (uuid4(), ws, status))
        c.execute("insert into public.kalmex_usage_ledger(id,user_id,provider,feature,build,status,basis,estimate_usd,cost_usd,settled_at) values(%s,%s,'test','metric','test','settled','measured',10,1.25,now())", (uuid4(), ws))
    counts = {}
    with psycopg.connect(s.stack.dsn()) as c:
        for metric, (table, timestamp, period, filters, summed) in SOURCES.items():
            table = ORACLE.get(metric, table)
            response = s.call('GET', '/metrics/' + metric, a.token, ws)
            assert response.status_code == 200, response.text
            value = response.json()
            assert value['state'] == 'value', (metric, value)
            if table == 'work.items':
                # S18 - REGISTRY-SLICE-2: the deck's work counts are the runtime's work items by state group
                from services.registry.look import items
                states = items()['work.items']['states'][filters['state']]
                expected = c.execute('select count(*) from public.kalmex_work_items where user_id=%s and state=any(%s)',
                                     (ws, list(states))).fetchone()[0]
                assert float(value['value']) == float(expected), metric
                counts[metric] = str(expected)
                continue
            key = 'workspace_id' if table == 'workspace_members' else 'id' if table == 'workspaces' else 'user_id'
            clauses, args = [f'{key}=%s'], [ws]
            for column, expected in filters.items():
                clauses.append(f'{column}=any(%s)' if isinstance(expected, tuple) else f'{column}=%s'); args.append(list(expected) if isinstance(expected, tuple) else expected)
            if period:
                clauses.extend([f'{timestamp}>=%s', f'{timestamp}<%s'])
                args.extend([value['start'], value['end']])
            expression = ("count(*) + count(*) filter(where reply <> '')" if table == 'kalmex_chat_turns' else f'coalesce(sum({summed}),0)' if summed else 'count(*)')
            expected = c.execute(f'select {expression} from public.{table} where ' + ' and '.join(clauses), args).fetchone()[0]
            assert float(value['value']) == float(expected), metric
            counts[metric] = str(expected)
    report('accuracy.json', {'exact': len(counts), 'values': counts})


@pytest.mark.isolation
def test_count_only_role_privacy(app_stack):
    """Independent multi-person oracle: counting private work never grants its contents."""
    from uuid import uuid4
    import httpx
    from db.tests.test_chat_history_isolation import as_person
    s = app_stack
    owner, ws = s.owner_with_workspace('Count privacy')
    admin, member = s.sign_up(), s.sign_up()
    outsider, other = s.owner_with_workspace('Other count business')
    secrets, ids = [], []
    now = datetime.now(timezone.utc)
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for person, role in ((admin, 'admin'), (member, 'member')):
            c.execute('insert into public.workspace_members(workspace_id,user_id,role) values(%s,%s,%s)', (ws, person.user_id, role))
        # Owner private, admin private, member private, owner shared: 4 chats, 7 messages.
        for i, person in enumerate((owner, admin, member, owner)):
            cid, tid, jid = uuid4(), uuid4(), uuid4()
            ids.extend(map(str, (cid, tid, jid)))
            secret = 'private-metric-content-' + str(i)
            secrets.append(secret)
            c.execute('insert into public.kalmex_chat_sessions(id,user_id,author_id,created_at) values(%s,%s,%s,%s)', (cid, ws, person.user_id, now))
            c.execute('update public.kalmex_chat_directory set title=%s,shared_at=%s where id=%s', (secret, now if i == 3 else None, cid))
            c.execute("insert into public.kalmex_chat_turns(id,user_id,conversation_id,author_id,message,reply,status,created_at) values(%s,%s,%s,%s,%s,%s,'done',%s)", (tid, ws, cid, person.user_id, secret, '' if i == 0 else secret, now))
            for status in ('waiting', 'working', 'failed'):
                c.execute('insert into public.kalmex_jobs(id,user_id,kind,request,status,context) values(%s,%s,%s,%s,%s,%s)', (jid if status == 'failed' else uuid4(), ws, 'metric_test', secret, status, json.dumps({'conversation_id': str(cid)})))
        # Shared business jobs without a thread remain visible to all members.
        c.execute("insert into public.kalmex_jobs(id,user_id,kind,request,status) values(%s,%s,'metric_test','Business work','failed')", (uuid4(), ws))
    from services import metrics_catalog as m
    from routers import metrics as route
    from unittest.mock import patch
    # the deck's jobs.* read the runtime's work items since S18 - REGISTRY-SLICE-2 (db/tests/test_registry_work_db.py):
    # the old jobs below are no runtime work, so the route counts none; the old count function's own privacy is still
    # proven here and below on its rows
    for person in (owner, admin, member):
        for metric in ('jobs.waiting', 'jobs.working', 'jobs.failed'):
            r = s.call('GET', '/metrics/' + metric, person.token, ws)
            assert r.status_code == 200 and r.json()['value'] == 0, (metric, r.text)
    metrics = ('chats.today', 'chats.this_week', 'messages.today', 'messages.this_week', 'jobs.waiting', 'jobs.working', 'jobs.failed')
    roles = ((owner, [4, 4, 7, 7, 4, 4, 5]), (admin, [4, 4, 7, 7, 4, 4, 5]), (member, [2, 2, 4, 4, 2, 2, 3]))
    checks = 0
    with patch.object(route, 'read', lambda metric, workspace: m.read(metric, workspace, now=now)):
        for person, expected in roles:
            for metric, count in zip(metrics, expected):
                r = s.call('GET', '/metrics/' + metric, person.token, ws)
                assert r.status_code == 200, r.text
                value = r.json()
                if not metric.startswith('jobs.'):     # the route's jobs.* read work items now (above); the old
                    assert value['state'] == 'value' and type(value['value']) is int and value['value'] == count, (metric, value, count)
                assert set(value) <= {'id', 'as_of', 'source', 'state', 'value', 'start', 'end'}
                assert not any(secret in r.text for secret in secrets + ids)
                args = {'p_user': ws, 'p_metric': metric}
                r = httpx.post(s.stack.url + '/rest/v1/rpc/kalmex_metric_count', json=args,
                               headers=s.headers(person.token, ws, {'apikey': s.stack.anon_key}))
                assert r.status_code == 200 and type(r.json()) is int and r.json() == count, r.text
                with psycopg.connect(s.stack.dsn()) as c:
                    as_person(c, person, ws)
                    assert c.execute('select public.kalmex_metric_count(%s,%s)', tuple(args.values())).fetchone() == (count,)
                checks += 1
            # Counts do not broaden the underlying row permissions, even for admins/owners.
            with psycopg.connect(s.stack.dsn()) as c:
                as_person(c, person, ws)
                assert c.execute('select count(*) from public.kalmex_chat_directory where user_id=%s', (ws,)).fetchone() == (2,)
                assert c.execute('select count(*) from public.kalmex_jobs where user_id=%s', (ws,)).fetchone() == (7,)
    for person, header in ((outsider, other), (outsider, ws), (member, other)):
        for rpc, metric in (('kalmex_metric_count', 'jobs.failed'), ('kalmex_week_metric_count', 'chats.this_week')):
            with psycopg.connect(s.stack.dsn()) as c:
                as_person(c, person, header)
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    c.execute(f'select public.{rpc}(%s,%s)', (ws, metric))
            response = httpx.post(s.stack.url + '/rest/v1/rpc/' + rpc,
                                  json={'p_user': ws, 'p_metric': metric},
                                  headers=s.headers(person.token, header, {'apikey': s.stack.anon_key}))
            assert response.status_code == 403, response.text
    # A demotion must immediately remove business totals, without trusting a caller's cached role.
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("update public.workspace_members set role='member' where workspace_id=%s and user_id=%s", (ws, admin.user_id))
    with psycopg.connect(s.stack.dsn()) as c:
        as_person(c, admin, ws)
        assert c.execute("select public.kalmex_metric_count(%s,'jobs.failed')", (ws,)).fetchone() == (3,)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("select kalmex_private.kalmex_metric_count(%s,'jobs.failed')", (ws,))
    report('count-privacy.json', {'api_rpc_sql_comparisons': checks, 'cross_workspace_sql_refused': 6, 'cross_workspace_rpc_refused': 6,
                                'private_content_leaked': 0, 'demotion_checked': True})


def test_week_start(app_stack, monkeypatch):
    """Different business settings must produce different counts for the same four dates."""
    from uuid import uuid4
    from zoneinfo import ZoneInfo
    from services import metrics_catalog as m
    from routers import metrics as route
    s = app_stack
    zone = ZoneInfo('America/New_York')
    now = datetime.now(zone)
    monkeypatch.setattr(route, 'read', lambda metric, workspace: m.read(metric, workspace, now=now))
    cases = []
    for week_start, weekday in (('monday', 0), ('sunday', 6), ('saturday', 5), ('friday', 4)):
        owner, ws = s.owner_with_workspace('Week setting ' + week_start)
        first = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=(now.weekday() - weekday) % 7)
        with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
            c.execute('insert into public.workspace_settings(user_id,timezone,week_start) values(%s,%s,%s) on conflict(user_id) do update set timezone=excluded.timezone,week_start=excluded.week_start', (ws, zone.key, week_start))
            for instant in (first - timedelta(milliseconds=1), first, first + timedelta(days=7) - timedelta(milliseconds=1), first + timedelta(days=7)):
                cid = uuid4()
                c.execute('insert into public.kalmex_chat_sessions(id,user_id,author_id,created_at) values(%s,%s,%s,%s)', (cid, ws, owner.user_id, instant))
                c.execute("insert into public.kalmex_chat_turns(id,user_id,conversation_id,author_id,message,reply,status,created_at) values(%s,%s,%s,%s,'Week question','Week answer','done',%s)", (uuid4(), ws, cid, owner.user_id, instant))
        for metric, expected in (('chats.this_week', 2), ('messages.this_week', 4)):
            r = s.call('GET', '/metrics/' + metric, owner.token, ws)
            value = r.json()
            assert r.status_code == 200 and value['state'] == 'value' and value['value'] == expected, value
            assert datetime.fromisoformat(value['start']) == first
            cases.append({'week_start': week_start, 'metric': metric, 'value': expected})
    report('week-start.json', {'exact': len(cases), 'cases': cases})


def test_honest_states(app_stack, monkeypatch):
    from services import metrics_catalog as m
    s = app_stack
    a, ws = s.owner_with_workspace('Metrics states')
    results = {}
    for item in m.catalog():
        value = s.call('GET', '/metrics/' + item['id'], a.token, ws).json()
        assert value['state'] in ('value', 'not_connected', 'connection_expired', 'source_failing')
        assert value['source'] and value['as_of']
        if value['state'] != 'value':
            assert 'value' not in value
        if item['id'] == 'ig.followers.daily':
            assert value['state'] == 'not_connected' and value['offered'] is False
        results[item['id']] = value['state']
    def broken():
        raise RuntimeError('source unavailable')
    monkeypatch.setattr(m, 'get_supabase', broken)
    for metric in m.SOURCES:
        value = m.read(metric, ws)
        assert value['state'] == 'source_failing' and 'value' not in value
    report('honest-states.json', {'normal': results, 'failed_reads': len(m.SOURCES), 'fake_zeros': 0})


def test_day_boundaries(app_stack, monkeypatch):
    from services.metrics_catalog import bounds
    from zoneinfo import ZoneInfo
    from datetime import timedelta
    from uuid import uuid4
    from services import metrics_catalog as m
    from routers import metrics as route
    s = app_stack
    results = []
    for zone in ('America/New_York', 'Asia/Jerusalem'):
        for day in (1, 2):
            now = datetime(2026, 11, day, 0, 1, tzinfo=ZoneInfo(zone))
            start, end = bounds(now, zone, 'day')
            assert start <= now.astimezone(timezone.utc) < end
            assert start.astimezone(ZoneInfo(zone)).day == day
            assert end.astimezone(ZoneInfo(zone)).day == day + 1
            assert start.astimezone(ZoneInfo(zone)).hour == 0
            a, ws = s.owner_with_workspace('Metric midnight')
            with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
                c.execute("insert into public.workspace_settings(user_id,timezone) values(%s,%s) on conflict(user_id) do update set timezone=excluded.timezone", (ws, zone))
                for instant, cost in ((start-timedelta(seconds=1), 1), (start, 2), (end-timedelta(seconds=1), 4), (end, 8)):
                    c.execute("insert into public.kalmex_usage_ledger(id,user_id,provider,feature,build,status,basis,estimate_usd,cost_usd,reserved_at,settled_at) values(%s,%s,'test','metric','test','settled','measured',10,%s,%s,%s)", (uuid4(), ws, cost, instant, instant))
            monkeypatch.setattr(route, 'read', lambda metric, workspace, instant=now: m.read(metric, workspace, now=instant))
            value = s.call('GET', '/metrics/ai.cost.today', a.token, ws).json()
            assert value['state'] == 'value' and float(value['value']) == 6, value
            results.append({'zone': zone, 'day': day, 'start': start.isoformat(), 'end': end.isoformat()})
    report('day-boundaries.json', {'passed': 4, 'cases': results})


def test_unknown_metrics(app_stack):
    s = app_stack
    a, ws = s.owner_with_workspace('Unknown metrics')
    for metric in ('unknown.one', 'unknown.two', 'unknown.three', 'unknown.four', 'unknown.five'):
        r = s.call('GET', '/metrics/' + metric, a.token, ws)
        assert r.status_code == 404 and r.json()['detail'] == 'unknown_metric'

@pytest.mark.skipif(decks.needs_home_review(), reason="deck home migration awaits review")
def test_unknown_metric_binding_can_be_saved(app_stack):
    s = app_stack
    a, ws = s.owner_with_workspace('Unknown metric binding')
    row = s.call('POST', '/decks/main', a.token, ws).json()
    layout = decks.layout(1); layout['widgets'][0]['metric'] = 'unknown.one'
    r = s.call('POST', f"/decks/{row['id']}/changes", a.token, ws,
               json={'operation': 'save', 'expected_revision': row['revision'], 'layout': layout})
    assert r.status_code == 200, r.text
    report('unknown-metrics.json', {'unknown_requests': 5, 'binding_saved': True})


@pytest.mark.isolation
def test_metrics_isolation(app_stack):
    from services.metrics_catalog import catalog
    s = app_stack
    a, wa = s.owner_with_workspace('Metrics A')
    b, wb = s.owner_with_workspace('Metrics B')
    statuses = []
    for item in catalog():
        r = s.call('GET', '/metrics/' + item['id'], b.token, wa)
        assert r.status_code in (403, 404), item['id']
        statuses.append(r.status_code)
    import httpx
    from services.metrics_catalog import LIST, SOURCES, WORK
    direct = 0
    headers = {'apikey': s.stack.anon_key, 'Authorization': 'Bearer ' + b.token, 'X-Kalmex-Workspace': wb}
    with psycopg.connect(s.stack.dsn()) as c:
        readable = {t: c.execute("select has_table_privilege('authenticated', %s, 'SELECT')", (f'public.{t}',)).fetchone()[0]
                    for t in {'kalmex_work_items' if spec[0] == WORK else spec[0] for spec in SOURCES.values()}   # the
                    | set(ORACLE.values()) if t != LIST}             # registry's work.items reads kalmex_work_items
    for table in sorted(readable):
        key = 'workspace_id' if table == 'workspace_members' else 'id' if table == 'workspaces' else 'user_id'
        response = httpx.get(f'{s.stack.url}/rest/v1/{table}', params={key: 'eq.' + wa}, headers=headers)
        if readable[table]:
            assert response.status_code == 200 and response.json() == [], table
        else:
            # the hosted database's rights: the signed-in role may not read the table at all, so B gets no row of A
            assert response.status_code in (401, 403) and response.json().get('code') == '42501', (table, response.text)
            assert wa not in response.text, table
        direct += 1
    # the team list the two membership metrics read: B's own businesses only, never A
    response = httpx.post(f'{s.stack.url}/rest/v1/rpc/{LIST}', json={}, headers=headers)
    assert response.status_code == 200 and wa not in response.text and wb in response.text, response.text
    direct += 1
    # the team metric's source admits no other business: A's second business has more people, and A's count in its
    # first business stays its own
    wa2 = s.new_workspace(a, 'Metrics A second')
    other = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for person in (b, other):
            c.execute("insert into public.workspace_members(workspace_id,user_id,role) values(%s,%s,'member')",
                      (wa2, person.user_id))
    for ws, people in ((wa, 1), (wa2, 3)):
        r = s.call('GET', '/metrics/team.members', a.token, ws)
        assert r.status_code == 200 and r.json().get('value') == people, (ws, r.text)
    report('isolation.json', {'refused': len(statuses), 'direct_tables': direct, 'values_leaked': 0})


def test_google_states(app_stack):
    from db.tests import connections_helpers as h
    from services.connectors import store
    s = app_stack
    a, ws = s.owner_with_workspace('Metric Google states')
    google = h.standin(s)
    try:
        h.enable(s, ws)
        email = 'metrics@example.test'
        h.account(google, email, mail=[{'id': 'm1', 'thread': 't1', 'from': 'sender@example.test',
                  'subject': 'Question', 'snippet': 'Question', 'body': 'Question'}])
        done, _ = h.connect(s, a, ws, google, 'Metric mailbox', ['mail', 'calendar'], email)
        assert done.status_code == 200, done.text
        # one event today in the business's own day, one the day before, one the day after: only today's counts
        with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
            c.execute("insert into public.workspace_settings (user_id, timezone) values (%s, 'Pacific/Auckland') "
                      'on conflict (user_id) do update set timezone = excluded.timezone', (ws,))
        zone = ZoneInfo('Pacific/Auckland')
        noon = datetime.now(zone).replace(hour=12, minute=0, second=0, microsecond=0)
        events = [{'id': f'e{n}', 'status': 'confirmed', 'summary': f'Event {n}',
                   'start': {'dateTime': (noon + timedelta(days=n)).isoformat()},
                   'end': {'dateTime': (noon + timedelta(days=n, hours=1)).isoformat()}} for n in (-1, 0, 1)]
        google.admin('POST', 'seed-google-content', json={'email': email, 'mail': [{'id': 'm1', 'thread': 't1', 'from': 'sender@example.test',
                     'subject': 'Question', 'snippet': 'Question', 'body': 'Question'}], 'events': events})
        for metric in ('calendar.count',):
            value = s.call('GET', '/metrics/' + metric, a.token, ws).json()
            assert value['state'] == 'value' and value['value'] == 1, value
        with psycopg.connect(s.stack.dsn()) as c:      # reading the figures takes no permission from the connection
            assert c.execute("select status from public.kalmex_connections where user_id = %s", (ws,)).fetchall() == [('connected',)]
        for metric, endpoint in (('calendar.count', 'calendar'),):
            google.admin('POST', 'faults', json={'email': email, 'endpoint': endpoint, 'kind': 'unavailable'})
            value = s.call('GET', '/metrics/' + metric, a.token, ws).json()
            assert value['state'] == 'source_failing' and 'value' not in value, value
            google.admin('POST', 'faults', json={'email': email, 'clear': True})
        with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
            c.execute("update public.kalmex_connections set status='needs_reconnect' where user_id=%s", (ws,))
        store.forget(ws)
        for metric in ('calendar.count',):
            value = s.call('GET', '/metrics/' + metric, a.token, ws).json()
            assert value['state'] == 'connection_expired' and 'value' not in value, value
        report('google-states.json', {'connected_values': 1, 'expired': 1, 'failing': 1})
    finally:
        h.stop(google)


@pytest.mark.isolation
def test_arbitrary_windows_refused(app_stack):
    import httpx
    from db.tests.test_chat_history_isolation import as_person
    s = app_stack
    owner, ws = s.owner_with_workspace('Fixed metric periods')
    with psycopg.connect(s.stack.dsn()) as c:
        signatures = c.execute("select proargnames from pg_proc p join pg_namespace n on n.oid=p.pronamespace where n.nspname='public' and proname='kalmex_metric_count'").fetchall()
        assert signatures == [(['p_user', 'p_metric'],)]
    for metric in ('chats.today', 'chats.this_week', 'messages.today', 'messages.this_week'):
        args = {'p_user': ws, 'p_metric': metric, 'p_start': '2026-11-02T09:41:17.249Z', 'p_end': '2026-11-02T09:41:17.250Z'}
        r = httpx.post(s.stack.url + '/rest/v1/rpc/kalmex_metric_count', json=args,
                       headers=s.headers(owner.token, ws, {'apikey': s.stack.anon_key}))
        assert r.status_code == 404, r.text
        with psycopg.connect(s.stack.dsn()) as c:
            as_person(c, owner, ws)
            with pytest.raises(psycopg.errors.UndefinedFunction):
                c.execute('select public.kalmex_metric_count(%s,%s,%s,%s)', tuple(args.values()))


def test_private_sources_unavailable_to_staff(app_stack):
    s = app_stack
    owner, ws = s.owner_with_workspace('Private metric sources')
    for role in ('admin', 'member'):
        person = s.sign_up()
        with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
            c.execute('insert into public.workspace_members(workspace_id,user_id,role) values(%s,%s,%s)', (ws, person.user_id, role))
        for metric in ('calendar.count',):
            r = s.call('GET', '/metrics/' + metric, person.token, ws)
            assert r.status_code == 200 and r.json()['state'] == 'not_available', r.text
            assert 'value' not in r.json()

def test_friday_sql_edge(app_stack):
    from uuid import uuid4
    from db.tests.test_chat_history_isolation import as_person

    s = app_stack
    owner, ws = s.owner_with_workspace('Friday boundary')
    with psycopg.connect(s.stack.dsn()) as conn:
        now, = conn.execute('select current_timestamp').fetchone()
        friday = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=(now.weekday() - 4) % 7)
        conn.execute("update public.workspace_settings set timezone='UTC', week_start='friday' where user_id=%s", (ws,))
        conn.execute("insert into public.workspace_settings(user_id,timezone,week_start) values(%s,'UTC','friday') "
                     "on conflict (user_id) do nothing", (ws,))
        for at in (friday - timedelta(seconds=1), friday, friday, friday + timedelta(days=7) - timedelta(seconds=1),
                   friday + timedelta(days=7)):
            cid = uuid4()
            conn.execute('insert into public.kalmex_chat_sessions(id,user_id,author_id,created_at) values(%s,%s,%s,%s)',
                         (cid, ws, owner.user_id, at))
            conn.execute('update public.kalmex_chat_directory set started_at=%s where id=%s', (at, cid))
            conn.execute("insert into public.kalmex_chat_turns(id,user_id,conversation_id,author_id,message,reply,status,created_at) "
                         "values(%s,%s,%s,%s,'Question','Answer','done',%s)", (uuid4(), ws, cid, owner.user_id, at))
        as_person(conn, owner, ws)
        for metric, expected in (('chats.this_week', 3), ('messages.this_week', 6)):
            assert conn.execute('select public.kalmex_week_metric_count(%s,%s)', (ws, metric)).fetchone() == (expected,)


@pytest.mark.parametrize('zone', ['America/New_York', 'Asia/Jerusalem'])
@pytest.mark.parametrize('day', [1, 2])
def test_usage_period_day_boundaries(app_stack, zone, day):
    from uuid import uuid4
    from zoneinfo import ZoneInfo

    s = app_stack
    owner, ws = s.owner_with_workspace('Ledger midnight')
    start = datetime(2026, 11, day, tzinfo=ZoneInfo(zone))
    end = start + timedelta(days=1)
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('insert into workspace_settings(user_id,timezone) values(%s,%s) '
                  'on conflict(user_id) do update set timezone=excluded.timezone', (ws, zone))
        for instant, cost in ((start-timedelta(seconds=1), 1), (start, 2),
                              (end-timedelta(seconds=1), 4), (end, 8)):
            c.execute("insert into kalmex_usage_ledger(id,user_id,provider,feature,build,status,basis,"
                      "estimate_usd,cost_usd,reserved_at,settled_at) "
                      "values(%s,%s,'test','ledger','test','settled','measured',10,%s,%s,%s)",
                      (uuid4(), ws, cost, instant, instant))
    date = start.date().isoformat()
    response = s.call('GET', f'/usage/period?period=custom&start={date}&end={date}', owner.token, ws)
    assert response.status_code == 200, response.text
    assert response.json()['spent_usd'] == 6, response.text
