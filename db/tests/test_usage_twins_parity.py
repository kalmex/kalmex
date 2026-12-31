"""The Usage functions answer exactly what the charges of a business say, in its own time zone.

Every expected figure is counted here from the charges this file writes: the days of a period by the business's calendar,
the sums and calls of its features, the private part, the open charges.

    rights     each function's result, volatility, security, settings and EXECUTE set
    zone rule  kalmex_private.business_zone for every stored zone shape, the malformed values the column's shape rule
               refuses included: a name of the zone list as it is written there, else UTC
    figures    every function, called by REST with a person's token, for every period (the six named ones, valid custom
               ranges, invalid ones), three zones (one across a day boundary, one with daylight saving), every stored zone
               shape and every role (owner, admin, member, outsider; the account total with and without the workspace header)
    routes     /usage/period, /usage/ledger and /usage/all, and the registry's costs.charges answers, give those figures
"""
from __future__ import annotations

import json
import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import psycopg
import pytest

from db.tests.test_usage_isolation import rest

FUNCTIONS = ('kalmex_usage_bounds', 'kalmex_usage_business_figures_v2', 'kalmex_usage_figures_v2', 'kalmex_usage_open_charges')
MANAGERS_ONLY = ('kalmex_usage_business_figures_v2', 'kalmex_usage_open_charges')
# across a day boundary from UTC (UTC+14), with daylight saving, and one west of UTC by 11 hours
ZONES = ('Pacific/Kiritimati', 'America/New_York', 'Etc/GMT+11')
# stored shapes the column's rule accepts (valid IANA names, unknown names, POSIX-style values, abbreviations, null) and
# the zone the business then lives in
SHAPES = {'Europe/Berlin': 'Europe/Berlin', 'Mars/Olympus': 'UTC', 'UTC+3': 'UTC', 'EST5EDT': 'EST5EDT', 'GMT0': 'GMT0',
          'america/new_york': 'UTC', 'KALMEX7': 'UTC', 'PST': 'UTC', 'Etc/GMT+99': 'UTC', None: 'UTC'}
# values the column's rule refuses (a direct write before the rule, or a rule dropped later)
MALFORMED = ('New York', '', ' UTC', 'Europe/Berlin ', 'Europe//Berlin', '+03:00', 'x' * 80)


def _periods(today: date) -> list[tuple[str, str | None, str | None]]:
    return [('today', None, None), ('yesterday', None, None), ('last_7_days', None, None), ('this_month', None, None),
            ('last_month', None, None), ('this_year', None, None),
            ('custom', (today - timedelta(days=40)).isoformat(), (today - timedelta(days=2)).isoformat()),
            ('custom', (today - timedelta(days=3)).isoformat(), (today - timedelta(days=3)).isoformat()),
            ('custom', (today - timedelta(days=2)).isoformat(), (today - timedelta(days=4)).isoformat()),
            ('custom', (today - timedelta(days=500)).isoformat(), (today - timedelta(days=2)).isoformat()),
            ('custom', today.isoformat(), (today + timedelta(days=3)).isoformat()),
            ('custom', None, None), ('decade', None, None)]


def _window(zone: str, period: str, start: str | None, end: str | None):
    """The first moment of the period and the first moment after it, or None for a period the calendar refuses."""
    tz = ZoneInfo(zone)
    today = datetime.now(tz).date()
    first = last = today
    if period == 'yesterday':
        first = last = today - timedelta(days=1)
    elif period == 'last_7_days':
        first = today - timedelta(days=6)
    elif period == 'this_month':
        first = today.replace(day=1)
    elif period == 'last_month':
        last = today.replace(day=1) - timedelta(days=1)
        first = last.replace(day=1)
    elif period == 'this_year':
        first = today.replace(month=1, day=1)
    elif period == 'custom':
        if not start or not end:
            return None
        first, last = date.fromisoformat(start), date.fromisoformat(end)
        if last < first or last > today or (last - first).days > 364:
            return None
    elif period != 'today':
        return None
    return tuple(datetime.combine(day, time(0), tz).astimezone(timezone.utc) for day in (first, last + timedelta(days=1)))


