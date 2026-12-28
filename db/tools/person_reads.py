"""Every backend read with a person's database client of a table the signed-in role may not read (FACTS-READ-FIX,
fix round 1).

Inside a person's request the backend's database client carries the person's own token (services/supabase_client.py:
get_supabase() is RequestAccess.client(), a ScopedClient), so the database answers with the signed-in role's rights.
On the hosted database that role may not read workspace_members, workspaces, workspace_invites, the flag tables and
some others at all, and two tables only in some columns. A read of one of them with a person's client fails there
(42501) and, swallowed, turns into a wrong answer (the metrics of 13 Nov answered "source failing"). The first guard
covered two named functions; this one reads the whole backend (every file outside tests/ and scripts/, like the
service key audit) with Python's own parser.

A read is a call `<client>.table(<name>)` or `.from_(<name>)` (not a storage bucket). Its table is the literal, the
module constant it names, or, for any other expression (a variable filled from a table of sources, say), every table
name written in that module: a read whose table cannot be named is counted for each table it could be. A function
that only passes its own parameter on (`def rows(name): ... .table(name)`) is followed to its callers. A read of a
table the role may not read is allowed only where the client is the server's own, proven from the code:

  scope       it runs inside `with service_scope(...)`, `bound_job(...)` or `worker_calls(...)`, or a context manager
              of the same module that opens one of them
  client      the client is made by service_client(), lookup_client() or a function whose every return is one of
              them (directly, or a local name every assignment of which is one of them)
  no request  the client is get_supabase() (or a name only ever assigned it), read after
              `if ...in_request(): return` (or raise) at the top of the same function: outside a person's request
              it is the server's own (a job's bound client, a trusted scope's)
  bound       the read sits where the client is the worker's own WorkspaceBoundClient (made from the service key
              only): inside `if isinstance(client, WorkspaceBoundClient)` or a function that is only that test, in
              the else of its negation, or after `if not <bound>: return`, for the same plain client name
  route       the function is the handler of an admin or callback route (services/auth.py ROUTE_RULES): the auth gate
              runs those in a service scope, never with a person's token
  callers     every use of the function, in the whole backend, is itself proven by one of these (a function nobody
              calls, or one handed to a table at module level, is not)

A read of a table the role may read only in some columns passes when every column it selects or filters on is one
of them, written as literals. Anything else is a finding. The rights come from the caller: the staging export
(db/live/staging-grants-*.json) for the backend tests, the migration-built database with staging's rights for the
database tests.
"""
from __future__ import annotations

import ast
import json
from dataclasses import dataclass, field
from pathlib import Path

SERVICE_SCOPES = {'service_scope', 'bound_job', 'worker_calls'}
SERVICE_CLIENTS = {'service_client', 'lookup_client', '_service_client'}
BOUND_CLIENTS = {'WorkspaceBoundClient'}      # services/background/job_client.py: built from the service key only
READS = ('table', 'from_')
WRITES = {'insert', 'upsert', 'update'}
FILTERS = {'eq', 'neq', 'gt', 'gte', 'lt', 'lte', 'like', 'ilike', 'is_', 'in_', 'contains', 'contained_by', 'order',
           'filter', 'not_', 'like_all_of', 'like_any_of', 'ilike_all_of', 'ilike_any_of', 'overlaps', 'text_search',
           'fts', 'plfts', 'phfts', 'wfts', 'match', 'or_'}
ROUTE_METHODS = {'get': 'GET', 'post': 'POST', 'put': 'PUT', 'patch': 'PATCH', 'delete': 'DELETE', 'websocket': 'WS'}


# ------------------------------------------------------------------ the rights

def rights_from_export(path: Path) -> tuple[dict, set]:
    """({table: readable columns (empty: none)} for every table the signed-in role may not read whole, every table
    name) from the staging export. A name the residue guard refuses is kept there as a digest; it is never read by
    name in the backend, so it is left out."""
    snap = json.loads(Path(path).read_text(encoding='utf-8'))
    limited = {}
    for table, roles in snap['tables'].items():
        if table.startswith('sha256:'):
            continue
        if 'SELECT' not in roles['authenticated']:
            limited[table] = set(snap['columns'].get(table, {}).get('authenticated', {}).get('SELECT', []))
    return limited, {t for t in snap['tables'] if not t.startswith('sha256:')}


