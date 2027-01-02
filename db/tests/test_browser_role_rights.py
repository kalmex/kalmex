"""No row rule and no backend read needs a right the signed-in role does not have.

The browser roles (anon, authenticated) get no read and no write on a new table: a migration that wants one grants it by
name. A rule that reads another table runs with the rights of the person who reads, so a rule that asks a table without
such a grant is refused (42501) for everybody.

  a new table            gives the browser roles neither a read nor a write
  every rule reads       the signed-in owner, an admin and a member read every table that has a rule for them, with and
                         without naming the business: any 42501 fails
  the rule guard         no row rule reads a table the signed-in role may not read except through a helper that runs
                         as its owner: every rule as PostgreSQL parsed it (db/tools/rule_reads.py: comma joins,
                         subqueries, CTEs, the functions a rule calls and what they read as the person), and every
                         rule run as the signed-in owner, admin and member over a stand-in row; no function that runs
                         as the signed-in person (or as a trigger of a table the person writes) reads such a table
  the backend guard      no backend read with a person's client of a table the signed-in role may not read
                         (db/tools/person_reads.py); the auth gate's object checks read only tables the person may read
  the whole path         the Facts window loads for the owner, an admin and a member, the memory of a chat turn reads
                         the facts (an admin's turn holds the shared fact of a member), and who is in the business and
                         its name answer for everybody in it
"""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

import httpx
import psycopg
import pytest

from db.tests.seed import Plan

ROOT = Path(__file__).resolve().parents[2]
ROLES = ('anon', 'authenticated')


def table_rights(c) -> dict:
    """{table: {role: [privileges]}} of the browser roles on every public table."""
    out = {t: {r: [] for r in ROLES} for (t,) in c.execute(
        "select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
        "where n.nspname = 'public' and c.relkind in ('r', 'p', 'v', 'm')").fetchall()}
    for t, role, priv in c.execute(
            "select table_name, grantee, privilege_type from information_schema.role_table_grants "
            "where table_schema = 'public' and grantee in ('anon', 'authenticated')").fetchall():
        out[t][role].append(priv)
    return {t: {r: sorted(p) for r, p in v.items()} for t, v in out.items()}


def default_rights(c) -> dict:
    """The default privileges of the migration role in public for the browser roles (and everyone), as letters."""
    kinds = {'r': 'tables', 'S': 'sequences', 'f': 'functions'}
    out = {k: {} for k in kinds.values()}
    for kind, acl in c.execute(
            "select d.defaclobjtype, d.defaclacl::text from pg_default_acl d join pg_namespace n "
            "on n.oid = d.defaclnamespace where n.nspname = 'public' "
            "and d.defaclrole = (select r.oid from pg_roles r where r.rolname = current_user)").fetchall():
        for item in acl.strip('{}').split(','):
            who, rest = item.split('=', 1)
            who = who or 'PUBLIC'
            if who in ROLES or who == 'PUBLIC':
                out[kinds[kind]][who] = rest.split('/')[0]
    return out


# ------------------------------------------------------------------ a new table

def test_a_new_table_gives_the_browser_roles_no_read_and_no_write(app_stack):
    with db(app_stack) as c:
        defaults = default_rights(c)
    read_or_write = set('arwdD')                         # insert, select, update, delete, truncate
    assert not {who for who, letters in defaults['tables'].items() if set(letters) & read_or_write}, defaults
    assert not defaults['sequences'] and not defaults['functions'], defaults


# ------------------------------------------------------------------ every rule reads

def db(s):
    return psycopg.connect(s.stack.dsn(), autocommit=True)


