"""S14 - NEW-BUSINESS-SETTINGS: a new business is made with its starting settings in one step, or not at all.

Before, POST /workspaces made the business and then wrote the starting settings (the browser's time zone, the
sign-up country and its currency) in a second write with the person's token, logging and ignoring a refusal. The
row rules refused it for an owner without two-step sign-in yet in a business that requires it (the sign-up of
every new person wherever two_step_required is on, as on the test site), and for any business made while another
one is open. The business then started with no place: UTC, USD, no country.

Now one database function (kalmex_create_workspace_with_settings, migration 20261118115800) makes both. Each
suggestion is judged on its own: a value the backend does not know is skipped (that setting keeps its default,
the answer names it in `skipped`); only a malformed body is refused (422, nothing made). A write the database
refuses rolls the business back and reaches the caller.
"""
from __future__ import annotations

import contextlib
import json

import psycopg
import pytest

PLACE = {'timezone': 'Asia/Jerusalem', 'currency': 'ILS', 'country': 'IL'}


@contextlib.contextmanager
def two_step_for_everyone(s):
    """two_step_required on for every business (as on the test site and in the browser journeys)."""
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        had = c.execute("select enabled, everyone from public.kalmex_feature_flags where key = 'two_step_required'").fetchone()
        c.execute("insert into public.kalmex_feature_flags (key, enabled, everyone, description) values "
                  "('two_step_required', true, true, 'new business settings test') "
                  "on conflict (key) do update set enabled = true, everyone = true")
    try:
        yield
    finally:
        with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
            if had is None:
                c.execute("delete from public.kalmex_feature_flags where key = 'two_step_required'")
            else:
                c.execute("update public.kalmex_feature_flags set enabled = %s, everyone = %s where key = 'two_step_required'",
                          had)


def settings_row(s, ws):
    with psycopg.connect(s.stack.dsn()) as c:
        return c.execute('select timezone, currency, country, language from public.workspace_settings where user_id = %s',
                         (ws,)).fetchone()


def businesses_of(s, person) -> list:
    with psycopg.connect(s.stack.dsn()) as c:
        return [str(r[0]) for r in c.execute(
            'select m.workspace_id from public.workspace_members m where m.user_id = %s order by m.created_at',
            (person.user_id,)).fetchall()]


def create(s, person, name, first=False, workspace=None, **place):
    return s.call('POST', '/workspaces', person.token, workspace, json={'name': name, 'first': first, **place})


def test_the_sign_up_business_starts_with_its_place_while_two_step_is_not_set_up_yet(app_stack):
    s = app_stack
    with two_step_for_everyone(s):
        person = s.sign_up()
        assert person.claims.get('aal', 'aal1') == 'aal1'
        r = create(s, person, 'Sign-up Place', first=True, **PLACE)
        assert r.status_code == 201, r.text
        assert settings_row(s, r.json()['id']) == ('Asia/Jerusalem', 'ILS', 'IL', None)
        # a second tab asking for the sign-up business gets the same one, its settings left as they are
        again = create(s, person, 'Sign-up Place', first=True, timezone='Europe/London', currency='GBP', country='GB')
        assert again.status_code == 201 and again.json()['id'] == r.json()['id'], again.text
        assert settings_row(s, r.json()['id']) == ('Asia/Jerusalem', 'ILS', 'IL', None)
        assert len(businesses_of(s, person)) == 1


def test_a_session_before_its_second_step_does_not_cache_an_empty_place(app_stack):
    """The owner in the setup state reads the business's settings through the gate (the row rules hide the row
    from that session); that empty answer must not stand for the business in the process cache, or the owner
    sees "nothing saved" right after setting up two-step sign-in (the Region panel then saves a detected place)."""
    s = app_stack
    from services import workspace_settings
    with two_step_for_everyone(s):
        person = s.sign_up()
        r = create(s, person, 'Cache Place', first=True, **PLACE)
        assert r.status_code == 201, r.text
        ws = r.json()['id']
        workspace_settings.forget(ws)
        me = s.call('GET', '/account/me', person.token, ws)
        assert me.status_code == 200, me.text
        assert me.json()['two_step']['state'] == 'setup', me.text
        hit = workspace_settings._cache.get(ws)
        assert hit is None or hit[1].saved, 'a read the second step kept empty was cached for everyone'
        assert settings_row(s, ws) == ('Asia/Jerusalem', 'ILS', 'IL', None)


