"""What the worker closes by itself every half minute (services/background/chat_upkeep.py): a message whose server died,
a shown number whose time is over, and work that an earlier version of Kalmex left open."""
from __future__ import annotations

import asyncio
import uuid

import pytest

from db.tests.test_b4_fix1_db import CALL, age, answers, lapse, row, running_item
from db.tests.test_b4_planner_db import inputs, long_item, proposed_item, take
from db.tests.test_b5_p3a_db import lapse as writer_gone
from db.tests.test_b5_p3a_db import trip
from db.tests.test_chat_remember_db import new_chat, w  # noqa: F401
from db.tests.test_facts_isolation import db
from db.tests.test_request_record import call


def tick():
    from services.background import chat_upkeep
    from services.supabase_client import service_scope
    with service_scope(f'job:{chat_upkeep.KEY}'):
        asyncio.run(chat_upkeep.tick())


@pytest.fixture
def t(w):
    return {**w, 'owner_chat': new_chat(w['s'], w['owner'], w['ws'])}


def request_of(c, rid):
    return c.execute("select state, failure ->> 'code' from public.kalmex_requests where id = %s", (rid,)).fetchone()


def test_a_message_whose_server_died_is_closed_and_one_that_is_written_is_left_alone(t):
    dead, alive = str(uuid.uuid4()), str(uuid.uuid4())
    with db(t['s']) as c:
        trip(c, t, t['owner_chat'], dead)
        trip(c, t, new_chat(t['s'], t['owner'], t['ws']), alive)
        writer_gone(c, dead)
        c.execute("update public.kalmex_requests set live_at = now() - interval '1 hour', writer_at = now() - interval '1 hour' where id = %s", (dead,))
        tick()
        assert request_of(c, dead) == ('failed', 'writer_gone')
        assert request_of(c, alive)[0] == 'received'


@pytest.mark.parametrize('stood', ['queued', 'planning', 'running', 'waiting for a yes'])
def test_work_an_earlier_version_left_open_ends_by_itself_and_says_so(t, stood):
    """No code runs it any more, so each round of the clean-up brings it closer to its end; it never starts."""
    with db(t['s']) as c:
        if stood == 'running':
            wid, rid, lease = running_item(c, t)
            held = str(uuid.uuid4())                                    # it died in the middle of a paid call
            call(c, 'kalmex_work_reserve', t['ws'], wid, lease, held, {**CALL, 'inputs': inputs()})
        elif stood == 'waiting for a yes':
            wid, rid, pid, _ = proposed_item(c, t)
            tick()
            assert row(c, wid)['state'] == 'waiting_approval', 'its own time is not over yet'
            with c.transaction():                                       # a plan is written once: the clock is moved instead
                c.execute('set local session_replication_role = replica')
                c.execute("update public.kalmex_work_plans set expires_at = now() - interval '1 minute' where id = %s", (pid,))
        else:
            wid, rid = long_item(c, t['owner'], t['ws'], t['owner_chat'])
            if stood == 'planning':
                lease = take(c, t['ws'], 'work', wid, 'planner')['token']
                c.execute('select public.kalmex_work_update(%s, %s, %s, %s)', (t['ws'], wid, lease, '{"state": "planning"}'))
            age(c, wid)
        for _ in range(8):
            lapse(c, wid)
            tick()
        item = row(c, wid)
        assert item['state'] == ('stopped' if stood == 'waiting for a yes' else 'failed'), item
        assert len(answers(c, rid)) == 1 and request_of(c, rid)[0] != 'received'
        assert not c.execute("select 1 from public.kalmex_jobs where kind = 'work_item' and user_id = %s "
                             "and status in ('waiting', 'working')", (t['ws'],)).fetchone()
        if stood == 'running':
            settled, = c.execute('select settled_at from public.kalmex_usage_ledger where id = %s', (held,)).fetchone()
            assert settled, 'no money stays held for it'


@pytest.mark.parametrize('stood', ['paused', 'continue', 'action'])
def test_old_work_that_waited_for_a_person_ends_too_and_its_chat_can_be_deleted(t, stood):
    """Nothing can take it up again: while it stayed open, its chat could never be deleted."""
    chat = t['owner_chat']
    gone = lambda: t['s'].call('DELETE', f'/chats/{chat}', t['owner'].token, workspace=t['ws']).status_code  # noqa: E731
    with db(t['s']) as c:
        wid, rid, _ = running_item(c, t)
        card = None
        if stood == 'action':
            card = call(c, 'kalmex_chat_approval_propose_v2', t['ws'], chat, None, 'work.act', 'Send', '',
                        {'work_item_id': wid, 'request_id': rid}, 3600)
        with c.transaction():                                           # as the engine of the earlier version left it
            c.execute('set local session_replication_role = replica')
            c.execute('update public.kalmex_work_items set state = %s, waiting_for = %s where id = %s',
                      ('paused' if stood == 'paused' else 'waiting_approval', None if stood == 'paused' else stood, wid))
        assert gone() == 409, 'it holds its chat'
        for _ in range(2):                                              # ended once, said once
            tick()
        assert row(c, wid)['state'] == 'stopped' and request_of(c, rid)[0] == 'stopped'
        said, = answers(c, rid)
        assert any(str(x).startswith('Stopped. What was done is kept.') for x in said), said
        assert card is None or c.execute('select count(*) from public.kalmex_chat_approvals where conversation_id = %s '
                                         "and status = 'pending'", (chat,)).fetchone() == (0,)
        assert gone() in (200, 204)


def test_one_old_work_that_can_not_end_leaves_the_others_alone(t):
    with db(t['s']) as c:
        bad, good = running_item(c, t)[0], running_item(c, {**t, 'owner_chat': new_chat(t['s'], t['owner'], t['ws'])})[0]
        with c.transaction():
            c.execute('set local session_replication_role = replica')
            c.execute("update public.kalmex_work_items set state = 'paused' where id = any(%s::uuid[])", ([bad, good],))
        c.execute(f"""create function pg_temp.no() returns trigger language plpgsql as $$ begin
            if new.id = '{bad}' and new.state = 'stopped' then raise exception 'no'; end if; return new; end $$""")
        c.execute('create trigger zz_no before update on public.kalmex_work_items for each row execute function pg_temp.no()')
        try:
            tick()
        finally:
            c.execute('drop trigger zz_no on public.kalmex_work_items')
        assert (row(c, bad)['state'], row(c, good)['state']) == ('paused', 'stopped')
        tick()
        assert row(c, bad)['state'] == 'stopped'


def test_nobody_but_the_server_may_end_old_work(t):
    import psycopg
    with db(t['s']) as c, pytest.raises(psycopg.errors.InsufficientPrivilege), c.transaction():
        c.execute('set local role authenticated')
        c.execute('select public.kalmex_old_work_end()')


def test_the_worker_starts_it():
    from services.background import chat_upkeep, worker
    started = []

    async def go():
        async def noted(name, fn):
            started.append((name, fn))
        real, worker.supervised_loop = worker.supervised_loop, noted
        try:
            await asyncio.gather(*await worker.Worker.start_platform(None))
        finally:
            worker.supervised_loop = real
    asyncio.run(go())
    assert (chat_upkeep.KEY, chat_upkeep.run) in started
