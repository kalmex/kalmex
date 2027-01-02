"""Period boundaries use a pinned instant and the business's calendar."""
import pytest


@pytest.mark.parametrize(('instant', 'zone', 'period', 'start', 'end', 'bounds'), [
    ('2026-01-01 00:30+00', 'America/Los_Angeles', 'today', None, None,
     ('2025-12-31 08:00+00', '2026-01-01 08:00+00')),
    ('2026-03-09 12:00+00', 'America/New_York', 'yesterday', None, None,
     ('2026-03-08 05:00+00', '2026-03-09 04:00+00')),
    ('2024-03-01 12:00+00', 'UTC', 'custom', '2024-02-29', '2024-02-29',
     ('2024-02-29 00:00+00', '2024-03-01 00:00+00')),
    ('2024-03-01 12:00+00', 'UTC', 'custom', '2023-03-01', '2024-02-29',
     ('2023-03-01 00:00+00', '2024-03-01 00:00+00')),
    ('2026-01-01 12:00+00', 'UTC', 'last_month', None, None,
     ('2025-12-01 00:00+00', '2026-01-01 00:00+00')),
    ('2026-01-04 12:00+00', 'UTC', 'last_7_days', None, None,
     ('2025-12-29 00:00+00', '2026-01-05 00:00+00')),
    ('2026-01-01 00:30+00', 'America/Los_Angeles', 'this_month', None, None,
     ('2025-12-01 08:00+00', '2026-01-01 08:00+00')),
    ('2026-11-04 12:00+00', 'UTC', 'this_year', None, None,
     ('2026-01-01 00:00+00', '2026-11-05 00:00+00')),
])
def test_business_calendar(app_stack, instant, zone, period, start, end, bounds):
    import psycopg

    with psycopg.connect(app_stack.stack.dsn()) as db:
        assert db.execute(
            "select starts_at = %s::timestamptz and ends_at = %s::timestamptz "
            "from kalmex_private.usage_period_bounds(%s, %s, %s, %s, %s)",
            (*bounds, zone, period, start, end, instant),
        ).fetchone() == (True,)

def test_business_calendar_rejects_tomorrow(app_stack):
    import psycopg

    with psycopg.connect(app_stack.stack.dsn()) as db:
        with pytest.raises(psycopg.errors.InvalidParameterValue, match='usage_range_dates'):
            db.execute(
                "select * from kalmex_private.usage_period_bounds("
                "'America/Los_Angeles', 'custom', '2025-12-31', '2026-01-01', '2026-01-01 00:30+00')"
            )