def _put(c, ws, at, cost='0.01', *, feature='chat', build='', status='settled') -> dict:
    c.execute("insert into public.kalmex_usage_ledger (id, user_id, provider, feature, specialist, build, status, basis, "
              "estimate_usd, cost_usd, reserved_at) values (%s, %s, 'fake', %s, 'fake', %s, %s, %s, 0.02, %s, %s)",
              (uuid.uuid4(), ws, feature, build, status, '' if status == 'reserved' else 'measured',
               None if status == 'reserved' else Decimal(cost), at))
    return {'at': at, 'cost': None if status == 'reserved' else Decimal(cost), 'feature': feature, 'private': bool(build)}


def _charges(c, ws, zone, member_id) -> list[dict]:
    """Charges a second before and at both ends of a local day three days ago, today, yesterday, last month, an open
    one and one of a member's private work (tagged to the member, so the member's figures differ)."""
    now = datetime.now(timezone.utc)
    day = now.date() - timedelta(days=3)
    tz = ZoneInfo(zone) if zone else timezone.utc
    made = []
    for edge in (day, day + timedelta(days=1)):
        start = datetime.combine(edge, time(0), tz).astimezone(timezone.utc)
        made += [_put(c, ws, start - timedelta(seconds=1), '0.07', feature='edge'), _put(c, ws, start, '0.11', feature='edge')]
    return made + [
        _put(c, ws, now - timedelta(minutes=5), '0.13'),
        _put(c, ws, now - timedelta(days=1), '0.17', feature='think'),
        _put(c, ws, now.replace(day=1) - timedelta(days=2), '0.19'),
        _put(c, ws, now - timedelta(minutes=3), None, feature='open-feature', status='reserved'),
        _put(c, ws, now - timedelta(minutes=4), '2.00', build=f'person:{member_id}')]


@pytest.fixture(scope='module')
def world(app_stack):
    s = app_stack
    owner, admin, member = s.sign_up(), s.sign_up(), s.sign_up()
    outsider, outside_ws = s.owner_with_workspace('Usage outsider')
    zones, shapes, charges = {}, {}, {}
    for zone in ZONES:
        zones[zone] = s.new_workspace(owner, f'Usage {zone}')
    for shape in SHAPES:
        shapes[shape] = s.new_workspace(owner, f'Usage shape {shape}')
    malformed = s.new_workspace(owner, 'Usage malformed')
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for ws in [*zones.values(), *shapes.values(), malformed]:
            c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'admin'), "
                      "(%s, %s, 'member')", (ws, admin.user_id, ws, member.user_id))
        for zone, ws in [*zones.items(), *shapes.items()]:
            c.execute("insert into public.workspace_settings (user_id, timezone) values (%s, %s) "
                      "on conflict (user_id) do update set timezone = excluded.timezone", (ws, zone))
            charges[ws] = _charges(c, ws, zone if ws in zones.values() else None, member.user_id)
        charges[malformed] = _charges(c, malformed, None, member.user_id)
        charges[outside_ws] = _charges(c, outside_ws, None, outsider.user_id)
    persons = {'owner': owner, 'admin': admin, 'member': member, 'outsider': outsider}
    lives_in = {**{ws: zone for zone, ws in zones.items()}, **{ws: SHAPES[shape] for shape, ws in shapes.items()},
                malformed: 'UTC', outside_ws: 'UTC'}
    return {'s': s, 'persons': persons, 'zones': zones, 'shapes': shapes, 'malformed': malformed, 'charges': charges,
            'lives_in': lives_in, 'outside_ws': outside_ws, 'today': datetime.now(timezone.utc).date()}


# ------------------------------------------------------------------ what the charges say

def _in(world, ws, period, start, end) -> list[dict] | None:
    window = _window(world['lives_in'][ws], period, start, end)
    return None if window is None else [x for x in world['charges'][ws] if window[0] <= x['at'] < window[1]]


def _spent(rows) -> Decimal:
    return sum((x['cost'] for x in rows if x['cost'] is not None), Decimal(0))


def _by_feature(rows) -> list[dict]:
    names = {x['feature'] for x in rows}
    out = [{'feature': n, 'cost_usd': _spent([x for x in rows if x['feature'] == n]),
            'calls': sum(x['feature'] == n for x in rows)} for n in names]
    return sorted(out, key=lambda g: (-g['cost_usd'], g['feature']))


