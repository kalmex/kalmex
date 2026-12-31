"""Stop, stale decisions and the migration on real work and approval rows."""
import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from db.tests import earlier_work
from db.tests.test_open_items_reminder_db import chat, read, work
from db.tests.test_request_record import as_person, call, db, team  # noqa: F401


@pytest.fixture
def scene(team):
    from db.tests.test_work_rules_db import starts_on_its_own
    with db(team['s']) as c, starts_on_its_own(c, team['ws']):
        yield c, team


def card(c, t, cid, wid=None, *, linked=False):
    return str(c.execute("""
        insert into public.kalmex_chat_approvals
          (user_id, conversation_id, author_id, kind, title, payload, work_item_id, expires_at)
        values (%s,%s,%s,%s,'Private words',jsonb_strip_nulls(jsonb_build_object('work_item_id',%s::text)),
                %s,now()+interval '1 day') returning id
    """, (t['ws'], cid, t['member'].user_id, 'work.act' if wid else 'task.create',
          None if linked else wid, wid if linked else None)).fetchone()[0])


def state(c, aid):
    return c.execute("""select status, result->>'closed_reason', finished_at is not null, claim, executions
                        from public.kalmex_chat_approvals where id=%s""", (aid,)).fetchone()


def stop(c, t, wid, who='member'):
    """The work stopped by this person: the one function every stop goes through, which reads who asked."""
    with c.transaction():
        c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(t[who].claims),))
        return earlier_work.stop(c, t['ws'], wid)


def decide(c, t, cid, aid):
    with as_person(c, t['member'], t['ws']):
        return call(c, 'kalmex_chat_approval_decide', t['ws'], cid, aid, True, uuid4())


def test_stop_cards(scene):
    c, t = scene
    cid = chat(t)
    wid = work(c, t, cid)
    a, b = card(c, t, cid, wid), card(c, t, cid, wid, linked=True)
    direct, old = card(c, t, cid), card(c, t, cid, wid)
    c.execute("update public.kalmex_chat_approvals set expires_at=now()-interval '1 hour' where id=%s", (old,))
    assert {a, b, direct} <= {r['id'] for r in read(c, t)}
    assert stop(c, t, wid)['state'] == 'stopped'
    assert stop(c, t, wid)['replay']
    assert state(c, a) == state(c, b) == ('expired', 'stopped_by_person', True, None, 0)
    assert state(c, old)[1] == 'expired'
    assert state(c, direct)[0] == 'pending'
    assert decide(c, t, cid, a)['outcome'] == 'already_decided'
    assert not {a, b, old, wid} & {r['id'] for r in read(c, t)}
    with as_person(c, t['member'], t['ws']):
        for model in (False, True):
            rows = call(c, 'kalmex_actions_registry_v4', t['ws'], None, None, 5000, {}, model, None, None)['items']
            assert [r['status'] for r in rows if r.get('id') in (a, b)] == ['expired'] * 2
    events = c.execute("""select data from public.kalmex_request_events
                          where conversation_id=%s and type='approval.decided'""", (cid,)).fetchall()
    assert len(events) == 3 and {d['approval_id'] for d, in events} == {a, b, old}


@pytest.mark.parametrize('approve_first', [True, False])
def test_stop_race(scene, approve_first):
    c, t = scene
    cid = chat(t)
    with db(t['s']) as other, ThreadPoolExecutor(1) as pool:
        other.execute("set statement_timeout='5s'")
        for _ in range(10):
            wid = work(c, t, cid)
            aid = card(c, t, cid, wid)
            with c.transaction():
                if approve_first:
                    answer = decide(c, t, cid, aid)
                    second = pool.submit(stop, other, t, wid)
                else:
                    stop(c, t, wid)
                    second = pool.submit(decide, other, t, cid, aid)
                for _ in range(1000):
                    if c.execute('select pg_blocking_pids(%s)', (other.info.backend_pid,)).fetchone()[0]:
                        break
                else:
                    pytest.fail('the two transactions did not overlap')
            result = second.result(timeout=6)
            if approve_first:
                assert result['state'] == 'stopped'
                assert state(c, aid)[0] == 'approved'
                call(c, 'kalmex_chat_approval_finish', t['ws'], aid, answer['claim'], True, {'sent': True}, None)
                assert state(c, aid) == ('done', None, True, None, 1)
            else:
                assert result['outcome'] == 'already_decided' and not result.get('claim')
                assert state(c, aid)[0] == 'expired'