def rights_from_database(conn) -> tuple[dict, set]:
    """The same, read from a database (the signed-in role's rights as they are there)."""
    names = [r[0] for r in conn.execute(
        "select c.relname from pg_catalog.pg_class c join pg_catalog.pg_namespace n on n.oid = c.relnamespace "
        "where n.nspname = 'public' and c.relkind in ('r', 'p', 'v', 'm')").fetchall()]
    limited = {}
    for t in names:
        if not conn.execute("select pg_catalog.has_table_privilege('authenticated', %s, 'SELECT')",
                            (f'public.{t}',)).fetchone()[0]:
            limited[t] = {r[0] for r in conn.execute(
                "select a.attname from pg_catalog.pg_attribute a where a.attrelid = %s::regclass and a.attnum > 0 "
                "and not a.attisdropped and pg_catalog.has_column_privilege('authenticated', a.attrelid, a.attnum, "
                "'SELECT')", (f'public.{t}',)).fetchall()}
    return limited, set(names)


# ------------------------------------------------------------------ the code

@dataclass
class Func:
    module: str
    qual: str
    node: ast.AST
    parent: 'Func | None'
    params: list
    is_method: bool


@dataclass
class Site:
    """A place in the code: its module, line, the function it is in (None: module level) and the `with` calls around
    it inside that function."""
    module: str
    line: int
    func: 'Func | None'
    withs: list


@dataclass
class Read:
    site: Site
    tables: set
    chain: list                     # the calls after the read: [(name, args, keywords)]
    receiver: ast.AST | None
    via: str = ''                   # a function that passes its parameter on, when the read is its call
    verdict: str = ''
    proof: str = ''


@dataclass
class Module:
    name: str
    path: Path
    tree: ast.AST
    consts: dict = field(default_factory=dict)
    strings: set = field(default_factory=set)
    imports: dict = field(default_factory=dict)          # local name -> (module, attribute or None)
    prefixes: dict = field(default_factory=dict)         # router variable -> path prefix


def module_name(rel: str) -> str:
    return rel[:-3].replace('/', '.').removesuffix('.__init__')


def code_files(backend: Path):
    for p in sorted(backend.rglob('*.py')):
        rel = p.relative_to(backend).as_posix()
        if rel.startswith(('tests/', 'scripts/')) or '/tests/' in rel:
            continue
        yield rel, p


