"""B4, the planner: the database's own rules, one at a time (docs/evidence/b4/DESIGN.md 1 to 8, 11). The journeys are
db/tests/test_b4_planner_acceptance.py; here the units and the negative isolation with ids:

  - the estimate's data and the database's floor row say the same; the DESIGN's worked example to the cent
  - the private tables are no API role's; the server's functions are not the person's; the handle jobs are nobody's
  - another business, a member without access to the chat, a reader of a shared chat and an admin on the owner's
    private work: every person function with real ids answers as not found and changes nothing
  - a lease: taken once, an old token refused, a lapsed one taken over with a new generation
  - the settings: only owners and admins change them, every member reads them
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path

import psycopg
import pytest

from db.tests.test_request_record import as_person, call, db, delegate, new_chat, rest, team  # noqa: F401
from db.tests.test_staging_grants import apply_staging_rights  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
BRAIN = ROOT / 'backend' / 'services' / 'brain'
ESTIMATE = json.loads((BRAIN / 'estimate.json').read_text(encoding='utf-8'))
WORK_MODELS = json.loads((BRAIN / 'data' / 'models.json').read_text(encoding='utf-8'))
ESTIMATE['tokens']['max_added_per_call'] = WORK_MODELS['search']['modes']['long']['max_added_per_call']
PRIVATE = ('work_secrets', 'leases', 'work_reservations', 'work_actions', 'work_estimate_floor')
SERVER_ONLY = ('kalmex_lease_take', 'kalmex_lease_beat', 'kalmex_lease_release', 'kalmex_work_plan_propose',
               'kalmex_work_plan_keep', 'kalmex_work_update', 'kalmex_work_reserve', 'kalmex_work_settle',
               'kalmex_work_action_claim', 'kalmex_work_action_close', 'kalmex_work_answer', 'kalmex_work_wake',
               'kalmex_work_sweep',
               # S18 - WORK-HANDOFF-S1-FIX2: the claim the database refuses after a stop, server-only like the old one
               'kalmex_work_action_claim_v2')


def inputs():
    # The original plan RPC and rollover tests use a version approved before measured reservations.
    m = 1_000_000
    tokens = dict(ESTIMATE['tokens'], prefix=12000, output_per_round=800, search=2500, closing_output=3000)
    return {'model': 'claude-opus-5-5', 'tokens': tokens, 'band': ESTIMATE['band'],
            'auto_start_margin': ESTIMATE['auto_start_margin'],
            'rates': {'in': 4.0 / m, 'out': 20.0 / m, 'cr': 0.2 / m, 'cw': 5.0 / m, 'check_in': 2.0 / m,
                      'check_out': 10.0 / m}, 'fees': {'search': 0.01}}


def long_item(c, person, ws, cid):
    rid = str(uuid.uuid4())
    with as_person(c, person, ws):
        call(c, 'kalmex_request_begin', ws, cid, rid, f'Long work {rid[:8]}', None, None)
    wid = delegate(c, person, ws, rid, kind='long', executor='inline')['work_item_id']
    return wid, rid


def take(c, ws, subject, sid, kind):
    with c.transaction():
        return call(c, 'kalmex_lease_take', ws, subject, sid, kind, 'b4-db-test')


def proposed_item(c, t, person=None, cid=None):
    """A long item with a version waiting for its author (server propose, the planner's lease)."""
    person, cid = person or t['owner'], cid or t['owner_chat']
    # the business always asks first (ask-me-first amount 0): the version waits for its author
    c.execute('insert into public.kalmex_work_settings (user_id, plan_ask_usd) values (%s, 0) '
              'on conflict (user_id) do update set plan_ask_usd = 0', (t['ws'],))
    wid, rid = long_item(c, person, t['ws'], cid)
    lease = take(c, t['ws'], 'work', wid, 'planner')['token']
    call(c, 'kalmex_work_update', t['ws'], wid, lease, {'state': 'planning'})
    got = call(c, 'kalmex_work_plan_propose', t['ws'], wid, lease, {'kind': 'plan', 'plan': {
        'title': 'Tenders', 'tools': ['web_search'], 'steps': [
            {'n': 1, 'title': 'Search the tender sites', 'tools': ['web_search'], 'counts': {'rounds': 2, 'searches': 1}}]},
        'estimate_inputs': inputs()})
    return wid, rid, got['plan_id'], lease


@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
@pytest.mark.parametrize('number', [19, 20])
def test_the_guards_of_parts_19_and_20_are_exactly_what_the_generator_writes(cluster, number):
    from db import migrate
    from db.tools import function_guards
    part = function_guards.part_numbered(number)
    assert not part.review and part.out.parent.name == 'migrations'
    name = f'kalmex_part{number}_' + uuid.uuid4().hex[:8]
    cluster.create_db(name)
    try:
        dsn = cluster.dsn(name)
        migrate.apply_release(dsn, shim=True, log=lambda *_: None, until=part.until)
        assert function_guards.build(dsn, part) == part.out.read_text(encoding='utf-8'), \
            f'part {number} is out of date: python -m db.tools.function_guards --part {number} --dsn <...{part.until}>'
    finally:
        cluster.drop_db(name)


def test_the_estimate_data_and_the_floor_row_agree(team):
    with db(team['s']) as c:
        f = c.execute('select tokens, planning_allowance_usd, max_replans, lease_seconds, queued_grace_seconds '
                      'from kalmex_private.work_estimate_floor').fetchone()
    assert float(f[1]) == ESTIMATE['planning_allowance_usd'] and f[2] == ESTIMATE['max_replans']
    assert f[3] == ESTIMATE['lease_seconds'] and f[4] == ESTIMATE['queued_grace_seconds']
    assert all(ESTIMATE['tokens'][k] >= v for k, v in f[0].items()), 'a provisional constant is below its floor'


def test_the_designs_worked_example_to_the_cent(team):
    steps = [{'n': 1, 'title': 'Search', 'counts': {'rounds': 3, 'searches': 6, 'pages': 0, 'vision': 0, 'checks': 0}},
             {'n': 2, 'title': 'Read', 'counts': {'rounds': 2, 'searches': 0, 'pages': 2, 'vision': 0, 'checks': 0}}]
    with db(team['s']) as c:
        got = c.execute('select kalmex_private.work_estimate(%s, %s, 0, 0, %s)',
                        (json.dumps(steps), json.dumps(inputs()), 'plan')).fetchone()[0]
    assert (float(got['low']), float(got['high'])) == (0.60, 0.85), got
    assert abs(float(got['base']) - 0.33756) < 1e-6 and abs(float(got['closing']) - 0.3064) < 1e-6
    assert 2 <= len(got['reasons']) <= 3 and not any('usd' in r for r in got['reasons'])


def test_private_tables_belong_to_no_api_role_and_server_functions_not_to_people(team):
    with db(team['s']) as c:
        for t in PRIVATE:
            for role in ('anon', 'authenticated', 'service_role'):
                assert not c.execute("select has_table_privilege(%s, %s, 'select')",
                                     (role, f'kalmex_private.{t}')).fetchone()[0], (role, t)
        for fn in SERVER_ONLY:
            rows = c.execute("select p.oid::regprocedure::text, has_function_privilege('authenticated', p.oid, 'execute') "
                             "from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
                             "where n.nspname = 'public' and p.proname = %s", (fn,)).fetchall()
            assert rows and not any(granted for _, granted in rows), (fn, rows)
        for t in ('kalmex_work_items', 'kalmex_work_steps', 'kalmex_work_plans'):
            for priv in ('insert', 'update', 'delete', 'truncate'):
                assert not c.execute('select has_table_privilege(%s, %s, %s)',
                                     ('service_role', f'public.{t}', priv)).fetchone()[0], (t, priv)
        policy = c.execute("select permissive, qual from pg_policies where tablename = 'kalmex_jobs' "
                           "and policyname = 'work_item_handles_hidden'").fetchone()
        assert policy and policy[0] == 'RESTRICTIVE' and 'work_item' in policy[1]


def test_a_lease_is_held_once_an_old_token_is_refused_and_a_lapsed_one_is_taken_over(team):
    t = team
    with db(t['s']) as c:
        wid, _ = long_item(c, t['owner'], t['ws'], t['owner_chat'])
        first = take(c, t['ws'], 'work', wid, 'starter')
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
            take(c, t['ws'], 'work', wid, 'starter')                       # one engine at a time
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
            with c.transaction():
                call(c, 'kalmex_lease_beat', t['ws'], 'work', wid, str(uuid.uuid4()))
        c.execute("update kalmex_private.leases set until = now() - interval '1 minute' where subject_id = %s", (wid,))
        second = take(c, t['ws'], 'work', wid, 'starter')
        assert second['generation'] == first['generation'] + 1 and second['token'] != first['token']
        with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
            with c.transaction():
                call(c, 'kalmex_work_update', t['ws'], wid, first['token'], {'state': 'planning'})
        call(c, 'kalmex_work_update', t['ws'], wid, second['token'], {'state': 'planning'})
        # a planner's lease ends with planning: once the item waits, the next engine takes it at once
        assert take(c, t['ws'], 'work', wid, 'planner')['token']


def test_a_stop_token_is_random_and_the_handle_holds_nothing(team):
    t = team
    with db(t['s']) as c:
        wid, rid, pid, _ = proposed_item(c, t)
        with as_person(c, t['owner'], t['ws']):
            call(c, 'kalmex_work_plan_decide', t['ws'], pid, 'approve', 'click-1')
        token, key = c.execute('select stop_token, action_key from kalmex_private.work_secrets where work_item_id = %s',
                               (wid,)).fetchone()
        job = c.execute('select j.context, j.result, j.request from public.kalmex_jobs j join public.kalmex_work_items w '
                        'on w.job_id = j.id where w.id = %s', (wid,)).fetchone()
    assert len(token) == 64 and len(key) == 32 and wid.replace('-', '') not in token + key
    assert job[0] == {} and wid not in json.dumps(job, default=str)


# ------------------------------------------------------------------ negative isolation with ids

PERSON_CALLS = (('kalmex_work_pause', 'work'), ('kalmex_work_resume', 'work'),
                ('kalmex_work_info_answer', 'work_answer'), ('kalmex_work_plan_decide', 'plan_decide'),
                ('kalmex_work_plan_decide', 'plan_cancel'), ('kalmex_work_plan_edit', 'plan_edit'),
                ('kalmex_work_stop', 'work'))


def _args(kind, ws, wid, pid):
    # a cancel too: the version's own rule refuses an approval by anyone but its author a second time, a cancel only
    # the decision function's person check does
    return {'work': (ws, wid), 'work_answer': (ws, wid, {'region': 'north'}),
            'plan_decide': (ws, pid, 'approve', 'click-x'), 'plan_cancel': (ws, pid, 'cancel', 'click-y'),
            'plan_edit': (ws, pid, {'text': 'only Israel'})}[kind]


def _refused(c, person, ws, fn, args) -> str | None:
    try:
        with as_person(c, person, ws):
            call(c, fn, *args)
        return None
    except psycopg.Error as exc:
        return type(exc).__name__


@pytest.mark.parametrize('who', ['other_business', 'member_without_access', 'reader_of_shared_chat',
                                 'admin_on_owner_work'])
def test_nobody_but_the_author_acts_on_a_plan_or_its_work(team, who):
    t = team
    with db(t['s']) as c:
        cid = new_chat(t['s'], t['owner'], t['ws'])
        if who == 'reader_of_shared_chat':
            r = t['s'].call('POST', f'/history/threads/{cid}/share', t['owner'].token, t['ws'], json={'shared': True})
            assert r.status_code == 200, r.text
        wid, rid, pid, _ = proposed_item(c, t, cid=cid)
        person, ws = {'other_business': (t['other'], t['other_ws']), 'member_without_access': (t['member'], t['ws']),
                      'reader_of_shared_chat': (t['member'], t['ws']), 'admin_on_owner_work': (t['admin'], t['ws'])}[who]
        before = c.execute('select state, stop_requested_at, pause_requested_at from public.kalmex_work_items '
                           'where id = %s', (wid,)).fetchone()
        for fn, kind in PERSON_CALLS:
            for header in {ws, t['ws']}:
                got = _refused(c, person, header, fn, _args(kind, t['ws'], wid, pid))
                assert got == 'InsufficientPrivilege', (who, fn, header, got)
        # the admin may not stop the owner's private work even with its real token
        token = c.execute('select stop_token from kalmex_private.work_secrets where work_item_id = %s', (wid,)).fetchone()[0]
        assert _refused(c, person, ws, 'kalmex_work_stop_ref', (ws, token)) == 'InsufficientPrivilege'
        after = c.execute('select state, stop_requested_at, pause_requested_at from public.kalmex_work_items '
                          'where id = %s', (wid,)).fetchone()
        assert after == before == ('waiting_approval', None, None)
        # nothing of it is readable by someone who may not read the chat
        if who in ('other_business', 'member_without_access', 'admin_on_owner_work'):
            for table, col in (('kalmex_work_plans', 'id'), ('kalmex_work_items', 'id'), ('kalmex_work_steps', 'work_item_id')):
                rows = rest(t['s'], person, ws, f"{table}?{col}=eq.{pid if table == 'kalmex_work_plans' else wid}&select=*")
                assert rows.status_code == 200 and rows.json() == [], (who, table, rows.text[:200])
        # positive control: the author's decision is taken
        assert _refused(c, t['owner'], t['ws'], 'kalmex_work_plan_decide', (t['ws'], pid, 'cancel', 'c-ok')) is None


def test_only_owners_and_admins_change_the_work_settings_every_member_reads_them(team):
    t = team
    with db(t['s']) as c:
        assert _refused(c, t['member'], t['ws'], 'kalmex_work_settings_save', (t['ws'], {'plan_ask_usd': 50})) \
            == 'InsufficientPrivilege'
        assert _refused(c, t['other'], t['other_ws'], 'kalmex_work_settings_save', (t['ws'], {'plan_ask_usd': 50})) \
            == 'InsufficientPrivilege'
        with as_person(c, t['admin'], t['ws']):
            got = call(c, 'kalmex_work_settings_save', t['ws'], {'plan_ask_usd': 2.5, 'plan_card_expiry_hours': 12})
        assert float(got['plan_ask_usd']) == 2.5 and float(got['plan_card_expiry_hours']) == 12
        assert _refused(c, t['admin'], t['ws'], 'kalmex_work_settings_save', (t['ws'], {'surprise': 1})) == 'InvalidParameterValue'
    rows = rest(t['s'], t['member'], t['ws'], f"kalmex_work_settings?user_id=eq.{t['ws']}&select=plan_ask_usd").json()
    assert rows == [{'plan_ask_usd': 2.5}]
    assert rest(t['s'], t['other'], t['other_ws'], f"kalmex_work_settings?user_id=eq.{t['ws']}&select=*").json() == []
    with db(t['s']) as c, as_person(c, t['owner'], t['ws']):
        call(c, 'kalmex_work_settings_save', t['ws'], {'plan_ask_usd': 1.0, 'plan_card_expiry_hours': 24})


def test_a_version_is_written_once_and_the_approval_names_its_author(team):
    t = team
    with db(t['s']) as c:
        wid, rid, pid, lease = proposed_item(c, t)
        for change in ("cost_high_usd = 0.01", "expires_at = now() + interval '1 year'", "plan = '{}'::jsonb"):
            with pytest.raises(psycopg.Error):
                with c.transaction():
                    c.execute(f'update public.kalmex_work_plans set {change} where id = %s', (pid,))
        # even the table owner cannot approve a version for someone who did not ask
        with pytest.raises(psycopg.Error):
            with c.transaction():
                c.execute("update public.kalmex_work_plans set state = 'approved', decided_at = now(), "
                          'decided_by = %s, approved_usd = spent_before_usd + cost_high_usd where id = %s',
                          (t['admin'].user_id, pid))
        with as_person(c, t['owner'], t['ws']):
            got = call(c, 'kalmex_work_plan_decide', t['ws'], pid, 'approve', 'click-a')
            again = call(c, 'kalmex_work_plan_decide', t['ws'], pid, 'approve', 'click-a')
        assert got['work_state'] == 'running' and again['replay'] is True
