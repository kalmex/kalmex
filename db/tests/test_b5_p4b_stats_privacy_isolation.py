"""S18 - B5, piece P4b, fix round 1: each figure is held back by its OWN denominator (H2), the
catalog entry's claim that the stats answer holds no person or thread (M2), and one refusal for a member and an
outsider (L1). Rows are planted as the database owner in a rolled-back transaction (db/tests/b5_p4b_plant.py).
Fakes only: no model, provider or network.
"""
from __future__ import annotations

import json
import uuid

import pytest

from db.tests import b5_p4b_plant as p
from db.tests.test_request_record import db, new_chat, rest, team  # noqa: F401

pytestmark = pytest.mark.isolation
PRIVATE = {'first_words': 4321, 'committed': 9876, 'cold': True, 'recall_skipped': True, 'lookup_round': 1}


@pytest.mark.parametrize('private', [1, 2], ids=['one-private', 'two-private'])
def test_a_cell_of_eleven_shows_nothing_of_a_members_private_requests(team, private):
    """H2, the check's first leak: 11 - `private` requests of the owner's without timing and `private` requests in a
    member's private chat (timed, cold, a note, failed work, routed to the fallback). The cell is not small, yet every
    figure only the private requests decide (timings, cold, note, work, mean cost) is held back for the owner and the
    admin. The shares over all 11 requests are held back for the owner (who could take out their own) and shown to the
    admin, for whom all 11 are other people's (at least SMALL)."""
    s, ws, member = team['s'], team['ws'], team['member']
    with db(s) as c, c.transaction(force_rollback=True):
        p.setup(c, ws)
        for _ in range(11 - private):
            p.request(c, ws, team['owner'].user_id, cid=team['owner_chat'])
        for _ in range(private):
            p.request(c, ws, member.user_id, cid=team['member_chat'], outcome='delegate', state='failed',
                      timing=PRIVATE, reason='fallback', notes=[{'n': 1}], cost=0.02, work=('failed', 30))
        answers = {who: p.stats(c, team[who], ws, '2026-10-10', '2026-10-11') for who in ('owner', 'admin')}
    for who, got in answers.items():
        for day in (None, '2026-10-10'):
            row = p.cell(got, 'new', day)
            assert row['count'] == 11 and row['small'] is False
            over_all = ['stepped_rule_share', 'stepped_unsure_share', 'fallback_share', 'lookup_share',
                        'recall_skipped_share', 'failed_share']
            assert p.shown(row) == ([] if who == 'owner' else over_all), (who, day, p.shown(row))
        text = json.dumps(got)
        assert '4321' not in text and '9876' not in text, who


def test_a_group_of_three_with_two_of_the_admins_own_hides_the_third(team):
    """H2, the check's second leak: the admin's two requests (10 and 20 ms) and one member's private request
    (7777 ms, failed, fallback) on one day. The admin knows their own two values, so the cell of 3 must not show the
    member's: every figure is held back for the admin."""
    s, ws, admin, member = team['s'], team['ws'], team['admin'], team['member']
    with db(s) as c, c.transaction(force_rollback=True):
        p.setup(c, ws)
        for ms in (10, 20):
            p.request(c, ws, admin.user_id, timing={'first_words': ms, 'committed': ms})
        p.request(c, ws, member.user_id, cid=team['member_chat'], state='failed', reason='fallback',
                  timing={'first_words': 7777, 'committed': 7777})
        got = p.stats(c, admin, ws, '2026-10-10', '2026-10-10')
    row = p.cell(got, 'new', '2026-10-10')
    assert row['count'] == 3 and row['small'] is False
    assert p.shown(row) == [], p.shown(row)
    assert '7777' not in json.dumps(got)


def test_the_old_flow_holds_back_a_single_private_turn(team):
    """H2, the check's third leak, on the old flow: one private old turn of a member on the 13th next to three of the
    admin's on the 14th; the range row of 4 shows nothing of the member's turn."""
    s, ws, admin, member = team['s'], team['ws'], team['admin'], team['member']
    with db(s) as c, c.transaction(force_rollback=True):
        p.setup(c, ws)
        p.turn(c, ws, member.user_id, at='2026-10-13 12:00+00', status='failed', cid=team['member_chat'],
               metrics={'total_ms': 31337, 'stages': {'first_text_ms': 2222}, 'estimated_cost_usd': 0.5})
        for ms in (100, 200, 300):
            p.turn(c, ws, admin.user_id, at='2026-10-14 12:00+00', metrics={'total_ms': ms, 'stages': {'first_text_ms': ms}})
        got = p.stats(c, admin, ws, '2026-10-13', '2026-10-14')
    row = p.cell(got, 'old', None)
    assert row['count'] == 4 and row['small'] is False
    assert p.shown(row) == [], p.shown(row)
    assert '31337' not in json.dumps(got) and '2222' not in json.dumps(got)


def test_three_other_requests_are_shown(team):
    """H2: the threshold is SMALL (3) requests of other people per figure: at three, the figure is shown."""
    s, ws, member = team['s'], team['ws'], team['member']
    with db(s) as c, c.transaction(force_rollback=True):
        p.setup(c, ws)
        for ms in (100, 200, 300):
            p.request(c, ws, member.user_id, cid=team['member_chat'], timing={'first_words': ms})
        got = p.stats(c, team['owner'], ws, '2026-10-10', '2026-10-10')
    row = p.cell(got, 'new', None)
    assert (row['first_words_ms_p50'], row['first_words_ms_p90']) == (200, 300) and row['failed_share'] == 0


