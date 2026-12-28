"""Typed answer rules through the guarded writer, the window, raw SQL and maintenance."""
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

from db.tests.test_facts_isolation import db, rpc, status, turn

pytestmark = pytest.mark.isolation
WRITE = 'kalmex_fact_remember_v2'


@pytest.fixture
def people(app_stack):
    owner, ws = app_stack.owner_with_workspace('Answer rules')
    member = app_stack.sign_up()
    with db(app_stack) as conn:
        conn.execute("insert into public.workspace_members(workspace_id,user_id,role) values (%s,%s,'member')",
                     (ws, member.user_id))
    return app_stack, ws, owner, member


def draft(subject, kind='length', value='Two sentences', customer=False, **extra):
    return dict(subject=('style.customers.' if customer else 'style.chat.') + subject,
                scope='business' if customer else 'personal', category='policy' if customer else 'preference',
                label='No tables', value=value, quote=value, rule_kind=kind, **extra)


def params(s, ws, who, fact):
    return dict(p_user=ws, p_turn=turn(s, who, ws, fact['quote'])[1], p_facts=[fact])


def save(s, ws, who, fact):
    result = rpc(s, WRITE, params(s, ws, who, fact), who, ws)
    assert result.status_code == 200, result.text
    return result.json()[0]['id']


def test_subjects_scopes_and_approval(people):
    s, ws, owner, member = people
    first = save(s, ws, owner, draft('first'))
    personal = save(s, ws, member, draft('first'))
    customer = save(s, ws, owner, draft('first', customer=True))
    second = save(s, ws, owner, draft('second', value='100 words'))
    lists = save(s, ws, owner, draft('second', 'no_lists', 'No lists'))
    assert status(s, first) == ('replaced', second, None)
    assert status(s, second) == ('active', None, first)
    for fid in (personal, customer, lists):
        assert status(s, fid)[0] == 'active'
    pending = save(s, ws, member, draft('new', customer=True, value='Eight lines'))
    assert status(s, pending)[0] == 'unconfirmed' and status(s, customer)[0] == 'active'
    assert rpc(s, 'kalmex_fact_confirm', dict(p_user=ws, p_fact=pending), owner, ws).status_code == 200
    assert status(s, customer) == ('replaced', pending, None)
    assert status(s, pending) == ('active', None, customer)
    corrected = rpc(s, 'kalmex_fact_correct', dict(p_user=ws, p_fact=second, p_value='Five lines'), owner, ws)
    assert corrected.status_code == 200
    with db(s) as c:
        assert c.execute('select rule_kind from public.kalmex_stated_facts where id=%s',
                         (corrected.json(),)).fetchone() == ('length',)


def test_stale_cross_person_foreign_workspace_and_invalid(people):
    s, ws, owner, member = people
    old = save(s, ws, owner, draft('first'))
    live = save(s, ws, owner, draft('second'))
    b, wb = s.owner_with_workspace('Elsewhere')
    for who, workspace, fact in [(owner, ws, draft('stale', replaces=old)), (member, ws, draft('mine', replaces=live)),
                                 (b, wb, draft('foreign', replaces=live)), (owner, ws, draft('bad', 'invented')),
                                 (owner, ws, draft('wrong', 'no_lists', replaces=live))]:
        assert rpc(s, WRITE, params(s, workspace, who, fact), who, workspace).status_code >= 400
    assert status(s, live)[0] == 'active'


def test_two_first_saves(people):
    s, ws, owner, _ = people
    calls = [params(s, ws, owner, draft(key, expect_empty=True)) for key in ('one', 'two')]
    with ThreadPoolExecutor(2) as pool:
        replies = list(pool.map(lambda p: rpc(s, WRITE, p, owner, ws), calls))
    assert sorted(r.status_code == 200 for r in replies) == [False, True]
    assert next(r.json()['code'] for r in replies if r.status_code != 200) == '40001'


def seed(c, ws, owner, subject, quote, kind=None):
    return c.execute("""
        insert into public.kalmex_stated_facts(user_id,scope,person_id,subject,rule_kind,label,value,
            authority,source_kind,source_quote,stated_at,stated_by,stated_by_role)
        values (%s,'personal',%s,%s,%s,'No lists','No tables',4,'chat',%s,clock_timestamp(),%s,'owner')
        returning id::text
    """, (ws, owner.user_id, 'style.chat.' + subject, kind, quote, owner.user_id)).fetchone()[0]


def test_skipping_writer_is_refused(people):
    s, ws, owner, _ = people
    with db(s) as c:
        seed(c, ws, owner, 'one', 'Two sentences', 'length')
        with pytest.raises(psycopg.errors.UniqueViolation, match='one_active_answer_rule'):
            seed(c, ws, owner, 'two', 'Five lines', 'length')
        for key in ('one', 'two'):
            seed(c, ws, owner, 'other.' + key, 'Be warm', 'other')


@pytest.mark.needs_source('tools/collapse_answer_rules.py')
def test_seven(people, capsys):
    from tools.collapse_answer_rules import collapse
    s, ws, owner, _ = people
    with db(s) as c:
        ids = [seed(c, ws, owner, str(i), '2 sentences' if i < 2 else 'Keep answers to two sentences')
               for i in range(7)]
        unknown = seed(c, ws, owner, 'unknown', 'Keep a friendly tone')
        with c.transaction():
            c.execute('set transaction read only')
            collapse(c)
        lines = capsys.readouterr().out.splitlines()
        ours = [line for line in lines if line.split()[1] in ids + [unknown]]
        print(*ours, sep='\n')
        assert 'keep ' + ids[-1] + ' chat length' in ours and 'review ' + unknown in ours
        assert {line.split()[1] for line in ours if line.startswith('end ')} == set(ids[:-1])
        assert all(status(s, fid)[0] == 'active' for fid in ids)
        with c.transaction():
            collapse(c, apply=True)
            assert c.execute("select id::text,rule_kind from public.kalmex_stated_facts where user_id=%s "
                             "and status='active' and rule_kind is not null", (ws,)).fetchall() == [(ids[-1], 'length')]
            assert c.execute("select count(*) from public.kalmex_stated_facts where replaced_by_id=%s "
                             "and status='replaced'", (ids[-1],)).fetchone() == (6,)
            raise psycopg.Rollback()


def test_unique_index_arbitrates_simultaneous_direct_inserts(people):
    from threading import Barrier
    s, ws, owner, _ = people
    ready = Barrier(2)

    def attempt(subject):
        with db(s) as c:
            ready.wait(timeout=30)
            try:
                seed(c, ws, owner, subject, 'Two sentences', 'length')
            except psycopg.errors.UniqueViolation as exc:
                return exc.diag.constraint_name
            return 'active'

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(attempt, ('one', 'two'))) == ['active', 'one_active_answer_rule']
