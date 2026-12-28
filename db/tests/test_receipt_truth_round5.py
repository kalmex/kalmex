"""Isolation of stored historical decisions until the schema is retired."""
import re
import uuid

import httpx
import psycopg
import pytest
from psycopg.types.json import Jsonb

from db import migrate
from db.tests.chat_stream_fakes import business_with_a_key
from db.tests.test_receipt_truth_round3 import data_api, stored
from db.tests.test_receipt_truth_round4 import team4


# what names, or is made from, the business's money in a router decision (none may reach a member)
MONEY_KEYS = {'budget_usd', 'spent_usd', 'left_usd', 'left_pct', 'leaning_cheaper', 'effective_slider',
              'good_enough_at', 'needed', 'scores', 'filtered', 'policy', 'why'}
MONEY_WORDS = re.compile(r"\d+\s*%|leaning cheaper|month's budget|of the budget", re.I)
PREVIOUS = '20261113120000'


def shown(entry):
    fields = ('kind', 'difficulty', 'language', 'time_budget', 'stakes', 'inputs', 'needs', 'explored', 'shadow')
    row = {k: entry[k] for k in fields if k in entry}
    for key, names in [('chosen', ('option', 'provider', 'model', 'effort')),
                       ('reason', ('category', 'explored', 'stepped_up', 'failed', 'answered_by'))]:
        if key in entry:
            row[key] = {k: entry[key][k] for k in names if k in entry[key]}
    if 'shadow' in row:
        row['shadow'] = {k: v for k, v in row['shadow'].items() if v is not None}
    return row


def money_in(value, where='') -> list[str]:
    """Every place in a JSON value that names, or says, a figure of the business's money."""
    found = []
    if isinstance(value, dict):
        for k, v in value.items():
            if k in MONEY_KEYS and v not in (None, {}, []):
                found.append(f'{where}.{k}')
            found += money_in(v, f'{where}.{k}')
    elif isinstance(value, list):
        for i, v in enumerate(value):
            found += money_in(v, f'{where}[{i}]')
    elif isinstance(value, str) and MONEY_WORDS.search(value):
        found.append(f'{where}: {value[:80]}')
    return found


def test_e_the_database_keeps_every_decision_split_and_nobody_but_the_trigger_writes_the_owners_part(team4):
    w = team4
    full = {'kind': 'writing', 'difficulty': 'easy', 'time_budget': 'chat', 'stakes': 'normal', 'language': 'en',
            'good_enough_at': 74.0, 'why': 'leaning cheaper: 3% of the month\'s budget is left',
            'policy': {'budget_usd': 150, 'spent_usd': 145.2, 'left_usd': 4.8, 'leaning_cheaper': True},
            'chosen': {'option': 'm@low', 'provider': 'anthropic', 'model': 'm', 'effort': 'low', 'quality': 80},
            'scores': [{'option': 'm@low', 'cost_usd': 0.001}], 'filtered': {'budget': ['x@high']},
            'reason': {'category': 'simple_request', 'code': 'good_enough', 'needed': 74, 'left_pct': 3,
                       'leaning_cheaper': True, 'explored': False}, 'explored': False, 'cascade': 'n@low'}
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as c:
        # the database keeps only public fields, for a whole explanation and odd ones
        for e in (full, {}, {'shadow': {'of': None, 'kept': True}}, {'reason': {'left_pct': 3}, 'other': 1}):
            ((got,),) = c.execute('select kalmex_private.router_explanation_shown(%s)', (Jsonb(e),)).fetchall()
            assert got == shown(e), (e, got)
        # any writer (here the server's own role) leaves only what the requester reads on the row
        did = str(c.execute("select kalmex_private.kalmex_ai_router_decision_record(%s, %s)", (w['ws'], Jsonb({
            'person_id': w['member'].user_id, 'kind': 'writing', 'difficulty': 'easy', 'language': 'en',
            'time_budget': 'chat', 'stakes': 'normal', 'option_id': 'm@low', 'provider': 'anthropic', 'model': 'm',
            'chosen_by': 'smart', 'status': 'ok', 'explanation': full}))).fetchone()[0])
        row, apart = c.execute('select d.explanation, f.explanation from ai_router_decisions d join '
                               'ai_router_decision_figures f on f.decision_id = d.id where d.id = %s', (did,)).fetchone()
    assert row == shown(full) and apart == full
    assert not money_in(row)
    assert data_api(w, w['member'], 'ai_router_decision_figures?select=decision_id').json() == []
    # a person writes no owners' part, and changes none
    for person in (w['member'], w['owner']):
        h = {'apikey': w['s'].stack.anon_key, 'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': w['ws'],
             'Content-Type': 'application/json', 'Prefer': 'return=representation'}
        base = f"{w['s'].stack.url}/rest/v1/ai_router_decision_figures"
        made = httpx.post(base, headers=h, json={'decision_id': did, 'user_id': w['ws'], 'explanation': {}}, timeout=30)
        changed = httpx.patch(f'{base}?decision_id=eq.{did}', headers=h, json={'explanation': {}}, timeout=30)
        gone = httpx.delete(f'{base}?decision_id=eq.{did}', headers=h, timeout=30)
        assert made.status_code in (401, 403) and changed.status_code in (401, 403) and gone.status_code in (401, 403), \
            (made.status_code, changed.status_code, gone.status_code)
    assert stored(w, 'select explanation from ai_router_decision_figures where decision_id = %s', did)[0][0] == full
    # the owner of another business reads none of A's owners' part, naming A, its own business or none
    stranger, theirs = business_with_a_key(w['s'], 'Round five other business')
    for header in (w['ws'], theirs, None):
        h = {'apikey': w['s'].stack.anon_key, 'Authorization': f'Bearer {stranger.token}'}
        if header:
            h['X-Kalmex-Workspace'] = header
        r = httpx.get(f"{w['s'].stack.url}/rest/v1/ai_router_decision_figures?select=decision_id&user_id=eq.{w['ws']}",
                      headers=h, timeout=30)
        assert r.status_code in (401, 403) or r.json() == [], (header, r.status_code, r.text[:120])


