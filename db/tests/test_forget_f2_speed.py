"""FORGET-F2 acceptance 13 (design O3): a forget on a business of 10,000 requests, local, whole path through the route
(begin, scan over every request, hide, finish). Runs only when asked: KALMEX_FORGET_SPEED=1 (quiet machine); writes
KALMEX_FORGET_SPEED_OUT (JSON) with p50, p90, the hidden counts and the wrongly hidden counts of the planted set."""
import json
import os
import random
import statistics
import time
import uuid
from pathlib import Path

import pytest

from db.tests.test_chat_lock_order_db import _f1_answer, _f1_hidden, _f1_remember, roomy, stater_may_erase  # noqa: F401
from db.tests.test_b5_p5_merge_db import t5  # noqa: F401
from db.tests.test_request_record import db, new_chat, team  # noqa: F401

pytestmark = pytest.mark.skipif(os.environ.get('KALMEX_FORGET_SPEED') != '1', reason='speed run only when asked')
N = int(os.environ.get('KALMEX_FORGET_SPEED_N', '10000'))
RUNS = int(os.environ.get('KALMEX_FORGET_SPEED_RUNS', '10'))
WORDS = ('order supplier delivery invoice meeting customer price quote tender shipment payment schedule report budget '
         'contract warranty pickup oven kitchen freezer menu staff shift roster holiday weekend morning evening call '
         'email draft review approve reject urgent normal pallet carton label barcode stock count audit refund credit '
         'tax vat salary bonus lease rent repair service inspection permit license').split()


def text(rng, plant=None):
    parts = [rng.choice(WORDS) for _ in range(rng.randint(25, 70))]
    for _ in range(rng.randint(0, 3)):
        parts.insert(rng.randrange(len(parts)), rng.choice(['on March 12', 'at 4:30 PM', 'for 450 USD', '15%', 'order #' + str(rng.randint(1000, 9999)),
                                                           'January 5-9', '12 units']))
    if plant:
        parts.insert(rng.randrange(len(parts)), plant)
    return ' '.join(parts).capitalize() + '.'


@pytest.mark.usefixtures('stater_may_erase')
def test_forget_speed_on_a_big_business(roomy):
    t = roomy
    s, ws, owner, member = t['s'], t['ws'], t['owner'], t['member']
    rng = random.Random(7)
    chats = [new_chat(s, owner, ws) for _ in range(max(10, N // 100))]
    begin_time = time.time()
    with db(s) as c:
        for i in range(N):
            _f1_answer(c, t, owner, chats[i % len(chats)], text(rng), text(rng))
    seeded = time.time() - begin_time
    times, hidden_counts, wrong = [], [], []
    for run in range(RUNS):
        tag = 'zq' + uuid.uuid4().hex[:8].translate(str.maketrans('0123456789', 'ghijklmnop'))
        m_chat = new_chat(s, member, ws)
        with db(s) as c:
            src = _f1_answer(c, t, member, m_chat, f'Remember the code {tag}', 'Noted.')
            fid = _f1_remember(c, t, member, src, tag, label=f'Code {tag}', value=tag)
            right = [_f1_answer(c, t, owner, chats[k], text(rng, tag), text(rng, tag)) for k in range(3)]
            lookalike = [_f1_answer(c, t, owner, chats[k], text(rng), text(rng)) for k in range(3)]
        started = time.perf_counter()
        r = s.call('POST', f'/facts/{fid}/erase', member.token, ws)
        times.append(time.perf_counter() - started)
        assert r.status_code == 200, r.text
        with db(s) as c:
            got = c.execute('select count(*) from kalmex_private.model_hidden h join kalmex_private.forgets f on f.id = h.forget_id '
                            "where f.user_id = %s and h.rule in ('R3', 'R4') and f.roots @> array[%s::uuid]", (ws, fid)).fetchone()[0]
            hidden_counts.append(got)
            assert all(_f1_hidden(c, t, x) for x in right), 'the requests that state it are hidden'
            wrong.append(sum(_f1_hidden(c, t, x) for x in lookalike))
    times.sort()
    out = {'requests': N, 'runs': RUNS, 'seed_seconds': round(seeded, 1), 'p50_s': round(statistics.median(times), 3),
           'p90_s': round(times[min(len(times) - 1, int(0.9 * len(times)))], 3), 'max_s': round(times[-1], 3),
           'hidden_per_forget_R3_R4': hidden_counts, 'wrongly_hidden_per_forget_of_3_lookalikes': wrong,
           'all_s': [round(x, 3) for x in times]}
    if os.environ.get('KALMEX_FORGET_SPEED_OUT'):
        Path(os.environ['KALMEX_FORGET_SPEED_OUT']).write_text(json.dumps(out, indent=1), encoding='utf-8')
    print(json.dumps(out))
    assert out['p90_s'] <= 5.0
