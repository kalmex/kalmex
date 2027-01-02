"""What the worker closes by itself every half minute (services/background/chat_upkeep.py): a message whose server
died."""
from __future__ import annotations

import asyncio
import uuid

import pytest

from db.tests.test_begin_trip_db import lapse as writer_gone
from db.tests.test_begin_trip_db import trip
from db.tests.test_chat_remember_db import new_chat, w  # noqa: F401
from db.tests.test_facts_isolation import db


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


def test_nobody_but_the_server_may_run_the_round(t):
    import psycopg
    with db(t['s']) as c, pytest.raises(psycopg.errors.InsufficientPrivilege), c.transaction():
        c.execute('set local role authenticated')
        c.execute('select public.kalmex_work_sweep_v2(true, true)')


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
