"""S18 - REGISTRY-SLICE-3: the database part of Pause all honoured by the runtime's work
(supabase/migrations/20261127160000_settings_live_readers.sql), through the real functions on a database built with
every migration and the test site's grants. Fakes only: no model, no outside service.

  kalmex_business_pause   only an owner or an admin of the business pauses or resumes (a member, another business and
                          an anonymous caller are refused and change nothing); both switches change in one call; Resume
                          lets every item held for the pause go on (a new handle job, from its checkpoint) and nothing
                          else: an item its author paused stays paused
  kalmex_work_hold        holds a running long item only while the database reads the business as paused, only with
                          the item's current lease, never a work asked to stop; the older background switch counts too;
                          think and quick work and long work not running are never held (the table's own rule)
  the race                a hold and a Resume at the same moment, both orders: the item is never left held after the
                          Resume (the switches' share lock, plant P-RACE)
"""
from __future__ import annotations

import json
import threading
import time
import uuid

import psycopg
import pytest

from db.tests.test_b4_fix1_db import quick_running, running_item
from db.tests.test_request_record import as_person, call, db, team  # noqa: F401


def err(c, fn, *args):
    try:
        with c.transaction():
            call(c, fn, *args)
    except psycopg.Error as exc:
        return exc.sqlstate, getattr(exc.diag, 'message_hint', None)
    return None


def item(c, wid) -> dict:
    row = c.execute('select state, reason_code, executor, job_id, pause_requested_at from public.kalmex_work_items '
                    'where id = %s', (wid,)).fetchone()
    return dict(zip(('state', 'reason_code', 'executor', 'job_id', 'pause_requested_at'), row))


def switches(c, ws) -> tuple:
    a = c.execute('select paused from public.kalmex_agent_settings where user_id = %s', (ws,)).fetchone()
    b = c.execute('select autonomy_paused from public.user_settings where user_id = %s', (ws,)).fetchone()
    return (a[0] if a else None, b[0] if b else None)


def pause(c, t, paused: bool, person=None, ws=None):
    """Pause all or Resume all as the backend makes it (services/agent/autonomy.py set_paused): both switches in one
    call, then on Resume one held item per call (kalmex_work_resume_held) until none is left."""
    ws = ws or t['ws']
    with as_person(c, person or t['owner'], ws):
        got = call(c, 'kalmex_business_pause', ws, paused)
    resumed = 0
    while not paused:
        with as_person(c, person or t['owner'], ws):
            one = call(c, 'kalmex_work_resume_held', ws)
        if not one['resumed']:
            assert one['left'] == 0, one
            break
        resumed += 1
    return {**got, 'resumed': resumed}


def hold(c, t, wid, lease):
    with c.transaction():
        return call(c, 'kalmex_work_hold', t['ws'], wid, lease)


def events(c, wid) -> list:
    return [r[0] for r in c.execute("select data from public.kalmex_request_events where type = 'work.state' and "
                                    "data ->> 'work_item_id' = %s order by seq", (str(wid),)).fetchall()]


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
        with pytest.raises(psycopg.Error) as exc:
            with as_person(c, t['member'], t['ws']):
                call(c, 'kalmex_work_resume_held', t['ws'])
        assert exc.value.sqlstate == '42501'
        # another business's owner, naming this business
        with pytest.raises(psycopg.Error) as exc:
            pause(c, t, True, person=t['other'], ws=t['ws'])
        assert exc.value.sqlstate == '42501'
        got = pause(c, t, True, person=t['admin'])
        assert got == {'paused': True, 'resumed': 0} and switches(c, t['ws']) == (True, True)
        got = pause(c, t, False)
        assert got['paused'] is False and switches(c, t['ws']) == (False, False)
    # an anonymous caller cannot reach it at all
    with db(t['s']) as c:
        with pytest.raises(psycopg.Error):
            with c.transaction():
                c.execute('set local role anon')
                c.execute('select public.kalmex_business_pause(%s, true)', (t['ws'],))


# ------------------------------------------------------------------ the hold

def test_a_hold_needs_the_pause_the_lease_and_no_stop(team):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_item(c, t)
        # not paused: nothing changes
        got = hold(c, t, wid, lease)
        assert got['held'] is False and got['paused'] is False and item(c, wid)['state'] == 'running'
        pause(c, t, True)
        # a made-up lease holds nothing (the item's lease is the engine's own)
        assert err(c, 'kalmex_work_hold', t['ws'], wid, str(uuid.uuid4()))[0] == '55000'
        assert item(c, wid)['state'] == 'running'
        got = hold(c, t, wid, lease)
        assert got['held'] is True and item(c, wid)['state'] == 'paused'
        assert item(c, wid)['reason_code'] == 'business_paused'
        assert events(c, wid)[-1]['state'] == 'paused' and events(c, wid)[-1]['reason_code'] == 'business_paused'
        # held twice: nothing more (a paused item is not held again)
        assert hold(c, t, wid, lease)['held'] is False


