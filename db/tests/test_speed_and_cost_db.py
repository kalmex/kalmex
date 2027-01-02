"""The figures of Settings > Speed and cost on the real database: on planted messages, whose numbers stand beside them, and on messages
that the program itself answered (the AI is a script), held against their rows by hand."""
from __future__ import annotations

import json
import re

import pytest

from db.tests import stats_rows as p
from db.tests.test_mind_db import a_new_minute as a_new_minute, chat, say, sql, world as world  # noqa: PLC0414
from db.tests.test_request_record import db, rest, team  # noqa: F401
from db.tools import final_schema
from services.brain.stats import check

ZONE = 'Pacific/Kiritimati'            # UTC+14: 11:00 UTC on the 10th is the 11th there
DAY, WHOLE = '2026-11-11', ('2026-11-01', '2026-11-30')


def plant(c, ws, author, cid):
    """Seven messages on one day of the business, two on the next day, one alone on another; and three that do not count."""
    p.setup(c, ws, ZONE)
    at = '2026-11-10 11:00+00'
    made = [p.request(c, ws, author, cid=cid, at=at, first=first, complete=first + 400, notes=[{'n': 1}] if n == 0 else [], cost=0.01 * (n + 1),
                      reason='fallback' if n == 3 else 'conversation_fixed') for n, first in enumerate((500, 700, 900, 1100))]
    made += [p.request(c, ws, author, cid=cid, at=at, outcome='ask', first=600, complete=800) for _ in range(2)]
    made.append(p.request(c, ws, author, cid=cid, at=at, outcome='failed'))
    made.append(p.request(c, ws, author, cid=cid, at='2026-11-11 10:30+00', first=800, complete=2000))                    # the 12th there
    made.append(p.request(c, ws, author, cid=cid, at='2026-11-11 10:30+00', outcome='failed'))
    made.append(p.request(c, ws, author, cid=cid, at='2026-11-20 09:00+00', outcome='ask', first=650, complete=700, cost=0.5))
    p.request(c, ws, author, cid=cid, at=at, outcome='received')                                 # still being answered
    p.request(c, ws, author, cid=cid, at=at, origin='schedule', first=1, complete=1)             # the report of a job
    p.request(c, ws, author, cid=cid, at='2026-12-20 09:00+00', first=9, complete=9)             # another month
    return made


def test_each_figure_is_the_one_of_its_rows(team):
    s, ws, owner = team['s'], team['ws'], team['owner']
    with db(s) as c, c.transaction(force_rollback=True):
        made = plant(c, ws, owner.user_id, team['owner_chat'])
        got = p.stats(c, owner, ws, *WHOLE)
        empty = p.stats(c, owner, ws, '2026-10-01', '2026-10-02')
        admin = p.stats(c, team['admin'], ws, *WHOLE)
    assert check(got) == got and check(empty) == empty
    assert [p.cell(admin, *of) for of in ((None,), (DAY, 'answer'))] == [p.cell(got, *of) for of in ((None,), (DAY, 'answer'))]
    nothing = {'day': None, 'outcome': 'all', 'small': False, **dict.fromkeys(p.KEYS), 'count': 0}
    assert empty == {'from': '2026-10-01', 'to': '2026-10-02', 'rows': [nothing]}
    assert p.cell(got, DAY, 'answer') == {
        'day': DAY, 'outcome': 'answer', 'small': False, 'count': 4, 'first_words_ms_p50': 700, 'first_words_ms_p90': 1100,
        'complete_ms_p50': 1100, 'complete_ms_p90': 1500, 'fallback_share': 0.25, 'failed_share': 0, 'note_share': 0.25,
        'usd_total': 0.1, 'usd_mean': 0.025}
    day = p.cell(got, DAY)
    assert day['count'] == 7 and day['failed_share'] == 0.1429 and day['note_share'] == 0.1667, 'the failed one counts and has no answer'
    assert (day['first_words_ms_p50'], day['complete_ms_p50']) == (600, 900)
    asks = p.cell(got, DAY, 'ask')
    assert (asks['count'], asks['small'], asks['usd_total'], p.shown(asks)) == (2, True, None, [])
    alone = p.cell(got, '2026-11-20', 'ask')
    assert (alone['count'], alone['small'], alone['usd_total'], p.shown(alone)) == (1, True, 0.5, [])
    assert p.cell(got, '2026-11-12')['count'] == 2
    whole = p.cell(got, None)
    assert whole['count'] == 10 and whole['usd_total'] == 0.6 and whole['usd_mean'] == 0.12 and whole['failed_share'] == 0.2
    days = [r['day'] for r in got['rows']]
    assert days == sorted(days, key=lambda d: d or ''), 'the whole range, then day after day'
    text = json.dumps(got)
    assert not [x for x in ('PLANT-9', *made) if x in text]
    assert all(re.fullmatch(r'\d{4}-\d\d-\d\d|all|answer|ask', v) for r in got['rows'] for v in r.values() if isinstance(v, str))


