"""What the tenant-key trigger costs.

The trigger refuses an UPDATE that moves a row to another business. Its first version turned both whole rows
into JSON on every update of every business table: 5,000 rows that each hold a list of 768 numbers
updated nine times slower. Now the trigger's WHEN clause compares the one column, and its function runs only to
refuse. Measured here on the same rows, alternating with and without the trigger (nine times each, the
median), and the refusal still holds.
"""
from __future__ import annotations

import json
import random
import statistics
import time
import uuid

import psycopg


ROWS = 5000


def test_the_tenant_key_trigger_costs_an_update_almost_nothing(new_db):
    from db import migrate
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=lambda *_: None)
    rng = random.Random(11)
    with psycopg.connect(dsn, autocommit=True) as c:
        ws, other = (str(uuid.uuid4()) for _ in range(2))
        for w in (ws, other):
            c.execute("insert into auth.users (id) values (%s) on conflict do nothing", (w,))
            c.execute("insert into public.workspaces (id, name) values (%s, 'cost') on conflict do nothing", (w,))
        with c.cursor() as cur:
            with cur.copy('copy public.kalmex_jobs (id, user_id, kind, request, result) from stdin') as cp:
                for i in range(ROWS):
                    numbers = json.dumps({'numbers': [round(rng.random(), 5) for _ in range(768)]})
                    cp.write_row((str(uuid.uuid4()), ws, 'cost', f'question {i}', numbers))
        c.execute('analyze public.kalmex_jobs')
        trigger = c.execute("select pg_get_triggerdef(oid) from pg_trigger "
                            "where tgrelid = 'public.kalmex_jobs'::regclass and tgname = 'kalmex_keep_tenant_key'").fetchone()[0]

        def one_update(n):
            t0 = time.perf_counter()
            c.execute('update public.kalmex_jobs set request = request || %s where user_id = %s', (f' {n}', ws))
            return time.perf_counter() - t0
        with_trigger, without = [], []
        one_update(0)                                       # warm the cache
        for n in range(9):
            with_trigger.append(one_update(n + 1))
            c.execute('alter table public.kalmex_jobs disable trigger kalmex_keep_tenant_key')
            without.append(one_update(n + 100))
            c.execute('alter table public.kalmex_jobs enable trigger kalmex_keep_tenant_key')
        refused = False
        try:
            c.execute('update public.kalmex_jobs set user_id = %s where id = '
                      '(select id from public.kalmex_jobs where user_id = %s limit 1)', (other, ws))
        except psycopg.Error as exc:
            refused = 'cannot move to another business' in str(exc)
    med_with, med_without = statistics.median(with_trigger), statistics.median(without)
    report = {'rows': ROWS, 'numbers_in_a_row': 768, 'trigger': trigger,
              'seconds_with_the_trigger': [round(x, 3) for x in with_trigger],
              'seconds_without': [round(x, 3) for x in without],
              'median_with': round(med_with, 3), 'median_without': round(med_without, 3),
              'extra_percent': round(100 * (med_with - med_without) / med_without, 1),
              'a_move_to_another_business_refused': refused}
    assert 'WHEN' in trigger.upper(), trigger
    assert refused, report
    assert med_with <= med_without * 1.2, report
