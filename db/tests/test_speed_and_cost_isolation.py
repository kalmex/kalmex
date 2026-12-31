"""Who reads the conversation statistics through the API, and eight planted faults in the SQL, each in a
transaction that is rolled back."""
import uuid

import pytest

from db.tests.test_request_record import db, rest, new_chat, team  # noqa: F401
from db.tests.test_speed_and_cost_db import _plant, _stats, _refused
from db.tools import final_schema

pytestmark = pytest.mark.isolation
PLANTS = [
    ('role', 'if not kalmex_private.sees_business_totals(p_user)', 'if false'),
    ('small', 'n between 1 and 2', 'n between 1 and 1'),
    ('median', 'percentile_disc(array[.5, .9])', 'percentile_disc(array[.9, .9])'),
    ('day', 'local_day(r.created_at, v_zone) d', 'local_day(r.created_at, v_zone) + 1 d'),
    ('cost', 'sum(l.cost_usd) cost', 'sum(l.cost_usd) * 2 cost'),
    ('mean', 'round(avg(cost), 6)', 'round(sum(cost), 6)'),
    ('mirror', 'and not exists (select 1 from public.kalmex_requests', 'and exists (select 1 from public.kalmex_requests'),
    ('missing', "then (r.timing->'begin')::float8 end bg", "then (r.timing->'begin')::float8 else 0 end bg"),
]

@pytest.mark.parametrize('name,original,wrong', PLANTS, ids=[p[0] for p in PLANTS])
def test_stats_sql_plants_are_caught(team, name, original, wrong):
    s, ws = team['s'], team['ws']
    with db(s) as c, c.transaction(force_rollback=True):
        _plant(c, ws, team['member_chat'], team['member'].user_id)
        baseline = _stats(c, team['owner'], ws)
        assert _refused(lambda: _stats(c, team['member'], ws)) == '42501'
        source = final_schema.function('kalmex_private.kalmex_brain_stats').replace('CREATE FUNCTION', 'create or replace function', 1)
        assert original in source, name
        c.execute('reset role')
        c.execute(source.replace(original, wrong))
        if name == 'role':
            assert _refused(lambda: _stats(c, team['member'], ws)) != '42501'
        else:
            assert _stats(c, team['owner'], ws) != baseline, name


def test_stats_private_requests_through_database_api(team):
    s, ws = team['s'], team['ws']
    with db(s) as c:
        made = _plant(c, ws, team['member_chat'], team['member'].user_id)
        baseline = _stats(c, team['owner'], ws)
    payload = {'p_user': ws, 'p_from': '2026-11-01', 'p_to': '2026-11-30'}
    for person in (team['owner'], team['admin']):
        response = rest(s, person, ws, 'rpc/kalmex_brain_stats', 'POST', json=payload)
        assert response.status_code == 200, response.text
        assert response.json() == baseline
        assert all(rid not in response.text for group in made.values()
                   for rid in (group if isinstance(group, list) else [group]))
    for person in (team['member'], team['other']):
        response = rest(s, person, ws, 'rpc/kalmex_brain_stats', 'POST', json=payload)
        assert response.status_code == 403
        assert 'rows' not in response.json()
    with db(s) as c:
        assert _refused(lambda: _stats(c, team['other'], ws)) == '42501'
        assert _refused(lambda: _stats(c, team['member'], ws)) == '42501'


def test_stats_ledger_states_and_business_scope(team):
    s, ws = team['s'], team['ws']
    cid = new_chat(s, team['member'], ws)
    with db(s) as c, c.transaction(force_rollback=True):
        made = _plant(c, ws, cid, team['member'].user_id)
        before = _stats(c, team['owner'], ws)
        c.execute('reset role')
        for business, state, cost in [(ws, 'reserved', 99), (ws, 'expired', 0.005),
                                      (team['other_ws'], 'settled', 77)]:
            c.execute("insert into public.kalmex_usage_ledger (id,user_id,provider,feature,build,specialist,"
                      "status,basis,estimate_usd,cost_usd) values (%s,%s,'anthropic','conversation',%s,"
                      "'conversation',%s,'measured',%s,%s)",
                      (str(uuid.uuid4()), business, 'turn:' + made['answers'][0], state,
                       cost, None if state == 'reserved' else cost))
        after = _stats(c, team['owner'], ws)
        totals = lambda answer: next(r for r in answer['rows']
                                    if r['flow'] == 'new' and r['day'] is None and r['outcome'] == 'all')
        assert totals(after)['usd_total'] - totals(before)['usd_total'] == pytest.approx(0.005)
        assert _refused(lambda: _stats(c, team['owner'], ws, None, '2026-11-30')) == '22023'


def test_stats_legacy_falls_back_to_measured_numbers(team):
    s, ws = team['s'], team['ws']
    cid = new_chat(s, team['member'], ws)
    with db(s) as c, c.transaction(force_rollback=True):
        _plant(c, ws, cid, team['member'].user_id)
        for _ in range(3):
            c.execute("insert into public.kalmex_chat_turns (id,user_id,conversation_id,message,reply,status,"
                      "metrics,created_at,author_id) values (%s,%s,%s,'private','private','done',"
                      "'{\"stages\":{\"first_text_ms\":null,\"done_shown_ms\":null,\"total_ms\":\"unknown\"},"
                      "\"first_text_server_ms\":321,\"total_ms\":654}'::jsonb,'2026-10-10 11:00+00',%s)",
                      (str(uuid.uuid4()), ws, team['member_chat'], team['member'].user_id))
        rows = _stats(c, team['owner'], ws, '2026-10-11', '2026-10-11')['rows']
        old = next(r for r in rows if r['flow'] == 'old' and r['day'] is None)
        assert old['count'] == 3
        assert old['first_words_ms_p50'] == 321 and old['complete_ms_p90'] == 654
