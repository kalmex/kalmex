"""Who deletes a fact for good: a business fact by an owner or an admin, a personal one by its person. A member keeps the
forget that can be restored. Tried on the web app's route and on every database function a person can call directly."""
from __future__ import annotations

import json
import uuid

import psycopg
import pytest

pytestmark = pytest.mark.isolation


@pytest.fixture(scope='module')
def world(app_stack):
    s = app_stack
    owner, ws = s.owner_with_workspace('Erase business')
    people = {'owner': owner, 'member': s.sign_up(), 'admin': s.sign_up()}
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for role in ('member', 'admin'):
            c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                      (ws, people[role].user_id, role))
    return {'s': s, 'ws': ws, 'people': people}


def fact(w, person, scope='business') -> str:
    """A fact this person stated themselves."""
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as c:
        return str(c.execute(
            'insert into public.kalmex_stated_facts (user_id, scope, person_id, subject, label, value, stated_by, stated_by_role, '
            "authority, source_kind, source_quote, stated_at) values (%s, %s, %s, %s, 'Gate code', '4471', %s, %s, 2, 'screen', 'gate code 4471', now()) returning id",
            (w['ws'], scope, person.user_id if scope == 'personal' else None, f'gate.{uuid.uuid4().hex[:8]}', person.user_id,
             'owner' if person is w['people']['owner'] else 'member')).fetchone()[0])


def status(w, fid):
    with psycopg.connect(w['s'].stack.dsn()) as c:
        return (c.execute('select status from public.kalmex_stated_facts where id = %s', (fid,)).fetchone() or ['gone'])[0]


def direct(w, person, sql, params) -> str:
    with psycopg.connect(w['s'].stack.dsn()) as c:
        c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(person.claims),))
        c.execute("select set_config('request.headers', %s, true)", (json.dumps({'x-kalmex-workspace': w['ws']}),))
        c.execute('set local role authenticated')
        try:
            c.execute(sql, params)
            return 'done'
        except psycopg.errors.InsufficientPrivilege as exc:
            return str(exc).split(':')[0]
        finally:
            c.rollback()


def card(w, person, fid) -> str:
    """An approved forget card of this person."""
    chat = w['s'].call('POST', '/brain/v2/chats', person.token, w['ws']).json()['conversation_id']
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as c:
        return str(c.execute(
            'insert into public.kalmex_chat_approvals (user_id, conversation_id, author_id, kind, title, summary, payload, status, expires_at) '
            "values (%s, %s, %s, 'agent.forget', 'Forget', 'Gate code', %s, 'approved', now() + interval '1 hour') returning id",
            (w['ws'], chat, person.user_id, json.dumps({'tool': 'forget', 'content': {'ids': [fid]}}))).fetchone()[0])


@pytest.mark.parametrize('role,scope,may', [('member', 'business', False), ('admin', 'business', True),
                                            ('owner', 'business', True), ('member', 'personal', True)])
def test_who_deletes_for_good_on_the_route_and_on_every_direct_call(world, role, scope, may):
    w, person = world, world['people'][role]
    s, ws = w['s'], w['ws']
    fid = fact(w, person, scope)
    seen = s.call('GET', f'/facts/{fid}', person.token, ws).json()
    assert (seen['can_change'], seen['can_erase']) == (True, may)
    for call in ('kalmex_fact_forget_begin(%s, %s)', 'kalmex_fact_forget_v2(%s, %s)', 'kalmex_fact_forget(%s, %s)'):
        got = direct(w, person, f'select public.{call}', (ws, fid))          # undone after each, so the fact stays for the next
        assert got == ('done' if may else 'fact_forget_role'), call
    approval = card(w, person, fid)
    for sql, params in (('select public.kalmex_fact_forget_card(%s, %s)', (ws, approval)),
                        ("select public.kalmex_fact_forget_card(%s, %s, %s::uuid[], '{}')", (ws, approval, [fid]))):
        assert direct(w, person, sql, params) == ('done' if may else 'fact_forget_role'), sql
    r = s.call('POST', f'/facts/{fid}/erase', person.token, ws)
    assert r.status_code == (200 if may else 403), r.text
    assert may or r.json()['code'] == 'role_required'
    assert status(w, fid) == ('gone' if may else 'active')


@pytest.mark.parametrize('case', ['demoted in between', 'begun before this check existed'])
def test_a_deletion_that_was_begun_does_not_end_for_a_member(world, case):
    w, person = world, world['people']['admin']
    fid = fact(w, person)
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as c:
        def role(name):
            c.execute('update public.workspace_members set role = %s where workspace_id = %s and user_id = %s',
                      (name, w['ws'], person.user_id))
        try:
            if case == 'demoted in between':
                forget = begun(w, person, fid)
                role('member')
            else:                                    # as the version before left it: a member's own beginning
                role('member')
                forget = str(c.execute(
                    'insert into kalmex_private.forgets (user_id, person_id, roots, facts, first_stated_at, r5_request_ids) '
                    "values (%s, %s, array[%s]::uuid[], array[%s]::uuid[], now(), '{}') returning id",
                    (w['ws'], person.user_id, fid, fid)).fetchone()[0])
            assert direct(w, person, 'select public.kalmex_fact_forget_finish(%s, %s)', (w['ws'], forget)) == 'fact_forget_role'
            assert status(w, fid) == 'active'
        finally:
            role('admin')
    # the same beginning ends well for an admin
    assert direct(w, person, 'select public.kalmex_fact_forget_finish(%s, %s)', (w['ws'], forget)) == 'done'


def begun(w, person, fid) -> str:
    with psycopg.connect(w['s'].stack.dsn()) as c:
        c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(person.claims),))
        c.execute("select set_config('request.headers', %s, true)", (json.dumps({'x-kalmex-workspace': w['ws']}),))
        c.execute('set local role authenticated')
        return str(c.execute('select public.kalmex_fact_forget_begin(%s, %s)', (w['ws'], fid)).fetchone()[0])


def test_a_member_still_forgets_and_restores_the_business_fact_they_stated(world):
    w, person = world, world['people']['member']
    fid = fact(w, person)
    assert w['s'].call('POST', f'/facts/{fid}/forget', person.token, w['ws']).status_code == 200
    assert status(w, fid) == 'forgotten'
    row = w['s'].call('GET', f'/facts/{fid}', person.token, w['ws']).json()
    assert row['can_restore'] is True and row['can_erase'] is False
    assert w['s'].call('POST', f'/facts/{fid}/erase', person.token, w['ws']).status_code == 403
    assert w['s'].call('POST', f'/facts/{fid}/restore', person.token, w['ws']).status_code == 200
    assert status(w, fid) == 'active'
