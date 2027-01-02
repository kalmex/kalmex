"""A session that gave only the first step (the password is known, the second step was not given) sees nothing of a business and changes
nothing in it, whatever it sends to the database: every table, read, insert, update and delete. The writes name no row and read nothing
back: PostgreSQL asks the read rule as well as soon as a write has a WHERE or returns its rows, and that hid a loose write rule.

Then the class: every row rule, and every function a signed-in person may call, either asks the second step or stands below with its reason.
"""
from __future__ import annotations

import re
import uuid

import psycopg
import pytest

from db import migrate
from db.tests.seed import Plan
from db.tests.test_account_security_review import As, person
from db.tests.test_workspace_row_rules import BUCKETS

pytestmark = pytest.mark.isolation

REFUSED = psycopg.errors.InsufficientPrivilege
SEEN = {'public.workspaces': 'the names of my businesses, to choose one'}
# the person's own row, the same in every business: the welcome of a new account is marked as seen before its second step is set up
OWN = {'public.person_preferences'}

RULES = {          # row rules for a signed-in person that do not ask the second step
    ('public.workspaces', 'workspaces_read'): 'the list of my businesses, to choose one',
    ('public.person_preferences', 'own_preferences'): "the person's own row, no business in it",
    ('kalmex_private.account_alerts', 'own_alerts'): "the person's own account; nobody signed in has a right on the table itself",
    ('kalmex_private.account_devices', 'own_devices'): 'the same',
    ('kalmex_private.account_recovery_codes', 'own_recovery_codes'): 'the same',
    ('kalmex_private.account_sign_ins', 'own_sign_ins'): 'the same',
}
FUNCTIONS = {      # functions of the API that run with the owner's rights, which a signed-in person may call and which do not ask it
    'kalmex_create_first_workspace': 'a new business of their own; nothing of another one',
    'kalmex_create_workspace': 'the same',
    'kalmex_create_workspace_with_settings': 'the same',
    'kalmex_list_workspaces': 'the list of my businesses, to choose one',
    'kalmex_deleted_workspaces': 'the list of my deleted businesses; restoring one asks the second step',
    'kalmex_use_workspace': 'marks which of my businesses was opened last',
    'kalmex_whoami': 'who I am and my role, for the page that asks for the second step',
    'kalmex_sign_in_state': 'whether a second step is needed and which kinds are set up',
    'kalmex_notice_context': "my role and the owner's name, for the mail about my own sign-in",
    'kalmex_use_recovery_code': 'stands in for the second step: takes one of the codes',
    'kalmex_use_recovery_code_counted': 'the same',
    'kalmex_queue_recovery_alert': 'the mail after a recovery code was used',
    'kalmex_save_recovery_codes': 'asks for a session with the second step itself',
    'kalmex_register_device': 'remembers the device of this sign-in',
    'kalmex_session_touch': 'when this session was last used',
    'kalmex_security_account_hit': 'counts the tries of an account',
    'kalmex_not_me': 'the code of a mail, without a session',
    'kalmex_sign_up_open': 'whether the installation takes new accounts',
}


# ------------------------------------------------------------------ what such a session can do

@pytest.fixture(scope='module')
def world(cluster):
    """Three businesses with a row in every table, two-step sign-in required of owners and admins; and who asks for which business."""
    name = 'kalmex_first_step_' + uuid.uuid4().hex[:8]
    cluster.create_db(name)
    dsn = cluster.dsn(name)
    migrate.apply_release(dsn, shim=True, log=lambda *_: None)
    setup, admin, factor, closed = (person(dsn, n) for n in ('setup', 'admin', 'factor', 'closed'))
    ws = {}
    for who, title in ((setup, 'No second step yet'), (factor, 'Second step not given'), (closed, 'Deleted')):
        with As(dsn, who) as c:
            ws[who['id']] = str(c.execute('select public.kalmex_create_workspace(%s)', (title,)).fetchone()[0])
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'admin')", (ws[setup['id']], admin['id']))
        plan = Plan.read(c)
        rows = {business: plan.seed(c, business, f'first-step-{n}') for n, business in enumerate(ws.values())}
        for business in ws.values():
            for bucket, layouts in BUCKETS.items():
                c.execute('insert into storage.objects (bucket_id, name) values (%s, %s)', (bucket, layouts[0].format(ws=business)))
        c.execute("insert into auth.mfa_factors (id, user_id, factor_type, status) values (gen_random_uuid(), %s, 'totp', 'verified')", (factor['id'],))
        c.execute('update public.workspaces set deleted_at = now(), deleted_by = %s where id = %s', (closed['id'], ws[closed['id']]))
        c.execute("insert into public.kalmex_feature_flags (key, enabled, everyone) values ('two_step_required', true, true)")
    yield {'dsn': dsn, 'plan': plan, 'rows': rows, 'ws': ws, 'who': {
        'an owner who set up no second step': (setup, ws[setup['id']], 'aal1'), 'an admin who set up none': (admin, ws[setup['id']], 'aal1'),
        'an owner who did not give it': (factor, ws[factor['id']], 'aal1'), 'the owner of a deleted business': (closed, ws[closed['id']], 'aal2'),
        'an owner who gave it': (factor, ws[factor['id']], 'aal2')}}
    cluster.drop_db(name)


