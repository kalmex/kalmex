"""The database part of Pause all, through the real functions on a database built with every migration and the test
site's grants. Fakes only: no model, no outside service.

  kalmex_business_pause   only an owner or an admin of the business pauses or resumes (a member, another business and
                          an anonymous caller are refused and change nothing); both switches change in one call
  the question            "is Kalmex paused?" is answered with the state the window shows, to every member
"""
from __future__ import annotations

import asyncio
import json

import psycopg
import pytest

from db.tests.test_request_record import as_person, call, db, team  # noqa: F401


def switches(c, ws) -> tuple:
    a = c.execute('select paused from public.kalmex_agent_settings where user_id = %s', (ws,)).fetchone()
    b = c.execute('select autonomy_paused from public.user_settings where user_id = %s', (ws,)).fetchone()
    return (a[0] if a else None, b[0] if b else None)


def pause(c, t, paused: bool, person=None, ws=None):
    """Pause all or Resume all as the backend makes it (services/agent/autonomy.py set_paused): both switches in one call."""
    ws = ws or t['ws']
    with as_person(c, person or t['owner'], ws):
        return call(c, 'kalmex_business_pause', ws, paused)


@pytest.fixture(autouse=True)
def _running_again(team):
    """Every test starts with the business running (both switches off)."""
    yield
    with db(team['s']) as c:
        pause(c, team, False)


# ------------------------------------------------------------------ who may pause

def test_only_an_owner_or_admin_pauses_and_both_switches_change_together(team):
    t = team
    with db(t['s']) as c:
        for who in ('member',):
            with pytest.raises(psycopg.Error) as exc:
                pause(c, t, True, person=t[who])
            assert exc.value.sqlstate == '42501'
        assert switches(c, t['ws']) in ((None, None), (False, False), (False, None), (None, False))
        # another business's owner, naming this business
        with pytest.raises(psycopg.Error) as exc:
            pause(c, t, True, person=t['other'], ws=t['ws'])
        assert exc.value.sqlstate == '42501'
        got = pause(c, t, True, person=t['admin'])
        assert got == {'paused': True} and switches(c, t['ws']) == (True, True)
        got = pause(c, t, False)
        assert got == {'paused': False} and switches(c, t['ws']) == (False, False)
    # an anonymous caller cannot reach it at all
    with db(t['s']) as c:
        with pytest.raises(psycopg.Error):
            with c.transaction():
                c.execute('set local role anon')
                c.execute('select public.kalmex_business_pause(%s, true)', (t['ws'],))


def test_the_older_background_switch_counts_as_a_pause(team):
    from db.tests.test_registry_costs_rights import client_of
    from services.agent import autonomy
    t = team

    def paused():
        return asyncio.run(autonomy.is_paused(t['ws'], client_of(t, t['owner'])))
    with db(t['s']) as c:
        pause(c, t, False)
        assert paused() is False
        c.execute('update public.user_settings set autonomy_paused = true where user_id = %s', (t['ws'],))
        assert switches(c, t['ws']) == (False, True) and paused() is True


# ------------------------------------------------------------------ "is Kalmex paused?"

@pytest.mark.parametrize('who', ['owner', 'member'])
def test_is_kalmex_paused_is_answered_with_the_state_the_window_shows(team, who):
    """`look settings.permissions one` with the asker's own client reads what What Kalmex may do shows (GET
    /agent/settings, the same registry read), paused and resumed, for an owner and a member alike."""
    from db.tests.test_registry_costs_rights import client_of
    from services.registry import look
    t = team
    ctx = look.Context(client=client_of(t, t[who]), workspace_id=t['ws'])
    for paused in (True, False):
        assert t['s'].call('POST', '/agent/pause' if paused else '/agent/resume', t['owner'].token,
                           t['ws']).status_code == 200
        window = t['s'].call('GET', '/agent/settings', t[who].token, t['ws']).json()
        looked = look.run({'item': 'settings.permissions', 'op': 'one'}, ctx)
        got = json.loads(looked.content)
        assert not looked.is_error and got['recorded'] is True and looked.record['item'] == 'settings.permissions'
        assert got['row']['paused'] is window['paused'] is paused
        assert got['row']['modes'] == window['modes']
    # another business's owner, naming this business while it is paused, reads nothing of it (its row rules)
    assert t['s'].call('POST', '/agent/pause', t['owner'].token, t['ws']).status_code == 200
    other = look.Context(client=client_of({'ws': t['other_ws']}, t['other']), workspace_id=t['ws'])
    row = json.loads(look.run({'item': 'settings.permissions', 'op': 'one'}, other).content)['row']
    assert row['paused'] is False and row['set'] is False
