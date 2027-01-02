"""Account security enforcement, on a scratch database.

  1. the database itself refuses a session that skipped its second step: a person with a verified
     two-step factor reads no business row with an aal1 token, straight in SQL as the signed-in role,
     and reads them with an aal2 token; a person without a factor is unaffected;
  2. the setup state holds in the database too: when a business requires two-step sign-in (the flag
     two_step_required), its owners and admins without a factor reach only the account side (their own
     membership row, who they are, their list of businesses) until they set one up; members are not asked.
"""
from __future__ import annotations

import json
import uuid

import psycopg
import pytest

from db import migrate



@pytest.fixture(scope='module')
def db(cluster):
    name = 'kalmex_review_' + uuid.uuid4().hex[:8]
    cluster.create_db(name)
    dsn = cluster.dsn(name)
    migrate.apply_release(dsn, shim=True, log=lambda *_: None)
    yield dsn
    cluster.drop_db(name)


class As:
    """SQL as the signed-in role with one person's live session (what PostgREST does for a token)."""

    def __init__(self, dsn, person, aal='aal1', workspace=None):
        self.dsn, self.person, self.aal, self.workspace = dsn, person, aal, workspace

    def __enter__(self):
        self.c = psycopg.connect(self.dsn, autocommit=True)
        self.t = self.c.transaction()
        self.t.__enter__()
        self.c.execute('set local role authenticated')
        claims = {'sub': self.person['id'], 'role': 'authenticated', 'session_id': self.person['session'], 'aal': self.aal}
        self.c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(claims),))
        self.c.execute("select set_config('request.headers', %s, true)",
                       (json.dumps({'x-kalmex-workspace': self.workspace} if self.workspace else {}),))
        return self.c

    def __exit__(self, *exc):
        self.t.__exit__(*exc)
        self.c.close()


def person(dsn, label):
    pid, sid = str(uuid.uuid4()), str(uuid.uuid4())
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute('insert into auth.users (id, email, email_confirmed_at) values (%s, %s, now())',
                  (pid, f'{label}-{pid[:6]}@example.com'))
        c.execute('insert into auth.sessions (id, user_id) values (%s, %s)', (sid, pid))
    return {'id': pid, 'session': sid, 'email': f'{label}-{pid[:6]}@example.com'}


def test_the_database_refuses_a_session_that_skipped_its_second_step(db):
    a, plain = person(db, 'twostep'), person(db, 'plain')
    with As(db, a) as c:
        ws = str(c.execute("select public.kalmex_create_workspace('Second step')").fetchone()[0])
    with As(db, plain) as c:
        ws2 = str(c.execute("select public.kalmex_create_workspace('No second step')").fetchone()[0])
    with psycopg.connect(db, autocommit=True) as c:
        c.execute("insert into public.tasks (user_id, title) values (%s, 'kept'), (%s, 'kept too')", (ws, ws2))
        c.execute("insert into auth.mfa_factors (id, user_id, factor_type, status) values (%s, %s, 'totp', 'verified')",
                  (str(uuid.uuid4()), a['id']))
    for header in (ws, None):
        with As(db, a, 'aal1', header) as c:
            assert c.execute('select count(*) from public.tasks').fetchone()[0] == 0
            # the account side: the person's own list of businesses (the signed-in role cannot read workspace_members
            # itself on the hosted database; the list is how the app reads its own memberships)
            assert c.execute('select count(*) from public.kalmex_list_workspaces() where id = %s', (ws,)).fetchone()[0] == 1
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with c.transaction():
                    c.execute("select public.kalmex_rename_workspace(%s, 'renamed with one step')", (ws,))
        with As(db, a, 'aal2', header) as c:
            assert c.execute('select count(*) from public.tasks').fetchone()[0] == 1
    with As(db, plain, 'aal1', ws2) as c:
        assert c.execute('select count(*) from public.tasks').fetchone()[0] == 1


def test_the_setup_state_reaches_only_the_account_side(db):
    owner, admin, member = (person(db, n) for n in ('setup-owner', 'setup-admin', 'setup-member'))
    with As(db, owner) as c:
        ws = str(c.execute("select public.kalmex_create_workspace('Requires two-step')").fetchone()[0])
    with psycopg.connect(db, autocommit=True) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'admin'), "
                  "(%s, %s, 'member')", (ws, admin['id'], ws, member['id']))
        c.execute("insert into public.tasks (user_id, title) values (%s, 'kept')", (ws,))
        c.execute("insert into public.kalmex_feature_flags (key, everyone) values ('two_step_required', true)")
    for who in (owner, admin):
        for header in (ws, None):
            with As(db, who, 'aal1', header) as c:
                assert c.execute('select count(*) from public.tasks').fetchone()[0] == 0
                assert c.execute('select count(*) from public.kalmex_list_workspaces() where id = %s',
                                 (ws,)).fetchone()[0] == 1          # the own membership: the account side
                me = c.execute('select public.kalmex_sign_in_state(%s)', (ws,)).fetchone()[0]
                assert me['ok'] and me['workspace_id'] == ws and me['two_step_required'], me
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    with c.transaction():
                        c.execute("select public.kalmex_rename_workspace(%s, 'renamed in setup')", (ws,))
        with As(db, who, 'aal2', ws) as c:                   # after the second step (a factor set up)
            assert c.execute('select count(*) from public.tasks').fetchone()[0] == 1
    with As(db, member, 'aal1', ws) as c:                     # a member is not asked
        assert c.execute('select count(*) from public.tasks').fetchone()[0] == 1
    with psycopg.connect(db, autocommit=True) as c:           # it is not required any more
        c.execute("delete from public.kalmex_feature_flags where key = 'two_step_required'")
    with As(db, owner, 'aal1', ws) as c:
        assert c.execute('select count(*) from public.tasks').fetchone()[0] == 1