@pytest.mark.needs_source('supabase/migrations/20261023000300_workspace_function_guards.sql')
def test_e_decisions_saved_before_the_split_keep_no_figure_where_a_member_reads_it(new_db):
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=lambda *_: None, until=PREVIOUS)
    full = {'kind': 'writing', 'difficulty': 'easy', 'time_budget': 'chat', 'stakes': 'normal',
            'why': 'the cheapest option predicted good enough; leaning cheaper: 3% of the month\'s budget is left',
            'policy': {'budget_usd': 150, 'spent_usd': 145.5, 'left_usd': 4.5}, 'good_enough_at': 74.0,
            'chosen': {'option': 'm@low', 'provider': 'anthropic', 'model': 'm', 'quality': 80, 'cost_usd': 0.01},
            'reason': {'code': 'good_enough', 'left_pct': 3, 'leaning_cheaper': True, 'explored': False}}
    shadow = {'shadow': {'of': str(uuid.uuid4()), 'kept': True, 'agreement': 0.9}}
    with psycopg.connect(dsn, autocommit=True) as c:
        person = str(uuid.uuid4())
        c.execute('insert into auth.users (id) values (%s)', (person,))
        ws = c.execute("insert into public.workspaces (name) values ('Old decisions') returning id").fetchone()[0]
        ids = []
        for e, by in ((full, 'smart'), (shadow, 'shadow')):
            ids.append(c.execute(
                "insert into public.ai_router_decisions (user_id, person_id, kind, difficulty, language, time_budget, "
                "stakes, option_id, provider, model, chosen_by, status, explanation) values (%s, %s, 'writing', 'easy', "
                "'en', 'chat', 'normal', 'm@low', 'anthropic', 'm', %s, 'ok', %s) returning id",
                (ws, person, by, Jsonb(e))).fetchone()[0])
    migrate.apply_release(dsn, shim=True, log=lambda *_: None)
    with psycopg.connect(dsn) as c:
        rows = dict(c.execute('select id, explanation from public.ai_router_decisions where user_id = %s', (ws,)).fetchall())
        apart = dict(c.execute('select decision_id, explanation from public.ai_router_decision_figures where user_id = %s',
                               (ws,)).fetchall())
    assert rows[ids[0]] == shown(full) and not money_in(rows[ids[0]]), rows[ids[0]]
    assert apart == {ids[0]: full}, 'the figures moved to the owners\' part, nothing deleted'
    assert rows[ids[1]] == shadow, 'a decision with nothing to hide stays as it was'
