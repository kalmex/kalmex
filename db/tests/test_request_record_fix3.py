"""B3 fix round 3 on the database (the independent check of 15 Nov: Y2 and item 2's second half), with the test site's
grants (the `team` of test_request_record.py).

  writer rule     a replayed begin of a request still waiting for its words says who writes it: `alive` (its writer
                  saved since it took the request, within 12 s), `pending` (taken less than 3 s ago, no save yet: send
                  again) or `yours` (nobody saved: the caller takes it over and starts the one writer); a new begin is
                  `yours`; an answered request has no writer to take
  replay race     two replays of the same stored message at once, in two connections: one takes it, the other is
                  told `pending` (the chat's lock orders them); the one answer stays one
  working         the server's own role cannot move a request to working without its work item (only the record's
                  delegate outcome, which writes both in one transaction)
"""
from __future__ import annotations

import threading
import uuid

import psycopg
import pytest

from db.tests.test_request_record import as_person, begin, call, db, delegate, new_chat, team  # noqa: F401


def _age(c, rid, *, writer=None, live=None):
    sets = []
    if writer is not None:
        sets.append(f"writer_at = now() - interval '{writer} seconds'")
    if live is not None:
        sets.append(f"live_at = now() - interval '{live} seconds'")
    c.execute(f"update public.kalmex_requests set {', '.join(sets)} where id = %s", (rid,))


def test_a_replayed_begin_says_whether_its_writer_lives_and_takes_over_a_request_nobody_writes(team):
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        rid, got = begin(c, owner, ws, cid, 'Find the solar tenders')
        assert got['writer'] == 'yours' and not got.get('replay')
        # at once again: the writer the first begin started may not have saved yet
        assert begin(c, owner, ws, cid, 'Find the solar tenders', rid)[1]['writer'] == 'pending'
        # its first save: alive, whatever came before
        with as_person(c, owner, ws):
            call(c, 'kalmex_request_live', ws, rid, 'answer', '', 'conversation')
        again = begin(c, owner, ws, cid, 'Find the solar tenders', rid)[1]
        assert again['replay'] is True and again['writer'] == 'alive' and again['state'] == 'received'
        # its saves stopped 13 s ago: gone, the replay takes it over (once)
        _age(c, rid, writer=60, live=13)
        took = begin(c, owner, ws, cid, 'Find the solar tenders', rid)[1]
        assert took['writer'] == 'yours'
        assert c.execute("select writer_at > now() - interval '2 seconds' from public.kalmex_requests where id = %s",
                         (rid,)).fetchone()[0]
        assert begin(c, owner, ws, cid, 'Find the solar tenders', rid)[1]['writer'] == 'pending'
        # the lost reply: stored 4 s ago, no writer ever saved
        lost, _ = begin(c, owner, ws, cid, 'A message whose reply was lost')
        _age(c, lost, writer=4)
        assert begin(c, owner, ws, cid, 'A message whose reply was lost', lost)[1]['writer'] == 'yours'
        # an answered request has no writer to take: the replay only says its state
        with as_person(c, owner, ws):
            call(c, 'kalmex_request_outcome', ws, lost, {'outcome': 'answer', 'answer': {'text': 'Done.'}})
        done = begin(c, owner, ws, cid, 'A message whose reply was lost', lost)[1]
        assert done['state'] == 'answered' and done['writer'] is None


def test_two_replays_at_once_one_takes_the_request_and_the_other_is_asked_again(team):
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        rid, _ = begin(c, owner, ws, cid, 'Stored, reply lost')
        _age(c, rid, writer=10)
    for _ in range(5):                                          # five rounds, a fresh race each
        gate, got = threading.Barrier(2), []

        def replay():
            with db(s) as c:
                gate.wait(10)
                got.append(begin(c, owner, ws, cid, 'Stored, reply lost', rid)[1]['writer'])
        threads = [threading.Thread(target=replay) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        assert sorted(got) == ['pending', 'yours'], got
        with db(s) as c:
            _age(c, rid, writer=10)
    # whoever takes it, the request still gets one answer: two writers racing the answer store it once
    with db(s) as c:
        results = []

        def answer(n):
            with db(s) as c2:
                try:
                    with as_person(c2, owner, ws):
                        results.append(call(c2, 'kalmex_request_answer', ws, rid, {'kind': 'answer',
                                                                                  'text': f'Answer {n}.'}))
                except psycopg.Error as exc:
                    results.append(type(exc).__name__)
        threads = [threading.Thread(target=answer, args=(n,)) for n in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        assert c.execute('select count(*) from public.kalmex_request_answers where request_id = %s',
                         (rid,)).fetchone()[0] == 1
        assert c.execute("select count(*) from public.kalmex_request_events where request_id = %s "
                         "and type = 'answer.committed'", (rid,)).fetchone()[0] == 1


def test_the_servers_role_cannot_move_a_request_to_working_without_its_work_item(team):
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        rid, _ = begin(c, owner, ws, cid, 'Do the research')
        with pytest.raises(psycopg.errors.CheckViolation, match='working only with its work item'):
            with c.transaction():
                c.execute('set local role service_role')
                c.execute("update public.kalmex_requests set state = 'working', outcome = 'delegate' where id = %s",
                          (rid,))
        assert c.execute('select state from public.kalmex_requests where id = %s', (rid,)).fetchone()[0] == 'received'
        # the record's delegate writes the item and the state in one transaction: allowed
        out = delegate(c, owner, ws, rid, 'Research work')
        assert out['state'] == 'working' and out['work_item_id']
