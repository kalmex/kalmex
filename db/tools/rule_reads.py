"""What a row rule reads, from PostgreSQL's own parse of it.

A row rule runs with the rights of the person reading, so every table it reads must be one the signed-in role may
read, or be reached through a helper that runs as its owner (security definer). The first guard looked for the table
after FROM or JOIN in the rule's text and missed a comma join (FROM a, b), so nothing here reads the text. PostgreSQL
keeps every rule already parsed and analysed (pg_policy.polqual and polwithcheck, the node trees its planner uses):
each table the rule reads, wherever it is written (a join, a comma join, a subquery, IN, EXISTS, a CTE, LATERAL), is a
range table entry there, with the rights the executor will check (RTEPERMISSIONINFO: the table, the rights and the
columns). Each function the rule calls is there too, by its id:

  security definer          runs as its owner: what it reads is not the person's to read (a kalmex_private helper)
  security invoker, SQL     runs as the person: its body is read the same way (PostgreSQL parses it, BEGIN ATOMIC)
  security invoker, other   runs as the person, but PostgreSQL keeps no parse of a PL/pgSQL body: reported, and
                            db/tests/test_browser_role_rights.py evaluates every rule as the signed-in person, which runs it
  C and internal            the server's own code: reads no table

A view the rule reads is checked like a table; one that runs as the person (security_invoker) is read through too.

    reads(conn, role, tree)   every (table, why) the role may not read in a parsed expression, following functions
"""
from __future__ import annotations

ACL_SELECT = 1 << 1                 # src/include/nodes/parsenodes.h (ACL_INSERT is 1 << 0)
FIRST_LOW_INVALID = -7              # FirstLowInvalidHeapAttributeNumber: the column numbers in a bitmap are offset by it
USER_SCHEMAS_SKIP = ('pg_catalog', 'information_schema')


# ------------------------------------------------------------------ the node tree, as PostgreSQL writes it

def tokens(text: str):
    """pg_strtok (src/backend/nodes/read.c): tokens split at white space and at ( ) { }, which are tokens of their
    own; a backslash takes the next character literally."""
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in ' \t\n\r':
            i += 1
            continue
        if ch in '(){}':
            yield ch
            i += 1
            continue
        out = []
        while i < n and text[i] not in ' \t\n\r(){}':
            if text[i] == '\\' and i + 1 < n:
                out.append(text[i + 1])
                i += 2
            else:
                out.append(text[i])
                i += 1
        yield ''.join(out)


def parse(text: str | None):
    """A node tree as Python: a node is a dict {'': NAME, field: value}, a list is a list (a bitmap or an integer
    list keeps its letter first: ['b', '9', '10']), anything else a string or a list of strings (a Datum: '4 [ 1 0 ]')."""
    if not text:
        return None
    stream = list(tokens(text))
    pos = 0

    def value():
        nonlocal pos
        tok = stream[pos]
        if tok == '{':
            pos += 1
            node = {'': stream[pos]}
            pos += 1
            while stream[pos] != '}':
                field = stream[pos]
                pos += 1
                parts = []
                while stream[pos] != '}' and not stream[pos].startswith(':'):
                    parts.append(value())
                node[field[1:]] = parts[0] if len(parts) == 1 else parts
            pos += 1
            return node
        if tok == '(':
            pos += 1
            items = []
            while stream[pos] != ')':
                items.append(value())
            pos += 1
            return items
        pos += 1
        return tok

    out = [value()]
    while pos < len(stream):
        out.append(value())
    return out[0] if len(out) == 1 else out


def nodes(tree):
    """Every node of a parsed tree, depth first."""
    stack = [tree]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            yield item
            stack.extend(v for k, v in item.items() if k)
        elif isinstance(item, list):
            stack.extend(item)


def _ints(value) -> list[int]:
    if isinstance(value, list):
        return [int(x) for x in value if isinstance(x, str) and x.lstrip('-').isdigit()]
    return []