def test_the_sign_up_business_starts_with_its_place_without_the_flag(app_stack):
    s = app_stack
    person = s.sign_up()
    r = create(s, person, 'Plain Place', first=True, **PLACE)
    assert r.status_code == 201 and r.json()['created'] is True, r.text
    assert settings_row(s, r.json()['id']) == ('Asia/Jerusalem', 'ILS', 'IL', None)
    retry = create(s, person, 'Plain Place', first=True, **PLACE)
    assert retry.status_code == 201 and retry.json()['created'] is False, retry.text
    assert retry.json()['id'] == r.json()['id']


def test_a_business_made_while_another_is_open_starts_with_its_own_place(app_stack):
    s = app_stack
    person = s.sign_up()
    first = create(s, person, 'Open One', first=True, **PLACE)
    assert first.status_code == 201, first.text
    ws1 = first.json()['id']
    # the open business named in the request (as the backend does from the last one used) must not narrow the write
    second = create(s, person, 'Made Second', workspace=ws1, timezone='Europe/London', currency='GBP', country='GB',
                    language='en')
    assert second.status_code == 201, second.text
    assert settings_row(s, second.json()['id']) == ('Europe/London', 'GBP', 'GB', 'en')
    assert settings_row(s, ws1) == ('Asia/Jerusalem', 'ILS', 'IL', None), 'the open business is untouched'
    third = create(s, person, 'Made Third', timezone='America/New_York', currency='USD', country='US')
    assert third.status_code == 201, third.text
    assert settings_row(s, third.json()['id']) == ('America/New_York', 'USD', 'US', None)


def test_an_unknown_zone_alone_is_skipped_and_the_business_is_made(app_stack):
    """R1 ruling: a suggestion never blocks a sign-up. The zone keeps its default and the answer names it."""
    s = app_stack
    person = s.sign_up()
    r = create(s, person, 'Unknown Zone', first=True, timezone='Etc/Unknown')
    assert r.status_code == 201, r.text
    assert r.json()['skipped'] == ['timezone'], r.text
    assert businesses_of(s, person) == [r.json()['id']]
    assert settings_row(s, r.json()['id']) is None, 'nothing known to save: every setting keeps its default'


def test_an_unknown_zone_with_a_known_country_saves_the_country_and_currency(app_stack):
    s = app_stack
    person = s.sign_up()
    r = create(s, person, 'Zone Default', first=True, timezone='Etc/Unknown', country='GB', currency='GBP')
    assert r.status_code == 201, r.text
    assert r.json()['skipped'] == ['timezone'], r.text
    assert settings_row(s, r.json()['id']) == (None, 'GBP', 'GB', None)
    view = s.call('GET', '/workspace/settings', person.token, r.json()['id']).json()['settings']
    assert (view['timezone'], view['currency'], view['country']) == ('UTC', 'GBP', 'GB'), view


def test_all_unknown_suggestions_make_the_business_with_every_default(app_stack):
    s = app_stack
    person = s.sign_up()
    r = create(s, person, 'All Unknown', first=True, timezone='Etc/Unknown', country='ZZ', currency='XYZ',
               language='xx', week_start='friday')
    assert r.status_code == 201, r.text
    assert r.json()['skipped'] == ['country', 'currency', 'language', 'timezone', 'week_start'], r.text
    assert settings_row(s, r.json()['id']) is None
    assert len(businesses_of(s, person)) == 1


