"""A connection or a switch that was changed a moment ago counts in the next answer: what Kalmex can do is read fresh each time."""
from __future__ import annotations

import asyncio

from db.tests.test_request_record import db, team  # noqa: F401


def test_a_new_connection_and_a_switch_count_at_once(team):
    from services.brain import abilities
    from services.supabase_client import bound_job
    from services.tenancy import workspace_context
    s, ws, owner = team['s'], team['ws'], team['owner']

    def now():
        with bound_job(ws, 'job:test-abilities'), workspace_context(ws, person_id=owner.user_id):
            rows = asyncio.run(abilities.build(ws, owner.user_id))
        return {r['key']: (r['status'], r['reason_code']) for r in rows}, str(rows.accounts)

    can, accounts = now()
    assert can['calendar_read'] == ('needs_connection', 'not_connected') and 'Calendar of the business' not in accounts
    with db(s) as c:
        c.execute("insert into public.kalmex_connections (user_id, provider, label, services, scopes, account_id, status) "
                  "values (%s, 'google', 'Calendar of the business', array['calendar'], "
                  "array['https://www.googleapis.com/auth/calendar.events', 'https://www.googleapis.com/auth/calendar.readonly'], "
                  "'acct-abilities', 'connected')", (ws,))
    can, accounts = now()
    assert 'Calendar of the business' in accounts and can['create_task'] == ('yes', None)
    with db(s) as c:
        c.execute("insert into public.kalmex_agent_settings (user_id, modes) values (%s, '{\"record\": \"off\"}'::jsonb) "
                  "on conflict (user_id) do update set modes = excluded.modes, updated_at = now()", (ws,))
    assert now()[0]['create_task'] == ('switched_off', 'mode_off')