def load(backend: Path) -> dict[str, Module]:
    mods = {}
    for rel, p in code_files(backend):
        name = module_name(rel)
        tree = ast.parse(p.read_text(encoding='utf-8'), filename=rel)
        m = Module(name, p, tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                m.strings.add(node.value)
            if isinstance(node, ast.ImportFrom):
                base = node.module or ''
                if node.level:
                    parts = name.split('.')[:-node.level] if not rel.endswith('__init__.py') else name.split('.')[:len(
                        name.split('.')) - node.level + 1]
                    base = '.'.join(parts + ([base] if base else []))
                for a in node.names:
                    m.imports[a.asname or a.name] = (base, a.name)
            elif isinstance(node, ast.Import):
                for a in node.names:
                    if a.asname:
                        m.imports[a.asname] = (a.name, None)
                    else:
                        m.imports[a.name.split('.')[0]] = (a.name.split('.')[0], None)
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                target, value = node.targets[0].id, node.value
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    m.consts[target] = value.value
                if isinstance(value, ast.Call) and _name(value.func) in ('APIRouter', 'FastAPI'):
                    m.prefixes[target] = next((k.value.value for k in value.keywords if k.arg == 'prefix'
                                               and isinstance(k.value, ast.Constant)), '')
        mods[name] = m
    return mods


def _name(expr) -> str | None:
    if isinstance(expr, ast.Name):
        return expr.id
    if isinstance(expr, ast.Attribute):
        return expr.attr
    return None


class Index:
    """Functions, their uses and the read sites of the whole backend."""

    def __init__(self, mods: dict[str, Module], route_kind):
        self.mods, self.route_kind = mods, route_kind
        self.funcs: dict[tuple, Func] = {}
        self.by_name: dict[tuple, list[Func]] = {}           # (module, bare name) -> functions of that module
        self.uses: dict[tuple, list[Site]] = {}              # function key -> places that name it
        self.calls: list[tuple[Site, ast.Call]] = []
        self.routes: dict[tuple, str] = {}                   # function key -> its route's kind
        for m in mods.values():
            self._functions(m, m.tree, None, '')
        self.by_node = {id(f.node): f for f in self.funcs.values()}
        self.attr_names: dict[str, list[Func]] = {}
        for f in self.funcs.values():
            if f.is_method or f.parent is None:
                self.attr_names.setdefault(f.qual.rsplit('.', 1)[-1], []).append(f)
        self.scope_cms = self._wrappers(SERVICE_SCOPES, self._opens_scope)
        self.client_makers = self._wrappers(SERVICE_CLIENTS, self._returns_client)
        for m in mods.values():
            self._visit(m, m.tree, None, [])

    # functions
    def _functions(self, m, node, parent, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qual = f'{prefix}{child.name}'
                params = [a.arg for a in child.args.posonlyargs + child.args.args + child.args.kwonlyargs]
                f = Func(m.name, qual, child, parent, params, isinstance(node, ast.ClassDef))
                self.funcs[(m.name, qual)] = f
                self.by_name.setdefault((m.name, child.name), []).append(f)
                for dec in child.decorator_list:
                    if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) \
                            and isinstance(dec.func.value, ast.Name) and dec.func.value.id in m.prefixes \
                            and dec.func.attr in ROUTE_METHODS and dec.args and isinstance(dec.args[0], ast.Constant):
                        path = m.prefixes[dec.func.value.id] + dec.args[0].value
                        self.routes[(m.name, qual)] = self.route_kind(ROUTE_METHODS[dec.func.attr], path)
                self._functions(m, child, f, qual + '.')
            elif isinstance(child, ast.ClassDef):
                self._functions(m, child, parent, f'{prefix}{child.name}.')
            else:
                self._functions(m, child, parent, prefix)

    def resolve(self, module: str, expr) -> list[Func]:
        """The functions an expression names: a function of this module, an imported one, or module.attribute."""
        m = self.mods.get(module)
        if m is None:
            return []
        if isinstance(expr, ast.Name):
            if (module, expr.id) in self.by_name:
                return [f for f in self.by_name[(module, expr.id)] if f.parent is None]
            imp = m.imports.get(expr.id)
            if imp and imp[1]:
                return [f for f in self.by_name.get((imp[0], imp[1]), []) if f.parent is None]
        if isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name):
            imp = m.imports.get(expr.value.id)
            if imp:
                target = f'{imp[0]}.{imp[1]}' if imp[1] else imp[0]
                return [f for f in self.by_name.get((target, expr.attr), []) if f.parent is None]
        return []

    def _wrappers(self, base: set, test) -> set:
        """Functions that are, or wrap, one of `base` (by key), found until nothing new is added."""
        found: set = set()
        while True:
            new = {key for key, f in self.funcs.items() if key not in found and test(f, base, found)}
            if not new:
                return found
            found |= new

    def _is(self, module, call, base, found) -> bool:
        if not isinstance(call, ast.Call):
            return False
        if _name(call.func) in base and not self.resolve(module, call.func):
            return True                                   # the supabase_client functions themselves
        return any((f.module, f.qual) in found or (f.qual in base and f.module == 'services.supabase_client')
                   for f in self.resolve(module, call.func))

    def _opens_scope(self, f, base, found) -> bool:
        decorated = any(_name(d.func if isinstance(d, ast.Call) else d) in ('contextmanager', 'asynccontextmanager')
                        for d in f.node.decorator_list)
        return decorated and any(isinstance(n, (ast.With, ast.AsyncWith)) and any(
            self._is(f.module, i.context_expr, base, found) for i in n.items) for n in ast.walk(f.node))

    def _returns_client(self, f, base, found) -> bool:
        rets = [n for n in ast.walk(f.node) if isinstance(n, ast.Return) and n.value is not None]
        return bool(rets) and all(self._is(f.module, r.value, base, found) for r in rets)

    # uses and calls
    def _visit(self, m, node, func, withs):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                inner = self.by_node.get(id(child))
                for dec in child.decorator_list:
                    self._visit(m, dec, func, withs)
                self._visit(m, child, inner, [])
                continue
            if isinstance(child, (ast.With, ast.AsyncWith)):
                for item in child.items:
                    self._visit(m, item, func, withs)
                inner = withs + [i.context_expr for i in child.items]
                for stmt in child.body:
                    self._note(m, stmt, func, inner)
                    self._visit(m, stmt, func, inner)
                continue
            self._note(m, child, func, withs)
            self._visit(m, child, func, withs)

    def _note(self, m, node, func, withs):
        site = Site(m.name, getattr(node, 'lineno', 0), func, list(withs))
        if isinstance(node, (ast.Name, ast.Attribute)) and isinstance(getattr(node, 'ctx', None), ast.Load):
            for f in self.resolve(m.name, node) or self._nested(func, node):
                self.uses.setdefault((f.module, f.qual), []).append(site)
            if isinstance(node, ast.Attribute) and not self.resolve(m.name, node) and node.attr not in READS:
                # a method or a function reached through an object: every function of that name is used here
                for f in self.attr_names.get(node.attr, ()):
                    self.uses.setdefault((f.module, f.qual), []).append(site)
        if isinstance(node, ast.Call):
            self.calls.append((site, node))

    def _nested(self, func, node) -> list[Func]:
        """A function defined inside an enclosing function, named from there."""
        if not isinstance(node, ast.Name):
            return []
        scope = func
        while scope is not None:
            hit = self.funcs.get((scope.module, f'{scope.qual}.{node.id}'))
            if hit is not None:
                return [hit]
            scope = scope.parent
        return []


