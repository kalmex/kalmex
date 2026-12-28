"""S18 - WORK-HANDOFF-S1-FIX2: the database is the last word on an outward action (codex WORK-HANDOFF-S1-FIX2.md design
point H-A; check CHECK-S1-FIX.md H-A and L2), through the real functions on a database built with every migration and
the test site's grants (20261127120000_work_action_claim_v2.sql and its generated guard, part 30).

Every case here runs with no engine at all, so with the engine's own look before the claim removed (the checker's
plant K1, which left 259 engine tests green): the database alone holds.

  H-A  a claim after a committed stop is refused (55000 hint stopped) for think, quick and long work; no action row
       is written, so no close as sent can follow (the close finds no claim: 42501); nothing is listed
  H-A  a claim racing an uncommitted stop waits on the item's row lock the stop holds, then is refused
  H-A  a claim committed before the stop stays (it may already be with the provider): the stop waits for it, its close
       as sent is recorded, and a second claim after the stop (a replay) is refused
  H-A  the claim of a work nobody stopped is taken once (control); the old claim is untouched and server-only
  tools think and quick work claim only a tool they were given (the tools recorded in a quick item's plan, the
       engine's own source; a think item is given none), as long work only a tool of its approved plan (42501)
  L2   a lease whose time ran out claims nothing (55000 hint lease), before the sweep takes it over
  M-A  a document a work made, opened on History (Results), shows its request's settled ledger total (the work's and
       the conversation's charges under turn:<request>) through the real route, though its saved row says $0 / none;
       the lists show no cost
  plant S1F2-P1 (db/tools/work_life_mutations.py): the claim without its stop rule turns the H-A cases red
Fakes only: no model, no outside service.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

import psycopg
import pytest

from db.tests.test_b4_fix1_db import lapse, ledger_row, quick_running, row
from db.tests.test_b5_p5_merge_db import role_item, t5  # noqa: F401
from db.tests.test_request_record import as_person, call, db, team  # noqa: F401
from db.tests.test_work_life_s1_db import ITEMS, err, stop
from db.tests.test_work_life_s1_fix_db import made, save

ROOT = Path(__file__).resolve().parents[2]
CLAIM = 'kalmex_work_action_claim_v2'
HASH = 'ab' * 16


def tool_of(kind: str) -> str:
    # a long item acts only within its approved plan (the plan of running_item searches): the stop is refused first
    return 'web_search' if kind == 'long' else 'send_email'


def actions(c, wid) -> dict:
    """Everything a claim or a close could leave for this work: its private action rows and their outcomes, and the
    job's action rows."""
    rows = c.execute('select state, outcome from kalmex_private.work_actions where work_item_id = %s order by started_at',
                     (wid,)).fetchall()
    jobs = c.execute('select count(*) from public.kalmex_job_actions j join public.kalmex_work_items w '
                     'on w.job_id = j.job_id where w.id = %s', (wid,)).fetchone()[0]
    return {'actions': [tuple(r) for r in rows], 'job_actions': jobs}


def key_of(c, wid, tool, digest=HASH) -> str:
    """The once-only key a claim of this content would carry (the work's own secret, never a person's)."""
    secret = c.execute('select action_key from kalmex_private.work_secrets where work_item_id = %s', (wid,)).fetchone()[0]
    return f'work:{secret}:{tool}:{digest[:16]}'


def give(c, wid, *tools):
    """The tools recorded with a work item (its plan's tools: what the conversation gave it, what the engine reads)."""
    with c.transaction():
        c.execute('set local session_replication_role = replica')
        c.execute("update public.kalmex_work_items set plan = coalesce(plan, '{}'::jsonb) || jsonb_build_object('tools', "
                  '%s::jsonb) where id = %s', (json.dumps(list(tools)), wid))


def given_quick(c, t, *tools):
    wid, rid, lease = quick_running(c, t)
    give(c, wid, *(tools or ('send_email',)))
    return wid, rid, lease