def test_what_the_program_writes_is_what_the_page_shows(world):
    """Messages through the real chat: three answers, one with a note, a question, one that failed."""
    w = world
    sql(w, 'delete from public.kalmex_usage_ledger where user_id = %s', w['ws'])
    cid = chat(w)
    w['ai'].wait = 0.1                            # between two pieces of a text: complete comes after the first word
    say(w, cid, 'Hello', 'Good morning.')
    say(w, cid, 'What do I have to do?', [('get_tasks', {})], 'Nothing today.')
    say(w, cid, 'Where do I see my costs?', [('open_page', {'page': 'usage'})], 'Here they are.')
    say(w, cid, 'Plan my day', [('ask_choices', {'questions': [{'question': 'When do you start?', 'options': ['8', '9']}]})], 'One thing first.')
    w['ai'].lines.extend(RuntimeError('gone') for _ in range(8))
    say(w, cid, 'And now?')
    w['ai'].lines.clear()
    w['ai'].wait = 0.0
    rows = sql(w, "select r.state, r.outcome, (r.routing ->> 'first_word_ms')::int, (r.timing ->> 'committed')::int, "
                  "coalesce(jsonb_array_length(a.notes), 0) > 0, r.routing ->> 'reason', (select sum(l.cost_usd) from kalmex_usage_ledger l "
                  "where l.build = 'turn:' || r.id and l.status in ('settled', 'expired')) "
                  'from kalmex_requests r left join kalmex_request_answers a on a.request_id = r.id where r.user_id = %s', w['ws'])
    assert sorted((state, outcome) for state, outcome, *_ in rows) == [
        ('answered', 'answer'), ('answered', 'answer'), ('answered', 'answer'), ('answered', 'ask'), ('failed', None)]
    today, = sql(w, "select kalmex_private.local_day(now(), kalmex_private.workspace_zone(%s))::text", w['ws'])
    got = w['api'].get('/brain/v2/stats', headers=w['h'], params={'from': today[0], 'to': today[0]}).json()
    first, complete = (sorted(r[n] for r in rows if r[n] is not None) for n in (2, 3))
    costs = [float(r[6]) for r in rows if r[6] is not None]
    assert len(first) == 4 and len(complete) == 4 and len(costs) >= 4
    assert all(r[3] - r[2] >= 100 for r in rows if r[2] is not None), 'the first word comes before the last'
    nth = lambda values, share: values[-(-len(values) * share // 100) - 1]                       # noqa: E731 - the measured value, never one between
    assert p.cell(got, None) == {
        'day': None, 'outcome': 'all', 'small': False, 'count': 5, 'first_words_ms_p50': nth(first, 50), 'first_words_ms_p90': nth(first, 90),
        'complete_ms_p50': nth(complete, 50), 'complete_ms_p90': nth(complete, 90),
        'fallback_share': sum(r[5] == 'fallback' for r in rows) / 5, 'failed_share': 0.2, 'note_share': sum(r[4] for r in rows) / 4,
        'usd_total': pytest.approx(sum(costs)), 'usd_mean': pytest.approx(sum(costs) / len(costs), abs=1e-6)}
    assert p.cell(got, None, 'answer')['count'] == 3 and p.cell(got, today[0], 'ask')['count'] == 1


PLANTS = [
    ('role', 'if not kalmex_private.sees_business_totals(p_user)', 'if false'),
    ('small', 'n < v_small small', 'n < 2 small'),
    ('median', 'percentile_disc(array[.5, .9])', 'percentile_disc(array[.9, .9])'),
    ('day', 'local_day(r.created_at, v_zone) d', 'local_day(r.created_at, v_zone) + 1 d'),
    ('cost', 'sum(l.cost_usd) cost', 'sum(l.cost_usd) * 2 cost'),
    ('mean', 'avg(cost) mean', 'sum(cost) mean'),
    ('failed', "r.state in ('answered', 'failed')", "r.state = 'answered'"),
    ('job', "r.origin <> 'schedule'", 'true'),
    ('missing', "then (r.routing -> 'first_word_ms')::float8 end", "then (r.routing -> 'first_word_ms')::float8 else 0 end"),
]


@pytest.mark.parametrize('name, original, wrong', PLANTS, ids=[x[0] for x in PLANTS])
def test_a_mistake_planted_in_the_function_is_seen(team, name, original, wrong):
    s, ws = team['s'], team['ws']
    with db(s) as c, c.transaction(force_rollback=True):
        plant(c, ws, team['member'].user_id, team['member_chat'])
        right = p.stats(c, team['owner'], ws, *WHOLE)
        assert p.refusal(lambda: p.stats(c, team['member'], ws, *WHOLE))[0] == '42501'
        source = final_schema.function('kalmex_private.kalmex_brain_stats').replace('CREATE FUNCTION', 'create or replace function', 1)
        assert original in source, name
        c.execute(source.replace(original, wrong))
        if name == 'role':
            assert p.refusal(lambda: p.stats(c, team['member'], ws, *WHOLE)) is None
        else:
            assert p.stats(c, team['owner'], ws, *WHOLE) != right, name


def test_only_charges_of_this_business_that_are_settled_count(team):
    s, ws = team['s'], team['ws']
    with db(s) as c, c.transaction(force_rollback=True):
        rid = plant(c, ws, team['member'].user_id, team['member_chat'])[0]
        before = p.cell(p.stats(c, team['owner'], ws, *WHOLE), None)['usd_total']
        for business, status, cost in ((ws, 'reserved', 99), (ws, 'expired', 0.005), (team['other_ws'], 'settled', 77)):
            p.charge(c, business, rid, cost, status)
        assert p.cell(p.stats(c, team['owner'], ws, *WHOLE), None)['usd_total'] - before == pytest.approx(0.005)
        for day_from, day_to in ((None, '2026-11-30'), ('2026-11-30', '2026-11-01'), ('2026-08-01', '2026-11-30'), ('-infinity', 'infinity')):
            assert p.refusal(lambda: p.stats(c, team['owner'], ws, day_from, day_to))[0] == '22023'  # noqa: B023


def test_who_gets_them_through_the_data_api(team):
    s, ws = team['s'], team['ws']
    payload = {'p_user': ws, 'p_from': WHOLE[0], 'p_to': WHOLE[1]}
    for who, status in (('owner', 200), ('admin', 200), ('member', 403), ('other', 403)):
        answer = rest(s, team[who], ws, 'rpc/kalmex_brain_stats', 'POST', json=payload)
        assert answer.status_code == status and ('rows' in answer.json()) is (status == 200), (who, answer.text)