# ------------------------------------------------------------------ the reads

def chain_after(call: ast.Call, parents: dict) -> list:
    """The calls chained after the read: client.table(t).select('a').eq('b', x) -> [select('a'), eq('b', x)]."""
    out, node = [], call
    while True:
        attr = parents.get(id(node))
        if not isinstance(attr, ast.Attribute):
            return out
        outer = parents.get(id(attr))
        if not isinstance(outer, ast.Call) or outer.func is not attr:
            return out
        out.append((attr.attr, outer.args, outer.keywords))
        node = outer


def table_names(idx: Index, site: Site, arg, tables: set):
    """(tables, parameter): the tables an argument can name, or the parameter of the function it passes on."""
    m = idx.mods[site.module]
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return {arg.value}, None
    if isinstance(arg, ast.Name):
        if arg.id in m.consts:
            return {m.consts[arg.id]}, None
        if site.func is not None and arg.id in site.func.params:
            return set(), arg.id
    if isinstance(arg, ast.Attribute) and isinstance(arg.value, ast.Name):
        imp = m.imports.get(arg.value.id)
        target = idx.mods.get(f'{imp[0]}.{imp[1]}' if imp and imp[1] else imp[0]) if imp else None
        if target is not None and arg.attr in target.consts:
            return {target.consts[arg.attr]}, None
    return {s for s in m.strings if s in tables}, None


def reads(idx: Index, tables: set) -> list[Read]:
    parents = {}
    for m in idx.mods.values():
        for node in ast.walk(m.tree):
            for child in ast.iter_child_nodes(node):
                parents[id(child)] = node
    out, passes = [], {}
    for site, call in idx.calls:
        f = call.func
        if not (isinstance(f, ast.Attribute) and f.attr in READS and call.args):
            continue
        if _name(f.value) == 'storage' or (isinstance(f.value, ast.Call) and _name(f.value.func) == 'storage'):
            continue                                      # a storage bucket, not a table
        names, param = table_names(idx, site, call.args[0], tables)
        if param is not None:
            if site.func.qual.rsplit('.', 1)[-1] not in READS:      # the clients' own table() pass it on by design
                passes[(site.func.module, site.func.qual)] = (param, site.func.params.index(param))
            continue
        out.append(Read(site, names, chain_after(call, parents), f.value))
    for site, call in idx.calls:                           # the callers of a function that passes a table name on
        for target in idx.resolve(site.module, call.func):
            key = (target.module, target.qual)
            if key not in passes:
                continue
            param, pos = passes[key]
            pos -= 1 if target.is_method else 0
            arg = next((k.value for k in call.keywords if k.arg == param), None)
            if arg is None and len(call.args) > pos:
                arg = call.args[pos]
            if arg is not None:
                names, _ = table_names(idx, site, arg, tables)
                out.append(Read(site, names, chain_after(call, parents), None, via=target.qual))
    for site, call in idx.calls:                           # a table read straight through the REST API's URL
        for arg in list(call.args) + [k.value for k in call.keywords]:
            if not isinstance(arg, ast.JoinedStr):
                continue
            for i, part in enumerate(arg.values):
                if not (isinstance(part, ast.Constant) and isinstance(part.value, str) and '/rest/v1/' in part.value):
                    continue
                rest = part.value.split('/rest/v1/', 1)[1]
                if rest.startswith('rpc/'):
                    continue
                if rest:
                    out.append(Read(site, {rest.split('?')[0].split('/')[0]}, [], None, via='the REST URL'))
                elif i + 1 < len(arg.values):
                    out.append(Read(site, None, [], None, via='the REST URL'))      # named at run time
    return out