def test_usage_period_permissions_and_sums(app_stack):
    from datetime import datetime, timezone
    from decimal import Decimal
    from uuid import uuid4

    import psycopg

    from db.tests.test_usage_isolation import rest

    s = app_stack
    owner, a = s.owner_with_workspace('Period A')
    admin, b = s.owner_with_workspace('Period B')
    member = s.sign_up()
    outsider, c = s.owner_with_workspace('Period C')
    other_member = s.sign_up()
    clock = datetime.now(timezone.utc)

    with psycopg.connect(s.stack.dsn(), autocommit=True) as db:
        db.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'admin'),"
                   "(%s, %s, 'admin'), (%s, %s, 'member'), (%s, %s, 'member')",
                   (a, admin.user_id, b, owner.user_id, a, member.user_id, a, other_member.user_id))
        db.execute("insert into public.workspace_settings (user_id, timezone) values (%s, 'UTC'),"
                   "(%s, 'Pacific/Honolulu') on conflict (user_id) do update set timezone=excluded.timezone", (a, b))
        charge_ids = [uuid4() for _ in range(31)]
        with db.cursor() as cur:
            cur.executemany(
                "insert into public.kalmex_usage_ledger "
                "(id, user_id, provider, feature, specialist, build, status, basis, estimate_usd, cost_usd, reserved_at) "
                "values (%s, %s, 'fake', 'chat', 'fake', %s, 'settled', %s, 0, %s, %s)",
                [(charge_id, a, '', 'measured', Decimal('0.01'), clock) for charge_id in charge_ids]
                + [(uuid4(), a, f'person:{other_member.user_id}', 'estimated', Decimal('2.00'), clock)]
                + [(uuid4(), b, '', 'estimated', Decimal('3.00'), clock),
                   (uuid4(), c, '', 'measured', Decimal('5.00'), clock)],
            )
        args = {'p_user': a, 'p_period': 'today', 'p_start': None, 'p_end': None}
        no_workspace = {key: value for key, value in args.items() if key != 'p_user'}
        for person, count in ((owner, 2), (admin, 2), (member, 0), (outsider, 1)):
            response = rest(s, 'POST', 'rpc/kalmex_usage_account_total', person.token, json=no_workspace)
            assert response.status_code == 200, response.text
            assert len(response.json()['businesses']) == count
        for person, status in ((owner, 200), (admin, 200), (member, 403), (outsider, 403)):
            figures = rest(s, 'POST', 'rpc/kalmex_usage_business_figures_v2', person.token, a, json=args)
            assert figures.status_code == status, figures.text
            if status == 200:
                data = figures.json()
                assert data.pop('measured_usd') == 0.31
                assert data.pop('estimated_usd') == 2
                assert data == {'spent_usd': 2.31, 'scope': 'business', 'timezone': 'UTC',
                                'by_feature': [{'feature': 'chat', 'cost_usd': 2.31, 'calls': 32}]}
        wrong_workspace = rest(s, 'POST', 'rpc/kalmex_usage_business_figures_v2', owner.token, b, json=args)
        assert wrong_workspace.status_code == 403, wrong_workspace.text
        for person, status in ((owner, 200), (admin, 200), (member, 200), (outsider, 403), (None, 401)):
            response = s.call('GET', '/usage/period?period=today', person.token if person else None, a)
            assert response.status_code == status, response.text
            if status == 200 and person is member:
                assert response.json()['scope'] == 'member'
                assert response.json()['spent_usd'] == 0.31
                assert 'private_spent_usd' not in response.json()
                assert 'measured_usd' not in response.json()
                assert 'estimated_usd' not in response.json()
                assert 'spent_usd' not in response.json()['current_month']

        date = clock.date().isoformat()
        custom = s.call('GET', f'/usage/period?period=custom&start={date}&end={date}', owner.token, a)
        assert custom.status_code == 200, custom.text
        assert custom.json()['measured_usd'] == 0.31
        assert custom.json()['estimated_usd'] == 2
        assert custom.json()['private_spent_usd'] == 2
        assert s.call('GET', f'/usage/period?period=custom&start={date}&end={date}', outsider.token, a).status_code == 403

        assert s.call('GET', '/usage/ledger?period=today', owner.token, a).json()['next_offset'] is not None
        legacy_args = {'p_user': a, 'p_default_cap': 150}
        legacy = rest(s, 'POST', 'rpc/kalmex_usage_summary', owner.token, a, json=legacy_args)
        assert legacy.status_code == 200, legacy.text
        assert legacy.json()['spent_usd'] == 2.31
        assert legacy.json()['scope'] == 'business'
        for period in ('today', 'yesterday', 'last_7_days', 'this_month', 'last_month', 'this_year'):
            response = s.call('GET', f'/usage/period?period={period}', owner.token, a)
            assert response.status_code == 200, response.text
            totals = response.json()
            assert totals['cost_currency'] == 'USD'
            assert (Decimal(str(totals['measured_usd'])) + Decimal(str(totals['estimated_usd']))
                    == Decimal(str(totals['spent_usd'])))
            assert sum(Decimal(str(f['cost_usd'])) for f in totals['by_feature']) == Decimal(str(totals['spent_usd']))
            offset = 0
            charges = []
            while offset is not None:
                page = s.call('GET', f'/usage/ledger?period={period}&limit=7&offset={offset}', owner.token, a)
                assert page.status_code == 200, page.text
                assert len(page.json()['charges']) <= 7
                charges.extend(page.json()['charges'])
                offset = page.json()['next_offset']
            assert len({row['id'] for row in charges}) == len(charges)
            visible = sum(Decimal(str(row['cost_usd'])) for row in charges)
            assert visible + Decimal(str(totals['private_spent_usd'])) == Decimal(str(totals['spent_usd']))
            if period == 'today':
                assert [row['id'] for row in charges] == sorted(map(str, charge_ids), reverse=True)
                assert totals['private_spent_usd'] == 2
                assert totals['current_month']['spent_usd'] == 2.31
                assert totals['current_month']['cap_usd'] > 0
            if period == 'last_month':
                assert totals['spent_usd'] == 0
                assert totals['current_month']['spent_usd'] == 2.31

        response = s.call('GET', '/usage/all?period=this_year', owner.token)
        assert response.status_code == 200, response.text
        totals = response.json()
        assert totals['mixed_zones']
        assert totals['cost_currency'] == 'USD'
        assert {row['id'] for row in totals['businesses']} == {a, b}
        assert totals['spent_usd'] == 5.31
        assert s.call('GET', '/usage/all?period=last_month', owner.token).json()['spent_usd'] == 0
        assert s.call('GET', '/usage/all', member.token).json()['businesses'] == []
        assert s.call('GET', '/usage/all').status_code == 401
        for start, end, reason in (
            ('2020-01-01', '2021-01-01', 'usage_range_year'),
            ('2020-01-01', '9999-12-31', 'usage_range_dates'),
            ('2024-03-01', '2024-02-29', 'usage_range_dates'),
        ):
            invalid = s.call('GET', f'/usage/period?period=custom&start={start}&end={end}', owner.token, a)
            assert invalid.status_code == 422, invalid.text
            assert invalid.json() == {'code': reason, 'detail': reason}, 'the code the Usage window has a line for'
            rejected = rest(s, 'POST', 'rpc/kalmex_usage_business_figures_v2', owner.token, a,
                            json={**args, 'p_period': 'custom', 'p_start': start, 'p_end': end})
            assert rejected.status_code == 400, rejected.text
            assert rejected.json()['message'] == reason
        db.execute('update public.workspaces set deleted_at = now() where id = %s', (b,))
        deleted = s.call('GET', '/usage/all', owner.token)
        assert deleted.status_code == 200, deleted.text
        assert {row['id'] for row in deleted.json()['businesses']} == {a}
        db.execute('update public.workspaces set deleted_at = null where id = %s', (b,))
        db.execute('delete from public.workspace_members where workspace_id = %s and user_id = %s', (b, owner.user_id))
        assert {row['id'] for row in s.call('GET', '/usage/all', owner.token).json()['businesses']} == {a}

