"""Account security enforcement (20261030130000_account_security_enforcement.sql), on a scratch database. It must

  1. be refused by the release guard ONLY for the items a person has to review (two triggers on existing
     tables, two replaced function bodies, one new trigger function): nothing removed, nothing narrowed,
     no existing row changed;
  2. write the team's change log: who joined (an invite accepted, a business made), whose role changed
     from what to what, who was removed or left, which invite was sent or withdrawn, and by whom; owners
     and admins read it, members and other businesses read nothing;
  3. make the database itself refuse a session that skipped its second step: a person with a verified
     two-step factor reads no business row with an aal1 token, straight in SQL as the signed-in role,
     and reads them with an aal2 token; a person without a factor is unaffected;
  4. hold the setup state in the database too: when a business requires two-step sign-in (the flag
     two_step_required), its owners and admins without a factor reach only the account side (their own
     membership row, who they are, their list of businesses) until they set one up; members are not asked.

Where the file is at hand it is applied again here, which changes nothing (every statement replaces its object). A
copy of the source without it has the same objects from the start file, and points 2 to 4 are checked on those.
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path

import psycopg
import pytest

from db import migrate

ROOT = Path(__file__).resolve().parents[2]
FILE = 'supabase/migrations/20261030130000_account_security_enforcement.sql'
REVIEW = ROOT / FILE


@pytest.mark.needs_source(FILE, 'tools/release/migration_guard.py')
def test_the_guard_finds_only_review_items(cluster):
    from tools.release import migration_guard as guard
    # compared with the schema before it, so the guard sees every object the file changes
    before = sorted(p for p in (ROOT / 'supabase' / 'migrations').glob('*.sql') if p.name < REVIEW.name)
    results = guard.scratch(guard.check_sequence, before, [REVIEW], log=lambda *_: None)
    assert len(results) == 1
    problems = results[0].problems
    print('\n[review] the guard asks a person to check:\n  ' + '\n  '.join(problems))
    assert problems, 'the file changes existing objects: the guard must ask for a review'
    assert all(p.startswith(guard.REVIEW) for p in problems), [p for p in problems if not p.startswith(guard.REVIEW)]
    assert results[0].reviewed, 'the owner-approved migration carries a review mark'


@pytest.fixture(scope='module')
def db(cluster):
    name = 'kalmex_review_' + uuid.uuid4().hex[:8]
    cluster.create_db(name)
    dsn = cluster.dsn(name)
    migrate.apply_release(dsn, shim=True, log=lambda *_: None)
    with psycopg.connect(dsn, autocommit=True) as c:
        if REVIEW.is_file():
            c.execute(REVIEW.read_text(encoding='utf-8'))
            c.execute(REVIEW.read_text(encoding='utf-8'))          # twice: the file can be applied again
        n = c.execute("select count(*) from pg_trigger where tgname in ('workspace_members_team_events', "
                      "'workspace_invites_team_events')").fetchone()[0]
        assert n == 2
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


def joins(dsn, who, token_hash):
    """The invited person becomes a member of the business: the two rows an accepted invite leaves, written in that
    person's session (Core 0 has no function that accepts an invite; the change log is written for every way in)."""
    with psycopg.connect(dsn, autocommit=True) as c, c.transaction():
        c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(
            {'sub': who['id'], 'role': 'authenticated', 'session_id': who['session'], 'aal': 'aal1'}),))
        ws, role, by = c.execute('update public.workspace_invites set accepted_at = now(), accepted_by = %s where token_hash = %s '
                                 'returning workspace_id, role, invited_by', (who['id'], token_hash)).fetchone()
        c.execute('insert into public.workspace_members (workspace_id, user_id, role, invited_by, last_used_at) '
                  'values (%s, %s, %s, %s, now())', (ws, who['id'], role, by))


def events(dsn, ws):
    with psycopg.connect(dsn) as c:
        return c.execute('select action, actor_email, subject_email, old_role, new_role from public.workspace_team_events '
                         'where user_id = %s order by created_at, action', (ws,)).fetchall()