def tables(c) -> list[tuple]:
    """Every table a signed-in person has a right on: (name, may read, the columns they may write, may insert, may delete)."""
    return c.execute("""
        select n.nspname || '.' || t.relname, has_any_column_privilege('authenticated', t.oid, 'select'),
               array(select a.attname::text from pg_attribute a where a.attrelid = t.oid and a.attnum > 0 and not a.attisdropped and a.attgenerated = ''
                     and a.attidentity <> 'a' and has_column_privilege('authenticated', t.oid, a.attnum, 'update')),
               has_any_column_privilege('authenticated', t.oid, 'insert'), has_table_privilege('authenticated', t.oid, 'delete')
        from pg_class t join pg_namespace n on n.oid = t.relnamespace
        where n.nspname in ('public', 'kalmex_private', 'storage') and t.relkind in ('r', 'p') order by 1""").fetchall()


def sent(c, sql, params=None):
    """How many rows it touched; None: refused. Any other error came after the rules had let it through."""
    try:
        with c.transaction():
            return c.execute(sql, params).rowcount
    except REFUSED:
        return None
    except psycopg.Error as exc:
        return f'{type(exc).__name__}: {exc.diag.message_primary}'


def everything(c, world) -> dict:
    """What the server sees of the three businesses, their members and their files."""
    got = {business: world['plan'].checksum(c, business) for business in world['ws'].values()}
    for table in ('public.workspaces', 'public.workspace_members', 'storage.objects'):
        got[table] = c.execute(f'select md5(string_agg(t::text, $$|$$ order by t::text)) from {table} t').fetchone()[0]
    return got


def new_row(world, c, table, who, business):
    if table == 'storage.objects':
        bucket, layouts = next(iter(BUCKETS.items()))
        return {'bucket_id': bucket, 'name': layouts[0].format(ws=business).replace('/f.', '/new.')}
    if table == 'public.person_preferences':
        return {'person_id': who['id']}
    row = world['plan'].row(world['plan'].tables[table.split('.')[1]], business, 'one step only', 7, world['rows'][business], who['id'])
    allowed = {a for a, in c.execute("select a.attname::text from pg_attribute a where a.attrelid = %s::regclass and a.attnum > 0 "
                                     "and has_column_privilege('authenticated', a.attrelid, a.attnum, 'insert')", (table,))}
    return {k: v for k, v in row.items() if k in allowed}


def done(world, c, who, business) -> dict:
    """Every read and every write, in the signed-in role: {(what, table): what it got}, only where it got something."""
    got = {}
    c.execute('reset role')
    todo = [(*t, new_row(world, c, t[0], who, business) if t[3] else {}) for t in tables(c)]
    c.execute('set local role authenticated')
    for table, read, writable, _insert, delete, row in todo:
        if read:
            got['read', table] = sent(c, f'select * from {table}')
        for column in writable:
            got[f'update {column}', table] = sent(c, f'update {table} set {column} = null')
        if row:
            got['insert', table] = sent(c, f"insert into {table} ({', '.join(row)}) values ({', '.join(['%s'] * len(row))})", list(row.values()))
        if delete:
            got['delete', table] = sent(c, f'delete from {table}')
    return {k: v for k, v in got.items() if v}


@pytest.mark.parametrize('header', ['names the business', 'names none'])
@pytest.mark.parametrize('label', ['an owner who set up no second step', 'an admin who set up none', 'an owner who did not give it',
                                   'the owner of a deleted business'])
def test_nothing_is_seen_and_nothing_changes(world, label, header):
    who, business, aal = world['who'][label]
    with As(world['dsn'], who, aal, business if header == 'names the business' else None) as c, c.transaction(force_rollback=True):
        c.execute('reset role')
        before = everything(c, world)
        got = done(world, c, who, business)
        c.execute('reset role')
        assert {k: v for k, v in got.items() if k[1] not in OWN and not (k[0] == 'read' and k[1] in SEEN)} == {}
        assert everything(c, world) == before