def permissions(tree) -> list[tuple[int, int, list[int]]]:
    """(relation oid, required rights, selected column numbers) of every relation the expression reads, as the
    executor checks them. PostgreSQL 16 and later keep them in RTEPERMISSIONINFO; before 16 in RANGETBLENTRY."""
    out = []
    for node in nodes(tree):
        if node[''] == 'RTEPERMISSIONINFO' or (node[''] == 'RANGETBLENTRY' and 'requiredPerms' in node):
            cols = [b + FIRST_LOW_INVALID for b in _ints(node.get('selectedCols'))]
            out.append((int(node['relid']), int(node['requiredPerms']), cols))
    return out


def relations(tree) -> list[int]:
    """Every table, view or other relation in a range table of the expression (rtekind 0, RTE_RELATION)."""
    return [int(n['relid']) for n in nodes(tree) if n[''] == 'RANGETBLENTRY' and n.get('rtekind') == '0']


def functions(tree) -> set[int]:
    """Every function the expression calls: a call, an operator's function, an aggregate, a window function."""
    out = set()
    for n in nodes(tree):
        for key in ('funcid', 'opfuncid', 'aggfnoid', 'winfnoid'):
            if key in n and str(n[key]).isdigit() and int(n[key]):
                out.add(int(n[key]))
    return out


# ------------------------------------------------------------------ the rights of a role, as the executor checks them

def may_read(conn, role: str, relid: int, cols: list[int]) -> bool:
    """ExecCheckOneRelPerms for SELECT: the table's right, or else the right on every column read (the whole row is
    column 0: every column), or on any column when the expression reads none (count(*), EXISTS (SELECT 1 ...))."""
    if conn.execute('select pg_catalog.has_table_privilege(%s, %s::oid, %s)', (role, relid, 'SELECT')).fetchone()[0]:
        return True
    cols = [c for c in cols if c >= 0]
    if not cols:
        return conn.execute('select pg_catalog.has_any_column_privilege(%s, %s::oid, %s)',
                            (role, relid, 'SELECT')).fetchone()[0]
    if 0 in cols:
        return False
    return all(conn.execute('select pg_catalog.has_column_privilege(%s, %s::oid, %s::smallint, %s)',
                            (role, relid, c, 'SELECT')).fetchone()[0] for c in cols)


def name_of(conn, relid: int) -> str:
    return conn.execute('select %s::oid::regclass::text', (relid,)).fetchone()[0]


def function_body(conn, oid: int):
    """The parse of an SQL function's body: its own (BEGIN ATOMIC), or PostgreSQL's parse of the text, made by
    creating the same function with BEGIN ATOMIC in a transaction that is rolled back. None: no SQL body."""
    lang, body, src, args, result = conn.execute(
        'select l.lanname, p.prosqlbody::text, p.prosrc, pg_catalog.pg_get_function_arguments(p.oid), '
        'pg_catalog.pg_get_function_result(p.oid) from pg_catalog.pg_proc p '
        'join pg_catalog.pg_language l on l.oid = p.prolang where p.oid = %s', (oid,)).fetchone()
    if lang != 'sql':
        return None
    if body:
        return parse(body)
    text = (src or '').strip().rstrip(';').strip()
    try:
        with conn.transaction(force_rollback=True):
            conn.execute(f'create function pg_temp.kalmex_rule_reads_probe({args}) returns {result} language sql '
                         f'begin atomic\n{text}\n; end')
            got = conn.execute("select p.prosqlbody::text from pg_catalog.pg_proc p where p.proname = "
                               "'kalmex_rule_reads_probe' and p.pronamespace = pg_catalog.pg_my_temp_schema()").fetchone()
    except Exception as exc:  # noqa: BLE001 - reported as not read
        raise ValueError(f'PostgreSQL could not parse the body: {str(exc).splitlines()[0]}') from None
    return parse(got[0])


