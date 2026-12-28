"""S18 - B5, piece P4b (the speed and cost page) on the real database (docs/evidence/b5/P4B-SPEC.md; CONTRACT 13, the
rights table of section 1; attack 81; I16): `kalmex_brain_stats` as owner, admin, member and another business, on
rows planted with SQL as the database owner (triggers and references off for the planting transaction only), so the
test depends on no writer function a later piece changes. Fakes only: no model, provider or network call.
"""
from __future__ import annotations

import json
import re
import uuid

import psycopg
import pytest

from db.tests.test_request_record import as_person, call, db, team  # noqa: F401

ZONE = 'Pacific/Kiritimati'            # UTC+14: 11:00 UTC on the 10th is the 11th there
DAY = '2026-11-11'
ENUMS = {'new', 'old', 'all', 'answer', 'ask', 'cannot', 'control', 'delegate', 'think', 'quick', 'long'}


def _plant(c, ws, cid, author):
    """New-flow requests (routing.conversation), their answers, a work item, ledger rows; old-flow turns."""
    made = {}
    with c.transaction():
        c.execute('set local session_replication_role = replica')
        c.execute("insert into public.workspace_settings (user_id, timezone) values (%s, %s) "
                  "on conflict (user_id) do update set timezone = excluded.timezone", (ws, ZONE))
        seq = [7000]

        def request(outcome, *, timing=None, reason='conversation_fixed', state='answered', at='2026-11-10 11:00+00',
                    notes=None, cost=None):
            rid = str(uuid.uuid4())
            seq[0] += 1
            routing = {'conversation': 'claude-sonnet-5-5@low', 'reason': reason}
            c.execute("insert into public.kalmex_requests (id, user_id, conversation_id, author_id, seq, message, state, "
                      "outcome, routing, timing, created_at) values (%s, %s, %s, %s, %s, 'Hello SECRET-77', %s, %s, "
                      "%s::jsonb, %s::jsonb, %s::timestamptz)",
                      (rid, ws, cid, author, seq[0], state, outcome, json.dumps(routing), json.dumps(timing or {}), at))
            if outcome in ('answer', 'ask') and state == 'answered':
                c.execute("insert into public.kalmex_request_answers (request_id, user_id, conversation_id, kind, text, "
                          "written_by, notes) values (%s, %s, %s, %s, 'Words of writer A', 'conversation', %s::jsonb)",
                          (rid, ws, cid, outcome, json.dumps(notes or [])))
            if cost is not None:
                c.execute("insert into public.kalmex_usage_ledger (id, user_id, provider, feature, build, specialist, "
                          "status, basis, estimate_usd, cost_usd, settled_at) values (%s, %s, 'anthropic', "
                          "'conversation', %s, 'conversation', 'settled', 'measured', %s, %s, now())",
                          (str(uuid.uuid4()), ws, f'turn:{rid}', cost, cost))
            return rid

        made['answers'] = [request('answer', timing={'first_words': fw, 'committed': fw + 400, 'cold': i == 0},
                                   notes=[{'n': 1}] if i == 0 else [], cost=0.01 * (i + 1),
                                   reason='stepped_up_rule' if i == 3 else 'conversation_fixed')
                           for i, fw in enumerate((500, 700, 900, 1100))]
        made['asks'] = [request('ask', timing={'first_words': 600}) for _ in range(2)]
        made['untimed'] = [request('cannot') for _ in range(3)]               # no timing yet: no data, never zero
        made['late'] = request('answer', timing={'first_words': 800}, at='2026-11-11 10:30+00')   # the 12th there
        rid = request('delegate', state='working', timing={'first_words': 650})
        c.execute("insert into public.kalmex_work_items (id, user_id, request_id, conversation_id, author_id, kind, "
                  "executor, title, state, budget_usd, created_at, finished_at, item_number) values (%s, %s, %s, %s, %s, "
                  "'quick', 'inline', 'Solar tender search', 'done', 0.5, '2026-11-10 11:00+00', '2026-11-10 11:00:30+00', "
                  "(select coalesce(max(z.item_number), 0) + 1 from public.kalmex_work_items z "
                  "where z.conversation_id = %s))",
                  (str(uuid.uuid4()), ws, rid, cid, author, cid))
        made['delegate'] = rid
        # CONTRACT 18.45 H2 holds a figure back from a caller who is not the author when fewer than 3 requests decide
        # it; three more 30 s work items (on the untimed requests) let the admin see the work figures the owner sees.
        for untimed in made['untimed']:
            c.execute("insert into public.kalmex_work_items (id, user_id, request_id, conversation_id, author_id, kind, "
                      "executor, title, state, budget_usd, created_at, finished_at, item_number) values (%s, %s, %s, %s, %s, "
                      "'quick', 'inline', 'Solar tender search', 'done', 0.5, '2026-11-10 11:00+00', "
                      "'2026-11-10 11:00:30+00', (select coalesce(max(z.item_number), 0) + 1 from public.kalmex_work_items z "
                      "where z.conversation_id = %s))",
                      (str(uuid.uuid4()), ws, untimed, cid, author, cid))
        for i, total in enumerate((2000, 4000, 6000)):
            c.execute("insert into public.kalmex_chat_turns (id, user_id, conversation_id, message, reply, status, "
                      "metrics, created_at, author_id) values (%s, %s, %s, 'Hello SECRET-77', 'Words of writer B', %s, "
                      "%s::jsonb, '2026-11-10 11:00+00', %s)",
                      (str(uuid.uuid4()), ws, cid, 'failed' if i == 2 else 'done', json.dumps(
                          {'path': 'agent', 'estimated_cost_usd': 0.02, 'total_ms': total,
                           'stages': {'first_text_ms': 1000 + i * 100, 'total_ms': total}}), author))
        # a new-flow request's own mirror turn: never counted in the old flow
        c.execute("insert into public.kalmex_chat_turns (id, user_id, conversation_id, message, reply, status, metrics, "
                  "created_at, author_id) values (%s, %s, %s, 'm', 'r', 'done', '{\"total_ms\": 99}'::jsonb, "
                  "'2026-11-10 11:00+00', %s)", (made['answers'][0], ws, cid, author))
        # Keep every planted request's foreign key valid after replication mode ends.
        # The one explicit mirror above still tests exclusion; these have no measured figures.
        ids = [rid for group in made.values() for rid in (group if isinstance(group, list) else [group])]
        c.execute("insert into public.kalmex_chat_turns (id,user_id,conversation_id,message,reply,status,metrics,"
                  "created_at,author_id) select r.id,r.user_id,r.conversation_id,'m','r','done','{}'::jsonb,"
                  "r.created_at,r.author_id from public.kalmex_requests r where r.id = any(%s::uuid[]) "
                  "and not exists (select 1 from public.kalmex_chat_turns t where t.id = r.id)", (ids,))
    return made


