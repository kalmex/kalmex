"""S18 - USAGE-ZONE-SPEED-EXPAND (release N of expand, then contract): the new Usage functions answer exactly as the
seven live functions they replace, and the live functions are untouched.

    untouched  each of the seven old functions has the same body (md5), result, volatility, security, settings,
               owner, comment and EXECUTE set on this branch's database as on the database built from every migration
               before this release's file (core-dev's schema)
    zone rule  kalmex_private.business_zone equals kalmex_private.usage_zone for every stored zone shape, the malformed
               values the column's shape rule refuses included
    pairs      every old and new function, called by REST with a person's token in one database, gives the same status
               and the same response bytes, for every period (the six named ones, a valid custom range, invalid ones),
               three zones (one across a day boundary, one with daylight saving), every stored zone shape and every
               role (owner, admin, member, outsider; the account total with and without the workspace header)
    routes     /usage/period, /usage/ledger and /usage/all, and the registry's costs.charges answers, give the same
               bytes as the same requests answered with the backend's calls sent to the old functions (a test-only
               client wrapper here; nothing in product code chooses between them)

The contract release removes the old functions and this file with them; the parity
list of rule 29 is TWINS below, plus the zone rule and the 22023 and 42501 refusals, each proven here.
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

NEW_FILE = '20261126174500_business_zone.sql'
# each new function and the live function it replaces (rule 29: every ability of the old path, carried)
TWINS = {
    'kalmex_usage_bounds': 'kalmex_usage_period_bounds',
    'kalmex_usage_business_figures': 'kalmex_usage_period',
    'kalmex_usage_figures': 'kalmex_usage_readable_period',
    'kalmex_usage_open_charges': 'kalmex_usage_period_open',
    'kalmex_usage_account_total': 'kalmex_usage_all',
}
PERIOD_PAIRS = ('kalmex_usage_bounds', 'kalmex_usage_business_figures', 'kalmex_usage_figures',
                'kalmex_usage_open_charges')
# the seven functions the contract release removes
RETIRING = ('kalmex_private.usage_zone(uuid)', 'public.kalmex_usage_period_bounds(uuid, text, date, date)',
            'public.kalmex_usage_period(uuid, text, date, date)',
            'public.kalmex_usage_readable_period(uuid, text, date, date)',
            'kalmex_private.kalmex_usage_period_open(uuid, text, date, date)',
            'public.kalmex_usage_period_open(uuid, text, date, date)', 'public.kalmex_usage_all(text, date, date)')
# across a day boundary from UTC (UTC+14), with daylight saving, and one west of UTC by 11 hours
ZONES = ('Pacific/Kiritimati', 'America/New_York', 'Etc/GMT+11')
# stored shapes the column's rule accepts: valid IANA names, unknown names, POSIX-style values, abbreviations, null
SHAPES = ('Europe/Berlin', 'Mars/Olympus', 'UTC+3', 'EST5EDT', 'GMT0', 'america/new_york', 'KALMEX7', 'PST',
          'Etc/GMT+99', None)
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


def _put(c, ws, at, cost='0.01', *, feature='chat', build='', status='settled'):
    c.execute("insert into public.kalmex_usage_ledger (id, user_id, provider, feature, specialist, build, status, basis, "
              "estimate_usd, cost_usd, reserved_at) values (%s, %s, 'fake', %s, 'fake', %s, %s, %s, 0.02, %s, %s)",
              (uuid.uuid4(), ws, feature, build, status, '' if status == 'reserved' else 'measured',
               None if status == 'reserved' else Decimal(cost), at))


def _charges(c, ws, zone, member_id):
    """Charges a second before and at both ends of a local day three days ago, today, yesterday, last month, an open
    one and one of a member's private work (tagged to the member, so the member's figures differ)."""
    now = datetime.now(timezone.utc)
    day = now.date() - timedelta(days=3)
    tz = ZoneInfo(zone) if zone else timezone.utc
    for edge in (day, day + timedelta(days=1)):
        start = datetime.combine(edge, time(0), tz).astimezone(timezone.utc)
        _put(c, ws, start - timedelta(seconds=1), '0.07', feature='edge')
        _put(c, ws, start, '0.11', feature='edge')
    _put(c, ws, now - timedelta(minutes=5), '0.13')
    _put(c, ws, now - timedelta(days=1), '0.17', feature='think')
    _put(c, ws, now.replace(day=1) - timedelta(days=2), '0.19')
    _put(c, ws, now - timedelta(minutes=3), None, feature='open-feature', status='reserved')
    _put(c, ws, now - timedelta(minutes=4), '2.00', build=f'person:{member_id}')


@pytest.fixture(scope='module')
def world(app_stack):
    s = app_stack
    owner, admin, member = s.sign_up(), s.sign_up(), s.sign_up()
    outsider, outside_ws = s.owner_with_workspace('Twins outsider')
    zones, shapes = {}, {}
    for zone in ZONES:
        zones[zone] = s.new_workspace(owner, f'Twins {zone}')
    for shape in SHAPES:
        shapes[shape] = s.new_workspace(owner, f'Twins shape {shape}')
    malformed = s.new_workspace(owner, 'Twins malformed')
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for ws in [*zones.values(), *shapes.values(), malformed]:
            c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'admin'), "
                      "(%s, %s, 'member')", (ws, admin.user_id, ws, member.user_id))
        for zone, ws in zones.items():
            c.execute("insert into public.workspace_settings (user_id, timezone) values (%s, %s) "
                      "on conflict (user_id) do update set timezone = excluded.timezone", (ws, zone))
            _charges(c, ws, zone, member.user_id)
        for shape, ws in shapes.items():
            c.execute("insert into public.workspace_settings (user_id, timezone) values (%s, %s) "
                      "on conflict (user_id) do update set timezone = excluded.timezone", (ws, shape))
            _charges(c, ws, None, member.user_id)
        _charges(c, malformed, None, member.user_id)
        _charges(c, outside_ws, None, outsider.user_id)
    people = {'owner': owner, 'admin': admin, 'member': member, 'outsider': outsider}
    return {'s': s, 'people': people, 'zones': zones, 'shapes': shapes, 'malformed': malformed,
            'outside_ws': outside_ws, 'today': datetime.now(timezone.utc).date()}


def _pair(s, token, header, new, args, seen):
    old = rest(s, 'POST', f'rpc/{TWINS[new]}', token, header, json=args)
    got = rest(s, 'POST', f'rpc/{new}', token, header, json=args)
    assert (got.status_code, got.content) == (old.status_code, old.content), (new, header, args, old.text, got.text)
    seen.setdefault(new, set()).add(got.status_code)
    return got


def _args(ws, period, start, end):
    return {'p_user': ws, 'p_period': period, 'p_start': start, 'p_end': end}


# ------------------------------------------------------------------ untouched

SNAPSHOT = """
select md5(p.prosrc), pg_get_function_result(p.oid), pg_get_function_arguments(p.oid), p.provolatile, p.prosecdef,
       p.proconfig, p.proowner::regrole::text, p.prolang, obj_description(p.oid, 'pg_proc'),
       exists (select 1 from aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
               where a.grantee = 0 and a.privilege_type = 'EXECUTE'),
       array(select r from unnest(array['anon', 'authenticated', 'service_role']) r
             where has_function_privilege(r, p.oid, 'execute'))