def claim(c, t, wid, lease, tool='send_email', digest=HASH):
    with c.transaction():
        return call(c, CLAIM, t['ws'], wid, lease, tool, digest)


# ------------------------------------------------------------------ H-A: after a committed stop

@pytest.mark.parametrize('kind', ['think', 'quick', 'long'])
def test_ha_a_claim_after_a_committed_stop_is_refused_and_nothing_can_be_closed_as_sent(team, kind):
    t = team
    with db(t['s']) as c:
        wid, rid, lease = ITEMS[kind](c, t)
        tool = tool_of(kind)
        if kind == 'quick':
            give(c, wid, tool)
        before = actions(c, wid)
        # the stop is recorded; the item still runs until its stopped answer (the engine's flag may not know yet)
        assert stop(c, t, wid)['stopping'] is True and row(c, wid)['state'] == 'running'
        assert err(c, CLAIM, t['ws'], wid, lease, tool, HASH) == ('55000', 'stopped')
        assert actions(c, wid) == before, 'a claim after the stop wrote an action'
        # the close as sent of the action that claim would have made: there is no claim of this work to close
        closed = err(c, 'kalmex_work_action_close', t['ws'], wid, lease, key_of(c, wid, tool), 'sent', {'id': 'msg-1'})
        assert closed is not None and closed[0] == '42501', closed
        assert actions(c, wid) == before, 'a close after the stop recorded something'


def test_ha_the_claim_of_a_work_nobody_stopped_is_taken_once(team):
    """The control: the refusal reads the stop flag, nothing else."""
    t = team
    with db(t['s']) as c:
        wid, _, lease = given_quick(c, t)
        assert claim(c, t, wid, lease)['state'] == 'new'
        assert claim(c, t, wid, lease)['state'] == 'mine'
        assert actions(c, wid)['actions'] == [('started', None)]


# ------------------------------------------------------------------ H-A: a claim racing a stop

def _person_tx(c, t):
    c.execute('begin')
    c.execute('set local role authenticated')
    c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(t['owner'].claims),))
    c.execute("select set_config('request.headers', %s, true)", (json.dumps({'x-kalmex-workspace': t['ws']}),))


def test_ha_a_claim_racing_an_uncommitted_stop_waits_for_it_then_is_refused(team):
    t = team
    s = t['s']
    with db(s) as c, db(s) as c2:
        wid, _, lease = given_quick(c, t)
        # the person's Stop is in flight: it holds the item's row lock, not committed yet
        _person_tx(c2, t)
        call(c2, 'kalmex_work_stop_v2', t['ws'], wid)
        out = {}

        def claimer():
            with db(s) as c3:
                out['got'] = err(c3, CLAIM, t['ws'], wid, lease, 'send_email', HASH)
                out['at'] = time.monotonic()
        th = threading.Thread(target=claimer)
        th.start()
        time.sleep(0.8)
        assert 'got' not in out, 'the claim did not wait for the stop in flight'
        committed_at = time.monotonic()
        c2.execute('commit')
        th.join(10)
        assert out['at'] >= committed_at
        assert out['got'] == ('55000', 'stopped'), out['got']
        assert actions(c, wid)['actions'] == []