def columns_ok(read: Read, readable: set, consts: dict) -> tuple[bool, str]:
    """Every column the read selects or filters on is one of `readable` (literals or module constants only); no
    write."""
    def text(arg):
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            return arg.value
        return consts.get(arg.id) if isinstance(arg, ast.Name) else None
    used = set()
    for name, args, keywords in read.chain:
        if name in WRITES:
            return False, f'.{name}() on it'
        if name == 'delete':
            continue
        if name == 'select':
            if not args:
                continue
            if text(args[0]) is None:
                return False, 'columns not written as a literal'
            cols = {c.strip() for c in text(args[0]).split(',') if c.strip()}
            if '*' in cols:
                return False, 'select("*")'
            used |= cols
        elif name in FILTERS:
            if name == 'or_' or not args:
                return False, f'.{name}() it cannot read'
            if name == 'match':
                if not isinstance(args[0], ast.Dict) or not all(isinstance(k, ast.Constant) for k in args[0].keys):
                    return False, '.match() it cannot read'
                used |= {k.value for k in args[0].keys}
                continue
            if text(args[0]) is None:
                return False, f'.{name}() on a column not written as a literal'
            used.add(text(args[0]).split('->')[0].split('.')[0])
    missing = sorted(used - readable)
    return (not missing), (f'columns {missing} the signed-in role may not read' if missing else
                           f'only the columns {sorted(used)}, which the signed-in role may read')