from pg_proc p where p.oid = to_regprocedure(%s)"""


def _snapshot(dsn):
    with psycopg.connect(dsn) as c:
        out = {}
        for signature in RETIRING:
            row = c.execute(SNAPSHOT, (signature,)).fetchone()
            assert row is not None, f'{signature} is missing'
            out[signature] = row
        return out


@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_the_seven_live_functions_are_untouched(app_stack, new_db):
    """The branch's database against the database of every migration before this release's file (core-dev's)."""
    from db import migrate
    versions = [m.version for m in migrate.list_migrations()]
    mine = NEW_FILE[:14]
    assert mine in versions
    before = max(v for v in versions if v < mine)
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=lambda *_: None, until=before)
    base = _snapshot(dsn)
    branch = _snapshot(app_stack.stack.dsn())
    assert branch == base
    # the comparison is not empty: each old function is callable as it was, and the new file defines none of them
    assert base['public.kalmex_usage_all(text, date, date)'][10] == ['authenticated', 'service_role']
    assert base['public.kalmex_usage_period_open(uuid, text, date, date)'][10] == ['authenticated', 'service_role']
    with psycopg.connect(dsn) as c:
        assert c.execute("select to_regprocedure('kalmex_private.business_zone(uuid)')").fetchone()[0] is None


# ------------------------------------------------------------------ rights: each new function has its twin's