def _want(world, fn, ws, role, period, start, end):
    """(status, answer) of one function for one role; the member wrote the private work, so the member reads every charge."""
    if role == 'outsider' or (role == 'member' and fn in MANAGERS_ONLY):
        return 403, None
    rows = _in(world, ws, period, start, end)
    if rows is None:
        return 400, None
    zone = world['lives_in'][ws]
    if fn == 'kalmex_usage_bounds':
        return 200, (*_window(zone, period, start, end), zone)
    if fn == 'kalmex_usage_open_charges':
        n = sum(x['cost'] is None for x in rows)
        return 200, {'by_feature': [{'feature': 'open-feature', 'open': n}] if n else []}
    figures = {'spent_usd': _spent(rows), 'timezone': zone, 'by_feature': _by_feature(rows)}
    if role == 'member':
        return 200, {**figures, 'scope': 'member'}
    figures = {**figures, 'scope': 'business', 'measured_usd': _spent(rows), 'estimated_usd': 0}
    if fn == 'kalmex_usage_figures_v2':
        figures['private_spent_usd'] = _spent([x for x in rows if x['private']])
    return 200, figures


def _want_all(world, role, header, period, start, end):
    """(status, answer) of the account total: every business the person manages, or the one the header names."""
    ws = [x for x in world['lives_in'] if x != world['outside_ws']]
    mine = {'owner': ws, 'admin': ws, 'member': [], 'outsider': [world['outside_ws']]}[role]
    member_of = {**{r: ws for r in ('owner', 'admin', 'member')}, 'outsider': [world['outside_ws']]}[role]
    if header is not None:
        if header not in member_of:
            return 403, None
        mine = [x for x in mine if x == header]
    rows = {x: _in(world, x, period, start, end) for x in mine}
    if any(r is None for r in rows.values()):
        return 400, None
    return 200, {'businesses': {x: _spent(r) for x, r in rows.items()}, 'spent_usd': sum(map(_spent, rows.values()), Decimal(0)),
                 'mixed_zones': len({world['lives_in'][x] for x in mine}) > 1}


def _loads(r):
    return json.loads(r.content, parse_float=Decimal)


def _check(world, role, ws, header, fn, period, start, end, seen, want_role=None):
    args = {'p_user': ws, 'p_period': period, 'p_start': start, 'p_end': end}
    r = rest(world['s'], 'POST', f'rpc/{fn}', world['persons'][role].token, header, json=args)
    status, want = _want(world, fn, ws, want_role or role, period, start, end)
    got = _loads(r)
    if status == 200 and r.status_code == 200 and fn == 'kalmex_usage_bounds':
        got = (*(datetime.fromisoformat(got[0][k]) for k in ('starts_at', 'ends_at')), got[0]['timezone'])
    assert r.status_code == status and (status != 200 or got == want), (fn, role, header, args, want, r.status_code, r.text)
    seen.setdefault(fn, set()).add(r.status_code)
    return got


def _check_all(world, role, header, period, start, end, seen):
    r = rest(world['s'], 'POST', 'rpc/kalmex_usage_account_total', world['persons'][role].token, header,
             json={'p_period': period, 'p_start': start, 'p_end': end})
    status, want = _want_all(world, role, header, period, start, end)
    got = _loads(r)
    if status == 200 and r.status_code == 200:
        got['businesses'] = {b['id']: b['spent_usd'] for b in got['businesses']}
    assert r.status_code == status and (status != 200 or got == want), (role, header, period, start, end, want, r.text)
    seen.add(r.status_code)
    return got


# ------------------------------------------------------------------ rights

SNAPSHOT = """
select pg_get_function_result(p.oid), p.provolatile, p.prosecdef, p.proconfig, l.lanname,
       exists (select 1 from aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
               where a.grantee = 0 and a.privilege_type = 'EXECUTE'),
       array(select r from unnest(array['anon', 'authenticated', 'service_role']) r
             where has_function_privilege(r, p.oid, 'execute'))
from pg_proc p join pg_language l on l.oid = p.prolang where p.oid = to_regprocedure(%s)"""


