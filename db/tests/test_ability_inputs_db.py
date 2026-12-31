"""Connection and mode changes invalidate the cached abilities."""
from __future__ import annotations

import asyncio
import importlib

import pytest

from db.tests.test_request_record import db, team  # noqa: F401


def feature(module: str, *attrs: str):
    try:
        mod = importlib.import_module(module)
    except ImportError as exc:
        pytest.fail(f'feature missing: {module} ({exc})')
    for a in attrs:
        if not hasattr(mod, a):
            pytest.fail(f'feature missing: {module}.{a}')
    return mod


def test_inputs_on_the_database(team):
    ab = feature('services.brain.abilities', 'read_inputs', 'version', 'derive')
    from services.supabase_client import bound_job
    from services.tenancy import workspace_context
    s, ws, owner, cid = team['s'], team['ws'], team['owner'], team['owner_chat']
    async def inputs():
        return await ab.read_inputs(ws, owner.user_id)

    with bound_job(ws, 'job:test-abilities'), workspace_context(ws):
        v1 = ab.version(asyncio.run(inputs()))
    with db(s) as c:
        c.execute("insert into public.kalmex_connections (user_id, provider, label, services, account_id, status) "
                  "values (%s, 'google', 'Mail of the business', array['mail'], 'acct-abilities', 'connected')", (ws,))
    with bound_job(ws, 'job:test-abilities'), workspace_context(ws):
        got_inputs = asyncio.run(inputs())
        v2 = ab.version(got_inputs)
    assert v2 != v1, 'a new connection row did not change the cache key'
    assert any(row[1] == 'google' and 'mail' in row[2] for row in got_inputs['connections'])
    with db(s) as c:
        c.execute("insert into public.kalmex_agent_settings (user_id, modes) values (%s, '{\"record\": \"off\"}'::jsonb) "
                  "on conflict (user_id) do update set modes = excluded.modes, updated_at = now()", (ws,))
    with bound_job(ws, 'job:test-abilities'), workspace_context(ws):
        got_inputs = asyncio.run(inputs())
    assert ab.version(got_inputs) != v2 and got_inputs['modes']['record'] == 'off'
    rows = {r['key']: r for r in ab.derive(got_inputs)}
    assert (rows['calendar_block']['status'], rows['calendar_block']['reason_code']) == ('switched_off', 'mode_off')
