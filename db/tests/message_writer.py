"""A message whose answer is being written, for the database tests: taken up by its writer, silent for a while, closed by the
worker's round, and the ledger row of its paid call. Not a test file."""
from __future__ import annotations

import uuid

import pytest

from db.tests.test_begin_trip_db import _as, trip
from db.tests.test_request_record import new_chat


@pytest.fixture(scope='module')
def t5(team):
    """The business of test_begin_trip_db with a chat of its owner, and the other business in the same shape as `o`."""
    t = {**team, 'owner_chat': new_chat(team['s'], team['owner'], team['ws'])}
    t['o'] = {**t, 'ws': team['other_ws'], 'owner': team['other'],
              'owner_chat': new_chat(team['s'], team['other'], team['other_ws'])}
    return t


def role_request(c, t, cid=None, message=None):
    """A message its writer holds: the begin trip took it. (rid, lease, cid, message)."""
    cid = cid or new_chat(t['s'], t['owner'], t['ws'])
    rid, message = str(uuid.uuid4()), message or f'Message {uuid.uuid4().hex[:6]}'
    got = trip(c, t, cid, rid, usd=None, message=message)[0]
    assert got['writer'] == 'yours', got['writer']
    return rid, got['lease'], cid, message


def answer(c, t, rid, lease, text='The one answer.'):
    """The writer's answer under its lease."""
    return _as(c, t, 'kalmex_request_outcome_v4', t['ws'], rid, {'outcome': 'answer', 'answer': {'text': text}}, lease)


def req(c, rid):
    return c.execute('select state, live_text, outcome, failure from public.kalmex_requests where id = %s',
                     (rid,)).fetchone()


def answers(c, rid) -> list:
    return [text for text, in c.execute('select text from public.kalmex_request_answers where request_id = %s', (rid,)).fetchall()]


def age(c, rid, seconds=50):
    """Nothing was saved and no beat came for so long."""
    c.execute('update public.kalmex_requests set writer_at = now() - make_interval(secs => %s), live_at = null '
              'where id = %s', (seconds, rid))


def sweep(c) -> dict:
    """The worker's round over messages whose server stopped, as its platform service calls it (no business named)."""
    with c.transaction():
        return c.execute('select public.kalmex_work_sweep_v2(true, true)').fetchone()[0]


def ledger(c, lid):
    return c.execute('select user_id, build, status, basis, estimate_usd, cost_usd from public.kalmex_usage_ledger '
                     'where id = %s', (lid,)).fetchone()
