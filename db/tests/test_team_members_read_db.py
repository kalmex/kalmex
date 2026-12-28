"""S18.335: team.members on a database built with every migration, through PostgREST and the database's own members
and invitations functions. Fakes only: no model, no outside service.

    T1  an owner, an admin and a member each ask who is on the team: the same people, in the same order
    T2  the invited who have not joined are an owner's or admin's to see (status invited, never counted as members);
        a member is shown the members and no invitation
    T3  a member who was removed does not come back; a person of another business reads nothing of this one
"""
from __future__ import annotations

import json
import uuid

import pytest

from db.tests.test_facts_isolation import db  # noqa: F401


@pytest.fixture(scope='module')
def world(app_stack):
    s = app_stack
    a, wa = s.owner_with_workspace('Team look A')
    b, wb = s.owner_with_workspace('Team look B')
    d, x, gone = s.sign_up(), s.sign_up(), s.sign_up()
    invited = f'invited-{uuid.uuid4().hex[:8]}@example.com'
    with db(s) as c:
        for p, role in ((d, 'admin'), (x, 'member'), (gone, 'member')):
            c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                      (wa, p.user_id, role))
        c.execute("insert into public.workspace_invites (workspace_id, email, role, token_hash, invited_by, expires_at) "
                  "values (%s, %s, 'member', %s, %s, now() + interval '5 days')",
                  (wa, invited, uuid.uuid4().hex + uuid.uuid4().hex, a.user_id))
        c.execute('delete from public.workspace_members where workspace_id = %s and user_id = %s', (wa, gone.user_id))
    roles = {'a': 'owner', 'd': 'admin', 'x': 'member', 'b': 'owner'}
    return {'s': s, 'a': a, 'wa': wa, 'b': b, 'wb': wb, 'd': d, 'x': x, 'gone': gone, 'invited': invited, 'roles': roles}


def look(w, who, slip=None, *, ws=None):
    from services import auth
    from services.registry import look as lk
    from services.supabase_client import RequestAccess
    person, ws = w[who], ws or w['wa']
    token = auth._principal.set(auth.Principal(person_id=person.user_id, access_token=person.token, workspace_id=ws,
                                               role=w['roles'][who]))
    try:
        got = lk.run(slip or {'item': 'team.members', 'op': 'list'},
                     lk.Context(client=RequestAccess(person.token, ws, '/test').client(), workspace_id=ws))
    finally:
        auth._principal.reset(token)
    return {**json.loads(got.content), '_raw': got.content, '_error': got.is_error}


def test_t1_everyone_in_the_business_reads_the_same_members(world):
    w = world
    seen = {}
    for who in ('a', 'd', 'x'):
        got = look(w, who)
        assert got['recorded'] is True, (who, got)
        seen[who] = [(r['email'], r['role']) for r in got['rows'] if r['status'] == 'member']
        assert got['count'] == 3, (who, got)
    assert seen['a'] == seen['d'] == seen['x']
    assert [e for e, _ in seen['a']] == [w['a'].email, w['d'].email, w['x'].email] or {e for e, _ in seen['a']} == {
        w['a'].email, w['d'].email, w['x'].email}
    assert dict(seen['a'])[w['a'].email] == 'owner' and dict(seen['a'])[w['d'].email] == 'admin'


def test_t2_the_invited_are_for_owners_and_admins_and_never_members(world):
    w = world
    for who in ('a', 'd'):
        got = look(w, who)
        invited = [r for r in got['rows'] if r['status'] == 'invited']
        assert [r['email'] for r in invited] == [w['invited']], (who, got)
        assert w['invited'] not in [r['email'] for r in got['rows'] if r['status'] == 'member']
        assert got['count'] == 3, 'an invitation is not counted as a member'
    member = look(w, 'x')
    assert w['invited'] not in member['_raw'] and {r['status'] for r in member['rows']} == {'member'}


def test_t3_a_removed_member_stays_removed_and_another_business_reads_nothing(world):
    w = world
    for who in ('a', 'd', 'x'):
        assert w['gone'].email not in look(w, who)['_raw'], who
    other = look(w, 'b', ws=w['wa'])
    assert other['_error'] or other.get('recorded') is False, other
    assert w['a'].email not in other['_raw'] and w['invited'] not in other['_raw']