class Proofs:
    def __init__(self, idx: Index):
        self.idx, self.memo = idx, {}
        # functions that are only `return isinstance(<their first parameter>, WorkspaceBoundClient)`
        self.bound_predicates = set()
        for f in idx.funcs.values():
            body = [s for s in f.node.body if not (isinstance(s, (ast.Import, ast.ImportFrom)) or (
                isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant)))]
            if len(body) == 1 and isinstance(body[0], ast.Return) and f.params and isinstance(body[0].value, ast.Call) \
                    and _name(body[0].value.func) == 'isinstance' and len(body[0].value.args) == 2 \
                    and isinstance(body[0].value.args[0], ast.Name) and body[0].value.args[0].id == f.params[0] \
                    and _name(body[0].value.args[1]) in BOUND_CLIENTS:
                self.bound_predicates.add(f.qual.rsplit('.', 1)[-1])

    def scope(self, site: Site) -> str:
        for w in site.withs:
            if self.idx._is(site.module, w, SERVICE_SCOPES, self.idx.scope_cms):
                return f'scope: inside `with {ast.unparse(w)[:60]}`'
        return ''

    def client(self, site: Site, receiver) -> str:
        def made(expr) -> bool:
            return self.idx._is(site.module, expr, SERVICE_CLIENTS, self.idx.client_makers)
        if receiver is None:
            return ''
        if made(receiver):
            return f'client: {ast.unparse(receiver)[:60]}'
        if isinstance(receiver, ast.Name) and site.func is not None:
            values = [n.value for n in ast.walk(site.func.node) if isinstance(n, ast.Assign)
                      and any(isinstance(t, ast.Name) and t.id == receiver.id for t in n.targets)]
            if values and all(made(v) for v in values) and receiver.id not in site.func.params:
                return f'client: {receiver.id} = {ast.unparse(values[0])[:60]}'
        return ''

    def function(self, f: Func, stack=()) -> str:
        key = (f.module, f.qual)
        if key in self.memo:
            return self.memo[key]
        if key in stack:
            return ''
        kind = self.idx.routes.get(key)
        if kind is not None:
            proof = f'route: {f.qual} is an {kind} route' if kind in ('admin', 'callback') else ''
            self.memo[key] = proof
            return proof
        uses = self.idx.uses.get(key, [])
        proofs = []
        for use in uses:
            p = self.scope(use) or (self.function(use.func, stack + (key,)) if use.func is not None else '')
            if not p:
                proofs = []
                break
            proofs.append(f'{use.module}:{use.line}')
        proof = f'callers: every use of {f.qual} is the server\'s ({", ".join(sorted(set(proofs)))})' if proofs else ''
        if not stack or proof:
            self.memo[key] = proof
        return proof

    def outside_request(self, site: Site, receiver) -> str:
        """get_supabase() read after `if ...in_request(): return` (or raise) at the top of the same function: outside
        a person's request get_supabase() is the server's own client (the job's bound client or a trusted scope's)."""
        if site.func is None or receiver is None:
            return ''

        def is_get_supabase(expr) -> bool:
            return self.idx._is(site.module, expr, {'get_supabase'}, set())

        if not is_get_supabase(receiver):
            # a plain name every assignment of which, in this function, is get_supabase()
            values = [n.value for n in ast.walk(site.func.node) if isinstance(n, ast.Assign)
                      and any(isinstance(t, ast.Name) and t.id == getattr(receiver, 'id', None) for t in n.targets)]
            if not (isinstance(receiver, ast.Name) and values and receiver.id not in site.func.params
                    and all(is_get_supabase(v) for v in values)):
                return ''
        for stmt in site.func.node.body:
            if stmt.lineno >= site.line:
                return ''
            if isinstance(stmt, ast.If) and not stmt.orelse and stmt.body \
                    and isinstance(stmt.body[-1], (ast.Return, ast.Raise)) \
                    and self.idx._is(site.module, stmt.test, {'in_request'}, set()):
                return (f'outside a request: get_supabase() after `if {ast.unparse(stmt.test)}: return` '
                        f'(line {stmt.lineno})')
        return ''

    def _bound_test(self, expr, name: str) -> bool:
        """`isinstance(<name>, WorkspaceBoundClient)`, or a call of a function that is only that test."""
        if not isinstance(expr, ast.Call):
            return False
        args = expr.args
        if not (len(args) >= 1 and isinstance(args[0], ast.Name) and args[0].id == name):
            return False
        fn = _name(expr.func)
        if fn == 'isinstance':
            return len(args) == 2 and _name(args[1]) in BOUND_CLIENTS
        return fn in self.bound_predicates

    def _in_bound_branch(self, expr, name: str) -> bool:
        """True when `expr` being true means the client is the worker's bound one."""
        if self._bound_test(expr, name):
            return True
        return isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.And) and any(
            self._in_bound_branch(v, name) for v in expr.values)

    def _unless_bound(self, expr, name: str) -> bool:
        """True when `expr` being false means the client is the worker's bound one (`not bound`, or an `or` that
        has `not bound` among its parts)."""
        if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
            return self._in_bound_branch(expr.operand, name)
        return isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.Or) and any(
            self._unless_bound(v, name) for v in expr.values)

    def bound_branch(self, site: Site, receiver) -> str:
        """The read runs only when the client is the worker's own (`WorkspaceBoundClient`, made from the service
        key and never handed to a person's request): inside `if isinstance(client, WorkspaceBoundClient): ...`
        (or a function that is only that test), in the `else` of its negation, or after an `if <not bound>: return`
        in the same block. The client must be the same plain name, and not assigned again after the test."""
        if site.func is None or not isinstance(receiver, ast.Name):
            return ''
        name = receiver.id

        def terminates(stmt) -> bool:
            return bool(stmt.body) and isinstance(stmt.body[-1], (ast.Return, ast.Raise)) and not stmt.orelse

        def reassigned(after: int) -> bool:
            for n in ast.walk(site.func.node):
                if isinstance(n, (ast.Assign, ast.AugAssign, ast.AnnAssign)) and n.lineno > after:
                    targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                    if any(isinstance(x, ast.Name) and x.id == name for t in targets for x in ast.walk(t)):
                        return True
            return False

        def walk(stmts) -> str:
            for i, stmt in enumerate(stmts):
                end = getattr(stmt, 'end_lineno', stmt.lineno)
                if not stmt.lineno <= site.line <= end:
                    continue
                for before in stmts[:i]:
                    if isinstance(before, ast.If) and terminates(before) and self._unless_bound(before.test, name) \
                            and not reassigned(before.lineno):
                        return (f'bound client: after `if {ast.unparse(before.test)[:70]}: return` '
                                f'(line {before.lineno})')
                if isinstance(stmt, ast.If):
                    in_body = stmt.body[0].lineno <= site.line <= stmt.body[-1].end_lineno
                    if in_body and self._in_bound_branch(stmt.test, name) and not reassigned(stmt.lineno):
                        return f'bound client: inside `if {ast.unparse(stmt.test)[:70]}` (line {stmt.lineno})'
                    if not in_body and isinstance(stmt.test, ast.UnaryOp) and self._unless_bound(stmt.test, name) \
                            and not reassigned(stmt.lineno):
                        return f'bound client: in the else of `if {ast.unparse(stmt.test)[:70]}` (line {stmt.lineno})'
                    return walk(stmt.body) if in_body else walk(stmt.orelse)
                for field in ('body', 'orelse', 'finalbody'):
                    inner = walk(getattr(stmt, field, None) or [])
                    if inner:
                        return inner
                for handler in getattr(stmt, 'handlers', []):
                    inner = walk(handler.body)
                    if inner:
                        return inner
            return ''

        return walk(site.func.node.body)

    def read(self, read: Read) -> str:
        """A nested function is proven through its uses, which are inside the function around it."""
        site = read.site
        return (self.scope(site) or self.client(site, read.receiver) or self.outside_request(site, read.receiver)
                or self.bound_branch(site, read.receiver)
                or (self.function(site.func) if site.func is not None else ''))