def test_a_one_person_business_sees_all_of_its_own_figures(team):
    """H2: every contributing request is the caller's own, so nothing is held back beside the small-cell rule, even
    a figure of one request (one work item among three requests)."""
    s, ws, person = team['s'], team['other_ws'], team['other']
    with db(s) as c, c.transaction(force_rollback=True):
        p.setup(c, ws)
        p.request(c, ws, person.user_id, outcome='delegate', timing={'first_words': 500, 'cold': True},
                  work=('done', 30), cost=0.03)
        for _ in range(2):
            p.request(c, ws, person.user_id, notes=[])
        got = p.stats(c, person, ws, '2026-10-10', '2026-10-10')
    row = p.cell(got, 'new', None)
    assert row['count'] == 3 and row['small'] is False
    assert row['first_words_ms_p50'] == 500 and row['work_done_ms_p50'] == 30000 and row['cold_share'] == 1
    assert row['work_stopped_share'] == 0 and row['note_share'] == 0 and row['usd_mean'] == pytest.approx(0.03)


# ------------------------------------------------------------------ M2: the catalog entry's claim

def _relabel(c, ws, a, b):
    """Swap two people's authorship and move every request and turn of the business into one other thread."""
    c.execute('reset role')
    x = str(uuid.uuid4())
    for table in ('kalmex_requests', 'kalmex_chat_turns', 'kalmex_work_items'):
        c.execute(f'update public.{table} set author_id = case author_id when %s::uuid then %s::uuid else %s::uuid end '
                  f'where user_id = %s and author_id in (%s::uuid, %s::uuid)', (a, x, a, ws, a, b))
        c.execute(f'update public.{table} set author_id = %s where user_id = %s and author_id = %s', (b, ws, x))
    thread = str(uuid.uuid4())
    for table in ('kalmex_requests', 'kalmex_chat_turns', 'kalmex_work_items', 'kalmex_request_answers'):
        c.execute(f'update public.{table} set conversation_id = %s where user_id = %s', (thread, ws))


def test_the_stats_answer_holds_no_person_or_thread(team):
    """M2 (the catalog entry "business totals: owner and admin only, returns no row keyed by a person or a thread",
    CONTRACT 18.45): for both callers and every range, the rows are keyed only by flow, day and outcome; no person,
    thread or request id is in the answer; and swapping two other people's authorship and moving every request into
    another thread leaves the answer identical, so no figure is split by person or thread."""
    s, ws = team['s'], team['ws']
    people = {who: team[who].user_id for who in ('owner', 'admin', 'member')}
    third = new_chat(s, team['admin'], ws)
    ranges = [('2026-10-10', '2026-10-10'), ('2026-10-09', '2026-10-12'), ('2026-10-01', '2026-12-31'),
              ('2026-01-01', '2026-01-02')]
    for caller, (a, b) in (('owner', ('admin', 'member')), ('admin', ('owner', 'member'))):
        with db(s) as c, c.transaction(force_rollback=True):
            p.setup(c, ws)
            ids = set(people.values()) | {team['owner_chat'], team['member_chat'], third, ws}
            for i, (who, chat) in enumerate([('owner', team['owner_chat']), ('member', team['member_chat']),
                                             ('admin', third)] * 4):
                at = f'2026-10-{10 + i % 3} 1{i % 10}:00+00'
                ids.add(p.request(c, ws, people[who], cid=chat, at=at, outcome=('answer', 'delegate', 'ask')[i % 3],
                                  timing={'first_words': 100 + i, 'committed': 900 + i, 'cold': i % 2 == 0},
                                  notes=[{'n': i}] if i % 3 == 0 else None, cost=0.01,
                                  work=('done', 10 + i) if i % 3 == 1 else None))
                ids.add(p.turn(c, ws, people[who], cid=chat, at=at, metrics={'total_ms': 50 + i}))
            before = [p.stats(c, team[caller], ws, f, t) for f, t in ranges]
            _relabel(c, ws, people[a], people[b])
            after = [p.stats(c, team[caller], ws, f, t) for f, t in ranges]
        assert after == before, caller
        assert any(r['count'] for got in before for r in got['rows']), 'the planted rows were not counted'
        for got in before:
            text = json.dumps(got)
            assert not [i for i in ids if i in text], caller
            for row in got['rows']:
                assert set(row) == {'flow', 'day', 'outcome', 'small', *p.KEYS}
            cells = [(r['flow'], r['day'], r['outcome']) for r in got['rows']]
            assert len(cells) == len(set(cells))


def test_a_member_and_an_outsider_get_the_same_refusal(team):
    """L1: a member of the business and a person of another business are refused with the same code and the same
    words, in the database and through the data API, so a member learns nothing an outsider does not."""
    s, ws = team['s'], team['ws']
    with db(s) as c, c.transaction(force_rollback=True):
        inside = p.refusal(lambda: p.stats(c, team['member'], ws, '2026-10-10', '2026-10-10'))
        outside = p.refusal(lambda: p.stats(c, team['other'], ws, '2026-10-10', '2026-10-10'))
    assert inside == outside == ('42501', 'workspace access denied')
    payload = {'p_user': ws, 'p_from': '2026-10-10', 'p_to': '2026-10-10'}
    answers = [rest(s, team[who], ws, 'rpc/kalmex_brain_stats', 'POST', json=payload) for who in ('member', 'other')]
    assert [a.status_code for a in answers] == [403, 403]
    assert answers[0].json() == answers[1].json()