def reads(conn, role: str, tree, *, path: str = '', seen: set | None = None, notes: list | None = None) -> list[str]:
    """Every read in the parsed expression (and in what it calls as the person) that `role` may not do, as text.
    `notes` collects what is followed or cannot be (a PL/pgSQL function that runs as the person)."""
    seen = set() if seen is None else seen
    notes = [] if notes is None else notes
    found = []
    checked = set()
    for relid, perms, cols in permissions(tree):
        if perms & ACL_SELECT and not may_read(conn, role, relid, cols):
            found.append(f'{path}reads {name_of(conn, relid)} directly, which {role} may not read')
        checked.add(relid)
    for relid in relations(tree):
        kind, invoker = conn.execute(
            "select c.relkind, coalesce('security_invoker=true' = any(c.reloptions) "
            "or 'security_invoker=on' = any(c.reloptions), false) from pg_catalog.pg_class c where c.oid = %s",
            (relid,)).fetchone()
        if relid not in checked and not may_read(conn, role, relid, []):
            found.append(f'{path}reads {name_of(conn, relid)} directly, which {role} may not read')
        if kind == 'v' and invoker and ('v', relid) not in seen:
            seen.add(('v', relid))
            for (action,) in conn.execute('select ev_action::text from pg_catalog.pg_rewrite where ev_class = %s',
                                          (relid,)).fetchall():
                found += reads(conn, role, parse(action), path=f'{path}view {name_of(conn, relid)} (runs as the '
                               'person): ', seen=seen, notes=notes)
    for oid in sorted(functions(tree)):
        if ('f', oid) in seen:
            continue
        seen.add(('f', oid))
        schema, sig, definer, lang = conn.execute(
            'select n.nspname, p.oid::regprocedure::text, p.prosecdef, l.lanname from pg_catalog.pg_proc p '
            'join pg_catalog.pg_namespace n on n.oid = p.pronamespace join pg_catalog.pg_language l on l.oid = p.prolang '
            'where p.oid = %s', (oid,)).fetchone()
        if schema in USER_SCHEMAS_SKIP or definer or lang in ('c', 'internal'):
            continue
        if lang != 'sql':
            notes.append(f'{path}calls {sig} ({lang}, runs as the person): PostgreSQL keeps no parse of its body')
            continue
        try:
            body = function_body(conn, oid)
        except ValueError as exc:
            found.append(f'{path}calls {sig} (runs as the person): {exc}')
            continue
        notes.append(f'{path}calls {sig} (sql, runs as the person): its body is read too')
        found += reads(conn, role, body, path=f'{path}{sig} (runs as the person): ', seen=seen, notes=notes)
    return found


COMMAND_RIGHT = {'r': 'SELECT', 'a': 'INSERT', 'w': 'UPDATE', 'd': 'DELETE'}


def rules(conn) -> list[dict]:
    """Every row rule, with the browser roles it is written for: authenticated when it names it (or PUBLIC), anon
    when it names anon, or PUBLIC while anon holds the right of its command on the table (anon holds none on a public
    table today). A rule for the signed-in role must be one that role can run, even while no grant lets the rule run
    yet (a write rule on a table only the server writes): a later grant must not turn it into a refusal."""
    out = []
    for oid, schema, table, name, cmd, roles, qual, check in conn.execute(
            'select p.polrelid, n.nspname, c.relname, p.polname, p.polcmd, '
            "array(select case r when 0 then 'PUBLIC' else pg_catalog.pg_get_userbyid(r) end from unnest(p.polroles) r), "
            'p.polqual::text, p.polwithcheck::text from pg_catalog.pg_policy p '
            'join pg_catalog.pg_class c on c.oid = p.polrelid join pg_catalog.pg_namespace n on n.oid = c.relnamespace '
            'order by 2, 3, 4').fetchall():
        rights = [COMMAND_RIGHT[cmd]] if cmd in COMMAND_RIGHT else list(COMMAND_RIGHT.values())
        acting = []
        if 'PUBLIC' in roles or 'authenticated' in roles:
            acting.append('authenticated')
        if 'anon' in roles or ('PUBLIC' in roles and any(
                conn.execute('select pg_catalog.has_table_privilege(%s, %s::oid, %s) or '
                             'pg_catalog.has_any_column_privilege(%s, %s::oid, %s)',
                             ('anon', oid, right, 'anon', oid, right)).fetchone()[0] for right in rights)):
            acting.insert(0, 'anon')
        out.append({'oid': oid, 'table': f'{schema}.{table}', 'name': name, 'cmd': cmd, 'roles': acting,
                    'qual': parse(qual), 'check': parse(check)})
    return out