def test_the_change_log_records_who_changed_what(db):
    owner, admin, member, outsider = (person(db, n) for n in ('owner', 'admin', 'member', 'outsider'))
    with As(db, owner) as c:
        ws = str(c.execute("select public.kalmex_create_workspace('Logged business')").fetchone()[0])
    with As(db, outsider) as c:
        other = str(c.execute("select public.kalmex_create_workspace('Other business')").fetchone()[0])
    tokens = {}
    with As(db, owner, workspace=ws) as c:
        for who, role in ((admin, 'admin'), (member, 'member')):
            tokens[who['id']] = uuid.uuid4().hex * 2
            c.execute('select public.kalmex_create_invite(%s, %s, %s, %s)', (ws, who['email'], role, tokens[who['id']]))
        withdrawn = c.execute("select public.kalmex_create_invite(%s, 'nobody@example.com', 'member', %s)",
                              (ws, uuid.uuid4().hex * 2)).fetchone()[0]
        c.execute('select public.kalmex_revoke_invite(%s, %s)', (ws, withdrawn))
    for who in (admin, member):
        joins(db, who, tokens[who['id']])
    with As(db, owner, workspace=ws) as c:
        c.execute("select public.kalmex_set_member_role(%s, %s, 'admin')", (ws, member['id']))
        c.execute("select public.kalmex_set_member_role(%s, %s, 'member')", (ws, member['id']))
    with As(db, admin, workspace=ws) as c:
        c.execute('select public.kalmex_remove_member(%s, %s)', (ws, member['id']))
        c.execute('select public.kalmex_remove_member(%s, %s)', (ws, admin['id']))      # leaves
    log = events(db, ws)
    print('\n[review] change log:\n  ' + '\n  '.join(map(str, log)))
    want = [
        ('joined', owner['email'], owner['email'], None, 'owner'),
        ('invited', owner['email'], admin['email'], None, 'admin'),
        ('invited', owner['email'], member['email'], None, 'member'),
        ('invited', owner['email'], 'nobody@example.com', None, 'member'),
        ('invite_withdrawn', owner['email'], 'nobody@example.com', None, 'member'),
        ('joined', admin['email'], admin['email'], None, 'admin'),
        ('joined', member['email'], member['email'], None, 'member'),
        ('role_changed', owner['email'], member['email'], 'member', 'admin'),
        ('role_changed', owner['email'], member['email'], 'admin', 'member'),
        ('removed', admin['email'], member['email'], 'member', None),
        ('left', admin['email'], admin['email'], 'admin', None),
    ]
    assert sorted(log, key=str) == sorted(want, key=str)
    # who reads it: the owner (and admins) of this business only
    with As(db, owner, workspace=ws) as c:
        assert c.execute('select count(*) from public.workspace_team_events').fetchone()[0] == len(want)
    with As(db, outsider) as c:
        assert c.execute('select count(*) from public.workspace_team_events where user_id = %s', (ws,)).fetchone()[0] == 0
        assert c.execute('select count(*) from public.workspace_team_events where user_id = %s', (other,)).fetchone()[0] == 1
    late = person(db, 'late')
    with psycopg.connect(db, autocommit=True) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')",
                  (ws, late['id']))
    with As(db, late, workspace=ws) as c:
        assert c.execute('select count(*) from public.workspace_team_events').fetchone()[0] == 0
    # the server's own change has no actor; a deleted business takes its log with it
    assert events(db, ws)[-1][1] is None
    with psycopg.connect(db, autocommit=True) as c:
        c.execute('delete from public.workspaces where id = %s', (other,))
    assert events(db, other) == []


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
        c.execute("insert into public.kalmex_feature_flags (key) values ('two_step_required') on conflict do nothing")
        c.execute("insert into public.kalmex_flag_workspaces (flag_key, workspace_id, is_on) "
                  "values ('two_step_required', %s, true)", (ws,))
    for who in (owner, admin):
        for header in (ws, None):
            with As(db, who, 'aal1', header) as c:
                assert c.execute('select count(*) from public.tasks').fetchone()[0] == 0
                assert c.execute('select count(*) from public.kalmex_list_workspaces() where id = %s',
                                 (ws,)).fetchone()[0] == 1          # the own membership: the account side
                me = c.execute('select public.kalmex_sign_in_state(%s)', (ws,)).fetchone()[0]
                assert me['ok'] and me['workspace_id'] == ws and me['two_step_required'], me
                for sql, args in (("select public.kalmex_rename_workspace(%s, 'renamed in setup')", (ws,)),
                                  ("select public.kalmex_create_invite(%s, 'x@example.com', 'admin', %s)",
                                   (ws, uuid.uuid4().hex * 2))):
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        with c.transaction():
                            c.execute(sql, args)
        with As(db, who, 'aal2', ws) as c:                   # after the second step (a factor set up)
            assert c.execute('select count(*) from public.tasks').fetchone()[0] == 1
    with As(db, member, 'aal1', ws) as c:                     # a member is not asked
        assert c.execute('select count(*) from public.tasks').fetchone()[0] == 1
    with psycopg.connect(db, autocommit=True) as c:           # the business stops requiring it
        c.execute("delete from public.kalmex_flag_workspaces where flag_key = 'two_step_required' and workspace_id = %s",
                  (ws,))
    with As(db, owner, 'aal1', ws) as c:
        assert c.execute('select count(*) from public.tasks').fetchone()[0] == 1


@pytest.mark.needs_source(FILE)
def test_the_review_file_comes_after_every_body_it_replaces():
    """The second step lives in the bodies of my_workspaces and my_role. A migration that sorts after this file
    and replaces either would take the second step away again once the file is reviewed and moved in (merging
    the owner's UI rounds did that once: 20261028120000_workspace_deletion.sql)."""
    import re
    later = []
    for p in sorted((ROOT / 'supabase' / 'migrations').glob('*.sql')):
        if p.name[:14] <= REVIEW.name[:14]:
            continue
        text = p.read_text(encoding='utf-8')
        if re.search(r'create\s+or\s+replace\s+function\s+(kalmex_private\.my_workspaces|kalmex_private\.my_role)\s*\(', text, re.I):
            later.append(p.name)
        # a later restore is fine only while it still asks for the second step
        for part in re.split(r'create\s+or\s+replace\s+function\s+public\.kalmex_restore_workspace\s*\(', text, flags=re.I)[1:]:
            if 'second_step_ok' not in part.split('end $$;')[0]:
                later.append(p.name)
    assert not later, f'these migrations replace a body of {REVIEW.name} after it: {later}'
    body = REVIEW.read_text(encoding='utf-8')
    for fn in ('kalmex_private.my_workspaces', 'kalmex_private.my_role'):
        part = body.split(f'function {fn}(')[1].split('$$;')[0]
        assert 'second_step_ok' in part and 'deleted_at is null' in part, fn
    assert 'second_step_ok' in body.split('function public.kalmex_restore_workspace(')[1].split('end $$;')[0]
