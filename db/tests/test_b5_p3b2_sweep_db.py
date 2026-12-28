"""The work sweep waits for nothing after its rows (CONTRACT 18.108 point 1, B5-P3B-2 round 4b).

A database built with every migration in the real order. Fakes only: the real database functions; no provider, no
model, no network. The sweep runs as the worker's platform service runs it (no business named).

  W1  an item whose chat's lock, request or work lease another session holds is skipped WHOLE by the sweep (no write
      on it, no event in its chat, no settle of its reservation), and the next run sweeps it
  W2  on a database nobody holds anything of, the sweep's money and work results are those of its body before 18.108
      (the same seeded data, both bodies, one after the other inside one transaction): ledger rows, reservations,
      the item, its lease and the chat's events
"""
from __future__ import annotations

import json
import re
import uuid

import psycopg

from db.tests.test_b4_fix1_db import CALL, lapse as lapse_work
from db.tests.test_b4_fix3_db import short_running
from db.tests.test_b4_planner_db import inputs
from db.tests.test_b5_p3a_db import team  # noqa: F401
from db.tests.test_b5_p5_merge_db import t5  # noqa: F401
from db.tests.test_request_record import call, db

TIME = re.compile(r'(_at|until|token|^id$|created|updated|seconds)', re.I)


def sweep(c, fn='kalmex_work_sweep'):
    return c.execute(f'select public.{fn}()').fetchone()[0]


def leaked(c, t):
    """A running inline item with one open paid call whose engine is gone (its lease ran out): (wid, rid, chat)."""
    wid, rid, lease = short_running(c, t, 'quick')
    with c.transaction():
        call(c, 'kalmex_work_reserve', t['ws'], wid, lease, str(uuid.uuid4()), {**CALL, 'inputs': inputs()})
    lapse_work(c, wid)
    cid = c.execute('select conversation_id from public.kalmex_work_items where id = %s', (wid,)).fetchone()[0]
    return wid, rid, str(cid)


def _clean(row: dict) -> dict:
    return {k: v for k, v in row.items() if not TIME.search(k)}


def picture(c, ws, wid, cid, since):
    """What the sweep wrote for this item, without times and tokens."""
    rows = lambda sql, *a: sorted(json.dumps(_clean(r[0]), sort_keys=True, default=str)  # noqa: E731
                                  for r in c.execute(sql, a).fetchall())
    return {
        'item': rows('select to_jsonb(w) from public.kalmex_work_items w where w.id = %s', wid),
        'reservations': rows('select to_jsonb(r) from kalmex_private.work_reservations r where r.work_item_id = %s', wid),
        'ledger': rows('select to_jsonb(u) from public.kalmex_usage_ledger u where u.user_id = %s', ws),
        'lease': rows("select to_jsonb(l) from kalmex_private.leases l where l.subject = 'work' and l.subject_id = %s",
                      wid),
        'events': [r[0] for r in c.execute('select type from public.kalmex_request_events where conversation_id = %s '
                                           'and seq > %s order by seq', (cid, since)).fetchall()],
    }


def last_seq(c, cid):
    return c.execute('select coalesce(max(seq), 0) from public.kalmex_request_events where conversation_id = %s',
                     (cid,)).fetchone()[0]


def test_w1_a_held_chat_request_or_lease_leaves_the_item_whole_for_the_next_run(t5):
    t = t5
    holds = {
        'chat': lambda h, wid, rid, cid: h.execute('select pg_advisory_xact_lock(hashtextextended(%s::text, 0))',
                                                   (cid,)),
        'request': lambda h, wid, rid, cid: h.execute('select 1 from public.kalmex_requests where id = %s for update',
                                                      (rid,)),
        'lease': lambda h, wid, rid, cid: h.execute("select 1 from kalmex_private.leases where subject = 'work' "
                                                    'and subject_id = %s for update', (wid,)),
    }
    with db(t['s']) as c:
        for name, hold in holds.items():
            wid, rid, cid = leaked(c, t)
            since = last_seq(c, cid)
            before = picture(c, t['ws'], wid, cid, since)
            holder = psycopg.connect(t['s'].stack.dsn())
            try:
                hold(holder, wid, rid, cid)
                with db(t['s']) as s2:
                    s2.execute("set lock_timeout = '5s'")
                    got = sweep(s2)                         # never waits for what the holder has
                assert all(str(x['work_item_id']) != wid for x in got.get('items') or []), (name, got)
                assert picture(c, t['ws'], wid, cid, since) == before, f'{name}: the sweep wrote part of the item'
            finally:
                holder.rollback()
                holder.close()
            sweep(c)                                        # the next run takes it
            after = picture(c, t['ws'], wid, cid, since)
            assert after['item'] != before['item'] and after['reservations'] != before['reservations'], name
            assert after['events'], name


def _before_body(c) -> str:
    """The 0-argument sweep's body before CONTRACT 18.108, made from its body now by taking out exactly what 18.108
    added (its comment lines, the skip of the request, the skip of the lease, the try of the chat's lock)."""
    src = c.execute("select pg_get_functiondef('public.kalmex_work_sweep()'::regprocedure)").fetchone()[0]
    out = []
    lines = src.split('\n')
    i = 0
    while i < len(lines):
        ln = lines[i]
        if 'CONTRACT 18.108' in ln or ln.strip().startswith('-- for: anything held elsewhere'):
            i += 1
            continue
        if ln.strip().startswith('continue when not pg_try_advisory_xact_lock(hashtextextended('):
            i += 1
            continue
        if ln.strip() == 'continue when not found;':
            i += 1
            continue
        if ln.strip().startswith('continue when not found and exists (select 1 from kalmex_private.leases'):
            i += 2
            continue
        ln = ln.replace("where z.id = w.request_id for no key update skip locked;",
                        "where z.id = w.request_id for no key update;")
        if ln.rstrip().endswith("lz.subject = 'work' and lz.subject_id = w.id") and lines[i + 1].strip() == \
                'for update skip locked;':
            ln = ln.rstrip() + ' for update;'
            i += 1
        out.append(ln)
        i += 1
    text = '\n'.join(out).replace('public.kalmex_work_sweep()', 'public.zz_sweep_before_18108()', 1)
    assert 'pg_try_advisory_xact_lock(hashtextextended(w.' not in text and '18.108' not in text
    return text


def test_w2_on_an_unlocked_database_the_sweep_writes_what_it_wrote_before(t5):
    t = t5
    with db(t['s']) as c:
        c.execute(_before_body(c))
        try:
            wid, rid, cid = leaked(c, t)
            since = last_seq(c, cid)
            got = {}
            for fn in ('zz_sweep_before_18108', 'kalmex_work_sweep'):
                with c.transaction(force_rollback=True):
                    out = sweep(c, fn)
                    got[fn] = (picture(c, t['ws'], wid, cid, since),
                               sorted(json.dumps({k: v for k, v in x.items() if k != 'token'}, sort_keys=True)
                                      for x in out.get('items') or []))
            old, new = got['zz_sweep_before_18108'], got['kalmex_work_sweep']
            assert old[0]['reservations'] != picture(c, t['ws'], wid, cid, since)['reservations'], 'the call was settled'
            assert new == old
        finally:
            c.execute('drop function if exists public.zz_sweep_before_18108()')