def test_each_usage_function_has_its_rights(app_stack):
    bounds = 'TABLE(starts_at timestamp with time zone, ends_at timestamp with time zone, timezone text)'
    period, account = '(uuid, text, date, date)', '(text, date, date)'
    # the member's figures run with the caller's own rights: the row rules of the charges decide what is summed
    want = {f'kalmex_usage_bounds{period}': (bounds, True), f'kalmex_usage_business_figures_v2{period}': ('jsonb', True),
            f'kalmex_usage_figures_v2{period}': ('jsonb', False), f'kalmex_usage_open_charges{period}': ('jsonb', True),
            f'kalmex_usage_account_total{account}': ('jsonb', True)}
    with psycopg.connect(app_stack.stack.dsn()) as c:
        for name, (result, definer) in want.items():
            got = c.execute(SNAPSHOT, (f'public.{name}',)).fetchone()
            assert got == (result, 's', definer, ['search_path=""'], 'plpgsql', False, ['authenticated', 'service_role']), (name, got)
        zone = c.execute(SNAPSHOT, ('kalmex_private.business_zone(uuid)',)).fetchone()
        assert zone[5] is False and not {'anon', 'authenticated'} & set(zone[6]), zone
        refresh = c.execute(SNAPSHOT, ('kalmex_private.refresh_zone_names()',)).fetchone()
        assert refresh[5] is False and refresh[6] == [], refresh
        assert not c.execute("select exists (select 1 from pg_class t, aclexplode(t.relacl) a where "
                             "t.oid = 'kalmex_private.zone_names'::regclass and a.grantee = 0)").fetchone()[0]
        for role in ('anon', 'authenticated', 'service_role'):
            assert not c.execute("select has_table_privilege(%s, 'kalmex_private.zone_names', "
                                 "'SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER')",
                                 (role,)).fetchone()[0], role


# ------------------------------------------------------------------ the zone rule

def test_business_zone_for_every_stored_shape(world):
    s = world['s']
    with psycopg.connect(s.stack.dsn()) as c:
        def zone(ws):
            return c.execute('select kalmex_private.business_zone(%s)', (ws,)).fetchone()[0]
        for name, ws in world['zones'].items():
            assert zone(ws) == name
        assert {shape: zone(ws) for shape, ws in world['shapes'].items()} == SHAPES
        assert zone(str(uuid.uuid4())) == 'UTC'
        # values the shape rule refuses, in a rolled-back transaction
        c.execute('alter table public.workspace_settings drop constraint workspace_settings_timezone_check')
        for value in MALFORMED:
            c.execute('insert into public.workspace_settings (user_id, timezone) values (%s, %s) '
                      'on conflict (user_id) do update set timezone = excluded.timezone', (world['malformed'], value))
            assert zone(world['malformed']) == 'UTC', value
        c.rollback()


# ------------------------------------------------------------------ every function by REST

def _few(today):
    """A named period, two more and a refused one: enough to cross with the stored shapes."""
    every = _periods(today)
    return [every[0], every[3], every[6], every[8]]


def test_every_function_gives_the_figures_for_every_period_zone_and_role(world):
    today = world['today']
    seen: dict[str, set] = {}
    for ws in world['zones'].values():
        for role in world['persons']:
            for period in _periods(today):
                for fn in FUNCTIONS:
                    _check(world, role, ws, ws, fn, *period, seen)
    for shape, ws in world['shapes'].items():
        for period in _few(today)[:3]:
            for fn in FUNCTIONS:
                got = _check(world, 'owner', ws, ws, fn, *period, seen)
                if fn == 'kalmex_usage_open_charges' and period[0] == 'today' and SHAPES[shape] == 'UTC':
                    assert got['by_feature'], shape
    # the outsider naming its own business with its header, and naming another business with that header
    outside, theirs = world['outside_ws'], world['zones'][ZONES[0]]
    for period in _few(today):
        for fn in ('kalmex_usage_bounds', 'kalmex_usage_open_charges'):
            _check(world, 'outsider', outside, outside, fn, *period, seen, want_role='owner')
        for fn in FUNCTIONS:
            _check(world, 'outsider', theirs, outside, fn, *period, seen)
    # each function was seen answering, refusing the role or the business, and refusing the period
    for fn in FUNCTIONS:
        assert {200, 403, 400} <= seen[fn], (fn, seen[fn])
    # the comparison compared something: a day boundary is inside a zone's own day, and the private work is counted
    ws = world['zones'][ZONES[0]]
    three_days_ago = _periods(today)[7]
    assert _want(world, 'kalmex_usage_figures_v2', ws, 'owner', *three_days_ago)[1]['spent_usd'] == Decimal('0.18')
    assert _check(world, 'owner', ws, ws, 'kalmex_usage_figures_v2', 'this_year', None, None, seen)['private_spent_usd'] in (0, 2)