@pytest.mark.parametrize('who', ['owner', 'admin'])
def test_blind_stop(scene, who):
    c, t = scene
    cid = chat(t)
    wid = work(c, t, cid)
    aid = card(c, t, cid, wid)
    result = stop(c, t, wid, who)
    assert 'Private words' not in str(result) and aid not in str(result)
    with as_person(c, t[who], t['ws']):
        assert not c.execute('select id from public.kalmex_chat_approvals where id=%s', (aid,)).fetchall()
    assert state(c, aid)[1] == 'stopped_by_' + who


def test_leave_and_retry(scene):
    c, t = scene
    cid = chat(t)
    wid = work(c, t, cid)
    aid = card(c, t, cid, wid)
    with c.transaction(force_rollback=True):
        c.execute('delete from public.workspace_members where workspace_id=%s and user_id=%s',
                  (t['ws'], t['member'].user_id))
        call(c, 'kalmex_work_sweep_v2', True, True)
        assert state(c, aid)[1] == 'author_left'
    stop(c, t, wid)
    retry = card(c, t, cid, work(c, t, cid))
    stop(c, t, wid)
    assert state(c, retry)[0] == 'pending'


@pytest.mark.needs_source('supabase/migrations/20261214100000_work_close_cards.sql')
@pytest.mark.parametrize('reason', ['stopped_by_person', 'forgotten'])
def test_history(scene, reason):
    from pathlib import Path
    c, t = scene
    cid = chat(t)
    wid = work(c, t, cid)
    stop(c, t, wid)
    with c.transaction(force_rollback=True):
        c.execute('set local session_replication_role = replica')
        c.execute('update public.kalmex_work_items set reason_code=%s where id=%s', (reason, wid))
        aid = card(c, t, cid, wid)
        c.execute('set local session_replication_role = origin')
        migration = Path(__file__).resolve().parents[2] / 'supabase/migrations/20261214100000_work_close_cards.sql'
        sql = migration.read_text(encoding='utf-8')
        backfill = sql[sql.index('do $$'):]
        for _ in range(2):
            c.execute(backfill)
            assert state(c, aid)[1] == reason
        if reason == 'forgotten':
            assert c.execute('select title,summary,payload from public.kalmex_chat_approvals where id=%s',
                             (aid,)).fetchone() == ('[forgotten]', '', {})
        assert c.execute("""select count(*) from public.kalmex_request_events
                            where data->>'approval_id'=%s and type='approval.decided'""", (aid,)).fetchone() == (1,)


def test_late_proposal_and_readers(scene):
    import psycopg
    from db.tests.test_actions_registry_db import asked, window
    c, t = scene
    cid = chat(t)
    wid = work(c, t, cid)
    card(c, t, cid, wid)
    person = t['member']
    before = window(t['s'], person, t['ws'])
    stop(c, t, wid)
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState):
        card(c, t, cid, wid)
    home = window(t['s'], person, t['ws'], limit=1)
    assert home['counts'] == asked(t, person, 'total')['counts']
    assert home['counts']['waiting'] == before['counts']['waiting'] - 1
    assert home['needs_you'] == before['needs_you'] - 1