def test_short_work_and_long_work_not_running_are_never_held(team):
    """The table's own rule stands (work_item_keep_rules: only running long work pauses): think and quick work and long
    work not approved yet are ended by the engine and the planner instead (db/tests/test_settings_flip_db.py)."""
    t = team
    from db.tests.test_request_record import begin, delegate
    with db(t['s']) as c:
        quick, _, ql = quick_running(c, t)
        rid, _ = begin(c, t['owner'], t['ws'], t['owner_chat'], f'Long look {uuid.uuid4().hex[:6]}')
        queued = delegate(c, t['owner'], t['ws'], rid, kind='long', executor='inline')['work_item_id']
        with c.transaction():
            sl = call(c, 'kalmex_lease_take', t['ws'], 'work', queued, 'starter', 'slice3-test')['token']
        pause(c, t, True)
        assert hold(c, t, quick, ql)['held'] is False and item(c, quick)['state'] == 'running'
        assert hold(c, t, queued, sl)['held'] is False and item(c, queued)['state'] == 'queued'


def test_the_older_background_switch_counts_as_a_pause(team):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_item(c, t)
        c.execute('insert into public.user_settings (user_id, autonomy_paused) values (%s, true) on conflict (user_id) '
                  'do update set autonomy_paused = true', (t['ws'],))
        assert hold(c, t, wid, lease)['held'] is True


def test_a_work_asked_to_stop_is_never_held(team):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_item(c, t)
        with as_person(c, t['owner'], t['ws']):
            call(c, 'kalmex_work_stop_v2', t['ws'], wid)
        pause(c, t, True)
        got = hold(c, t, wid, lease)
        assert got['held'] is False and got['stopping'] is True and item(c, wid)['state'] == 'running'


def test_another_business_holds_nothing_by_any_id(team):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_item(c, t)
        pause(c, t, True)
        with pytest.raises(psycopg.Error) as exc:
            with as_person(c, t['other'], t['other_ws']):
                call(c, 'kalmex_work_hold', t['other_ws'], wid, lease)
        assert exc.value.sqlstate == '42501' and item(c, wid)['state'] == 'running'


# ------------------------------------------------------------------ Resume all

def test_resume_lets_the_held_work_go_on_and_nothing_else(team):
    t = team
    with db(t['s']) as c:
        first, _, fl = running_item(c, t)
        second, _, sl = running_item(c, t)
        mine, _, ml = running_item(c, t)
        # the author pauses one long item by itself (its own pause), the engine moves it to paused
        with as_person(c, t['owner'], t['ws']):
            call(c, 'kalmex_work_pause', t['ws'], mine)
        with c.transaction():
            call(c, 'kalmex_work_update', t['ws'], mine, ml, {'state': 'paused'})
        pause(c, t, True)
        assert hold(c, t, first, fl)['held'] and hold(c, t, second, sl)['held']
        got = pause(c, t, False)
        assert got == {'paused': False, 'resumed': 2}
        for wid in (first, second):
            x = item(c, wid)
            assert x['state'] == 'running' and x['executor'] == 'worker' and x['job_id'] and x['reason_code'] is None
            job = c.execute('select kind, status from public.kalmex_jobs where id = %s', (x['job_id'],)).fetchone()
            assert job == ('work_item', 'waiting')
            assert events(c, wid)[-1]['state'] == 'running'
        assert item(c, mine)['state'] == 'paused', "the author's own pause stays until the author resumes it"
        # Resume again: nothing more goes on
        assert pause(c, t, False)['resumed'] == 0


# ------------------------------------------------------------------ the race of a hold and a Resume

@pytest.mark.parametrize('first', ['resume', 'hold'])
def test_a_hold_and_a_resume_at_once_never_leave_the_work_held(team, first):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_item(c, t)
        pause(c, t, True)
    done = {}
    with psycopg.connect(t['s'].stack.dsn(), autocommit=False) as a, \
            psycopg.connect(t['s'].stack.dsn(), autocommit=False) as b:
        if first == 'resume':
            # the Resume holds the switch row (uncommitted); the hold waits for it and then reads "not paused"
            a.execute('set local role authenticated')
            a.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(t['owner'].claims),))
            a.execute("select set_config('request.headers', %s, true)", (json.dumps({'x-kalmex-workspace': t['ws']}),))
            a.execute('select public.kalmex_business_pause(%s, false)', (t['ws'],))

            def go():
                done['hold'] = b.execute('select public.kalmex_work_hold(%s, %s, %s)', (t['ws'], wid, lease)).fetchone()[0]
                b.commit()
            th = threading.Thread(target=go)
            th.start()
            time.sleep(1.0)
            assert 'hold' not in done, 'the hold waits for the Resume in flight'
            a.commit()
            th.join(10)
            assert done['hold']['held'] is False
        else:
            # the hold commits first: the Resume that follows lets it go on
            done['hold'] = b.execute('select public.kalmex_work_hold(%s, %s, %s)', (t['ws'], wid, lease)).fetchone()[0]

            def go():
                with db(t['s']) as c2:
                    done['resume'] = pause(c2, t, False)
            th = threading.Thread(target=go)
            th.start()
            time.sleep(1.0)
            assert 'resume' not in done, 'the Resume waits for the hold in flight'
            b.commit()
            th.join(10)
            assert done['hold']['held'] is True and done['resume']['resumed'] == 1
    with db(t['s']) as c:
        assert item(c, wid)['state'] == 'running'


# ------------------------------------------------------------------ acceptance 5: "is Kalmex paused?"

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