def rest(s, method, path, person, ws, **kw):
    return httpx.request(method, f'{s.stack.url}/rest/v1/{path}', headers={
        'apikey': s.stack.anon_key, 'Content-Type': 'application/json', 'Prefer': 'return=representation',
        'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws}, timeout=30, **kw)


def keep(s, person, ws, message, fact):
    """A fact the person states in their own chat, kept with their own token."""
    cid = s.call('POST', '/brain/v2/chats', person.token, ws).json()['conversation_id']
    tid = str(uuid.uuid4())
    with db(s) as c:
        c.execute('insert into public.kalmex_chat_turns (id, user_id, conversation_id, author_id, message, status) '
                  "values (%s, %s, %s, %s, %s, 'done')", (tid, ws, cid, person.user_id, message))
    r = rest(s, 'POST', 'rpc/kalmex_fact_remember', person, ws, json={'p_user': ws, 'p_turn': tid, 'p_facts': [fact]})
    assert r.status_code == 200, r.text
    return r.json()[0]['id']


@pytest.fixture(scope='module')
def team(app_stack):
    """One business with an owner, an admin and two members, a row in every business table, the
    facts on, and a member's personal fact shared with the business."""
    from services import feature_flags
    s = app_stack
    owner, ws = s.owner_with_workspace('Grants business')
    admin, member, other = s.sign_up(), s.sign_up(), s.sign_up()
    with db(s) as c:
        for p, role in ((admin, 'admin'), (member, 'member'), (other, 'member')):
            c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                      (ws, p.user_id, role))
        Plan.read(c).seed(c, ws, f'G-{uuid.uuid4().hex[:12]}')
    feature_flags.store.refresh_now()
    shared = keep(s, member, ws, 'Remember: no meat for me at team lunch.', {
        'scope': 'personal', 'shared': True, 'subject': 'pref.lunch', 'label': 'Team lunch', 'value': 'no meat',
        'category': 'preference', 'quote': 'no meat for me at team lunch'})
    business = keep(s, owner, ws, 'Remember: a bike wash is 40 ILS.', {
        'scope': 'business', 'subject': 'bike_wash.price', 'label': 'Bike wash price', 'value': '40 ILS',
        'category': 'price', 'quote': 'a bike wash is 40 ILS'})
    return {'s': s, 'ws': ws, 'owner': owner, 'admin': admin, 'member': member, 'other': other,
            'shared': shared, 'business': business}


def readable_tables(c) -> list[str]:
    """Every public table with a rule that lets the signed-in role read, on which that role may SELECT (the table or
    some of its columns)."""
    return [r[0] for r in c.execute(
        "select distinct c.relname from pg_policy p join pg_class c on c.oid = p.polrelid "
        "join pg_namespace n on n.oid = c.relnamespace where n.nspname = 'public' and p.polcmd in ('r', '*') "
        "and (p.polroles = '{0}' or (select r.oid from pg_roles r where r.rolname = 'authenticated') = any(p.polroles)) "
        "and has_any_column_privilege('authenticated', c.oid, 'SELECT') order by 1").fetchall()]


def test_every_table_with_a_rule_reads_as_owner_admin_and_member(team):
    s, ws = team['s'], team['ws']
    problems, read = [], 0
    with db(s) as c:
        tables = readable_tables(c)
        for who in ('owner', 'admin', 'member'):
            claims = json.dumps(team[who].claims)
            for header in ({}, {'x-kalmex-workspace': ws}):
                for t in tables:
                    try:
                        with c.transaction():
                            c.execute('set local role authenticated')
                            c.execute("select set_config('request.jwt.claims', %s, true)", (claims,))
                            c.execute("select set_config('request.headers', %s, true)", (json.dumps(header),))
                            c.execute(f'select count(*) from public.{t}').fetchone()
                            read += 1
                    except psycopg.errors.InsufficientPrivilege as exc:
                        problems.append(f'{t} as the {who}{" naming the business" if header else ""}: 42501 '
                                        f'{str(exc).splitlines()[0]}')
    print(f'\n[grants] {len(tables)} tables with a rule, {read} reads as owner, admin and member; '
          f'{len(problems)} refused')
    for p in problems:
        print(f'[grants] REFUSED {p}')
    assert len(tables) >= 40
    assert not problems, problems


# ------------------------------------------------------------------ the rule guard

def test_no_row_rule_reads_a_table_the_person_may_not_read_except_through_a_private_helper(team):
    """A row rule runs with the rights of the person reading. It may read a table directly only when the signed-in
    role holds SELECT on it (that table's own rules then decide what the person reaches
    through it, which several chat rules use on purpose: a fact event is readable while its turn is); any other table
    only through a helper that runs as its owner. Read from PostgreSQL's own parse of every rule, not from its text:
    a comma join, a subquery, a CTE or LATERAL is a range table entry there like a join, and a function the rule
    calls that runs as the person is read the same way."""
    from db.tools import rule_reads
    found, direct, notes, checked = [], set(), [], 0
    with psycopg.connect(team['s'].stack.dsn(), autocommit=True) as c:
        c.execute("set search_path to ''")
        rules = rule_reads.rules(c)
        for rule in rules:
            for role in rule['roles']:
                for part, tree in (('using', rule['qual']), ('with check', rule['check'])):
                    if tree is None:
                        continue
                    checked += 1
                    where = f"{rule['table']} rule {rule['name']} ({part}, as {role}): "
                    found += rule_reads.reads(c, role, tree, path=where, notes=notes)
                    direct |= {f"{rule['table']} rule {rule['name']} reads {rule_reads.name_of(c, r)}"
                               for r in rule_reads.relations(tree)}
    print(f'\n[grants] {len(rules)} row rules, {checked} conditions read from their parse; {len(direct)} direct reads '
          f'of a table the person may read; {len(found)} of a table the person may not read')
    for f in sorted(direct):
        print(f'[grants] direct (its own rules decide) {f}')
    for n in sorted(set(notes)):
        print(f'[grants] followed {n}')
    for f in sorted(set(found)):
        print(f'[grants] DIRECT {f}')
    assert len(rules) >= 100 and checked >= 150
    assert not found, sorted(set(found))


def stand_in_row(c, oid) -> str:
    """One row of nulls with the columns of a table, to evaluate a rule's condition without reading the table."""
    cols = c.execute('select a.attname, pg_catalog.format_type(a.atttypid, a.atttypmod) from pg_catalog.pg_attribute a '
                     'where a.attrelid = %s and a.attnum > 0 and not a.attisdropped order by a.attnum', (oid,)).fetchall()
    return ', '.join(f'null::{t} as "{n}"' for n, t in cols)


def test_every_rule_runs_as_the_signed_in_owner_admin_and_member(team):
    """Every condition of every row rule for the signed-in role (read and write rules alike), run as that role with
    the rights of this database over a stand-in row of its table, as the owner, an admin and a member, with and without
    naming the business. PostgreSQL checks the rights of every table the condition reads before it runs it, and runs every
    function in it, so a PL/pgSQL function that runs as the person and reads a table it may not (which no parse can
    show) is refused here too. Any 42501 fails."""
    s, ws = team['s'], team['ws']
    problems, runs = [], 0
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("set search_path to ''")
        rules = c.execute(
            'select p.polrelid, c.relname, p.polname, pg_catalog.pg_get_expr(p.polqual, p.polrelid), '
            'pg_catalog.pg_get_expr(p.polwithcheck, p.polrelid) from pg_catalog.pg_policy p '
            "join pg_catalog.pg_class c on c.oid = p.polrelid where p.polroles = '{0}' or "
            "(select r.oid from pg_catalog.pg_roles r where r.rolname = 'authenticated') = any(p.polroles)").fetchall()
        for oid, table, name, qual, check in rules:
            row = stand_in_row(c, oid)
            for part, condition in (('using', qual), ('with check', check)):
                if not condition:
                    continue
                for who in ('owner', 'admin', 'member'):
                    for header in ({}, {'x-kalmex-workspace': ws}):
                        try:
                            with c.transaction():
                                c.execute('set local role authenticated')
                                c.execute("select set_config('request.jwt.claims', %s, true)",
                                          (json.dumps(team[who].claims),))
                                c.execute("select set_config('request.headers', %s, true)", (json.dumps(header),))
                                c.execute(f'select ({condition}) from (select {row}) as "{table}"').fetchall()
                                runs += 1
                        except psycopg.errors.InsufficientPrivilege as exc:
                            problems.append(f'{table} rule {name} ({part}) as the {who}: 42501 '
                                            f'{str(exc).splitlines()[0]}')
    print(f'\n[grants] {len(rules)} rules for the signed-in role, {runs} conditions run; {len(problems)} refused')
    for p in sorted(set(problems)):
        print(f'[grants] REFUSED {p}')
    assert len(rules) >= 100
    assert not problems, sorted(set(problems))


def test_no_function_that_runs_as_the_person_reads_a_table_the_person_may_not_read(team):
    """Every function the signed-in role may call, and every trigger function of a public table, that runs with the
    person's rights (not security definer). An SQL body is read from PostgreSQL's parse of it (db/tools/rule_reads.py);
    PostgreSQL keeps no parse of a PL/pgSQL body, so that is searched for the names of the tables the person may not
    read."""
    from db.tools import rule_reads
    found, parsed = [], 0
    with psycopg.connect(team['s'].stack.dsn(), autocommit=True) as c:
        blocked = [r[0] for r in c.execute(
            "select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            "where n.nspname = 'public' and c.relkind in ('r', 'p', 'v', 'm') "
            "and not has_any_column_privilege('authenticated', c.oid, 'SELECT')").fetchall()]
        pattern = re.compile(r'\b(?:from|join|update|into)\s+(?:only\s+)?(?:public\.)?('
                             + '|'.join(map(re.escape, blocked)) + r')\b', re.I)
        functions = c.execute(
            "select p.oid, n.nspname || '.' || p.proname || '(' || pg_get_function_identity_arguments(p.oid) || ')', "
            'l.lanname, p.prosrc from pg_proc p join pg_namespace n on n.oid = p.pronamespace '
            'join pg_language l on l.oid = p.prolang '
            "where n.nspname in ('public', 'kalmex_private') and p.prokind in ('f', 'p') and not p.prosecdef "
            "and l.lanname not in ('c', 'internal') and (has_function_privilege('authenticated', p.oid, 'EXECUTE') "
            "or p.oid in (select t.tgfoid from pg_trigger t join pg_class tc on tc.oid = t.tgrelid "
            "join pg_namespace tn on tn.oid = tc.relnamespace where tn.nspname = 'public' and not t.tgisinternal))"
        ).fetchall()
        for oid, sig, lang, src in functions:
            if lang == 'sql':
                parsed += 1
                try:
                    found += rule_reads.reads(c, 'authenticated', rule_reads.function_body(c, oid), path=f'{sig}: ')
                except ValueError as exc:
                    found.append(f'{sig}: {exc}')
            else:
                found += [f'{sig} reads public.{t}' for t in sorted(set(m.group(1) for m in pattern.finditer(src or '')))]
    print(f'\n[grants] {len(blocked)} tables the signed-in role may not read; {len(functions)} functions run as the '
          f'person ({parsed} SQL, read from their parse); {len(found)} read one of them')
    for f in found:
        print(f'[grants] INVOKER {f}')
    assert blocked and functions
    assert not found, found


# ------------------------------------------------------------------ the backend guard

def test_no_backend_read_with_a_persons_client_of_a_table_the_person_may_not_read(team):
    """db/tools/person_reads.py over the whole backend, with the signed-in role's rights in this database."""
    from db.tools import person_reads
    from services.auth import OBJECT_RULES, route_rule
    with psycopg.connect(team['s'].stack.dsn()) as c:
        limited, tables = person_reads.rights_from_database(c)
    reads, found = person_reads.scan(ROOT / 'backend', limited, tables, lambda m, p: route_rule(m, p)['kind'],
                                     OBJECT_RULES)
    print(f'\n[grants] {len(limited)} tables the signed-in role may not read whole; {len(reads)} backend reads of '
          f"them; {len(found)} with a client that may be a person's")
    for r in reads:
        print(f'[grants] read {r.verdict} {r.where} {r.function}: {r.proof[:160]}')
    for f in found:
        print(f'[grants] PERSON {f}')
    assert len(reads) >= 10
    assert not found, found


# ------------------------------------------------------------------ the whole path

def test_the_facts_window_loads_for_the_owner_an_admin_and_a_member(team):
    s, ws = team['s'], team['ws']
    for how in ('the Facts window', 'the row rule (REST)'):
        seen = {}
        for who in ('owner', 'admin', 'member', 'other'):
            if how == 'the Facts window':
                r = s.call('GET', '/facts', team[who].token, ws)
                assert r.status_code == 200, f'{how} as the {who}: {r.status_code} {r.text[:300]}'
                seen[who] = {f['id'] for f in r.json().get('facts', [])}
            else:
                r = rest(s, 'GET', 'kalmex_stated_facts?select=id', team[who], ws)
                assert r.status_code == 200, f'{how} as the {who}: {r.status_code} {r.text[:300]}'
                seen[who] = {f['id'] for f in r.json()}
        # the same meaning as before: the business fact for everyone, the shared personal fact for its person and the
        # owners and admins, never for another member
        assert all(team['business'] in ids for ids in seen.values()), (how, seen)
        assert all(team['shared'] in seen[who] for who in ('owner', 'admin', 'member')), (how, seen)
        assert team['shared'] not in seen['other'], (how, seen)


def test_the_team_list_and_the_business_answer_the_owner_an_admin_and_a_member(team):
    """Who is in the business and its name, with their own token: the signed-in role reads neither
    workspace_members nor workspaces directly, so both come from the functions every member may call."""
    from services import tenancy
    from services.supabase_client import RequestAccess
    s, ws = team['s'], team['ws']
    roles = {'owner': 'owner', 'admin': 'admin', 'member': 'member', 'other': 'member'}
    for who in roles:
        client = RequestAccess(team[who].token, ws).client()
        assert {p: tenancy.member_role(client, ws, team[p].user_id) for p in roles} == roles, who
        r = s.call('GET', f'/workspaces/{ws}', team[who].token, ws)
        assert r.status_code == 200 and r.json()['role'] == roles[who] and r.json()['name'], r.text


def test_a_chat_turn_reads_the_facts_with_the_persons_own_token(team):
    """The facts as the chat reads them (services/mind/facts.py), outside a request: the role comes from
    the database, not from the request's principal."""
    from db.tests.facts_read import facts_text
    from services.supabase_client import RequestAccess
    s, ws = team['s'], team['ws']
    got = {}
    for who in ('owner', 'admin', 'member', 'other'):
        client = RequestAccess(team[who].token, ws).client()
        got[who] = facts_text(client, ws, team[who].user_id)       # a refusal of the database surfaces here as itself (42501)
    assert all('40 ILS' in t for t in got.values()), got
    assert 'no meat' in got['admin'] and 'no meat' in got['owner'] and 'no meat' in got['member'], got
    assert 'no meat' not in got['other'], got['other']
