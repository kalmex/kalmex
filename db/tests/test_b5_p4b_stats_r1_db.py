"""S18 - B5, piece P4b, fix round 1 on the real database: the stats read only what the range needs
(H1), the edges the first round's tests missed (M3: one-request cells, the date window of a +14 and a -12 business,
the mean cost over requests that have a cost), and dates the database cannot use (L2). Rows are planted as the database
owner in a transaction that is rolled back (db/tests/b5_p4b_plant.py). Fakes only: no model, provider or network.
"""
from __future__ import annotations

import pytest

from db.tests import b5_p4b_plant as p
from db.tests.test_request_record import db, team  # noqa: F401

READS = "select coalesce(seq_scan, 0), coalesce(seq_tup_read, 0) + coalesce(idx_tup_fetch, 0) " \
        "from pg_stat_xact_user_tables where schemaname = 'public' and relname = %s"
TABLES = ('kalmex_usage_ledger', 'kalmex_requests', 'kalmex_chat_turns')


def test_stats_read_the_ledger_only_for_the_range_requests(team):
    """H1: a business with 3,000 requests, their turns and ledger rows before the range and 6 inside it. The call
    reads 6 ledger rows (one index lookup per request), never the business's whole ledger: no sequential scan, and
    the rows read stay under twice the range's own, while the first round read every ledger row once per request.
    The requests and turns are read through their time indexes the same way."""
    s, ws, owner = team['s'], team['ws'], team['owner']
    with db(s) as c, c.transaction(force_rollback=True):
        p.setup(c, ws)
        c.execute("insert into public.kalmex_requests (id, user_id, conversation_id, author_id, seq, message, state, outcome, "
                  "routing, timing, created_at) select gen_random_uuid(), %s, gen_random_uuid(), %s, g, 'm', 'answered', "
                  "'answer', '{\"conversation\": \"m\"}', '{\"first_words\": 1}', timestamptz '2026-06-01 00:00+00' "
                  "+ g * interval '17 minutes' from generate_series(1, 3000) g", (ws, owner.user_id))
        c.execute("insert into public.kalmex_usage_ledger (id, user_id, provider, feature, build, specialist, status, basis, "
                  "estimate_usd, cost_usd) select gen_random_uuid(), user_id, 'anthropic', 'conversation', 'turn:' || id, "
                  "'conversation', 'settled', 'measured', 0.001, 0.001 from public.kalmex_requests "
                  "where user_id = %s and created_at < '2026-07-01'", (ws,))
        c.execute("insert into public.kalmex_chat_turns (id, user_id, conversation_id, message, reply, status, metrics, "
                  "created_at, author_id) select id, user_id, conversation_id, 'm', 'r', 'done', '{}', created_at, author_id "
                  "from public.kalmex_requests where user_id = %s and created_at < '2026-07-01'", (ws,))
        for i in range(6):
            p.request(c, ws, owner.user_id, at=f'2026-10-10 1{i}:00+00', timing={'first_words': 100 * (i + 1)}, cost=0.01)
        for table in TABLES:
            c.execute(f'analyze public.{table}')
        before = {t: c.execute(READS, (t,)).fetchone() for t in TABLES}
        got = p.stats(c, owner, ws, '2026-10-08', '2026-10-14')
        after = {t: c.execute(READS, (t,)).fetchone() for t in TABLES}
    scans = {t: after[t][0] - before[t][0] for t in TABLES}
    rows = {t: after[t][1] - before[t][1] for t in TABLES}
    assert p.cell(got, 'new', None)['count'] == 6 and p.cell(got, 'new', None)['usd_total'] == pytest.approx(0.06)
    assert scans['kalmex_usage_ledger'] == 0, ('a sequential scan of the ledger', scans, rows)
    assert rows['kalmex_usage_ledger'] <= 12, ('the ledger was read beyond the range', rows)
    assert scans['kalmex_requests'] == 0 and rows['kalmex_requests'] <= 20, (scans, rows)
    assert scans['kalmex_chat_turns'] == 0 and rows['kalmex_chat_turns'] <= 20, (scans, rows)