def test_ha_a_claim_committed_before_the_stop_stays_and_its_close_as_sent_is_recorded(team):
    """The other order: the claim holds the row lock first; the stop waits for it. The action was claimed before the
    stop, so it may already be with the provider: its close as sent is recorded (the record lists it as sent before the
    stop). Any claim after the stop, the same action's replay included, is refused."""
    t = team
    s = t['s']
    with db(s) as c, db(s) as c2:
        wid, _, lease = given_quick(c, t)
        c2.execute('begin')
        key = call(c2, CLAIM, t['ws'], wid, lease, 'send_email', HASH)['key']
        done = {}

        def stopper():
            with db(s) as c3:
                done['got'] = stop(c3, t, wid)
                done['at'] = time.monotonic()
        th = threading.Thread(target=stopper)
        th.start()
        time.sleep(0.8)
        assert 'got' not in done, 'the stop did not wait for the claim in flight'
        committed_at = time.monotonic()
        c2.execute('commit')
        th.join(10)
        assert done['got']['stopping'] is True and done['at'] >= committed_at
        with c.transaction():
            closed = call(c, 'kalmex_work_action_close', t['ws'], wid, lease, key, 'sent', {'id': 'msg-1'})
        assert closed['state'] == 'sent'
        assert actions(c, wid)['actions'] == [('done', 'sent')]
        assert err(c, CLAIM, t['ws'], wid, lease, 'send_email', HASH) == ('55000', 'stopped')
        assert err(c, CLAIM, t['ws'], wid, lease, 'send_email', 'cd' * 16) == ('55000', 'stopped')
        assert actions(c, wid)['actions'] == [('done', 'sent')]


# ------------------------------------------------------------------ L2: a lease whose time ran out

def test_l2_a_lapsed_lease_claims_nothing_before_the_sweep_takes_it_over(team):
    t = team
    with db(t['s']) as c:
        wid, _, lease = given_quick(c, t)
        lapse(c, wid)
        assert err(c, CLAIM, t['ws'], wid, lease, 'send_email', HASH) == ('55000', 'lease')
        assert actions(c, wid)['actions'] == []


# ------------------------------------------------------------------ rights, and the old claim untouched

def test_the_new_claim_is_the_servers_only(team):
    t = team
    with db(t['s']) as c:
        wid, _, lease = given_quick(c, t)
        for person in (t['owner'], t['member']):
            with pytest.raises(psycopg.Error) as exc:
                with as_person(c, person, t['ws']):
                    call(c, CLAIM, t['ws'], wid, lease, 'send_email', HASH)
            assert exc.value.sqlstate == '42501', exc.value.sqlstate
        assert actions(c, wid)['actions'] == []
        granted = c.execute("select has_function_privilege('authenticated', p.oid, 'execute'), "
                            "has_function_privilege('anon', p.oid, 'execute'), "
                            "has_function_privilege('service_role', p.oid, 'execute') from pg_proc p "
                            "join pg_namespace n on n.oid = p.pronamespace where n.nspname = 'public' "
                            "and p.proname = %s", (CLAIM,)).fetchall()
        assert [tuple(g) for g in granted] == [(False, False, True)], granted


def _body(migration: str, name: str) -> str:
    text = (ROOT / 'supabase' / 'migrations' / migration).read_text(encoding='utf-8')
    m = re.search(r'create or replace function kalmex_private\.' + name + r'\(.*?\$\$(.*?)\$\$', text, re.S)
    assert m, (migration, name)
    return m.group(1)


def test_the_old_claim_is_still_the_servers_only(team):
    t = team
    with db(t['s']) as c:
        granted = c.execute("select has_function_privilege('authenticated', p.oid, 'execute'), "
                            "has_function_privilege('service_role', p.oid, 'execute') from pg_proc p "
                            "join pg_namespace n on n.oid = p.pronamespace where n.nspname = 'public' "
                            "and p.proname = 'kalmex_work_action_claim'").fetchall()
        assert [tuple(g) for g in granted] == [(False, True)], granted