def test_each_new_function_has_its_twins_rights(app_stack):
    # SNAPSHOT columns: 1 result, 2 arguments, 3 volatility, 4 security definer, 5 settings, 6 owner, 7 language,
    # 9 EXECUTE for PUBLIC, 10 the API roles with EXECUTE
    with psycopg.connect(app_stack.stack.dsn()) as c:
        for new, old in TWINS.items():
            args = '(text, date, date)' if new == 'kalmex_usage_account_total' else '(uuid, text, date, date)'
            got, want = (c.execute(SNAPSHOT, (f'public.{name}{args}',)).fetchone() for name in (new, old))
            # the open charges fold the old guard (search path public, extensions, pg_temp) and its body (an empty
            # one): the new function keeps the body's empty search path
            same = (1, 2, 3, 4, 6, 7, 9, 10) + (() if new == 'kalmex_usage_open_charges' else (5,))
            assert [got[i] for i in same] == [want[i] for i in same], (new, got, want)
            assert got[9] is False and 'anon' not in got[10], (new, got)
        open_new = c.execute(SNAPSHOT, ('public.kalmex_usage_open_charges(uuid, text, date, date)',)).fetchone()
        assert open_new[3:6] == ('s', True, ['search_path=""'])
        assert open_new[10] == ['authenticated', 'service_role']
        zone = c.execute(SNAPSHOT, ('kalmex_private.business_zone(uuid)',)).fetchone()
        assert zone[9] is False and not {'anon', 'authenticated'} & set(zone[10]), zone
        refresh = c.execute(SNAPSHOT, ('kalmex_private.refresh_zone_names()',)).fetchone()
        assert refresh[9] is False and refresh[10] == [], refresh
        assert not c.execute("select exists (select 1 from pg_class t, aclexplode(t.relacl) a where "
                             "t.oid = 'kalmex_private.zone_names'::regclass and a.grantee = 0)").fetchone()[0]
        for role in ('anon', 'authenticated', 'service_role'):
            assert not c.execute("select has_table_privilege(%s, 'kalmex_private.zone_names', "
                                 "'SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER')",
                                 (role,)).fetchone()[0], role


# ------------------------------------------------------------------ the zone rule

def test_business_zone_equals_usage_zone_for_every_stored_shape(world):
    s = world['s']
    with psycopg.connect(s.stack.dsn()) as c:
        def both(ws):
            return c.execute('select kalmex_private.usage_zone(%s), kalmex_private.business_zone(%s)',
                             (ws, ws)).fetchone()
        for zone, ws in world['zones'].items():
            assert both(ws) == (zone, zone)
        answers = {shape: both(ws) for shape, ws in world['shapes'].items()}
        for shape, (old, new) in answers.items():
            assert old == new, (shape, old, new)
        assert answers['UTC+3'] == ('UTC', 'UTC') and answers['EST5EDT'] == ('EST5EDT', 'EST5EDT')
        assert both(str(uuid.uuid4())) == ('UTC', 'UTC')
        # values the shape rule refuses, in a rolled-back transaction
        c.execute('alter table public.workspace_settings drop constraint workspace_settings_timezone_check')
        for value in MALFORMED:
            c.execute('update public.workspace_settings set timezone = %s where user_id = %s', (value, world['malformed']))
            if c.execute('select 1 from public.workspace_settings where user_id = %s', (world['malformed'],)).fetchone() is None:
                c.execute('insert into public.workspace_settings (user_id, timezone) values (%s, %s)',
                          (world['malformed'], value))
            old, new = both(world['malformed'])
            assert old == new == 'UTC', (value, old, new)
        c.rollback()


# ------------------------------------------------------------------ every pair by REST

def _few(today):
    """A named period, a valid custom range and a refused one: enough to cross with roles and shapes (each old call
    scans the zone catalogue, about a second here, so the full cross product would take most of an hour)."""
    every = _periods(today)
    return [every[0], every[3], every[6], every[8]]