def test_after_the_second_step_the_same_writes_arrive(world):
    """So that the test above sees something: the same session with its second step reads, changes, adds and deletes."""
    who, business, aal = world['who']['an owner who gave it']
    with As(world['dsn'], who, aal, business) as c, c.transaction(force_rollback=True):
        got = done(world, c, who, business)
    for what, names in {'read': ('kalmex_customers', 'workspace_settings', 'tasks', 'kalmex_agent_settings', 'kalmex_local_models'),
                        'insert': ('kalmex_customers', 'tasks'), 'delete': ('kalmex_customers', 'workspace_secrets', 'kalmex_local_models')}.items():
        assert [n for n in names if (what, f'public.{n}') not in got] == [], what
    for name in ('kalmex_customers', 'workspace_settings', 'kalmex_agent_settings', 'kalmex_local_models', 'kalmex_local_model_keys'):
        assert [k for k in got if k[0].startswith('update') and k[1] == f'public.{name}'], name


# ------------------------------------------------------------------ the class: what a new rule or function may lean on

STEP = 'kalmex_private.second_step_ok'


def leaning(c) -> tuple[list, list]:
    """(the row rules, the functions) that let a signed-in person in without the second step, those with a reason left out."""
    functions = c.execute("""
        select n.nspname || '.' || p.proname, regexp_replace(p.prosrc, '--[^\n]*', '', 'g'),
               p.prosecdef and n.nspname = 'public' and p.prorettype <> 'trigger'::regtype and has_function_privilege('authenticated', p.oid, 'execute')
        from pg_proc p join pg_namespace n on n.oid = p.pronamespace
        where n.nspname in ('public', 'kalmex_private')
          and not exists (select from pg_depend d where d.objid = p.oid and d.deptype = 'e')""").fetchall()
    body = {}
    for name, text, _ in functions:
        body[name] = body.get(name, '') + text
    named = re.compile(r'\b(' + '|'.join(re.escape(n) for n in body) + r')\s*\(')
    calls = {name: set(named.findall(text)) - {name} for name, text in body.items()}

    def reached(names):
        seen, todo = set(), list(names)
        while todo:
            if (name := todo.pop()) not in seen:
                seen.add(name)
                todo += calls[name]
        return seen

    asks = {name for name in body if STEP in reached([name])}
    # who belongs to which business, answered without the second step
    loose = {name for name, text in body.items() if re.search(r'\bworkspace_members\b', text) and name not in asks}
    rules = []
    for table, rule, kind, using, check in c.execute(
            """select schemaname || '.' || tablename, policyname, permissive, qual, with_check from pg_policies
               where roles && array['authenticated', 'public', 'anon']::name[] order by 1, 2"""):
        for half in (using, check):
            if half is None or kind == 'RESTRICTIVE' or (table, rule) in RULES:          # a restrictive rule only takes away
                continue
            leans = reached(named.findall(half))
            if STEP not in leans or leans & loose or re.search(r'\bworkspace_members\b', half):
                rules.append((table, rule))
    return sorted(set(rules)), sorted(name for name, _, callable_ in functions
                                      if callable_ and name not in asks and name.removeprefix('public.') not in FUNCTIONS)


def test_every_rule_and_every_function_asks_the_second_step_or_says_why_not(world):
    with psycopg.connect(world['dsn'], autocommit=True) as c:
        assert leaning(c) == ([], [])
        there = {(t, n) for t, n in c.execute("select schemaname || '.' || tablename, policyname from pg_policies")}
        names = {n for n, in c.execute("select proname::text from pg_proc where pronamespace = 'public'::regnamespace")}
    assert set(RULES) <= there and set(FUNCTIONS) <= names, 'a reason for something that is gone'


@pytest.mark.parametrize('plant, seen', [
    ("create policy planted on public.tasks for update to authenticated using (user_id in (select kalmex_private.all_my_workspaces()))",
     ([('public.tasks', 'planted')], [])),
    ("create policy planted on public.tasks for delete to authenticated using (user_id in (select kalmex_private.my_workspaces()) "
     "or user_id in (select kalmex_private.all_my_workspaces()))", ([('public.tasks', 'planted')], [])),
    ("create policy planted on public.tasks for select to authenticated using (user_id in (select m.workspace_id from public.workspace_members m "
     "where m.user_id = kalmex_private.signed_in_person() and kalmex_private.my_role(m.workspace_id) is not null))", ([('public.tasks', 'planted')], [])),
    ("create policy planted on public.tasks for insert to authenticated with check (true)", ([('public.tasks', 'planted')], [])),
    ("create function public.planted() returns bigint language sql security definer as 'select count(*) from public.tasks'; "
     "grant execute on function public.planted() to authenticated", ([], ['public.planted'])),
])
def test_a_new_one_that_does_not_ask_is_seen(world, plant, seen):
    with psycopg.connect(world['dsn'], autocommit=True) as c, c.transaction(force_rollback=True):
        c.execute(plant)
        assert leaning(c) == seen