def scan(backend: Path, limited: dict, tables: set, route_kind, object_rules=()) -> tuple[list[Read], list[str]]:
    """(every read of a table the signed-in role may not read whole, with its verdict, the findings)."""
    idx = Index(load(backend), route_kind)
    proofs = Proofs(idx)
    found, out = [], []
    for read in reads(idx, tables | set(limited)):
        where = f'{idx.mods[read.site.module].path.relative_to(backend).as_posix()}:{read.site.line}'
        fn = read.site.func.qual if read.site.func else '(module)'
        read.where, read.function = where, fn
        if read.tables is None:
            # a REST URL whose table is named at run time: only the auth gate's object check (services/auth.py,
            # which holds OBJECT_RULES) may do that, and its tables are checked against the rights below
            if 'OBJECT_RULES' in idx.mods[read.site.module].consts or any(
                    isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.target.id == 'OBJECT_RULES'
                    for n in idx.mods[read.site.module].tree.body):
                read.verdict, read.proof = 'object rules', 'the auth gate reads only the tables of OBJECT_RULES'
                out.append(read)
            else:
                found.append(f'{where} {fn} reads a table named at run time straight through the REST URL')
            continue
        hit = sorted(read.tables & set(limited))
        if not hit:
            continue
        proof = proofs.read(read)
        consts = idx.mods[read.site.module].consts
        if proof:
            read.verdict, read.proof = 'server', proof
        else:
            bad = []
            for t in hit:
                ok, why = columns_ok(read, limited[t], consts) if limited[t] else (False, 'no column')
                if read.via == 'the REST URL':
                    ok, why = False, 'straight through the REST URL'
                if not ok:
                    bad.append(f'{t} ({why})')
            read.verdict = 'person' if bad else 'columns'
            read.proof = '; '.join(bad) if bad else ', '.join(
                f'{t}: {columns_ok(read, limited[t], consts)[1]}' for t in hit)
            if bad:
                found.append(f'{where} {fn}{" via " + read.via if read.via else ""} reads {", ".join(bad)} with a '
                             "client that may be a person's")
        out.append(read)
    for prefix, param, table in object_rules:
        if table in limited:
            found.append(f'OBJECT_RULES {prefix} {param}: the auth gate reads {table} with the person\'s token, '
                         'which the signed-in role may not read')
    return out, found