@pytest.mark.needs_source('supabase/migrations/20261118121200_chat_lock_order_live.sql')
def test_the_old_claim_is_untouched(team):
    """Expand: the live kalmex_work_action_claim keeps its latest body (20261118121200_chat_lock_order_live.sql, read
    from the migration) and its rights, for the previous backend during a deploy; the contract file drops it."""
    with db(team['s']) as c:
        src = c.execute("select p.prosrc from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
                        "where n.nspname = 'kalmex_private' and p.proname = 'kalmex_work_action_claim'").fetchall()
        assert [r[0] for r in src] == [_body('20261118121200_chat_lock_order_live.sql', 'kalmex_work_action_claim')]
    contract = (ROOT / 'docs/evidence/work-handoff/next-release/work_action_claim_contract.sql').read_text(encoding='utf-8')
    assert contract.startswith('-- kalmex:contract ')
    assert re.findall(r'^drop function (.+);$', contract, re.M) == [
        'public.kalmex_work_action_claim(uuid, uuid, uuid, text, text)',
        'kalmex_private.kalmex_work_action_claim(uuid, uuid, uuid, text, text)']


# ------------------------------------------------------------------ M-A: the one cost of a saved result

def test_ma_history_and_results_show_the_requests_ledger_total_for_a_document_a_work_made(team):
    t = team
    s, owner, ws = t['s'], t['owner'], t['ws']
    with db(s) as c:
        wid, rid, lease = quick_running(c, t)
        # the request's charges: the work's call and the conversation's (both under turn:<request>)
        ledger_row(c, ws, rid, 0.00196, 'work.do')
        ledger_row(c, ws, rid, 0.00068, 'conversation.answer')
        m = made('Tender list')
        save(c, t, wid, lease, m)
        res, cost, basis = c.execute('select id, cost_usd, cost_basis from public.kalmex_chat_results '
                                     'where user_id = %s and job_id = %s', (ws, m['job_id'])).fetchone()
        # what the S13 trigger saved for it: the job's own ledger holds nothing (the M-A shape)
        assert float(cost) == 0 and basis == 'none'
        total = float(c.execute('select sum(cost_usd) from public.kalmex_usage_ledger where build = %s',
                                (f'turn:{rid}',)).fetchone()[0])
        cid = str(row(c, wid)['conversation_id'])
    r = s.call('GET', f'/history/results/{res}', owner.token, ws)
    assert r.status_code == 200, r.text
    got = r.json()
    assert got['request_id'] == str(rid)
    assert got['cost_usd'] == pytest.approx(total) and got['cost_basis'] == 'measured', (got['cost_usd'], total)
    for path in ('/history/results', f'/history/threads/{cid}/results'):
        r = s.call('GET', path, owner.token, ws)
        assert r.status_code == 200, r.text
        mine = [x for x in r.json()['results'] if x['id'] == str(res)]
        assert mine and 'cost_usd' not in mine[0] and 'cost_basis' not in mine[0], mine


# ------------------------------------------------------------------ think and quick work: only a tool they were given

def test_tools_quick_work_claims_only_a_tool_it_was_given(team):
    t = team
    with db(t['s']) as c:
        wid, _, lease = given_quick(c, t, 'web_search')
        got = err(c, CLAIM, t['ws'], wid, lease, 'send_email', HASH)
        assert got is not None and got[0] == '42501', got
        assert actions(c, wid)['actions'] == []
        give(c, wid, 'web_search', 'send_email')
        assert claim(c, t, wid, lease)['state'] == 'new'


def test_tools_quick_work_with_no_tools_recorded_claims_nothing(team):
    t = team
    with db(t['s']) as c:
        wid, _, lease = quick_running(c, t)
        assert not (row(c, wid)['plan'] or {}).get('tools')
        got = err(c, CLAIM, t['ws'], wid, lease, 'send_email', HASH)
        assert got is not None and got[0] == '42501', got


def test_tools_think_work_is_given_no_tool_and_claims_nothing(team):
    """The engine gives think work no tool (Engine.__init__): a tool recorded in its plan changes nothing."""
    t = team
    with db(t['s']) as c:
        wid, _, lease = ITEMS['think'](c, t)
        give(c, wid, 'send_email')
        got = err(c, CLAIM, t['ws'], wid, lease, 'send_email', HASH)
        assert got is not None and got[0] == '42501', got
        assert actions(c, wid)['actions'] == []