def test_one_request_cells_show_only_count_and_cost(team):
    """M3 (plant P02): a cell of ONE request, even the caller's own, shows its count and cost and nothing else; the
    first round's tests only had cells of two."""
    s, ws, owner = team['s'], team['ws'], team['owner']
    with db(s) as c, c.transaction(force_rollback=True):
        p.setup(c, ws)
        p.request(c, ws, owner.user_id, timing={'first_words': 500, 'committed': 900, 'cold': True}, cost=0.01,
                  notes=[{'n': 1}], reason='fallback')
        got = p.stats(c, owner, ws, '2026-10-10', '2026-10-10')
    for row in (p.cell(got, 'new', None), p.cell(got, 'new', '2026-10-10'), p.cell(got, 'new', None, 'answer')):
        assert row['count'] == 1 and row['small'] is True and row['usd_total'] == pytest.approx(0.01)
        assert p.shown(row) == [], row


@pytest.mark.parametrize('zone,inside,outside', [
    # UTC+14: the local 10th runs from 10:00 UTC on the 9th to 09:59:59 UTC on the 10th
    ('Pacific/Kiritimati', ('2026-10-09 10:00:00+00', '2026-10-10 09:59:59+00'),
     ('2026-10-09 09:59:59+00', '2026-10-10 10:00:00+00')),
    # UTC-12: from 12:00 UTC on the 10th to 11:59:59 UTC on the 11th
    ('Etc/GMT+12', ('2026-10-10 12:00:00+00', '2026-10-11 11:59:59+00'),
     ('2026-10-10 11:59:59+00', '2026-10-11 12:00:00+00')),
])
def test_the_date_window_holds_the_first_and_last_second_of_every_zone(team, zone, inside, outside):
    """M3 (plant P09): the UTC window the indexes read must hold the whole local range of a +14 and a -12 business:
    its first and last second count, one second outside does not, in both flows."""
    s, ws, owner = team['s'], team['ws'], team['owner']
    with db(s) as c, c.transaction(force_rollback=True):
        p.setup(c, ws, zone)
        for at in inside + outside:
            p.request(c, ws, owner.user_id, at=at)
            p.turn(c, ws, owner.user_id, at=at, metrics={'total_ms': 10})
        got = p.stats(c, owner, ws, '2026-10-10', '2026-10-10')
    assert p.cell(got, 'new', None)['count'] == 2
    assert p.cell(got, 'old', None)['count'] == 2


def test_mean_cost_is_over_the_requests_that_have_a_cost(team):
    """M3 (plant P10): usd_mean divides by the requests with a settled or expired ledger row, not by every request."""
    s, ws, owner = team['s'], team['ws'], team['owner']
    with db(s) as c, c.transaction(force_rollback=True):
        p.setup(c, ws)
        for i in range(4):
            p.request(c, ws, owner.user_id, cost=0.01 * (i + 1))
        for _ in range(6):
            p.request(c, ws, owner.user_id)
        got = p.stats(c, owner, ws, '2026-10-10', '2026-10-10')
    row = p.cell(got, 'new', None)
    assert row['count'] == 10 and row['usd_total'] == pytest.approx(0.10)
    assert row['usd_mean'] == pytest.approx(0.025)


@pytest.mark.parametrize('day_from,day_to', [
    ('infinity', 'infinity'), ('-infinity', '2026-10-10'), ('2026-10-10', 'infinity'),
    ('5874897-12-30', '5874897-12-31'), ('4713-01-01 BC', '4713-01-02 BC'), ('0001-12-31 BC', '0001-01-01'),
])
def test_dates_the_database_cannot_use_are_a_bad_range(team, day_from, day_to):
    """L2: infinite and out-of-range dates are refused with 22023 (the route's 422), never 22008 (a 500)."""
    s, ws, owner = team['s'], team['ws'], team['owner']
    with db(s) as c, c.transaction(force_rollback=True):
        assert p.refusal(lambda: p.stats(c, owner, ws, day_from, day_to)) == ('22023', 'bad range')


def test_the_first_and_last_dates_still_answer(team):
    """L2: the bounds themselves are dates like any other (an empty answer)."""
    s, ws, owner = team['s'], team['ws'], team['owner']
    with db(s) as c, c.transaction(force_rollback=True):
        for day in ('0001-01-01', '9999-12-31'):
            got = p.stats(c, owner, ws, day, day)
            assert [r['count'] for r in got['rows']] == [0, 0]