def test_many_cards(scene):
    from time import perf_counter
    c, t = scene
    cid = chat(t)
    wid = work(c, t, cid)
    aid = card(c, t, cid, wid)
    with c.transaction(force_rollback=True):
        c.execute("""insert into public.kalmex_chat_approvals
          (user_id,conversation_id,author_id,kind,title,payload,expires_at)
          select %s,%s,%s,'task.create','Other',jsonb_build_object('work_item_id',gen_random_uuid()),now()
          from generate_series(1,10000)""", (t['ws'], cid, t['member'].user_id))
        c.execute('analyze public.kalmex_chat_approvals')
        plan = c.execute("""explain select id from public.kalmex_chat_approvals where user_id=%s
            and status='pending' and coalesce(work_item_id::text,payload->>'work_item_id')=%s""",
                         (t['ws'], wid)).fetchall()
        assert 'kalmex_pending_work_cards' in str(plan)
        start = perf_counter()
        stop(c, t, wid)
        print('stop with 10000 unrelated offers, ms', round(1000 * (perf_counter() - start), 2))
        assert state(c, aid)[0] == 'expired'


@pytest.mark.parametrize('end', ['paused', 'month_budget', 'timeout', 'done'])
def test_work_end(scene, end):
    from db.tests.test_work_rules_db import running_item
    from db.tests.test_work_stop_db import work_answer
    c, t = scene
    cid = chat(t)
    wid, rid, lease = running_item(c, t, person=t['member'], cid=cid)
    aid = card(c, t, cid, wid)
    if end == 'paused':
        earlier_work.ask_pause(c, wid)
        call(c, 'kalmex_work_update', t['ws'], wid, lease, {'state': 'paused'})
        assert state(c, aid)[0] == 'pending'
        stop(c, t, wid)
    else:
        if end != 'done':
            c.execute('update public.kalmex_work_items set reason_code=%s where id=%s', (end, wid))
        work_answer(c, t, wid, lease, 'result' if end == 'done' else 'failed')
    assert state(c, aid)[0] == 'expired'
    assert state(c, aid)[1] == ('stopped_by_person' if end == 'paused' else end)
    assert c.execute("""select count(*) from public.kalmex_request_events
                        where request_id=%s and type='approval.decided'""", (rid,)).fetchone() == (1,)


def test_trash_erase(scene):
    from db.tests.test_chat_trash_db import trash_rpc
    c, t = scene
    cid = chat(t)
    wid = work(c, t, cid)
    aid = card(c, t, cid, wid)
    assert c.execute('select kalmex_private.chat_trash_blocker(%s,%s)', (t['ws'], cid)).fetchone() == ('busy',)
    stop(c, t, wid)
    result = t['s'].call('DELETE', f'/chats/{cid}', t['member'].token, workspace=t['ws'])
    assert result.json()['outcome'] == 'trashed'
    assert state(c, aid)[0] == 'expired'
    assert trash_rpc(t['s'], 'erase', t['member'], t['ws'], p_chat=cid)['outcome'] == 'erased'
    assert state(c, aid) is None


@pytest.mark.parametrize('flagged', [False, True])
def test_forgotten_works_do_not_block_the_sweep(scene, flagged):
    """Two works wait on a card that closed and their source was forgotten: one run ends both."""
    c, t = scene
    works = []
    for _ in range(2):
        cid = chat(t)
        wid = work(c, t, cid)
        c.execute("update public.kalmex_work_items set state='running' where id=%s", (wid,))
        c.execute("update public.kalmex_work_items set state='waiting_approval', waiting_for='action' where id=%s", (wid,))
        rid = c.execute('select request_id from public.kalmex_work_items where id=%s', (wid,)).fetchone()[0]
        fid = c.execute("""insert into kalmex_private.forgets (user_id, person_id, roots, facts, first_stated_at, state)
                           values (%s,%s,'{}','{}',now(),'done') returning id""",
                        (t['ws'], t['member'].user_id)).fetchone()[0]
        c.execute("""insert into kalmex_private.model_hidden (forget_id, user_id, conversation_id, reader_id, reader, rule)
                     values (%s,%s,%s,%s,'request','R1')""", (fid, t['ws'], cid, rid))
        works.append((wid, cid))
    if flagged:
        for wid, _ in works:
            c.execute('update public.kalmex_work_items set stop_requested_at=now() where id=%s', (wid,))
    assert call(c, 'kalmex_work_sweep_v2', True, True)['swept']
    for wid, _ in works:
        assert c.execute('select state, reason_code from public.kalmex_work_items where id=%s',
                         (wid,)).fetchone() == ('stopped', 'forgotten')