def test_all_usage_requires_second_step(app_stack):
    from db.tests import account_helpers
    from db.tests.test_usage_isolation import rest

    owner, workspace = app_stack.owner_with_workspace('Usage second step')
    account_helpers.set_flag(app_stack, 'two_step_required')
    try:
        args = {'p_period': 'this_month', 'p_start': None, 'p_end': None}
        for header in (None, workspace):
            response = rest(app_stack, 'POST', 'rpc/kalmex_usage_account_total', owner.token, header, json=args)
            assert response.status_code == 403, response.text
        blocked = app_stack.call('GET', '/usage/all', owner.token)
        assert blocked.status_code == 403
        assert blocked.json()['detail'] == 'usage_total_second_step_setup'

        account_helpers.enroll_totp(app_stack, owner)
        assert app_stack.call('GET', '/usage/all', owner.token).status_code == 200
        password_only = account_helpers.log_in(app_stack, owner.email)
        blocked = app_stack.call('GET', '/usage/all', password_only.token)
        assert blocked.status_code == 403
        assert blocked.json()['detail'] == 'usage_total_second_step'
    finally:
        account_helpers.clear_flag(app_stack, 'two_step_required')


def test_period_ledger_query_plan(app_stack, capsys):
    import json

    import psycopg

    owner, workspace = app_stack.owner_with_workspace('Usage plan')
    with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as db:
        db.execute("""
            insert into public.kalmex_usage_ledger
              (id, user_id, provider, feature, specialist, status, basis, estimate_usd, cost_usd, reserved_at)
            select gen_random_uuid(), %s, 'fake', 'chat', 'fake', 'settled', 'measured', 0, 0.01,
                   date_trunc('year', now()) + n * (now() - date_trunc('year', now())) / 200000
            from generate_series(0, 199999) n
        """, (workspace,))
        try:
            db.execute('analyze public.kalmex_usage_ledger')
            response = app_stack.call('GET', '/usage/period?period=this_year', owner.token, workspace)
            assert response.status_code == 200, response.text
            assert response.json()['spent_usd'] == 2000
            with db.transaction():
                db.execute('set local role authenticated')
                db.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(owner.claims),))
                db.execute("select set_config('request.headers', %s, true)",
                           (json.dumps({'x-kalmex-workspace': workspace}),))
                rows = db.execute("""
                    explain
                    select feature, coalesce(sum(cost_usd), 0), count(*)
                    from public.kalmex_usage_ledger
                    where user_id = %s and reserved_at >= date_trunc('year', now())
                      and reserved_at < date_trunc('day', now()) + interval '1 day'
                    group by feature
                """, (workspace,)).fetchall()
                assert any('Filter:' in text for (text,) in rows)
                with capsys.disabled():
                    print('\n'.join(text for (text,) in rows))
        finally:
            db.execute('delete from public.kalmex_usage_ledger where user_id = %s', (workspace,))


@pytest.mark.parametrize('zone', ['America/New_York', 'Asia/Jerusalem'])
@pytest.mark.parametrize('day', [1, 2])
def test_usage_period_day_boundaries(app_stack, zone, day):
    from datetime import datetime, timedelta
    from uuid import uuid4
    from zoneinfo import ZoneInfo

    import psycopg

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