def test_every_pair_answers_the_same_bytes_for_every_period_zone_and_role(world):
    s, people, today = world['s'], world['people'], world['today']
    seen: dict[str, set] = {}
    for zone, ws in world['zones'].items():
        # every period for the owner, in each zone; the other roles over a few periods
        for period, start, end in _periods(today):
            for new in PERIOD_PAIRS:
                _pair(s, people['owner'].token, ws, new, _args(ws, period, start, end), seen)
        for role in ('admin', 'member', 'outsider'):
            for period, start, end in _few(today):
                for new in PERIOD_PAIRS:
                    _pair(s, people[role].token, ws, new, _args(ws, period, start, end), seen)
    for shape, ws in world['shapes'].items():
        for period, start, end in _few(today)[:3]:
            for new in PERIOD_PAIRS:
                got = _pair(s, people['owner'].token, ws, new, _args(ws, period, start, end), seen)
                if period == 'today' and new == 'kalmex_usage_open_charges':
                    assert got.status_code == 200 and got.json()['by_feature'], (shape, got.text)
    # the outsider naming its own business with its header, and naming another business with that header
    for period, start, end in _few(today):
        for new in PERIOD_PAIRS:
            _pair(s, people['outsider'].token, world['outside_ws'], new,
                  _args(world['outside_ws'], period, start, end), seen)
            ws = world['zones'][ZONES[0]]
            _pair(s, people['outsider'].token, world['outside_ws'], new, _args(ws, period, start, end), seen)
    # each pair was proven on answers, refusals of the role and of the business, and refusals of the period
    for new in PERIOD_PAIRS:
        assert 200 in seen[new] and 403 in seen[new] and 400 in seen[new], (new, seen[new])
    figures = rest(s, 'POST', 'rpc/kalmex_usage_figures', people['owner'].token, world['zones'][ZONES[0]],
                   json=_args(world['zones'][ZONES[0]], 'this_year', None, None)).json()
    assert figures['scope'] == 'business' and Decimal(str(figures['private_spent_usd'])) >= Decimal('2.00'), figures


def test_the_account_totals_answer_the_same_bytes_with_and_without_the_header(world):
    s, people, today = world['s'], world['people'], world['today']
    seen: dict[str, set] = {}
    for role, person in people.items():
        for period, start, end in _periods(today) if role == 'member' else _few(today):
            args = {'p_period': period, 'p_start': start, 'p_end': end}
            for header in (None, world['zones'][ZONES[1]], world['outside_ws']):
                got = _pair(s, person.token, header, 'kalmex_usage_account_total', args, seen)
                if role == 'owner' and header is None and period == 'this_month':
                    body = got.json()
                    assert body['mixed_zones'] and len(body['businesses']) >= len(ZONES) + len(SHAPES) + 1, body
    assert {200, 403, 400} <= seen['kalmex_usage_account_total'], seen


def test_the_malformed_stored_values_answer_the_same_bytes(world):
    """The shape rule dropped for the test (committed, so PostgREST sees the values), then put back as it was."""
    s, owner, ws, today = world['s'], world['people']['owner'], world['malformed'], world['today']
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
                for period, start, end in _few(today):
                    for new in PERIOD_PAIRS:
                        got = _pair(s, owner.token, ws, new, _args(ws, period, start, end), seen)
                        if new == 'kalmex_usage_bounds' and got.status_code == 200:
                            assert got.json()[0]['timezone'] == 'UTC', (value, got.text)
                _pair(s, owner.token, ws, 'kalmex_usage_account_total',
                      {'p_period': 'this_month', 'p_start': None, 'p_end': None}, seen)
        finally:
            c.execute('update public.workspace_settings set timezone = null where user_id = %s', (ws,))
            c.execute(f'alter table public.workspace_settings add constraint workspace_settings_timezone_check '
                      f'{definition}')
        assert c.execute("select pg_get_constraintdef(oid) from pg_constraint "
                         "where conname = 'workspace_settings_timezone_check'").fetchone()[0] == definition


# ------------------------------------------------------------------ the routes and the registry, old and new

class _Calls:
    """A test-only stand-in around the backend's client: `old` sends each new function's call to its live twin (the
    previous release's path); without it, it only records the names, so the test sees the backend calls only the new
    functions."""

    def __init__(self, client, old: bool, names: list):
        self._client, self._old, self._names = client, old, names

    def rpc(self, name, params, *args, **kw):
        self._names.append(name)
        return self._client.rpc(TWINS.get(name, name) if self._old else name, params, *args, **kw)

    def __getattr__(self, name):
        return getattr(self._client, name)