def test_known_suggestions_are_all_saved_and_nothing_is_skipped(app_stack):
    s = app_stack
    person = s.sign_up()
    r = create(s, person, 'All Known', first=True, timezone='Europe/Paris', country='FR', currency='EUR',
               language='en', week_start='monday')
    assert r.status_code == 201 and r.json()['skipped'] == [], r.text
    with psycopg.connect(s.stack.dsn()) as c:
        assert c.execute('select timezone, currency, country, language, week_start from public.workspace_settings '
                         'where user_id = %s', (r.json()['id'],)).fetchone() == ('Europe/Paris', 'EUR', 'FR', 'en', 'monday')


def test_a_malformed_body_is_refused_and_makes_nothing(app_stack):
    s = app_stack
    person = s.sign_up()
    for bad in ({'timezone': 7}, {'country': ['GB']}, {'currency': 'POUNDS'}, {'timezone': 'A' * 65},
                {'week_start': {'day': 'monday'}}):
        r = create(s, person, 'Malformed', first=True, **bad)
        assert r.status_code == 422, f'{bad}: {r.status_code} {r.text}'
    assert businesses_of(s, person) == [], 'no business from a malformed body'


def test_a_refused_settings_write_rolls_the_business_back_and_is_visible(app_stack, monkeypatch):
    """A forced failure of the write itself (a value the table's own checks refuse, past the backend's checks)."""
    s = app_stack
    from services import workspace_settings
    person = s.sign_up()
    monkeypatch.setattr(workspace_settings, 'starting_settings', lambda changes: ({'currency': 'not a currency'}, []))
    r = create(s, person, 'Forced Failure', first=True, **PLACE)
    assert r.status_code >= 400, f'the failure must reach the caller: {r.status_code} {r.text}'
    assert businesses_of(s, person) == [], 'the business was rolled back with its settings'
    monkeypatch.undo()
    # the sign-up business can still be made afterwards: the failed try left no mark
    ok = create(s, person, 'Forced Failure', first=True, **PLACE)
    assert ok.status_code == 201, ok.text
    assert settings_row(s, ok.json()['id']) == ('Asia/Jerusalem', 'ILS', 'IL', None)


def test_the_function_writes_only_the_business_it_makes(app_stack):
    """Straight through SQL as the signed-in role: unknown keys and bad values are refused with nothing made."""
    s = app_stack
    person = s.sign_up()
    with psycopg.connect(s.stack.dsn()) as c:
        for bad in ({'user_id': '00000000-0000-0000-0000-000000000001'}, {'currency': 'usd'}, {'timezone': 7}, []):
            with c.transaction():
                c.execute('set local role authenticated')
                c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(person.claims),))
                try:
                    with c.transaction():
                        c.execute('select public.kalmex_create_workspace_with_settings(%s, false, %s::jsonb)',
                                  ('Direct', json.dumps(bad)))
                    refused = False
                except psycopg.Error:
                    refused = True
            assert refused, f'{bad} was accepted'
    assert businesses_of(s, person) == []
    with psycopg.connect(s.stack.dsn()) as c:          # signed out: refused
        with c.transaction():
            c.execute('set local role authenticated')
            try:
                with c.transaction():
                    c.execute("select public.kalmex_create_workspace_with_settings('Nobody', false, '{}'::jsonb)")
                refused = False
            except psycopg.Error:
                refused = True
        assert refused


def test_regional_calendar_and_manual_choice(app_stack):
    s = app_stack
    person = s.sign_up()
    made = create(s, person, 'Calendar Choice', first=True, **PLACE, week_start='monday')
    assert made.status_code == 201, made.text
    ws = made.json()['id']
    assert made.json()['skipped'] == ['week_start']

    def check(expected, manual):
        result = s.call('GET', '/workspace/settings', person.token, ws)
        assert result.status_code == 200, result.text
        assert result.json()['settings']['week_start'] == expected
        with psycopg.connect(s.stack.dsn()) as conn:
            assert conn.execute('select week_start, week_start_manual from public.workspace_settings '
                                'where user_id = %s', (ws,)).fetchone() == (expected, manual)

    def change(**values):
        result = s.call('PUT', '/workspace/settings', person.token, ws, json=values)
        assert result.status_code == 200, result.text

    check('sunday', False)
    change(country='DE', timezone='Europe/Berlin')
    check('monday', False)
    change(country='MV', timezone='Indian/Maldives')
    check('friday', False)
    change(week_start='sunday')
    check('sunday', True)
    change(country='AE', timezone='Asia/Dubai')
    check('sunday', True)
    change(week_start='friday')
    check('friday', True)


