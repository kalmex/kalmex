"""Who reads the team, on a database built with every migration, through PostgREST: the database's own members
function (tenancy.member_role stands on it). Fakes only: no model, no outside service.

    1  an owner, an admin and a member each ask who is on the team: the same people, in the same order
    2  a member who was removed does not come back; a person of another business reads nothing of this one
"""
from __future__ import annotations


import pytest

from db.tests.test_facts_isolation import db  # noqa: F401


@pytest.fixture(scope='module')
def world(app_stack):
    s = app_stack
    a, wa = s.owner_with_workspace('Team look A')
    b, wb = s.owner_with_workspace('Team look B')
    d, x, gone = s.sign_up(), s.sign_up(), s.sign_up()
    with db(s) as c:
        for p, role in ((d, 'admin'), (x, 'member'), (gone, 'member')):
            c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                      (wa, p.user_id, role))
        c.execute('delete from public.workspace_members where workspace_id = %s and user_id = %s', (wa, gone.user_id))
    return {'s': s, 'a': a, 'wa': wa, 'b': b, 'wb': wb, 'd': d, 'x': x, 'gone': gone}


def rows(w, who, fn, *, ws=None):
    """What the members function gives this person, with their own token; None when it refuses."""
    from postgrest.exceptions import APIError
    from services.supabase_client import RequestAccess
    client = RequestAccess(w[who].token, ws or w['wa'], '/test').client()
    try:
        return client.rpc(fn, {'p_workspace': w['wa']}).execute().data or []
    except APIError as exc:
        assert exc.code == '42501', exc
        return None


MEMBERS = 'kalmex_workspace_members'


def test_t1_everyone_in_the_business_reads_the_same_members(world):
    from services import tenancy
    from services.supabase_client import RequestAccess
    w = world
    seen = {who: [(r['email'], r['role']) for r in rows(w, who, MEMBERS)] for who in ('a', 'd', 'x')}
    assert seen['a'] == seen['d'] == seen['x'] and len(seen['a']) == 3
    assert dict(seen['a']) == {w['a'].email: 'owner', w['d'].email: 'admin', w['x'].email: 'member'} and seen['a'][0][1] == 'owner'
    client = RequestAccess(w['a'].token, w['wa'], '/test').client()
    assert {who: tenancy.member_role(client, w['wa'], w[who].user_id) for who in ('a', 'd', 'x', 'gone')} == {
        'a': 'owner', 'd': 'admin', 'x': 'member', 'gone': None}


def test_t2_a_removed_member_stays_removed_and_another_business_reads_nothing(world):
    w = world
    for who in ('a', 'd', 'x'):
        assert w['gone'].email not in [r['email'] for r in rows(w, who, MEMBERS)], who
    for who, ws in (('gone', w['wa']), ('b', w['wa']), ('b', w['wb'])):
        assert not rows(w, who, MEMBERS, ws=ws), (who, ws)