@pytest.fixture
def backend_calls(monkeypatch):
    """Switches the router's clients to the stand-in for one block: `with backend_calls(old=True) as names: ...`."""
    from contextlib import contextmanager

    import routers.usage as usage
    from services import db_retry
    from services.supabase_client import RequestAccess, get_supabase

    @contextmanager
    def switch(old: bool):
        names: list = []

        class Access(RequestAccess):
            def client(self):
                return _Calls(super().client(), old, names)
        with monkeypatch.context() as m:
            m.setattr(usage, 'get_supabase', lambda: _Calls(get_supabase(), old, names))
            m.setattr(usage, 'RequestAccess', Access)
            if old:
                # the old functions read the time zone catalogue for every row (7 to 10 s on Windows), and no page
                # waits for them any more: they get the client's 20 s. The new ones keep the page's own limit.
                m.setitem(db_retry.SECONDS, 'page', db_retry.ASK_SECONDS)
            yield names
    return switch


def _routes(today):
    out = []
    every = _periods(today)
    for period, start, end in (every[0], every[4], every[6], every[8]):
        query = f'period={period}' + (f'&start={start}' if start else '') + (f'&end={end}' if end else '')
        out += [f'/usage/period?{query}', f'/usage/ledger?{query}&limit=100', f'/usage/all?{query}']
    return out


def test_the_usage_routes_answer_the_same_bytes_on_the_old_and_the_new_functions(world, backend_calls):
    s, people, today = world['s'], world['people'], world['today']
    plan = []
    for role, person in people.items():
        for ws in (world['zones'][ZONES[0]], world['shapes']['UTC+3']):
            plan += [(role, person, ws, path) for path in _routes(today)]
        # the account total without the workspace header
        plan += [(role, person, None, path) for path in _routes(today) if path.startswith('/usage/all')]
    answers = {}
    for old in (True, False):
        with backend_calls(old) as names:
            for role, person, ws, path in plan:
                r = s.call('GET', path, person.token, ws)
                answers.setdefault((role, ws, path), []).append((r.status_code, r.content))
        called = set(names)
        if old:
            assert called & set(TWINS), 'the stand-in did not reach the old functions'
        else:
            assert not called & set(TWINS.values()), called & set(TWINS.values())
            assert {'kalmex_usage_bounds', 'kalmex_usage_figures_v2', 'kalmex_usage_account_total'} <= called, called
            # the period read moved to v2; the v1 wrapper is no longer on the route's path
            assert 'kalmex_usage_figures' not in called, called
    statuses = set()
    for key, (before, after) in answers.items():
        assert before == after, (key, before[0], after[0], before[1][:300], after[1][:300])
        statuses.add(after[0])
    assert {200, 403, 422} <= statuses, statuses


SLIPS = [{'item': 'costs.charges', 'op': 'total', 'period': p} for p in ('today', 'this_month', 'this_year')] + [
    {'item': 'costs.charges', 'op': 'total', 'period': 'this_month', 'filter': {'feature': 'open-feature'}},
    {'item': 'costs.charges', 'op': 'total', 'period': 'this_year', 'filter': {'model': 'nothing'}}] + [
    {'item': 'costs.charges', 'op': 'group', 'by': b, 'period': 'this_year', 'top': 10}
    for b in ('feature', 'model', 'day', 'month')] + [
    {'item': 'costs.charges', 'op': 'list', 'period': 'this_year'}]


def test_the_registry_costs_answers_are_the_same_on_the_old_and_the_new_functions(world):
    from services.registry import look
    from services.supabase_client import RequestAccess
    s, people = world['s'], world['people']
    compared = 0
    for role in ('owner', 'admin', 'member', 'outsider'):
        for ws in (world['zones'][ZONES[0]], world['shapes']['UTC+3']):
            client = RequestAccess(people[role].token, ws, '/test').client()
            new_names, old_names = [], []
            for slip in SLIPS:
                new = json.loads(look.run(slip, look.Context(client=_Calls(client, False, new_names),
                                                             workspace_id=ws)).content)
                old = json.loads(look.run(slip, look.Context(client=_Calls(client, True, old_names),
                                                             workspace_id=ws)).content)
                new.pop('as_of', None), old.pop('as_of', None)
                assert new == old, (role, slip, old, new)
                assert new.get('why') != 'unavailable' or role == 'outsider', (role, slip, new)
                compared += 1
            assert not set(new_names) & set(TWINS.values())
            if role != 'outsider':
                assert set(old_names) & set(TWINS), role
    total = json.loads(look.run(SLIPS[2], look.Context(client=RequestAccess(people['owner'].token,
                                                                             world['zones'][ZONES[0]], '/t').client(),
                                                       workspace_id=world['zones'][ZONES[0]])).content)
    assert total['recorded'] and total['scope'] == 'business' and total['open'] >= 1, total
    assert compared == 4 * 2 * len(SLIPS)