def test_the_account_totals_with_and_without_the_header(world):
    seen: set = set()
    for role in world['persons']:
        for period in _periods(world['today']):
            for header in (None, world['zones'][ZONES[1]], world['outside_ws']):
                got = _check_all(world, role, header, *period, seen)
                if role == 'owner' and header is None and period[0] == 'this_month':
                    assert got['mixed_zones'] and len(got['businesses']) == len(ZONES) + len(SHAPES) + 1, got
    assert {200, 403, 400} <= seen, seen


def test_the_malformed_stored_values_count_in_utc(world):
    """The shape rule dropped for the test (committed, so PostgREST sees the values), then put back as it was."""
    s, ws = world['s'], world['malformed']
    seen: dict[str, set] = {}
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        definition = c.execute("select pg_get_constraintdef(oid) from pg_constraint "
                               "where conname = 'workspace_settings_timezone_check'").fetchone()[0]
        c.execute('insert into public.workspace_settings (user_id, timezone) values (%s, null) '
                  'on conflict (user_id) do nothing', (ws,))
        c.execute('alter table public.workspace_settings drop constraint workspace_settings_timezone_check')
        try:
            for value in MALFORMED:
                c.execute('update public.workspace_settings set timezone = %s where user_id = %s', (value, ws))
                for period in _few(world['today']):
                    for fn in FUNCTIONS:
                        _check(world, 'owner', ws, ws, fn, *period, seen)
                _check_all(world, 'owner', ws, 'this_month', None, None, set())
        finally:
            c.execute('update public.workspace_settings set timezone = null where user_id = %s', (ws,))
            c.execute(f'alter table public.workspace_settings add constraint workspace_settings_timezone_check '
                      f'{definition}')
        assert c.execute("select pg_get_constraintdef(oid) from pg_constraint "
                         "where conname = 'workspace_settings_timezone_check'").fetchone()[0] == definition


# ------------------------------------------------------------------ the routes and the registry

def _query(period, start, end) -> str:
    return f'period={period}' + (f'&start={start}' if start else '') + (f'&end={end}' if end else '')


def test_the_usage_routes_give_the_same_figures(world):
    s = world['s']
    every = _periods(world['today'])
    statuses = set()
    for role, person in world['persons'].items():
        for ws in (world['zones'][ZONES[0]], world['shapes']['UTC+3']):
            for period in (every[0], every[4], every[6], every[8]):
                query = _query(*period)
                status, want = _want(world, 'kalmex_usage_figures_v2', ws, role, *period)
                r = s.call('GET', f'/usage/period?{query}', person.token, ws)
                assert r.status_code == {400: 422}.get(status, status), (role, query, r.text)
                statuses.add(r.status_code)
                if status == 200:
                    got = _loads(r)
                    # the page's figures are the database's, sent on as numbers
                    assert {k: got[k] for k in want} == want and got['cost_currency'] == 'USD', (role, query, want, r.text)
                r = s.call('GET', f'/usage/ledger?{query}&limit=100', person.token, ws)
                assert r.status_code == {400: 422}.get(status, status), (role, query, r.text)
                if status == 200:
                    rows = _in(world, ws, *period)
                    mine = sorted((x['at'], x['cost']) for x in rows if role == 'member' or not x['private'])
                    got = sorted((datetime.fromisoformat(x['reserved_at']), x['cost_usd']) for x in _loads(r)['charges'])
                    assert got == mine, (role, query)
        for header in (None, world['zones'][ZONES[0]], world['shapes']['UTC+3']):
            for period in (every[0], every[4], every[6], every[8]):
                # the page's total is of every business the person manages, whichever one is open; a business that is not
                # the person's is refused before the page is asked
                status, want = (403, None) if role == 'outsider' and header else _want_all(world, role, None, *period)
                r = s.call('GET', f'/usage/all?{_query(*period)}', person.token, header)
                assert r.status_code == {400: 422}.get(status, status), (role, header, period, r.text)
                statuses.add(r.status_code)
                if status == 200:
                    got = _loads(r)
                    assert {b['id']: b['spent_usd'] for b in got['businesses']} == want['businesses'], (role, header, period)
                    assert (got['spent_usd'], got['mixed_zones'], got['cost_currency']) == \
                        (want['spent_usd'], want['mixed_zones'], 'USD')
    assert {200, 403, 422} <= statuses, statuses