@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_region_migration_backfills_existing_country_weeks_and_cleans_retired_codes(cluster):
    from importlib.resources import files
    from db import migrate

    contents = (files('tzdata') / 'zoneinfo' / 'zone.tab').read_text(encoding='utf-8')
    retired, = {code for code, _, zone, *_ in (
        line.split('\t') for line in contents.splitlines() if line and not line.startswith('#')
    ) if zone == 'Asia/Hebron'}
    db = 'region_calendar_legacy'
    cluster.create_db(db)
    dsn = cluster.dsn(db)
    migrate.apply_release(dsn, until='20261121130100', shim=True, log=lambda *_: None)
    with psycopg.connect(dsn) as conn:
        query = ('select (select count(*) from public.workspace_settings where country = %s), '
                 '(select count(*) from kalmex_private.account_sign_ins where country = %s)')
        assert conn.execute(query, (retired, retired)).fetchone() == (0, 0)
        print('retired country rows in an unmodified scratch database: 0 settings, 0 sign-ins')
        workspace = conn.execute("insert into public.workspaces(name) values('Existing regional settings') returning id").fetchone()[0]
        preserved = conn.execute("insert into public.workspaces(name) values('Existing manual settings') returning id").fetchone()[0]
        unknown = conn.execute("insert into public.workspaces(name) values('No existing country') returning id").fetchone()[0]
        conn.execute('insert into public.workspace_settings(user_id, country, timezone, week_start) values '
                     '(%s, %s, %s, %s), (%s, %s, %s, %s), (%s, null, %s, %s)',
                     (workspace, retired, 'Asia/Hebron', 'monday', preserved, 'IL', 'Asia/Jerusalem', 'monday',
                      unknown, 'UTC', 'saturday'))
        person = conn.execute("insert into auth.users(email) values('region-test@example.com') returning id").fetchone()[0]
        conn.execute('insert into kalmex_private.account_sign_ins(session_id, person_id, country) '
                     'values(gen_random_uuid(), %s, %s), (gen_random_uuid(), %s, %s)', (person, retired, person, 'IL'))
        assert conn.execute(query, (retired, retired)).fetchone() == (1, 1)
    migrate.apply_release(dsn, shim=True, log=lambda *_: None)
    with psycopg.connect(dsn) as conn:
        assert conn.execute(query, (retired, retired)).fetchone() == (0, 0)
        assert conn.execute('select country from kalmex_private.account_sign_ins where person_id = %s '
                            'order by country nulls first', (person,)).fetchall() == [(None,), ('IL',)]
        row = 'select country, timezone, week_start, week_start_manual from public.workspace_settings where user_id = %s'
        assert conn.execute(row, (workspace,)).fetchone() == (None, 'Asia/Hebron', 'monday', None)
        assert conn.execute(row, (preserved,)).fetchone() == ('IL', 'Asia/Jerusalem', 'sunday', False)
        assert conn.execute(row, (unknown,)).fetchone() == (None, 'UTC', 'saturday', None)
        for table, key, value in (('public.workspace_settings', 'user_id', preserved),
                                  ('kalmex_private.account_sign_ins', 'person_id', person)):
            with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
                conn.execute(f'update {table} set country = %s where {key} = %s', (retired, value))
    print('retired country rows in a seeded scratch database: 1 settings and 1 sign-in before, 0 after')