def _stats(c, person, ws, day_from='2026-11-01', day_to='2026-11-30'):
    with as_person(c, person, ws):
        return call(c, 'kalmex_brain_stats', ws, day_from, day_to)


def _refused(fn) -> str | None:
    try:
        fn()
    except psycopg.Error as exc:
        return exc.sqlstate
    return None


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def test_p4b_stats_on_the_database(team):
    """Proves (CONTRACT 13, I16, attack 81, P4B-SPEC 1 to 5): owner and admin get numbers, a member and another
    business are refused 42501; days are the business's own (a request at 11:00 UTC on the 10th counts on the 11th in
    UTC+14); percentiles are measured values; shares and cost per request; a cell of 1 or 2 requests shows only count
    and cost; a point nobody measured is null, never zero; the old flow beside, never counting a new request; only
    dates and the closed enums as strings; the range rule refused with 22023."""
    s, ws, owner, admin, member = team['s'], team['ws'], team['owner'], team['admin'], team['member']
    with db(s) as c:
        if c.execute("select to_regprocedure('public.kalmex_brain_stats(uuid,date,date)')").fetchone()[0] is None:
            pytest.fail('feature missing: public.kalmex_brain_stats(uuid, date, date)')
        made = _plant(c, ws, team['owner_chat'], owner.user_id)
        got = _stats(c, owner, ws)
        assert _stats(c, admin, ws) == got
        assert _refused(lambda: _stats(c, member, ws)) == '42501'
        assert _refused(lambda: _stats(c, team['other'], ws)) == '42501'
        assert _refused(lambda: _stats(c, owner, ws, '2026-11-30', '2026-11-01')) == '22023'
        assert _refused(lambda: _stats(c, owner, ws, '2026-08-01', '2026-11-30')) == '22023'
        empty = _stats(c, owner, ws, '2026-10-01', '2026-10-02')
    assert set(got) == {'from', 'to', 'rows'} and (got['from'], got['to']) == ('2026-11-01', '2026-11-30')
    for text in _strings(got):
        assert text in ENUMS or re.fullmatch(r'\d{4}-\d{2}-\d{2}', text), text
    flat = json.dumps(got)
    for planted in ('SECRET-77', 'Words of writer', 'Solar tender', made['delegate']):
        assert planted not in flat, planted
    cells = {(r['flow'], r['day'], r['outcome']): r for r in got['rows']}
    answers = cells[('new', DAY, 'answer')]
    assert answers['count'] == 4 and answers['small'] is False
    assert (answers['first_words_ms_p50'], answers['first_words_ms_p90']) == (700, 1100)
    assert (answers['complete_ms_p50'], answers['complete_ms_p90']) == (1100, 1500)
    assert answers['cold_share'] == 0.25 and answers['note_share'] == 0.25 and answers['stepped_rule_share'] == 0.25
    assert answers['usd_total'] == pytest.approx(0.10) and answers['usd_mean'] == pytest.approx(0.025)
    assert answers['begin_ms_p50'] is None and answers['composer_free_ms_p90'] is None
    asks = cells[('new', DAY, 'ask')]
    assert asks['count'] == 2 and asks['small'] is True and asks['first_words_ms_p50'] is None
    untimed = cells[('new', DAY, 'cannot')]
    assert untimed['count'] == 3 and untimed['small'] is False and untimed['first_words_ms_p50'] is None
    assert untimed['usd_total'] is None and untimed['failed_share'] == 0
    assert cells[('new', '2026-11-12', 'answer')]['count'] == 1
    quick = cells[('new', DAY, 'quick')]
    assert quick['count'] == 1 and quick['small'] is True
    total = cells[('new', None, 'all')]
    assert total['count'] == 11 and total['work_done_ms_p50'] == 30000 and total['work_stopped_share'] == 0
    old = cells[('old', None, 'all')]
    assert old['count'] == 3 and old['failed_share'] == pytest.approx(0.3333, abs=1e-4)
    assert (old['first_words_ms_p50'], old['complete_ms_p90']) == (1100, 6000)
    assert old['usd_total'] == pytest.approx(0.06) and old['begin_ms_p50'] is None
    assert not [k for k in cells if k[0] == 'old' and k[2] != 'all']
    ecells = {(r['flow'], r['day'], r['outcome']): r for r in empty['rows']}
    assert set(ecells) == {('new', None, 'all'), ('old', None, 'all')}
    assert all(r['count'] == 0 and r['first_words_ms_p50'] is None for r in ecells.values())