def test_the_registry_costs_answers_give_the_same_figures(world):
    from services.registry import look
    from services.supabase_client import RequestAccess

    def ask(client, ws, **slip):
        return json.loads(look.run({'item': 'costs.charges', **slip}, look.Context(client=client, workspace_id=ws)).content,
                          parse_float=Decimal)
    for role in ('owner', 'admin', 'member', 'outsider'):
        for ws in (world['zones'][ZONES[0]], world['shapes']['UTC+3']):
            client = RequestAccess(world['persons'][role].token, ws, '/test').client()
            zone = ZoneInfo(world['lives_in'][ws])
            if role == 'outsider':
                for slip in ({'op': 'total'}, {'op': 'group', 'by': 'feature'}, {'op': 'group', 'by': 'day'}, {'op': 'list'}):
                    assert ask(client, ws, **slip, period='this_year')['recorded'] is False, slip
                continue
            scope = 'readable' if role == 'member' else 'business'
            for period in ('today', 'this_month', 'this_year'):
                rows = _in(world, ws, period, None, None)
                got = ask(client, ws, op='total', period=period)
                settled = [x for x in rows if x['cost'] is not None]
                if not settled:
                    assert got['recorded'] is False, (role, period, got)
                    continue
                assert (got['recorded'], got['scope'], got['timezone'], got['value_usd'], got['count'], got.get('open', 0)) == \
                    (True, scope, str(zone), _spent(rows), len(settled), len(rows) - len(settled)), (role, period, got)
            month, year = (_in(world, ws, p, None, None) for p in ('this_month', 'this_year'))
            if any(x['cost'] is None for x in month):        # charges that are all open: no figure, and how many they are
                got = ask(client, ws, op='total', period='this_month', filter={'feature': 'open-feature'})
                assert (got['recorded'], got['why'], got['open']) == (False, 'open', 1), got
            assert ask(client, ws, op='total', period='this_year', filter={'model': 'nothing'})['recorded'] is False
            # by feature the business's figures; by day, month and model, and the list, the charges this person can read
            got = ask(client, ws, op='group', by='feature', period='this_year', top=10)
            assert got['scope'] == scope and {g['key']: (g.get('value_usd'), g['count'], g.get('open', 0)) for g in got['groups']} == {
                g['feature']: (g['cost_usd'], g['calls'], 0) if g['feature'] != 'open-feature' else (None, 0, g['calls'])
                for g in _by_feature(year)}, (role, got)
            mine = [x for x in year if role == 'member' or not x['private']]
            for by, key in (('day', lambda x: x['at'].astimezone(zone).date().isoformat()),
                            ('month', lambda x: x['at'].astimezone(zone).date().isoformat()[:7]), ('model', lambda x: '')):
                want: dict[str, Decimal] = {}
                for x in mine:
                    want[key(x)] = want.get(key(x), Decimal(0)) + (x['cost'] or 0)
                got = ask(client, ws, op='group', by=by, period='this_year', top=10)
                assert got['scope'] == 'readable' and {g['key']: g.get('value_usd', Decimal(0)) for g in got['groups']} == want, (role, by, got)
            got = ask(client, ws, op='list', period='this_year')
            assert got['count'] == sum(x['cost'] is not None for x in mine) and got.get('open', 0) == sum(x['cost'] is None for x in mine)
            assert sorted(datetime.fromisoformat(x['at']) for x in got['rows']) == sorted(x['at'] for x in mine), (role, got)
