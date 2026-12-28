"""The registry's guards: what keeps the registry true, run in every
build by tools/guards/registry_check.py (tools/check.py, step `registry`). Slice 1 enforces G2, G4, G5, G6, G11 and
G12; slice 3 adds G7 (settings have a live reader); slice 2 adds G3 (for the work department), G2's routes, G4's
`not_read` and G10's literal counts; slice 4 enforces G1 (every table classified, each `retire` line checked by the
writer search), G8, G9 and G10 over the whole repository, with the known open findings listed and owned in `open`. The
live notes add G13, G14, G16 (its table part) and G17; the web reader
 adds G15.

    G1  every table of supabase/migrations has one place: an item's `tables`, an `open` item or G1 line with its step,
        `internal` (with why) or `retire`; a `retire` line names why, its drop step and the writer search's result
        (`table_writers`: the live backend files and reached database functions that write it), which must equal what
        the search finds, and a retired table may still be written only by the old path the line names
    G2  every item has a live writer, and no live writer is old code          (tools/guards/old-code.json); a route an
        item's screens read never reads a retired store (`retire`). An item held by a release (`held: release`, data
        only a release changes) has no live writer and no tables, and names its release files, each existing under
        backend/, in `writer.release`
    G3  screens read through the registry (the work department): a screen part calls only its item's `routes` and
        `actions`, and every route in `routes` calls the item's read function
    G4  one home: a store column is a field of one item only; a read function reads only its own item's tables and
        never names a column its item lists in `not_read` (a second home of a fact, such as a work's budget meter)
    G5  every field has a writer class; no money field of an item is `model`
    G6  the caller's client: reads.py never imports the server's key or calls get_supabase()
    G7  settings have a live reader: every key of the `settings` section that is not `open`
        names its runtime `reader` (file:function or file:Class.method, which exists) and its `flip_test` (file::test,
        each of which exists); an `open` key says why and its step; and every kind of action of What Kalmex may do
        (services/agent/kinds.py KINDS) and the pause have a key, so a setting the window changes is never without one;
        and every kind of work of the model catalogue has its `models.<kind>` key
    G8  person routes have a caller: every workspace or account route of the app (services/auth.py's rules), unless
        `routes.not_person` names it, is called by the web app, or an `open` line (guard G8) says why and its step
    G9  flags hide, never choose: every flag the code reads has a `flags` line (`use`: hide); a read whose two branches
        both do something fails unless an `open` line (guard G9) names the flag and the place
    G10 no literal state on screens (its count part): no screen part writes a count (`count: 0`, `count={3}`) itself,
        read with tools/guards/lines/jsx_scan.py
    G11 the truth check's `look:<item>` writer tables (agent/evidence/data/sources.json) are the registry's, generated
    G12 the `look` tool's description stays under 12,000 characters
    G13 the live kinds are the registry's: every item has a `live` field (null only while an `open` entry names it, or
        for an item held by a release, which nothing changes between releases and a release reloads every screen),
        and the migrations' seed of kalmex_private.live_kinds and live_sources and the two kind lists of
        kalmex_live_notes' checks equal the `live` fields of stores.json (items and open entries)
    G14 every durable event type (services/brain/events.py DURABLE) is a note source or `transcript_only`
    G15 every screen that shows a registry item listens: each screen part (a `.jsx` file; a `.js` client draws nothing)
        an item or an `open` entry with live notes names in `screens` calls useLive with that item's key, unless the
        `live.not_listening` list names that screen and kind with why and the step that wires it (design 2.9); a
        `not_listening` line for a screen that listens now, or names no screen of that kind, fails too, so the list only
        shrinks; and every useLive call in frontend/src names only live kinds. Per component: in a
        named screen part, every top-level component that loads when it opens (it calls useEffect) calls useLive with
        the kind itself; a component that only draws what it is handed needs none. Comments are not code: a call in a
        comment counts for nothing
    G16 notes hold no data: kalmex_live_notes has exactly its seven columns (the table part, L1); the live line's note
        frame has exactly type, seq, kind, ref and chat, in its contract (docs/evidence/live/frames.schema.json, extra
        forbidden, its kinds the registry's) and as services/live/channel.py builds it (the frame part, S123 - LIVE-L2)
    G17 one note writer: nothing but kalmex_private.live_note_write inserts or updates notes or marks (and nothing but
        the purge deletes them: old notes, and the notes and marks of a deleted account), no API role is granted a
        write on them, and every note trigger is a constraint trigger, deferrable initially deferred, on every source
        table
    G18 every field a result gives the model has a declared kind (S18 - FIGURES-F1: `envelope_kinds`, each item's
        `kinds`): a kind the figure table knows, every money field money:<currency> (an approval approval:<currency>),
        and a link names its home item's field (one fact, one origin)

Every check is a pure function of the registry's data and the repository's files, so a test plants a mistake in a
copy and sees the guard fail (backend/tests/test_registry_guard.py).

    python -m services.registry.guard --write-truth     # regenerate the look:<item> tables of sources.json
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
ROOT = BACKEND.parent
CLASSES = ('person', 'system', 'checked', 'outside', 'model')
MONEY = ('cost_usd', 'total_usd', 'value_usd', 'spent_usd', 'budget_usd')
DESCRIPTION_MAX = 12000
SOURCES = BACKEND / 'services' / 'agent' / 'evidence' / 'data' / 'sources.json'
READS = BACKEND / 'services' / 'registry' / 'reads.py'
FORBIDDEN_IMPORTS = ('service_client', 'service_scope', 'bound_job')
_CREATE = re.compile(r'create\s+(?:unlogged\s+)?table\s+(?:if\s+not\s+exists\s+)?(?:(\w+)\.)?"?(\w+)"?', re.I)
# the live notes
LIVE_COLUMNS = ('user_id', 'person_id', 'seq', 'kind', 'ref', 'chat', 'created_at')
LIVE_AUDIENCES = ('chat', 'business', 'owners')
NOTE_WRITER = 'kalmex_private.live_note_write'
NOTE_PURGE = 'public.kalmex_live_notes_purge'
EVENTS_TABLE = 'kalmex_request_events'
NOTE_FRAME = ('type', 'seq', 'kind', 'ref', 'chat')      # the live line's note frame (S123 - LIVE-L2, G16 frame part)
_USE_LIVE = re.compile(r'\buseLive\(\s*\[([^\]]*)\]')      # useLive(['kind', ...], reread) (S123 - LIVE-L3, G15)
# a top-level component of a screen part: `function Name(`, `export function Name(`, `const Name = (...) =>` (G15)
_COMPONENT = re.compile(r'^(?:export\s+(?:default\s+)?)?(?:function\s+([A-Z][a-z0-9]\w*)\s*\(|'
                        r'const\s+([A-Z][a-z0-9]\w*)\s*=\s*(?:async\s*)?(?:\(|function\b|\w+\s*=>|memo\(|forwardRef\())', re.M)


def load() -> dict:
    return json.loads((BACKEND / 'services' / 'registry' / 'stores.json').read_text(encoding='utf-8'))


# ------------------------------------------------------------------ G1

def migration_tables(root: Path = ROOT) -> set[str]:
    out = set()
    for _, raw in _migrations(root):
        for schema, name in _CREATE.findall(raw):
            out.add(name if (schema or 'public') == 'public' else f'{schema}.{name}')
    return out


def placements(reg: dict) -> dict[str, list[str]]:
    """table -> where the registry places it: an item's `tables`, an `open` entry's (an item not built yet, with the
    step that builds it), `internal` or `retire`."""
    out: dict[str, list[str]] = {}
    for key, item in reg['items'].items():
        for t in item.get('tables') or ():
            out.setdefault(t, []).append(f'item {key}')
    for entry in reg.get('open') or []:
        # an item not built yet, or a known finding of G1 (a store whose place a later step decides), with its step
        if (entry.get('item') or entry.get('guard') == 'G1') and str(entry.get('step') or '').strip():
            for t in entry.get('tables') or ():
                out.setdefault(t, []).append(f'open item {entry["item"]}' if entry.get('item') else 'open G1')
    for t in reg.get('internal') or {}:
        out.setdefault(t, []).append('internal')
    for t in reg.get('retire') or {}:
        out.setdefault(t, []).append('retire')
    return out


def g1_unplaced(reg: dict, root: Path = ROOT) -> list[str]:
    return sorted(migration_tables(root) - set(placements(reg)))


def g1(reg: dict, root: Path = ROOT, writers: dict[str, set[str]] | None = None) -> list[str]:
    """G1 enforced (slice 4): every table of supabase/migrations has a place, and one place only; every `internal`
    line says why and every `retire` line is checked by the writer search (`g1_retire`)."""
    problems = [f'G1 {t}: a table of supabase/migrations with no place in the registry (an item\'s `tables`, an '
                '`open` item or G1 line with its step, `internal` or `retire`)' for t in g1_unplaced(reg, root)]
    tables = migration_tables(root)
    internal = reg.get('internal') or {}
    for t, where in sorted(placements(reg).items()):
        items_only = all(w.startswith(('item ', 'open item ')) for w in where) and len(where) == len(set(where))
        if len(where) > 1 and not items_only:          # items may share a table; plumbing or retired is one place
            problems.append(f'G1 {t}: placed twice ({", ".join(where)})')
        if t not in tables and not (where == ['internal'] and str(internal.get(t, '')).startswith('not a table')):
            problems.append(f'G1 {t}: placed in the registry ({", ".join(where)}) but no migration creates it')
    for t, why in sorted((reg.get('internal') or {}).items()):
        if not str(why or '').strip():
            problems.append(f'G1 internal {t}: say why it is plumbing, not the business\'s data')
    return problems + g1_retire(reg, root, writers)


# ------------------------------------------------------------------ G1: the writer search behind every `retire` line

_PY_WRITES = ('insert', 'upsert', 'update')
_SQL_WRITE = re.compile(r'\b(?:insert\s+into|update|merge\s+into)\s+(?:only\s+)?(?:"?(\w+)"?\.)?"?(\w+)"?', re.I)
_SQL_FN = re.compile(r'create\s+(?:or\s+replace\s+)?function\s+(?:"?(\w+)"?\.)?"?(\w+)"?\s*\(', re.I)
_SQL_FN_MOVE = re.compile(r'alter\s+function\s+(?:"?(\w+)"?\.)?"?(\w+)"?\s*\([^;]*?\)\s*set\s+schema\s+"?(\w+)"?', re.I)
_SQL_TRIGGER = re.compile(r'create\s+(?:or\s+replace\s+)?(?:constraint\s+)?trigger\s+"?\w+"?\s+((?:before|after|instead\s+of)'
                          r'\s.*?)\s+on\s+(?:"?(\w+)"?\.)?"?(\w+)"?\b.*?\bexecute\s+(?:function|procedure)\s+'
                          r'(?:"?\w+"?\.)?"?(\w+)"?\s*\(', re.I | re.S)
# Live backend files whose strings name database functions without calling them: a list is not a caller.
NOT_CALLERS = {
    'backend/services/service_key_allowlist.py': "the service key's permission list: it names the functions the key "
                                                 'may call, it calls none',
    'backend/services/registry/guard.py': 'the guards name the functions they check',
}


def _fold(node) -> tuple[str, bool] | None:
    """A string an expression spells: a constant, constants joined with `+`, or an f-string. (text, whole): `whole` is
    False when part of it is code (that part is a NUL character)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value, True
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _fold(node.left), _fold(node.right)
        if left or right:
            lt, rt = left or ('\0', False), right or ('\0', False)
            return lt[0] + rt[0], lt[1] and rt[1]
        return None
    if isinstance(node, ast.JoinedStr):
        parts = [_fold(v) if isinstance(v, ast.Constant) else ('\0', False) for v in node.values]
        return ''.join(x[0] for x in parts), all(x[1] for x in parts)
    return None


def _py_strings(source: str) -> list[str]:
    """The strings a Python file spells (a backend calls a database function by its name in a string): every constant,
    and every string joined from parts (`'kalmex_' + 'x'`, f-strings), a part that is code kept as a NUL character."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    out = []
    for n in ast.walk(tree):
        if isinstance(n, (ast.Constant, ast.BinOp, ast.JoinedStr)):
            got = _fold(n)
            if got:
                out.append(got[0])
    return out


def _rpc_names(source: str) -> list[str]:
    """The database function names a Python file calls with a name joined at run time: the first argument of an
    `rpc(...)` call (or `_rpc`), and a `/rest/v1/rpc/<name>` path, spelled by `_fold` (a part that is code is a NUL
    character). A name that is all code (a parameter) is left to its callers, who spell it."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and n.args and getattr(n.func, 'attr', getattr(n.func, 'id', '')) in ('rpc', '_rpc'):
            got = _fold(n.args[0])
            if got and not got[1]:
                out.append(got[0])
        elif isinstance(n, (ast.JoinedStr, ast.BinOp)):
            got = _fold(n)
            if got and not got[1]:
                out += re.findall(r'/rest/v1/rpc/([\w\0]+)', got[0])
    return [x for x in out if '\0' in x and x.replace('\0', '')]


def _table_name(schema: str | None, name: str) -> str:
    return name if (schema or 'public').lower() == 'public' else f'{schema.lower()}.{name}'


def live_python(root: Path = ROOT) -> set[str]:
    """The backend files the running app reaches (tools/guards/import_graph.py from backend/main.py, backend/worker.py
    and the voice worker): a writer in one of them is a live writer; tests, scripts and files nothing imports are not."""
    root = root.resolve()
    if str(ROOT / 'tools' / 'guards') not in sys.path:
        sys.path.insert(0, str(ROOT / 'tools' / 'guards'))
    import import_graph
    saved = (import_graph.ROOT, import_graph.BACKEND)
    import_graph.ROOT, import_graph.BACKEND = root, root / 'backend'
    clear = getattr(import_graph._module_file, 'cache_clear', lambda: None)   # old_code_guard may cache the lookup
    clear()
    try:
        roots = [root / 'backend' / 'main.py', root / 'backend' / 'worker.py']
        roots += sorted((root / 'backend' / 'voice_worker').glob('*.py'))
        return {p.resolve().relative_to(root).as_posix() for p in import_graph.reach(roots)}
    finally:
        import_graph.ROOT, import_graph.BACKEND = saved
        clear()


_BUILDERS = ('table', 'from_')                 # a client's table builder and its alias (supabase_client, job_client)
_READS = ('select', 'delete')                 # a builder that only reads or deletes
_REST = re.compile(r'/rest/v1/(?!rpc/)([A-Za-z_\0][\w\0]*)')


class _Writes:
    """The writer search of one live backend file, started from the table's NAME: every
    place the file names a table (a string, joined strings, a constant of this file or one it imports, a REST path),
    followed to what it does there. A place the search cannot decide counts as a writer (fails closed)."""

    def __init__(self, rel: str, source: str, tables: set[str], consts: dict):
        self.rel, self.tables, self.consts = rel, tables, consts
        self.mod = _PyModule(rel, source)
        self.out: set[str] = set()
        self.param_writers: set[tuple[str, int]] = set()    # (function, the index of the parameter naming the table)

    def _value(self, v) -> list[str]:
        return [x for x in ([v] if isinstance(v, str) else (v or [])) if x in self.tables]

    def name_of(self, node) -> list[str]:
        """The table names an expression stands for: a string, joined strings, a constant (of this file or imported),
        or a collection of those."""
        got = _fold(node)
        if got:
            return [got[0]] if got[1] and got[0] in self.tables else []
        return self._value(self._constant(node))

    def _constant(self, node):
        """The value of a constant an expression names (of this file or imported), or None."""
        if isinstance(node, ast.Name):
            v = self.mod.consts.get(node.id)
            if v is None and node.id in self.mod.names:
                m, a = self.mod.names[node.id]
                v = self.consts.get(m, {}).get(a)
            return v
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in self.mod.names:
            m, a = self.mod.names[node.value.id]
            return self.consts.get(f'{m}.{a}' if a else m, {}).get(node.attr)
        return None

    def known(self, node) -> bool:
        """Is the whole name known from the code (a string spelled whole, or a constant)?"""
        got = _fold(node)
        return bool(got and got[1]) or self._constant(node) is not None

    def not_a_table(self, receiver) -> bool:
        """`x.storage.from_(bucket)` is a file bucket, and `module.table(...)` a function of a backend module (judged in
        its own file): neither is a table builder."""
        if isinstance(receiver, ast.Attribute) and receiver.attr == 'storage':
            return True
        if isinstance(receiver, ast.Name) and receiver.id in self.mod.names:
            m, a = self.mod.names[receiver.id]
            name = f'{m}.{a}' if a else m
            return name in self.consts                   # a live backend module, not a client
        return False

    def could_be(self, node) -> set[str]:
        """Every table a name may be (S18 - REGISTRY-SLICE-4-FIX2, the rule of function names): a name it can resolve
        is followed; a name built at run time is every table its fixed parts could spell; with no fixed part, every
        table (fails closed)."""
        names = self.name_of(node)
        if names:
            return set(names)
        if self.known(node):
            return set()                                 # a whole name that is no table (a file bucket, a view)
        got = _fold(node)
        text = got[0] if got else '\0'
        rx = re.compile('.*'.join(re.escape(x) for x in text.split('\0')))
        return {t for t in self.tables if rx.fullmatch(t)}

    def builder_use(self, node, depth: int = 0) -> str:
        """What a table builder (or a name holding one) does: 'write', 'read' or 'unknown' (counts as a write)."""
        parent = self.mod.parents.get(node)
        if isinstance(parent, ast.Attribute) and parent.value is node:
            if parent.attr in _PY_WRITES:
                return 'write'
            if parent.attr in _READS:
                return 'read'
            return 'unknown'
        if isinstance(parent, ast.Await):
            return self.builder_use(parent, depth)
        if isinstance(parent, ast.Assign) and len(parent.targets) == 1 and isinstance(parent.targets[0], ast.Name) \
                and depth < 3:
            scope = self.mod.function_of(parent) or self.mod.tree
            uses = [n for n in ast.walk(scope) if isinstance(n, ast.Name) and n.id == parent.targets[0].id
                    and isinstance(n.ctx, ast.Load)]
            kinds = {self.builder_use(u, depth + 1) for u in uses}
            return 'write' if 'write' in kinds else 'unknown' if 'unknown' in kinds or not uses else 'read'
        return 'unknown'

    def run(self) -> set[str]:
        mod = self.mod
        for n in ast.walk(mod.tree):
            if not isinstance(n, ast.Call):
                got = _fold(n) if isinstance(n, (ast.Constant, ast.JoinedStr, ast.BinOp)) else None
                if got:                                          # SQL written in a string
                    self.out |= {_table_name(sc, t) for sc, t in _SQL_WRITE.findall(got[0].replace('\0', ' '))}
                continue
            attr = n.func.attr if isinstance(n.func, ast.Attribute) else ''
            if attr in _BUILDERS and n.args:
                fn = mod.function_of(n)
                if fn is not None and fn.name in _BUILDERS:
                    continue                    # the client's own builder method: its callers name the table
                if self.not_a_table(n.func.value):
                    continue
                if self.builder_use(n) == 'read':
                    continue
                names = self.name_of(n.args[0])
                if names:
                    self.out |= set(names)
                    continue
                arg = n.args[0]
                params = [a.arg for a in fn.args.args] if fn is not None else []
                if isinstance(arg, ast.Name) and arg.id in params:
                    self.param_writers.add((fn.name, params.index(arg.id)))   # its callers name the table
                else:
                    self.out |= self.could_be(arg)               # a name built at run time: fails closed
            elif attr in ('post', 'put', 'patch', 'request', 'send', 'stream'):
                for a in list(n.args) + [k.value for k in n.keywords]:   # a raw REST write
                    got = _fold(a)
                    for t in _REST.findall(got[0]) if got else []:
                        if '\0' in t:
                            self.out |= self.could_be(ast.Constant(t))
                        elif t in self.tables:
                            self.out.add(t)
        return self.out


def _module_consts(source: str) -> dict:
    """A live file's module-level string constants and collections of strings, for the files that import them."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    out = {}
    for n in tree.body:
        if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None:
            targets = n.targets if isinstance(n, ast.Assign) else [n.target]
            got = _fold(n.value)
            value = got[0] if got and got[1] else [
                c.value for c in ast.walk(n.value) if isinstance(c, ast.Constant) and isinstance(c.value, str)] or None
            for t in targets:
                if isinstance(t, ast.Name) and value is not None:
                    out[t.id] = value
    return out


def py_table_writers(root: Path, live: set[str], tables: set[str]) -> dict[str, set[str]]:
    """table -> the live backend files that write it (the Python half of `table_writers`). A live file that does not
    parse writes `?` (fails closed: G1 says so)."""
    sources = {rel: (root / rel).read_text(encoding='utf-8', errors='replace') for rel in sorted(live)}
    consts = {_module_of(rel): _module_consts(src) for rel, src in sources.items()}
    writers: dict[str, set[str]] = {}
    searches = {}
    for rel, src in sources.items():
        try:
            w = _Writes(rel, src, tables, consts)
        except SyntaxError:
            writers.setdefault('?', set()).add(rel)
            continue
        searches[rel] = w
        for t in w.run():
            writers.setdefault(t, set()).add(rel)
    # a function that writes the table its caller names: each call of it names a written table
    by_fn = {(w.mod.module, fn): i for w in searches.values() for fn, i in w.param_writers}
    for w in searches.values():
        for n in ast.walk(w.mod.tree):
            if not isinstance(n, ast.Call) or not by_fn:
                continue
            f = n.func
            hits = []
            if isinstance(f, ast.Name):
                target = w.mod.names.get(f.id) or (w.mod.module, f.id)
                hits = [i for key, i in by_fn.items() if key == target]
            elif isinstance(f, ast.Attribute) and f.attr not in _BUILDERS:
                hits = [i for (m, fn), i in by_fn.items() if fn == f.attr]      # a method: by its name (fails closed)
            for i in hits:
                if len(n.args) > i:
                    for t in w.could_be(n.args[i]):
                        writers.setdefault(t, set()).add(w.rel)
    return writers


def sql_functions(root: Path = ROOT) -> tuple[dict[str, str], set[tuple]]:
    """Every database function of supabase/migrations by its name (`schema.name`), with its NEWEST body (a later
    `create or replace` replaces it), and every trigger as (table, the bare name of its function, fires on delete)."""
    bodies: dict[str, str] = {}
    triggers: set[tuple] = set()
    for _, raw in _migrations(root):
        sql = _no_comments(raw)
        steps = [(m.start(), 'create', m) for m in _SQL_FN.finditer(sql)]
        steps += [(m.start(), 'move', m) for m in _SQL_FN_MOVE.finditer(sql)]
        for _, kind, m in sorted(steps, key=lambda s: s[0]):
            if kind == 'move':          # alter function a.f(...) set schema b: the body now answers as b.f
                old = f'{(m.group(1) or "public").lower()}.{m.group(2).lower()}'
                if old in bodies:
                    bodies[f'{m.group(3).lower()}.{m.group(2).lower()}'] = bodies.pop(old)
                continue
            dm = re.search(r'\bas\s+(\$\w*\$)', sql[m.end():m.end() + 6000], re.I)
            if not dm:
                continue
            start = m.end() + dm.end()
            end = sql.find(dm.group(1), start)
            bodies[f'{(m.group(1) or "public").lower()}.{m.group(2).lower()}'] = sql[start:end if end > 0 else len(sql)]
        for events, schema, table, fn in _SQL_TRIGGER.findall(sql):
            triggers.add((_table_name(schema, table), fn.lower(), bool(re.search(r'\bdelete\b', events, re.I))))
    return bodies, triggers


def table_writers(root: Path = ROOT, live: set[str] | None = None) -> dict[str, set[str]]:
    """The writer search: table -> every LIVE writer found in the repository. A writer is a
    backend file the app reaches that inserts, upserts or updates the table (`backend/...`), or a database function
    that does (`sql:<name>`) and is reached: named in a live backend file or the web app, run by a trigger, or named in
    another reached function. Deleting is not writing (an account's or a business's deletion clears every table)."""
    live = live if live is not None else live_python(root)
    tables = migration_tables(root)
    writers = py_table_writers(root, live, tables | {t.rpartition('.')[2] for t in tables})
    texts, calls = [], []
    for rel in sorted(live):
        if rel not in NOT_CALLERS:
            source = (root / rel).read_text(encoding='utf-8', errors='replace')
            texts += _py_strings(source)
            calls += _rpc_names(source)
    bodies, triggers = sql_functions(root)
    by_bare: dict[str, set[str]] = {}
    for fn in bodies:
        by_bare.setdefault(fn.rpartition('.')[2], set()).add(fn)

    def named(words: set[str]) -> set[str]:
        return {fn for w in words & set(by_bare) for fn in by_bare[w]}

    # a function name joined at run time ('kalmex_' + kind) reaches every function its fixed parts could spell (fails
    # closed); a name that is all code is a parameter, and its callers spell it
    built = set()
    for text in calls:
        rx = re.compile('.*'.join(re.escape(x) for x in text.split('\0')))
        built |= {b for b in by_bare if rx.fullmatch(b)}
    # a trigger runs its function when its table is written live (or, on delete, always: deleting is not a write, but
    # a business's or an account's deletion reaches every table)
    reached = named(set(re.findall(r'\w+', '\n'.join(t.replace('\0', ' ') for t in texts)))) | named(built) | \
        named({fn for _, fn, on_delete in triggers if on_delete})
    while True:
        todo = list(reached)
        while todo:
            for fn in named(set(re.findall(r'\w+', bodies[todo.pop()]))) - reached:
                reached.add(fn)
                todo.append(fn)
        written = set(writers) | {t for fn in reached for t in sql_writes(bodies[fn], tables)}
        more = named({fn for table, fn, _ in triggers if table in written}) - reached
        if not more:
            break
        reached |= more
    for fn in sorted(reached):
        for t in sql_writes(bodies[fn], tables):
            writers.setdefault(t, set()).add(f'sql:{fn}')
    return writers


def sql_writes(body: str, tables: set[str]) -> set[str]:
    """The tables a function body writes: insert, update or merge into a named table; and a statement it builds at run
    time (`execute format(...)`, `execute v_sql`) writes every table the body names (fails closed)."""
    out = {_table_name(sc, t) for sc, t in _SQL_WRITE.findall(body)}
    if re.search(r"\bexecute\s+(?!')", body, re.I):
        words = set(re.findall(r"[A-Za-z_][\w.]*", body.replace("'", ' ')))
        out |= {t for t in tables if t in words or f'public.{t}' in words}
    return out


def g1_retire(reg: dict, root: Path = ROOT, writers: dict[str, set[str]] | None = None) -> list[str]:
    """Every `retire` line names its reason (`why`), the step that drops it (`drop`) and the writer search's result
    (`writers`, found by `table_writers`, never typed from memory). The search must find exactly those writers, and
    each one must be the old path the line names (`old_path`: what it is and the step that removes it). A retired
    table with any other live writer fails: something still fills a store nobody reads."""
    writers = writers if writers is not None else table_writers(root)
    problems = []
    for t, line in sorted((reg.get('retire') or {}).items()):
        if not isinstance(line, dict):
            problems.append(f'G1 retire {t}: a retire line is {{why, drop, writers}}, with the writer search\'s result')
            continue
        for field in ('why', 'drop'):
            if not str(line.get(field) or '').strip():
                problems.append(f'G1 retire {t}: no `{field}`')
        named = set(line.get('writers') or [])
        found = writers.get(t, set())
        for w in sorted(found - named):
            problems.append(f'G1 retire {t}: a live writer {w} (the writer search finds it): a retired store must have '
                            'no live writer')
        for w in sorted(named - found):
            problems.append(f'G1 retire {t}: the line names the writer {w}, which the writer search no longer finds '
                            '(write the search\'s result)')
        if found and not str(line.get('old_path') or '').strip():
            problems.append(f'G1 retire {t}: written by {sorted(found)}: only an old path that the line names, with '
                            'the step that removes it (`old_path`), may still write a retired store')
    return problems


# ------------------------------------------------------------------ G2

def g2(reg: dict, root: Path = ROOT) -> list[str]:
    old = set(json.loads((root / 'tools' / 'guards' / 'old-code.json').read_text(encoding='utf-8'))['old_files'])
    problems = []
    for key, item in reg['items'].items():
        live = (item.get('writer') or {}).get('live') or []
        if item.get('held') == 'release':
            release = (item.get('writer') or {}).get('release') or []
            if live:
                problems.append(f'G2 {key}: held by a release, yet it names a live writer {live} (data a release '
                                'changes has no live writer)')
            if item.get('tables'):
                problems.append(f'G2 {key}: held by a release, yet it names tables {item["tables"]} (release data '
                                'is files, not tables)')
            if not release:
                problems.append(f'G2 {key}: held by a release, and `writer.release` names no file')
            for f in release:
                if not (root / 'backend' / str(f)).is_file():
                    problems.append(f'G2 {key}: its release file backend/{f} does not exist')
            continue
        if not live:
            problems.append(f'G2 {key}: no live writer (an item nobody writes is read by nobody)')
        for w in live:
            path, _, fn = str(w).partition(':')
            file = BACKEND / path
            if f'backend/{path}' in old:
                problems.append(f'G2 {key}: its live writer {w} is old code (tools/guards/old-code.json)')
            elif not file.is_file() or not re.search(rf'^\s*(async\s+)?def {re.escape(fn)}\b',
                                                     file.read_text(encoding='utf-8'), re.M):
                problems.append(f'G2 {key}: its live writer {w} does not exist')
    return problems


# ------------------------------------------------------------------ G4

def _functions(source: str) -> dict[str, ast.AST]:
    return {n.name: n for n in ast.parse(source).body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def _tables_and_calls(node: ast.AST) -> tuple[set[str], set[str]]:
    tables, calls = set(), set()
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Attribute) and f.attr == 'table' and n.args and isinstance(n.args[0], ast.Constant):
                tables.add(str(n.args[0].value))
            if isinstance(f, ast.Name):
                calls.add(f.id)
    return tables, calls


def read_tables(fn_name: str, source: str) -> set[str]:
    """The tables a read function of reads.py selects from, itself and through the helpers of reads.py it calls
    (another item's read function is a link, not this item's read: not followed)."""
    fns = _functions(source)
    reads = {fn_name}
    seen, out, todo = set(), set(), [fn_name]
    while todo:
        name = todo.pop()
        if name in seen or name not in fns:
            continue
        seen.add(name)
        tables, calls = _tables_and_calls(fns[name])
        out |= tables
        todo += [c for c in calls if c in fns and (c.startswith('_') or c in reads)]
    return out


def g4(reg: dict, reads_source: str | None = None) -> list[str]:
    problems = []
    homes: dict[str, str] = {}
    for key, item in reg['items'].items():
        for fld, column in (item.get('store') or {}).items():
            if column in homes and homes[column] != key:
                problems.append(f'G4 {key}.{fld}: the store column {column} is already a field of {homes[column]}')
            homes.setdefault(column, key)
    source = reads_source if reads_source is not None else READS.read_text(encoding='utf-8')
    for key, item in reg['items'].items():
        path, _, fn = str(item['read']).partition(':')
        if path != 'services/registry/reads.py':
            problems.append(f'G4 {key}: its read {item["read"]} is not in services/registry/reads.py')
            continue
        if fn not in _functions(source):
            problems.append(f'G4 {key}: its read function {fn} does not exist')
            continue
        own = set(item.get('tables') or ())
        for t in sorted(read_tables(fn, source) - own):
            problems.append(f'G4 {key}: its read {fn} selects from {t}, which is not its store {sorted(own)}')
        for column in sorted(item.get('not_read') or {}):
            name = column.rpartition('.')[2]
            if name in read_strings(fn, source):
                problems.append(f'G4 {key}: its read {fn} names {column}, which the item lists in `not_read` (a second '
                                'home of the fact)')
    problems += work_money()
    return problems



_WORK_METER = re.compile(r'\b(?:spent_usd|planning_usd|spent_before_usd)\b')
# These functions handle budget state, the engine's replay protocol, or usage
# totals that already come from the ledger. Everything else is checked by search.
_SQL_METER_PROTOCOL = frozenset({
    'work_state_data', 'work_plan_keep_rules', 'work_plan_data', 'kalmex_work_plan_propose',
    'work_settle_leaked', 'work_ledger_repair', 'kalmex_work_update', 'kalmex_work_settle',
})
# Writers of a new release that snapshot spending into a plan (spent_before_usd) from the ledger itself
# (kalmex_private.work_ledger_state), never from the engine's meter. Added by the orchestrator (rule 33, 4 Dec 2026,
# MONEY-GATE-ESTIMATE Decision 4): the name alone is not enough, the body must read work_ledger_state.
_SQL_LEDGER_SNAPSHOT = frozenset({'kalmex_work_plan_propose_v2'})
_PYTHON_METER_PROTOCOL = {
    'services.brain.events': {'work_state'},
    'services.agent.turn_budget': {'TurnBudget'},
    'services.usage.ledger': {'summary', 'work_usage'},
    'services.registry.reads': {'_total', 'costs_cap'},
    'services.registry.look': {'_figures'},
    'services.registry.guard': {'work_money'},
}
# These are field names on the settled business Usage response, not on a work record.
_USAGE_RECEIVER = re.compile(r'\b(?:usage|month|business)\??\.spent_usd\b')


def _python_meter(source: str, module: str) -> list[int]:
    tree = ast.parse(source)
    allowed = _PYTHON_METER_PROTOCOL.get(module, ())
    problems = set()

    def scan(node):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name in allowed:
            return
        if isinstance(node, ast.Attribute) and _WORK_METER.fullmatch(node.attr):
            problems.add(node.lineno)
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load) and isinstance(node.slice, ast.Constant):
            if isinstance(node.slice.value, str) and _WORK_METER.fullmatch(node.slice.value):
                problems.add(node.lineno)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            # Includes aliased results, query projection and helper calls using a key.
            if any(isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                   and (_WORK_METER.search(arg.value) if node.func.attr == 'select' else _WORK_METER.fullmatch(arg.value))
                   for arg in node.args):
                problems.add(node.lineno)
        for child in ast.iter_child_nodes(node):
            scan(child)

    scan(tree)
    return sorted(problems)


def work_money(root: Path = ROOT) -> list[str]:
    """Find meter reads in runtime source and writes in active SQL, including new files."""
    problems = []
    folder = root / 'backend'
    for path in sorted(folder.rglob('*.py')):
        relative = path.relative_to(folder)
        if any(part in {'tests', 'scripts', 'node_modules'} or part.startswith('.') for part in relative.parts):
            continue
        source = path.read_text(encoding='utf-8')
        if not _WORK_METER.search(source):
            continue
        module = '.'.join(relative.with_suffix('').parts)
        for line in _python_meter(source, module):
            problems.append(f'G4 {path.relative_to(root).as_posix()}:{line}: work amount reads the meter')

    for path in sorted((root / 'frontend' / 'src').rglob('*')):
        if path.suffix not in {'.js', '.jsx', '.ts', '.tsx'} or '.test.' in path.name:
            continue
        source = re.sub(r'/\*.*?\*/|//[^\n]*', '', path.read_text(encoding='utf-8'), flags=re.S)
        if path.parent.name == 'workspace' and path.name in {'UsageWindow.jsx', 'UsagePeriod.jsx'}:
            source = _USAGE_RECEIVER.sub('', source)
        for number, line in enumerate(source.splitlines(), 1):
            # The decoder accepts old work.state events, whose meter it never copies into view state.
            if re.search(r'\bspent_usd:\s*nullable\(number\(0\)\)', line):
                line = re.sub(r'\bspent_usd:\s*nullable\(number\(0\)\)', '', line)
            if _WORK_METER.search(line):
                problems.append(f'G4 {path.relative_to(root).as_posix()}:{number}: work amount reads the meter')

    contract_dir = root / 'docs' / 'evidence' / 'registry' / 'next-release'
    retired = {fn for p in contract_dir.glob('*.sql') for fn in
               re.findall(r'^drop function ((?:public|kalmex_private)\.\w+)\(', p.read_text(encoding='utf-8'), re.M)}
    for name, raw in _migrations(root):
        sql = _no_comments(raw)
        old_release = name < '20261125120000'
        for fn, start, end in _bodies(sql):
            body = sql[start:end]
            bare = fn.rpartition('.')[2]
            if fn in retired and name < '20261127140000':
                continue
            if old_release and bare in _SQL_METER_PROTOCOL:
                continue
            if bare in _SQL_LEDGER_SNAPSHOT and re.search(r'\bwork_ledger_state\s*\(', body) and not re.search(
                    r'\b(?:spent_usd|planning_usd)\b',
                    re.sub(r'insert\s+into[^(]*\([^)]*\)', '', body, flags=re.I | re.S)):
                continue
            # Plan approval commits a budget limit. Its spent_before_usd input is
            # an immutable estimate input, and the card never draws it as a charge.
            body = re.sub(r'approved_usd\s*=\s*spent_before_usd\s*\+\s*cost_high_usd', '', body, flags=re.I)
            # The engine's replay answer returns the row's meter to the engine that sent the change, and the same
            # function refuses a change that names the meter (20261208130000). Any other mention is still a finding.
            if bare == 'kalmex_work_update':
                body = re.sub(r"'spent_usd',\s*v_new\.spent_usd|p_change\s*\?\|\s*array\[[^\]]*\]", '', body)
            # S18.362, the owner's yes of 16 Dec 2026: the estimate of a new plan adds the plan row's own
            # spent_before_usd, copied from the ledger when the row is proposed. Only this one line, in this one function.
            if fn == 'kalmex_private.work_plan_usage':
                body = re.sub(r'prior\s+numeric\s*:=\s*new\.spent_before_usd\s*;', '', body)
            # The event of a plan says the plan row's own two amounts again (20270105120000), as it did in the releases before
            # 20270103120000: the release before this one draws its card from the event alone.
            if fn == 'kalmex_private.work_plan_data':
                body = re.sub(r"'(planning_usd|spent_before_usd)',\s*p\.\1\b", '', body)
            work_source = re.search(r'\b(?:kalmex_work_items|kalmex_work_plans|work_item_id)\b', body)
            usage_projection = (bare.startswith('kalmex_usage_') and not work_source
                                and 'public.kalmex_usage_ledger' in body)
            if _WORK_METER.search(body) and not usage_projection and (not old_release or work_source):
                problems.append(f'G4 supabase/migrations/{name} {fn}: work amount reads the meter')
    return problems


def read_strings(fn_name: str, source: str) -> set[str]:
    """Every string a read function holds, itself, through the helpers of reads.py it follows (as `read_tables`) and
    through the module's constants it names: split into words, so a column named in a select list counts too."""
    tree = ast.parse(source)
    fns = _functions(source)
    consts = {t.id: n.value for n in tree.body if isinstance(n, ast.Assign) for t in n.targets
              if isinstance(t, ast.Name)}
    seen, todo, words = set(), [fn_name], set()
    while todo:
        name = todo.pop()
        if name in seen or name not in fns:
            continue
        seen.add(name)
        nodes = [fns[name]]
        for n in ast.walk(fns[name]):
            if isinstance(n, ast.Name) and n.id in consts:
                nodes.append(consts[n.id])
        for node in nodes:
            for n in ast.walk(node):
                if isinstance(n, ast.Constant) and isinstance(n.value, str):
                    words |= set(re.findall(r'\w+', n.value))
        _, calls = _tables_and_calls(fns[name])
        todo += [c for c in calls if c in fns and (c.startswith('_') or c == fn_name)]
    return words


# ------------------------------------------------------------------ G5

def g5(reg: dict) -> list[str]:
    problems = []
    for where, fields in [('envelope', reg.get('envelope') or {})] + [
            (k, item.get('fields') or {}) for k, item in reg['items'].items()]:
        for fld, cls in fields.items():
            if cls not in CLASSES:
                problems.append(f'G5 {where}.{fld}: writer class {cls!r} is not one of {CLASSES}')
            if fld in MONEY and cls == 'model':
                problems.append(f'G5 {where}.{fld}: a money field written by the model')
        if where != 'envelope':
            for fld in reg['items'][where].get('store') or {}:
                if fld not in fields:
                    problems.append(f'G5 {where}.{fld}: a stored field without a writer class')
    return problems


# ------------------------------------------------------------------ G6

def g6(reads_source: str | None = None) -> list[str]:
    source = reads_source if reads_source is not None else READS.read_text(encoding='utf-8')
    problems = []
    for n in ast.walk(ast.parse(source)):
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                if a.name.split('.')[-1] in FORBIDDEN_IMPORTS or a.name in FORBIDDEN_IMPORTS:
                    problems.append(f'G6 reads.py imports {a.name}: a read runs with the caller\'s client only')
        if isinstance(n, ast.Call):
            f = n.func
            name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ''
            if name in ('get_supabase',) + FORBIDDEN_IMPORTS:
                problems.append(f'G6 reads.py calls {name}(): a read takes the client it is given')
    return problems


# ------------------------------------------------------------------ G11

def truth_tables(reg: dict) -> dict[str, dict]:
    """The writer table of every item's `look` result (`look:<item>`): the envelope's fields and the item's own,
    and the names its `counts` stand under (the values of its filter, each counted by code)."""
    def counted(item):
        values = (item.get('filter') or {}).values() if 'counts' in (item.get('fields') or {}) else ()
        return {v: 'system' for group in values if isinstance(group, list) for v in group}
    return {f'look:{key}': {**(reg.get('envelope') or {}), **counted(item), **(item.get('fields') or {})}
            for key, item in reg['items'].items()}


def g11(reg: dict, sources: dict | None = None) -> list[str]:
    sources = sources if sources is not None else json.loads(SOURCES.read_text(encoding='utf-8'))
    have = {k: v for k, v in (sources.get('source_writers') or {}).items() if k.startswith('look:')}
    want = truth_tables(reg)
    problems = []
    for k in sorted(set(have) | set(want)):
        if have.get(k) != want.get(k):
            problems.append(f'G11 {k}: agent/evidence/data/sources.json differs from the registry '
                            '(python -m services.registry.guard --write-truth)')
    return problems


def write_truth(reg: dict) -> None:
    sources = json.loads(SOURCES.read_text(encoding='utf-8'))
    writers = {k: v for k, v in sources['source_writers'].items() if not k.startswith('look:')}
    writers.update(truth_tables(reg))
    sources['source_writers'] = writers
    SOURCES.write_text(json.dumps(sources, indent=2, ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')


# ------------------------------------------------------------------ G12

def g12(description: str | None = None) -> list[str]:
    if description is None:
        from services.registry import look
        description = look.description()
    if len(description) > DESCRIPTION_MAX:
        return [f'G12 the look tool\'s description is {len(description)} characters (at most {DESCRIPTION_MAX})']
    return []


# ------------------------------------------------------------------ G18

# words: stored text whose amounts reach the model only as references, marked by code (figures.mark_look)
MONEY_KINDS = ('money', 'cost', 'approval', 'worked', 'rate')
FIGURE_KINDS = (*MONEY_KINDS, 'count', 'number', 'text', 'words', 'flag', 'time', 'list', 'object')


def g18(reg: dict) -> list[str]:
    """Field kinds by declaration, never by a field's name: the figure table marks a money field as a reference and
    leaves every other kind as it is, so a field with no kind is a figure nobody decided about."""
    problems = []
    for where, fields, kinds in [('envelope', reg.get('envelope') or {}, reg.get('envelope_kinds') or {})] + [
            (k, item.get('fields') or {}, item.get('kinds') or {}) for k, item in reg['items'].items()]:
        for fld in sorted(set(fields) | set(kinds)):
            kind = kinds.get(fld)
            name, _, currency = str(kind or '').partition(':')
            if kind is None:
                problems.append(f'G18 {where}.{fld}: no kind (money:<currency>, approval:<currency>, '
                                f'{", ".join(FIGURE_KINDS[len(MONEY_KINDS):])})')
            elif name not in FIGURE_KINDS or (name in MONEY_KINDS) != bool(currency):
                problems.append(f'G18 {where}.{fld}: kind {kind!r} is not one the figure table knows')
            elif fld in MONEY and name not in MONEY_KINDS:
                problems.append(f'G18 {where}.{fld}: a money field declared {kind!r}')
            elif fld not in fields:
                problems.append(f'G18 {where}.{fld}: a kind for a field the item does not have')
    for key, item in reg['items'].items():
        for fld, link in (item.get('links') or {}).items():
            home = reg['items'].get(link.get('item'))
            if home is None or not link.get('field'):
                problems.append(f'G18 {key}.{fld}: a link must name its home item and that item\'s field')
    return problems


# ------------------------------------------------------------------ the live notes: G13, G14, G16, G17

def live_specs(reg: dict) -> dict[str, dict]:
    """kind -> its `live` field: the items' own and those of the `open` entries of items not built yet."""
    out = {key: item['live'] for key, item in reg['items'].items()
           if item.get('live') and 'reuse' not in item['live']}
    for entry in reg.get('open') or []:
        if entry.get('item') and entry.get('live'):
            out[entry['item']] = entry['live']
    return out


def live_wanted(reg: dict) -> tuple[set, set]:
    """The seed stores.json asks for: {(kind, audience, blind)} and {(source, kind, ref, chat)}."""
    kinds, sources = set(), set()
    for kind, spec in live_specs(reg).items():
        kinds.add((kind, spec.get('audience'), spec.get('blind')))
        for f in spec.get('from') or []:
            if 'event' in f:
                sources.add((f['event'], kind, f.get('ref'), 'conversation_id'))
            else:
                sources.add((f.get('table'), kind, f.get('ref'), f.get('chat')))
    return kinds, sources


def _migration_files(root: Path) -> list[Path]:
    """The database changes in order. A copy of the source without the oldest ones has the start file in their place: it
    holds the last definition of everything up to its version (supabase/baseline)."""
    files = sorted((root / 'supabase' / 'migrations').glob('*.sql'))
    here = {f.name for f in files}
    for start in sorted((ROOT / 'supabase' / 'baseline').glob('*.json'))[-1:]:
        covered = json.loads(start.read_text(encoding='utf-8'))['files']
        if covered[0] not in here and here & set(covered):
            return [start.with_suffix('.sql'), *(f for f in files if f.name not in set(covered))]
    return files


def _migrations(root: Path) -> list[tuple[str, str]]:
    return [(f.name, f.read_text(encoding='utf-8')) for f in _migration_files(root)]


def _no_comments(sql: str) -> str:
    return re.sub(r'--[^\n]*', '', sql)


def _sql_values(row: str) -> tuple:
    out = []
    for v in re.findall(r"'((?:[^']|'')*)'|\b(null)\b", row, re.I):
        out.append(None if v[1] else v[0].replace("''", "'"))
    return tuple(out)


def live_seed(root: Path = ROOT) -> tuple[set, set]:
    """The seed of kalmex_private.live_kinds and live_sources as the migrations write it, in order (a `delete from` the
    table without a condition starts it again; `where (source, kind) in (...)` takes those sources away)."""
    seed = {'live_kinds': set(), 'live_sources': set()}
    for _, raw in _migrations(root):
        sql = _no_comments(raw)
        for m in re.finditer(r'\b(insert\s+into|delete\s+from)\s+kalmex_private\.(live_kinds|live_sources)\b([^;]*);',
                             sql, re.I):
            table = m.group(2).lower()
            if m.group(1).lower().startswith('delete'):
                gone = re.search(r'\bwhere\s*\(\s*source\s*,\s*kind\s*\)\s*in\s*(.*)', m.group(3), re.I | re.S)
                gone = {_sql_values(row) for row in re.findall(r'\(([^()]*)\)', gone.group(1))} if gone else None
                seed[table] = set() if gone is None else {row for row in seed[table] if row[:2] not in gone}
                continue
            values = re.search(r'\bvalues\b(.*)', m.group(3), re.I | re.S)
            for row in re.findall(r'\(([^()]*)\)', values.group(1) if values else ''):
                seed[table].add(_sql_values(row))
    return seed['live_kinds'], seed['live_sources']


def _balanced(sql: str, start: int) -> str:
    """The text inside the parenthesis that opens at `start`."""
    depth = 0
    for i in range(start, len(sql)):
        depth += {'(': 1, ')': -1}.get(sql[i], 0)
        if depth == 0:
            return sql[start + 1:i]
    return sql[start + 1:]


def live_check_lists(root: Path = ROOT) -> dict[str, set]:
    """The kinds the newest kind check of kalmex_live_notes allows, and the kinds its blind check lets carry a ref
    without a chat (the business-wide kinds)."""
    out: dict[str, set] = {}
    for _, raw in _migrations(root):
        sql = _no_comments(raw)
        for name in ('kalmex_live_notes_kind_check', 'kalmex_live_notes_blind_check'):
            for m in re.finditer(r'\bconstraint\s+' + name + r'\s+check\s*\(', sql, re.I):
                # as a person writes it, or as PostgreSQL does in the start file: kind = ANY (ARRAY['a'::text, ...])
                lists = re.findall(r'\bkind\s+(?:in|=\s*any)\s*\((?:array\[)?([^()\]]*)\]?\)', _balanced(sql, m.end() - 1), re.I)
                out[name] = {v for row in lists for v in re.findall(r"'([^']*)'", row)}
    return out


def g13(reg: dict, root: Path = ROOT) -> list[str]:
    problems = []
    named = {e.get('item') for e in reg.get('open') or [] if e.get('item')}
    specs = live_specs(reg)
    for key, item in reg['items'].items():
        if 'live' not in item:
            problems.append(f'G13 {key}: no `live` field (which stored changes write its notes)')
        elif item['live'] is None and key not in named and item.get('held') != 'release':
            problems.append(f'G13 {key}: `live` is null and no `open` entry names the item')
        elif 'reuse' in (item.get('live') or {}):
            reuse = item['live']['reuse']
            if set(item['live']) != {'reuse'} or not isinstance(reuse, list) or not reuse or any(
                    not isinstance(kind, str) or kind not in specs for kind in reuse):
                problems.append(f'G13 {key}: reused live notes must name existing note kinds')
    for e in reg.get('open') or []:
        if e.get('live') and e.get('item') in reg['items'] and reg['items'][e['item']].get('live'):
            problems.append(f'G13 {e["item"]}: two `live` fields (the item and an open entry)')
    from services.brain import events
    for kind, spec in sorted(live_specs(reg).items()):
        if not re.fullmatch(r'[a-z]+\.[a-z_]+', kind):
            problems.append(f'G13 {kind}: a note kind is a registry item key (department.item)')
        if spec.get('audience') not in LIVE_AUDIENCES:
            problems.append(f'G13 {kind}: audience {spec.get("audience")!r} is not one of {LIVE_AUDIENCES}')
        if spec.get('blind') not in (None, 'admins') or (spec.get('blind') and spec.get('audience') != 'chat'):
            problems.append(f'G13 {kind}: blind is only `admins`, and only for a chat audience')
        if not spec.get('from'):
            problems.append(f'G13 {kind}: no source in `from`')
        for f in spec.get('from') or []:
            if ('event' in f) == ('table' in f):
                problems.append(f'G13 {kind}: a source names an event or a table: {f}')
            elif 'event' in f and f['event'] not in events.DURABLE:
                problems.append(f'G13 {kind}: {f["event"]} is not a durable event type')
            elif 'table' in f and 'chat' not in f:
                problems.append(f'G13 {kind}: the table source {f["table"]} does not say which column names its chat')
            ref = f.get('ref')
            business_note = ('table' in f and spec.get('audience') in ('business', 'owners')
                             and 'ref' in f and ref is None and 'chat' in f and f['chat'] is None)
            if not business_note and (not isinstance(ref, str) or not ref):
                problems.append(f'G13 {kind}: a source without its `ref`: {f}')
    want_kinds, want_sources = live_wanted(reg)
    have_kinds, have_sources = live_seed(root)
    for what, want, have in (('kalmex_private.live_kinds', want_kinds, have_kinds),
                             ('kalmex_private.live_sources', want_sources, have_sources)):
        for row in sorted(want - have, key=str):
            problems.append(f'G13 {what}: the migrations do not seed {row} (stores.json has it)')
        for row in sorted(have - want, key=str):
            problems.append(f'G13 {what}: the migrations seed {row}, which stores.json does not have')
    lists = live_check_lists(root)
    kinds = {k for k, _, _ in want_kinds}
    business = {k for k, audience, _ in want_kinds if audience == 'business'}
    with_business_ref = {kind for _, kind, ref, chat in want_sources if kind in business and ref and chat is None}
    if lists.get('kalmex_live_notes_kind_check') != kinds:
        problems.append(f'G13 kalmex_live_notes: its kind check allows {sorted(lists.get("kalmex_live_notes_kind_check") or [])}, '
                        f'stores.json has {sorted(kinds)}')
    if lists.get('kalmex_live_notes_blind_check') != with_business_ref:
        problems.append(f'G13 kalmex_live_notes: its blind check lets {sorted(lists.get("kalmex_live_notes_blind_check") or [])} '
                        f'name a ref without a chat, stores.json requires that for {sorted(with_business_ref)}')
    return problems


def g14(reg: dict) -> list[str]:
    from services.brain import events
    sources = {f['event'] for spec in live_specs(reg).values() for f in spec.get('from') or [] if 'event' in f}
    transcript = set((reg.get('live') or {}).get('transcript_only') or {})
    problems = []
    for t in events.DURABLE:
        if t not in sources and t not in transcript:
            problems.append(f'G14 {t}: a durable event type that writes no note and is not listed as transcript_only')
        if t in sources and t in transcript:
            problems.append(f'G14 {t}: both a note source and transcript_only')
    for t in sorted(transcript - set(events.DURABLE)):
        problems.append(f'G14 {t}: listed as transcript_only but not a durable event type')
    return problems


def live_columns(root: Path = ROOT) -> list[str]:
    cols: list[str] = []
    for _, raw in _migrations(root):
        sql = _no_comments(raw)
        m = re.search(r'\bcreate\s+table\s+(?:if\s+not\s+exists\s+)?public\.kalmex_live_notes\s*\(', sql, re.I)
        if m:
            depth, i = 1, m.end()
            while depth and i < len(sql):
                depth += {'(': 1, ')': -1}.get(sql[i], 0)
                i += 1
            parts, cur, depth = [], '', 0
            for c in sql[m.end():i - 1]:
                depth += {'(': 1, ')': -1}.get(c, 0)
                if c == ',' and depth == 0:
                    parts.append(cur)
                    cur = ''
                else:
                    cur += c
            parts.append(cur)
            cols = [p.split()[0].strip('"').lower() for p in parts if p.split() and p.split()[0].lower() not in (
                'primary', 'constraint', 'unique', 'check', 'foreign', 'exclude', 'like')]
        for a in re.finditer(r'\balter\s+table\s+(?:if\s+exists\s+)?(?:only\s+)?public\.kalmex_live_notes\b([^;]*);',
                             sql, re.I):
            for c in re.findall(r'\badd\s+(?:column\s+)?(?:if\s+not\s+exists\s+)?"?(\w+)"?', a.group(1), re.I):
                if c.lower() not in ('constraint', 'primary', 'unique', 'check', 'foreign'):
                    cols.append(c.lower())
            for c in re.findall(r'\bdrop\s+column\s+(?:if\s+exists\s+)?"?(\w+)"?', a.group(1), re.I):
                cols = [x for x in cols if x != c.lower()]
            for old, new in re.findall(r'\brename\s+(?:column\s+)?"?(\w+)"?\s+to\s+"?(\w+)"?', a.group(1), re.I):
                cols = [new.lower() if x == old.lower() else x for x in cols]
    return cols


def g16(root: Path = ROOT, reg: dict | None = None) -> list[str]:
    cols = live_columns(root)
    problems = []
    if tuple(sorted(cols)) != tuple(sorted(LIVE_COLUMNS)) or len(cols) != len(LIVE_COLUMNS):
        problems.append(f'G16 kalmex_live_notes has the columns {cols}: a note holds exactly {list(LIVE_COLUMNS)} (no '
                        'text, title, amount or state)')
    return problems + g16_frames(root, reg if reg is not None else load())


def g16_frames(root: Path = ROOT, reg: dict | None = None) -> list[str]:
    """The frame part of G16: the note frame of the live line's contract and of the line's own code
    holds exactly NOTE_FRAME, the contract forbids extra fields, and its kinds are the registry's live kinds."""
    path = root / 'docs' / 'evidence' / 'live' / 'frames.schema.json'
    try:
        schema = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        return [f'G16 {path.relative_to(root).as_posix()}: the live frames contract cannot be read ({type(exc).__name__})']
    problems = []
    note = ((schema.get('frames') or {}).get('note') or {}).get('fields') or {}
    if tuple(sorted(note)) != tuple(sorted(NOTE_FRAME)):
        problems.append(f'G16 the live note frame of the contract has {sorted(note)}: a note frame holds exactly '
                        f'{list(NOTE_FRAME)}')
    if schema.get('extra') != 'forbidden':
        problems.append('G16 the live frames contract must forbid extra fields (extra: forbidden)')
    kinds = set(live_specs(reg if reg is not None else load()))
    if set((note.get('kind') or {}).get('enum') or []) != kinds:
        problems.append(f'G16 the live note frame allows the kinds {sorted((note.get("kind") or {}).get("enum") or [])}, '
                        f'the registry has {sorted(kinds)}')
    try:
        from services.live import channel
        built = channel.note_frame({'seq': 1, 'kind': sorted(kinds)[0] if kinds else 'x.y',
                                    'ref': '00000000-0000-0000-0000-000000000001',
                                    'chat': '00000000-0000-0000-0000-000000000002', 'title': 'x', 'cost_usd': 1})
        if tuple(sorted(built)) != tuple(sorted(NOTE_FRAME)):
            problems.append(f'G16 services/live/channel.py builds a note frame with {sorted(built)}: exactly '
                            f'{list(NOTE_FRAME)}')
    except Exception as exc:  # noqa: BLE001 - said as the guard's finding
        problems.append(f'G16 services/live/channel.py note_frame cannot be checked ({type(exc).__name__})')
    return problems


_FN_HEAD = re.compile(r'create\s+(?:or\s+replace\s+)?function\s+((?:public|kalmex_private)\.\w+)\s*\(', re.I)
_NOTE_WRITE = re.compile(r'\b(insert\s+into|update|delete\s+from)\s+(?:only\s+)?'
                         r'(public\.kalmex_live_notes|kalmex_live_notes|kalmex_private\.live_marks)\b', re.I)
_GRANT_WRITE = re.compile(r'\bgrant\s+([^;]*?)\bon\s+(?:table\s+)?([^;]*?)\bto\b', re.I | re.S)
_TRIGGER = re.compile(r'create\s+(?:or\s+replace\s+)?(constraint\s+)?trigger\s+(\w+)\s+(?:before|after|instead\s+of)\s+'
                      r'(.*?)\s+on\s+(?:public\.)?(\w+)\b(.*?)execute\s+(?:function|procedure)\s+([\w.]+)\s*\(', re.I | re.S)
_DROP_TRIGGER = re.compile(r'drop\s+trigger\s+(?:if\s+exists\s+)?(\w+)\s+on\s+(?:public\.)?(\w+)', re.I)


def _bodies(sql: str) -> list[tuple[str, int, int]]:
    """(function name, start, end) of every function body written in a migration."""
    out = []
    for m in _FN_HEAD.finditer(sql):
        dm = re.search(r'\bas\s+(\$\w*\$)', sql[m.end():m.end() + 6000], re.I)
        if not dm:
            continue
        start = m.end() + dm.end()
        end = sql.find(dm.group(1), start)
        out.append((m.group(1).lower(), start, end if end > 0 else len(sql)))
    return out


def g17(reg: dict, root: Path = ROOT) -> list[str]:
    problems = []
    triggers: dict[tuple[str, str], tuple[bool, str]] = {}
    note_functions: dict[str, bool] = {}
    calls_writer = re.compile(r'\b' + re.escape(NOTE_WRITER) + r'\s*\(', re.I)
    for name, raw in _migrations(root):
        sql = _no_comments(raw)
        bodies = _bodies(sql)
        for fn, start, end in bodies:
            body = sql[start:end]
            note_functions[fn] = bool(calls_writer.search(body))
            for m in _NOTE_WRITE.finditer(body):
                verb, table = m.group(1).lower().split()[0], m.group(2).lower()
                allowed = fn == NOTE_WRITER and verb in ('insert', 'update')
                allowed = allowed or (fn == NOTE_PURGE and verb == 'delete')
                if not allowed:
                    problems.append(f'G17 {fn} ({name}): {verb} {table}: only {NOTE_WRITER} writes notes and marks '
                                    f'(and only {NOTE_PURGE} deletes them)')
        outside = sql
        for fn, start, end in reversed(bodies):
            outside = outside[:start] + outside[end:]
        for m in _NOTE_WRITE.finditer(outside):
            problems.append(f'G17 {name}: {m.group(1).lower()} {m.group(2).lower()} outside {NOTE_WRITER}')
        for m in _GRANT_WRITE.finditer(outside):
            privs, objects = m.group(1).lower(), m.group(2).lower()
            if ('kalmex_live_notes' in objects or 'live_marks' in objects) and (
                    re.search(r'\b(insert|update|delete|truncate|all)\b', privs)):
                problems.append(f'G17 {name}: grant {" ".join(privs.split())} on {" ".join(objects.split())}: no role '
                                'writes notes or marks')
        events_ = sorted([(m.start(), 'create', m) for m in _TRIGGER.finditer(sql)]
                         + [(m.start(), 'drop', m) for m in _DROP_TRIGGER.finditer(sql)], key=lambda e: e[0])
        for _, kind, m in events_:
            if kind == 'drop':
                triggers.pop((m.group(2).lower(), m.group(1).lower()), None)
            else:
                deferred = bool(m.group(1)) and bool(re.search(r'\binitially\s+deferred\b', m.group(5), re.I)) \
                    and not re.search(r'\bnot\s+deferrable\b', m.group(5), re.I)
                triggers[(m.group(4).lower(), m.group(2).lower())] = (deferred, m.group(6).lower())
    note_triggers = {key: deferred for key, (deferred, fn) in triggers.items() if note_functions.get(fn)}
    for (table, trig), deferred in sorted(note_triggers.items()):
        if not deferred:
            problems.append(f'G17 {table}.{trig}: the note trigger is not a constraint trigger, deferrable initially '
                            'deferred (it must run at commit, its lock last)')
    _, sources = live_wanted(reg)
    tables = {EVENTS_TABLE} | {src for src, _, _, _ in sources if '.' not in src}
    for table in sorted(tables - {t for t, _ in note_triggers}):
        problems.append(f'G17 {table}: a note source without its note trigger calling {NOTE_WRITER}')
    return problems


def code_only(source: str) -> str:
    """A JavaScript source without its comments (strings kept; a quote of ' or " ends at its line's end)."""
    out, i, n, quote = [], 0, len(source), None
    while i < n:
        c = source[i]
        if quote:
            out.append(c)
            if c == '\\' and i + 1 < n:
                out.append(source[i + 1])
                i += 2
                continue
            if c == quote or (c == '\n' and quote != '`'):
                quote = None
            i += 1
            continue
        if c in '\'"`':
            quote = c
        elif source.startswith('//', i):
            end = source.find('\n', i)
            i = n if end < 0 else end
            continue
        elif source.startswith('/*', i):
            end = source.find('*/', i + 2)
            i = n if end < 0 else end + 2
            out.append(' ')
            continue
        out.append(c)
        i += 1
    return ''.join(out)


def listened(source: str) -> set[str]:
    """The kinds a screen part's useLive calls name: useLive(['chats.chats', ...], reread) -> {'chats.chats', ...}.
    A call inside a comment is not a call."""
    kinds = set()
    for m in _USE_LIVE.finditer(code_only(source)):
        kinds |= set(re.findall(r"['\"]([\w.]+)['\"]", m.group(1)))
    return kinds


def components(source: str) -> dict[str, str]:
    """The top-level components of a screen part and their code (comments removed): {name: code}."""
    code = code_only(source)
    starts = [(m.start(), m.group(1) or m.group(2)) for m in _COMPONENT.finditer(code)]
    return {name: code[at:(starts[k + 1][0] if k + 1 < len(starts) else len(code))] for k, (at, name) in enumerate(starts)}


def g15(reg: dict, root: Path = ROOT) -> list[str]:
    """Every screen that shows a registry item listens."""
    problems = []
    specs = live_specs(reg)
    wanted: dict[str, set] = {}
    named = [(key, item.get('screens') or []) for key, item in reg['items'].items()]
    named += [(e['item'], e.get('screens') or []) for e in reg.get('open') or [] if e.get('item')]
    for kind, screens in named:
        live = (reg['items'].get(kind) or {}).get('live') or {}
        sources = (kind,) if kind in specs else live.get('reuse') or ()
        # the item's one record: a `.js` file of its screens that listens to all of its notes, for every part that shows it
        records = [Path(s).name for s in screens if sources and s.endswith('.js') and (root / s).is_file()
                   and set(sources) <= listened((root / s).read_text(encoding='utf-8'))]
        shows = re.compile(r'\bfrom\s+[\'"][^\'"]*/(?:' + '|'.join(map(re.escape, records)) + r')[\'"]') if records else None
        for screen in screens:
            if not screen.endswith('.jsx') or not sources:
                continue
            if shows and (root / screen).is_file() and shows.search(code_only((root / screen).read_text(encoding='utf-8'))):
                continue
            wanted.setdefault(screen, set()).update(sources)
    later: dict[tuple[str, str], dict] = {}
    for entry in (reg.get('live') or {}).get('not_listening') or []:
        screen, kind = entry.get('screen', ''), entry.get('kind', '')
        if not entry.get('why') or not entry.get('step'):
            problems.append(f'G15 not_listening {screen} {kind}: say why it does not listen and the step that wires it')
        if kind not in wanted.get(screen, set()):
            problems.append(f'G15 not_listening {screen} {kind}: no item with live notes names this screen for {kind}')
        later[(screen, kind)] = entry
    for screen, kinds in sorted(wanted.items()):
        file = root / screen
        if not file.is_file():
            problems.append(f'G15 {screen}: a screen part named in `screens` does not exist')
            continue
        source = file.read_text(encoding='utf-8')
        heard = listened(source)
        loading = {name: code for name, code in components(source).items() if re.search(r'\buseEffect\(', code)}
        for kind in sorted(kinds):
            if kind in heard and (screen, kind) in later:
                problems.append(f'G15 {screen}: listens to {kind} now; remove its not_listening line')
            elif (screen, kind) in later:
                continue
            elif kind not in heard:
                problems.append(f'G15 {screen}: shows {kind} but does not call useLive with it (a stale screen); '
                                'listen, or name it in live.not_listening with why and its step')
            else:
                for name, code in sorted(loading.items()):
                    if kind not in listened(code):
                        problems.append(f'G15 {screen} {name}: loads when it opens but does not call useLive with '
                                        f'{kind} (a stale part of a listening screen)')
    front = root / 'frontend' / 'src'
    if front.is_dir():
        for file in sorted(front.rglob('*.js*')):
            if 'node_modules' in file.parts or file.suffix not in ('.js', '.jsx') or file.name == 'useLive.js':
                continue
            for kind in sorted(listened(file.read_text(encoding='utf-8')) - set(specs)):
                problems.append(f'G15 {file.relative_to(root).as_posix()}: useLive names {kind!r}, which is no live kind')
    return problems


# ------------------------------------------------------------------ G2 (routes) and G3: screens read through the registry

_ROUTER_PREFIX = re.compile(r"APIRouter\(\s*prefix\s*=\s*['\"]([^'\"]*)['\"]")
_METHODS = ('get', 'post', 'put', 'patch', 'delete')
_PATH_LITERAL = re.compile(r"[`'\"](/[A-Za-z][A-Za-z0-9_\-./]*(?:(?:\$\{[^}`]*\}|\{\w+\})[A-Za-z0-9_\-./]*)*)")


def route_handlers(root: Path = ROOT) -> dict[str, str]:
    """'METHOD /prefix/path' -> the handler's source, for every route of backend/routers (its own router's prefix)."""
    out: dict[str, str] = {}
    for f in sorted((root / 'backend' / 'routers').glob('*.py')):
        src = f.read_text(encoding='utf-8')
        m = _ROUTER_PREFIX.search(src)
        prefix = m.group(1) if m else ''
        for node in ast.parse(src).body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for d in node.decorator_list:
                if (isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in _METHODS
                        and isinstance(d.func.value, ast.Name) and d.func.value.id == 'router' and d.args
                        and isinstance(d.args[0], ast.Constant)):
                    out[f'{d.func.attr.upper()} {prefix}{d.args[0].value}'] = ast.get_source_segment(src, node) or ''
    return out


def _route_tables(code: str) -> set[str]:
    return set(re.findall(r"\.table\(\s*['\"](\w+)['\"]", code))


def g2_routes(reg: dict, root: Path = ROOT) -> list[str]:
    """G2, the routes' half: a route an item's screens read (`routes`) never reads a store
    that is retired (`retire`: only old code writes it), so a screen can never be bound back to the old store."""
    retired = set(reg.get('retire') or {})
    handlers = route_handlers(root)
    problems = []
    for key, item in reg['items'].items():
        for route in item.get('routes') or []:
            for t in sorted(_route_tables(handlers.get(route, '')) & retired):
                problems.append(f'G2 {key}: its route {route} reads {t}, a retired store only old code writes')
    return problems


def _names(code: str, name: str) -> bool:
    """Does this code name `name` (as `name` or `x.name`), outside its strings and comments?"""
    import textwrap
    try:
        tree = ast.parse(textwrap.dedent(code))
    except SyntaxError:
        return False
    return any((isinstance(n, ast.Name) and n.id == name) or (isinstance(n, ast.Attribute) and n.attr == name)
               for n in ast.walk(tree))


def _norm_path(path: str) -> str:
    path = path.split('?')[0].rstrip('/')
    return re.sub(r'\$\{[^}]*\}|\{\w+(?::\w+)?\}', '{}', path)


def screen_paths(source: str) -> set[str]:
    """The backend paths a screen part's code names (string and template literals that start with a slash), with
    every ${...} and {param} as {} and the query left out."""
    return {_norm_path(m.group(1)) for m in _PATH_LITERAL.finditer(code_only(source))}


def g3(reg: dict, root: Path = ROOT, departments=('work',)) -> list[str]:
    """G3 screens read through the registry (enforced for the work department from slice 2): every backend path a
    screen part of the item names is one of the item's `routes` or `actions`; every route in `routes` exists and its
    handler calls the item's one read function."""
    handlers = route_handlers(root)
    problems = []
    for key, item in reg['items'].items():
        if item.get('department') not in departments:
            continue
        allowed = {_norm_path(r.split(' ', 1)[1]) for r in (item.get('routes') or []) + (item.get('actions') or [])}
        read_fn = str(item.get('read') or '').partition(':')[2]
        for route in item.get('routes') or []:
            code = handlers.get(route)
            if code is None:
                problems.append(f'G3 {key}: its route {route} is not a route of backend/routers')
            elif not _names(code, read_fn):
                problems.append(f'G3 {key}: its route {route} does not call the item\'s read {read_fn}')
        for screen in item.get('screens') or []:
            file = root / screen
            if not file.is_file():
                problems.append(f'G3 {key}: its screen part {screen} does not exist')
                continue
            for path in sorted(screen_paths(file.read_text(encoding='utf-8')) - allowed):
                problems.append(f'G3 {key}: {screen} calls {path}, which is not a route of the item (`routes`, `actions`)')
    return problems


# ------------------------------------------------------------------ G7

SETTING_STATUSES = ('live', 'open')


def _defined(file: Path, name: str) -> bool:
    """A function (`name`) or a method (`Class.method`) defined at the top of a Python file, or in its class."""
    if not file.is_file():
        return False
    tree = ast.parse(file.read_text(encoding='utf-8'))
    head, _, tail = name.partition('.')
    for node in tree.body:
        if not tail and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == head:
            return True
        if tail and isinstance(node, ast.ClassDef) and node.name == head:
            return any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == tail for n in node.body)
    return False


def setting_keys_wanted() -> set[str]:
    """The settings What Kalmex may do can change (the pause and one mode per kind of action) and the one model setting
    of every configurable kind of work in the catalogue (S10 - MODEL-SELECTOR-M2, design 9.4: `models.<kind>` for each kind of
    services/ai/catalogue/kinds.json, read through the catalogue's one reader)."""
    from services.agent.kinds import KINDS
    from services.ai import catalog
    return {'paused'} | {f'mode.{k}' for k in KINDS} | {f'models.{k}' for k in catalog.default().setting_kinds()}


def g7(reg: dict, root: Path = ROOT, wanted: set[str] | None = None) -> list[str]:
    problems = []
    keys = ((reg.get('settings') or {}).get('keys')) or {}
    for key in sorted((wanted if wanted is not None else setting_keys_wanted()) - set(keys)):
            problems.append(f"G7 {key}: a setting a person can change with no key in the registry's `settings`")
    items = set(reg['items'])
    for key, spec in sorted(keys.items()):
        status = spec.get('status')
        if status not in SETTING_STATUSES:
            problems.append(f'G7 {key}: status {status!r} is not one of {SETTING_STATUSES}')
            continue
        if spec.get('item') is not None and spec['item'] not in items:
            problems.append(f'G7 {key}: its item {spec["item"]} is not an item of the registry')
        if status == 'open':
            if not str(spec.get('why') or '').strip() or not str(spec.get('step') or '').strip():
                problems.append(f'G7 {key}: an open setting says why it has no live reader and its step')
            continue
        reader = str(spec.get('reader') or '')
        path, _, name = reader.partition(':')
        if not reader or not name:
            problems.append(f'G7 {key}: a live setting with no reader (the runtime function that honours it)')
        elif not _defined(root / 'backend' / path, name):
            problems.append(f'G7 {key}: its reader {reader} does not exist')
        for extra in spec.get('also') or []:
            path, _, name = str(extra).partition(':')
            if not _defined(root / 'backend' / path, name):
                problems.append(f'G7 {key}: its reader {extra} does not exist')
        tests = spec.get('flip_test') or []
        if isinstance(tests, str):
            tests = [tests]
        if not tests:
            problems.append(f'G7 {key}: a live setting with no flip test (a test that flips it and sees the change)')
        for t in tests:
            path, _, name = str(t).partition('::')
            if not name or not _defined(root / path, name):
                problems.append(f'G7 {key}: its flip test {t} does not exist')
    return problems


# ------------------------------------------------------------------ the web app's files, read by the line guard's reader

def _jsx_scan():
    """The reader of JavaScript and JSX (tools/guards/lines/jsx_scan.py): one reader of the screens for
    the line guard and the registry's G8, G9 and G10 (S18 - REGISTRY-SLICE-4: one guard's reader, not two)."""
    folder = str(ROOT / 'tools' / 'guards' / 'lines')
    if folder not in sys.path:
        sys.path.insert(0, folder)
    import jsx_scan
    return jsx_scan


def web_files(root: Path = ROOT, suffixes=('.js', '.jsx', '.mjs')) -> list[tuple[str, str]]:
    """(path, source) of every source file of the web app (frontend/src), tests and their fakes aside."""
    front = root / 'frontend' / 'src'
    out = []
    for f in sorted(front.rglob('*')) if front.is_dir() else []:
        if f.suffix in suffixes and 'node_modules' not in f.parts and not re.search(r'\.(?:test|spec)\.', f.name) \
                and 'tests' not in f.parts:
            out.append((f.relative_to(root).as_posix(), f.read_text(encoding='utf-8')))
    return out


def masked(sc) -> str:
    """The code of a scanned file with its comments blanked, every string and template reduced to its quotes (a
    non-empty one keeps an `x` per character) and the text between JSX tags blanked; same length, so an index in it is
    an index in the source."""
    s = list(sc.source)
    for a, b in sc.comments:
        s[a:b] = ' ' * (b - a)
    for a, b, *_ in sc.strings + sc.templates:
        if b - a >= 2:
            s[a + 1:b - 1] = 'x' * (b - a - 2)
    for a, _ in sc.texts:
        b = a
        while b < len(s) and s[b] not in '<{':
            b += 1
        s[a:b] = ' ' * (b - a)
    return ''.join(s)


# ------------------------------------------------------------------ G8: person routes have a caller

_PERSON_KINDS = ('workspace', 'account')


_ROUTE_METHODS = ('get', 'post', 'put', 'patch', 'delete')


def _route_rules(root: Path = ROOT) -> dict:
    """services/auth.py's ROUTE_RULES, read from its text (the guards job of the build runs without the backend's
    packages, so nothing here imports the app)."""
    tree = ast.parse((root / 'backend' / 'services' / 'auth.py').read_text(encoding='utf-8'))
    for n in tree.body:
        target = n.target if isinstance(n, ast.AnnAssign) else (n.targets[0] if isinstance(n, ast.Assign) else None)
        if isinstance(target, ast.Name) and target.id == 'ROUTE_RULES':
            return ast.literal_eval(n.value)
    return {}


def app_routes(root: Path = ROOT) -> list[tuple[str, str, str]]:
    """(method, path, kind) of every route the app mounts, read from the code: every APIRouter of the backend with its
    prefix and routes (`@router.get(...)`, `.websocket(...)` as WS), followed from the app's include_router calls
    (backend/main.py) through every router a router includes, with every prefix on the way; the
    kind from services/auth.py's rules (default: a workspace route). FastAPI's own pages (/docs, /openapi.json) are
    not the app's routes. backend/tests/test_registry_slice4.py holds this list equal to the running app's own."""
    routers: dict[tuple[str, str], dict] = {}
    app_includes: list = []
    app_direct: list = []
    found_includes: list = []
    for f in sorted((root / 'backend').rglob('*.py')):
        parts = f.relative_to(root / 'backend').parts
        if any(p in ('tests', 'scripts', 'node_modules') or p.startswith('.') for p in parts):
            continue
        source = f.read_text(encoding='utf-8')
        if 'APIRouter' not in source and 'include_router' not in source and '@app.' not in source:
            continue
        mod = _PyModule(f.relative_to(root).as_posix(), source)
        local = {}
        for n in mod.tree.body:
            if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and                     getattr(n.value.func, 'id', getattr(n.value.func, 'attr', '')) == 'APIRouter':
                prefix = next((k.value.value for k in n.value.keywords if k.arg == 'prefix'
                               and isinstance(k.value, ast.Constant)), '')
                for t in n.targets:
                    if isinstance(t, ast.Name):
                        local[t.id] = (mod.module, t.id)
                        routers[(mod.module, t.id)] = {'prefix': prefix, 'routes': [], 'includes': []}

        def resolve(node):
            if isinstance(node, ast.Name):
                if node.id in local:
                    return local[node.id]
                if node.id in mod.names:
                    return mod.names[node.id]
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in mod.names:
                m, a = mod.names[node.value.id]
                return (f'{m}.{a}' if a else m, node.attr)
            return None

        for n in ast.walk(mod.tree):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for d in n.decorator_list:
                    if not (isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)
                            and isinstance(d.func.value, ast.Name) and d.args and isinstance(d.args[0], ast.Constant)):
                        continue
                    owner, verb, path = d.func.value.id, d.func.attr, d.args[0].value
                    methods = [verb.upper()] if verb in _ROUTE_METHODS else ['WS'] if verb == 'websocket' else []
                    if verb == 'api_route':
                        methods = [str(m.value).upper() for k in d.keywords if k.arg == 'methods'
                                   for m in getattr(k.value, 'elts', []) if isinstance(m, ast.Constant)]
                    target = routers[local[owner]]['routes'] if owner in local else app_direct if owner == 'app' else None
                    if target is not None:
                        target += [(m, path) for m in methods]
            loops = {}
            if isinstance(n, ast.For) and isinstance(n.target, ast.Name) and isinstance(n.iter, (ast.Tuple, ast.List)):
                loops[n.target.id] = n.iter.elts
            for call in [c for c in ast.walk(n) if isinstance(c, ast.Call)] if loops else [n] if isinstance(n, ast.Call) else []:
                if not (isinstance(call.func, ast.Attribute) and call.func.attr == 'include_router' and call.args
                        and isinstance(call.func.value, ast.Name)):
                    continue
                prefix = next((k.value.value for k in call.keywords if k.arg == 'prefix'
                               and isinstance(k.value, ast.Constant)), '')
                arg = call.args[0]
                children = loops.get(arg.id, [arg]) if isinstance(arg, ast.Name) else [arg]
                owner = call.func.value.id
                for child in children:
                    found_includes.append((owner, local.get(owner), resolve(child), prefix))
    for owner, owner_key, child, prefix in found_includes:
        if child is None:
            continue
        if owner == 'app':
            app_includes.append((child, prefix))
        elif owner_key in routers:
            routers[owner_key]['includes'].append((child, prefix))
    rules = _route_rules(root)
    out: set[tuple[str, str, str]] = set()

    def walk(key, above, seen):
        r = routers.get(key)
        if r is None or key in seen:
            return
        for method, path in r['routes']:
            full = above + r['prefix'] + path
            out.add((method, full, (rules.get(f'{method} {full}') or {}).get('kind', 'workspace')))
        for child, prefix in r['includes']:
            walk(child, above + r['prefix'] + prefix, seen | {key})

    for key, prefix in app_includes:
        walk(key, prefix, frozenset())
    for method, path in app_direct:
        out.add((method, path, (rules.get(f'{method} {path}') or {}).get('kind', 'workspace')))
    return sorted(out, key=lambda r: (r[1], r[0]))


def person_routes(reg: dict, routes: list[tuple[str, str, str]]) -> dict[str, bool]:
    """'METHOD /path' -> person-facing or not: a workspace or account route of services/auth.py's rules (the person's
    own token) is person-facing, unless `routes.not_person` names it with why; public, admin and callback routes are
    not."""
    not_person = set(((reg.get('routes') or {}).get('not_person')) or {})
    return {f'{m} {p}': k in _PERSON_KINDS and f'{m} {p}' not in not_person for m, p, k in routes}


def _literals(code: str) -> list[str]:
    """Every string and template literal of masked-free code, a template's ${...} as {}."""
    out, i, n = [], 0, len(code)
    while i < n:
        c = code[i]
        if c in '\'"':
            j = i + 1
            while j < n and code[j] != c and code[j] != '\n':
                j += 2 if code[j] == '\\' else 1
            out.append(code[i + 1:j])
            i = j + 1
        elif c == '`':
            j, buf = i + 1, []
            while j < n and code[j] != '`':
                if code.startswith('${', j):
                    depth, k = 1, j + 2
                    while k < n and depth:
                        depth += {'{': 1, '}': -1}.get(code[k], 0)
                        k += 1
                    buf.append('{}')
                    j = k
                    continue
                buf.append(code[j])
                j += 1
            out.append(''.join(buf))
            i = j + 1
        else:
            i += 1
    return out


def screen_callers(root: Path = ROOT) -> dict[str, tuple[list[str], set[str]]]:
    """file -> (its path-like literals, the words of all its literals): what the web app can call."""
    out = {}
    for path, source in web_files(root):
        lits = [l.split('?')[0] for l in _literals(code_only(source))]
        words = {w for l in lits for w in re.findall(r'[A-Za-z][\w\-.]*', l)}
        paths = [l for l in lits if re.search(r'/[A-Za-z]', l) and not re.search(r'\s', l)]
        if paths:
            out[path] = (paths, words)
    return out


def route_caller(route_path: str, callers: dict) -> str | None:
    """The first web app file that calls this path: one of its literals is the path, a `${...}` standing for any
    part of it (`/workspaces/${id}${rest}`, `${base}/confirm`), or two of its literals joined are (BASE + '/skip'),
    and every fixed word of the path is a word of the file's literals."""
    r = _norm_path(route_path)
    need = set(re.findall(r'[A-Za-z][\w\-.]*', r.replace('{}', ' ')))
    for name, (paths, words) in sorted(callers.items()):
        if not need <= words:
            continue
        pats = [('.*'.join(re.escape(p) for p in l.rstrip('/').split('{}')), l) for l in paths]
        if any(re.fullmatch(rx, r) for rx, _ in pats):
            return name
        if any(re.fullmatch(a + b, r) for a, la in pats if la.startswith('/') for b, lb in pats if lb.startswith('/')):
            return name
    return None


def g8(reg: dict, root: Path = ROOT, routes: list[tuple[str, str, str]] | None = None) -> list[str]:
    """G8 person routes have a caller: every person-facing route of the app is called by the
    web app, or an `open` line (guard G8) names it with why and the step that gives it a caller or removes it. The open
    lines only shrink: a line for a route that has a caller now, is gone or is not person-facing fails."""
    routes = routes if routes is not None else app_routes()
    person = person_routes(reg, routes)
    callers = screen_callers(root)
    problems = []
    for route, why in sorted(((reg.get('routes') or {}).get('not_person') or {}).items()):
        if route not in person:
            problems.append(f'G8 not_person {route}: no such route of the app')
        if not str(why or '').strip():
            problems.append(f'G8 not_person {route}: say why no person calls it')
    open_ = {}
    for e in reg.get('open') or []:
        if e.get('guard') == 'G8':
            open_[e.get('route')] = e
            if not str(e.get('why') or '').strip() or not str(e.get('step') or '').strip():
                problems.append(f'G8 open {e.get("route")}: say why it has no caller and the step that brings one')
    for route, is_person in sorted(person.items()):
        method, _, path = route.partition(' ')
        caller = route_caller(path, callers) if is_person else None
        if is_person and caller is None and route not in open_:
            problems.append(f'G8 {route}: a person-facing route (services/auth.py) that no screen calls; call it from '
                            'its screen, or name it in `open` (guard G8) with why and its step')
        if route in open_ and caller is not None:
            problems.append(f'G8 open {route}: {caller} calls it now; remove its open line')
    for route in sorted(set(open_) - {r for r, p in person.items() if p}):
        problems.append(f'G8 open {route}: not a person-facing route of the app; remove its open line')
    return problems


# ------------------------------------------------------------------ G9: flags hide, never choose

_FLAG_FUNCS = ('flag_on', 'flag_state')
_SQL_FLAG = re.compile(r"\bflag_on\s*\(\s*'(\w+)'")
_SQL_BODY = re.compile(r'\bas\s+(\$\w*\$).*?\1', re.I | re.S)
_EMPTY_JS = {'', 'null', 'false', 'undefined', "''", '""', '``', '0', '[]', '()=>null', '() => null'}


def _module_of(rel: str) -> str:
    parts = Path(rel).with_suffix('').parts[1:]
    return '.'.join(parts[:-1] if parts[-1] == '__init__' else parts)


def _py_trivial(stmts: list) -> bool:
    """A branch that does nothing of its own: pass, a bare or empty return, raise, continue, break."""
    for s in stmts:
        if isinstance(s, (ast.Pass, ast.Raise, ast.Continue, ast.Break)):
            continue
        if isinstance(s, ast.Return) and (s.value is None or isinstance(s.value, ast.Constant) and
                                          s.value.value in (None, False, '', 0)):
            continue
        if isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant):
            continue
        return False
    return True


def _py_expr_trivial(node) -> bool:
    return isinstance(node, ast.Constant) and node.value in (None, False, '', 0) or \
        isinstance(node, (ast.List, ast.Dict, ast.Tuple)) and not getattr(node, 'elts', getattr(node, 'keys', None))


class _PyModule:
    def __init__(self, rel: str, source: str):
        self.rel, self.module = rel, _module_of(rel)
        self.tree = ast.parse(source)
        self.parents: dict = {}
        for n in ast.walk(self.tree):
            for c in ast.iter_child_nodes(n):
                self.parents[c] = n
        self.consts = {t.id: n.value.value for n in self.tree.body if isinstance(n, ast.Assign)
                       and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)
                       for t in n.targets if isinstance(t, ast.Name)}
        self.names: dict[str, tuple[str, str]] = {}      # local name -> (module, attribute or '')
        package = self.module.split('.') if rel.endswith('__init__.py') else self.module.split('.')[:-1]
        for n in ast.walk(self.tree):
            if isinstance(n, ast.ImportFrom) and (n.module or n.level):
                base = '.'.join(package[:len(package) - (n.level - 1)] if n.level > 1 else package) if n.level else ''
                module = '.'.join(p for p in (base, n.module or '') if p)
                for a in n.names:
                    self.names[a.asname or a.name] = (module, a.name)
            elif isinstance(n, ast.Import):
                for a in n.names:
                    self.names[a.asname or a.name.split('.')[0]] = (a.name if a.asname else a.name.split('.')[0], '')

    def function_of(self, node):
        while node in self.parents:
            node = self.parents[node]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) and not isinstance(node, ast.Lambda):
                return node
        return None


def _resolve_key(mod: _PyModule, node, consts: dict) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and node.id in mod.consts:
        return mod.consts[node.id]
    if isinstance(node, ast.Name) and node.id in mod.names:
        target, attr = mod.names[node.id]
        value = consts.get(target, {}).get(attr)
        return value if isinstance(value, str) else None
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in mod.names:
        target, attr = mod.names[node.value.id]
        target = f'{target}.{attr}' if attr else target
        return consts.get(target, {}).get(node.attr)
    return None


# A refusal or an empty answer is built, not done. Only the known refusals count (S18 - REGISTRY-SLICE-4-FIX2, L5),
# never any class by its capital: the refusal of a route (services/refusals.py Refused, a JSONResponse with its code),
# the rate limit's verdict (services/rate_limits.py Verdict), the work engine's refusal envelope and the auth gate's
# refusal. An early return of one of these, of a constant or of a container of them, is the off side of a hide.
_REFUSAL_MAKERS = ('Refused', 'JSONResponse', 'Verdict', 'failure_envelope', '_deny')


def _py_inert(node) -> bool:
    """An answer that does nothing: constants, names, attributes, containers of them, and a known refusal made from
    such parts; never anything else awaited or computed by a call."""
    for n in ast.walk(node):
        if isinstance(n, ast.Await) and not isinstance(n.value, ast.Call):
            return False
        if isinstance(n, ast.Call):
            name = n.func.id if isinstance(n.func, ast.Name) else n.func.attr if isinstance(n.func, ast.Attribute) else ''
            if name not in _REFUSAL_MAKERS:
                return False
    return True


def _py_acts(stmts: list) -> bool:
    """Does this path do something: more than a raise, a pass, or a return of an inert answer?"""
    for s in stmts:
        if isinstance(s, ast.Return):
            if s.value is not None and not _py_inert(s.value):
                return True
        elif isinstance(s, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Expr)):
            value = s.value
            if value is None:
                continue
            if isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and \
                    isinstance(value.func.value, ast.Name) and value.func.value.id in ('logger', 'logging', 'log'):
                continue                                   # a line in the log is not a path of its own
            if not _py_inert(value):
                return True
        elif not isinstance(s, (ast.Raise, ast.Pass, ast.Continue, ast.Break)):
            return True
    return False


def _py_cases(test, rest: list, mod=None) -> list:
    """The rest that can still run on the flag's other side when the test also names a case (`if tool ==
    'web_search' and flag: return ...`): an `if` of the rest that asks for another case of the same thing cannot run
    for this one, so it is left out."""
    cases = {}
    for v in (test.values if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And) else [test]):
        if isinstance(v, ast.Compare) and len(v.ops) == 1 and isinstance(v.ops[0], ast.Eq) and \
                isinstance(v.comparators[0], ast.Constant):
            cases[ast.dump(v.left)] = v.comparators[0].value
    if not cases:
        return rest

    def other_case(s) -> bool:
        t = s.test if isinstance(s, ast.If) and not s.orelse else None
        for v in (t.values if isinstance(t, ast.BoolOp) and isinstance(t.op, ast.And) else [t] if t is not None else []):
            if isinstance(v, ast.Compare) and len(v.ops) == 1 and ast.dump(v.left) in cases:
                c = v.comparators[0]
                if isinstance(v.ops[0], ast.Eq) and isinstance(c, ast.Constant) and c.value != cases[ast.dump(v.left)]:
                    return True
                if isinstance(v.ops[0], ast.In) and isinstance(c, ast.Name) and mod is not None:
                    c = next((a.value for a in mod.tree.body if isinstance(a, ast.Assign) and any(
                        isinstance(t, ast.Name) and t.id == c.id for t in a.targets)), c)   # a module constant
                if isinstance(v.ops[0], ast.In) and isinstance(c, (ast.Tuple, ast.List, ast.Set)) and all(
                        isinstance(e, ast.Constant) for e in c.elts) and cases[ast.dump(v.left)] not in [
                        e.value for e in c.elts]:
                    return True
        return False
    return [s for s in rest if not other_case(s)]


def _py_exits(stmts: list) -> bool:
    """Does this branch leave its block (return, raise, continue, break, or an if whose branches all leave)?"""
    if not stmts:
        return False
    last = stmts[-1]
    if isinstance(last, (ast.Return, ast.Raise, ast.Continue, ast.Break)):
        return True
    return isinstance(last, ast.If) and bool(last.orelse) and _py_exits(last.body) and _py_exits(last.orelse)


def _py_rest(mod: _PyModule, node) -> list:
    """The statements that run after `node` when it does not leave: the rest of its block, and of every enclosing
    block up to its function."""
    out = []
    while True:
        parent = mod.parents.get(node)
        if parent is None or isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module, ast.Lambda)):
            if parent is not None:
                for field in ('body',):
                    block = getattr(parent, field)
                    if node in block:
                        out += block[block.index(node) + 1:]
            return out
        for field in ('body', 'orelse', 'finalbody', 'handlers'):
            block = getattr(parent, field, None)
            if isinstance(block, list) and node in block:
                out += block[block.index(node) + 1:]
                break
        node = parent


def _py_use(mod: _PyModule, node) -> tuple[str, object]:
    """How a flag read (or a call of a reader of one) is used where it stands, judged by what depends on its value
    : ('return', function) when its value is the function's answer (the function reads
    the flag for its callers); ('two', where) when two different paths that both do something hang on it: an if with
    an else, an early return (`if flag: return new()` and the rest of the function), a conditional expression, a
    handler picked by it (`HANDLERS[flag]`, `.get(flag)`), `flag and new() or old()`; ('guard+' or 'guard-', where)
    when it only guards one step, by its value or its negation (both in one function is two paths); ('var',
    (function, name)) when it is kept in a local name; else ('one', where)."""
    child, n = node, mod.parents.get(node)
    negated = False
    fn = mod.function_of(node)
    where = f'{mod.rel}:{fn.name if fn else "<module>"}'
    while n is not None:
        if isinstance(n, ast.BoolOp) and isinstance(n.op, ast.Or) and child is not n.values[-1] and \
                isinstance(child, ast.BoolOp) and isinstance(child.op, ast.And) and \
                any(not _py_expr_trivial(v) for v in child.values[1:]) and \
                any(not _py_expr_trivial(v) for v in n.values[n.values.index(child) + 1:]):
            return ('two', where)                          # flag and new() or old()
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
            negated = not negated
        if isinstance(n, (ast.BoolOp, ast.UnaryOp, ast.Await, ast.Compare)) or \
                isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == 'bool':
            child, n = n, mod.parents.get(n)
            continue
        if isinstance(n, ast.Subscript) and child is n.slice:
            return ('two', where)                          # a handler picked by the flag's value
        if isinstance(n, ast.Call) and child in n.args and isinstance(n.func, ast.Attribute) and n.func.attr == 'get':
            return ('two', where)
        if isinstance(n, ast.Call) and child in n.args and isinstance(n.func, ast.Attribute) and \
                n.func.attr in ('to_thread', 'run_in_executor') or isinstance(n, ast.Call) and child in n.args and \
                isinstance(n.func, ast.Name) and n.func.id in ('blocking',):
            child, n = n, mod.parents.get(n)
            continue
        break
    if isinstance(n, ast.Return):
        return ('return', fn)
    if isinstance(n, ast.If) and child is n.test:
        if n.orelse:
            both = not _py_trivial(n.body) and not _py_trivial(n.orelse)
            return ('two' if both else 'one', where)
        rest = _py_cases(n.test, _py_rest(mod, n), mod)
        if _py_exits(n.body):                              # an early return: the rest of the function is the other path
            return ('two' if _py_acts(n.body) and _py_acts(rest) else 'one', where)
        if _py_trivial(n.body):
            return ('one', where)
        return ('guard-' if negated else 'guard+', where)
    if isinstance(n, ast.IfExp) and child is n.test:
        both = not _py_expr_trivial(n.body) and not _py_expr_trivial(n.orelse)
        return ('two' if both else 'one', where)
    if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name) and fn is not None:
        return ('var', (fn, n.targets[0].id))
    return ('one', where)


def flag_reads_py(root: Path = ROOT, live: set[str] | None = None) -> list[tuple[str, str, str]]:
    """(flag key, use, where) of every flag read of the running backend: a call of feature_flags' flag_on or
    flag_state, followed through every function that hands the flag's value on (its readers: `def enabled(ws):
    return flag_on(FLAG, ws)`) to the places that decide on it, and through the local names that keep it. A key the
    code cannot name from its text is `?`."""
    mods = {}
    for rel in sorted(live if live is not None else live_python(root)):
        if rel.startswith('backend/') and rel != 'backend/services/feature_flags.py':
            try:
                mods[rel] = _PyModule(rel, (root / rel).read_text(encoding='utf-8'))
            except SyntaxError:
                continue
    consts = {m.module: m.consts for m in mods.values()}
    by_module = {m.module: m for m in mods.values()}
    # readers: (module, function) -> the key it reads, or the index of the parameter that names it
    readers: dict[tuple[str, str], object] = {}
    sites: list[tuple[_PyModule, ast.AST, object]] = []        # (module, the call, key or None)

    def key_of_call(mod, call, spec):
        if isinstance(spec, int):
            args = call.args
            return _resolve_key(mod, args[spec], consts) if len(args) > spec else None
        return spec

    for mod in mods.values():
        for n in ast.walk(mod.tree):
            if isinstance(n, ast.Call):
                f = n.func

                def is_flag_func(node):
                    return isinstance(node, ast.Name) and mod.names.get(node.id, ('', ''))[0] == \
                        'services.feature_flags' and mod.names[node.id][1] in _FLAG_FUNCS
                # flag_on(key, ws), or flag_on handed to a runner with its key: blocking(flag_on, key, ws)
                at = 0 if is_flag_func(f) else next((k + 1 for k, a in enumerate(n.args) if is_flag_func(a)), None)
                if at is not None and len(n.args) > at:
                    key = _resolve_key(mod, n.args[at], consts)
                    fn = mod.function_of(n)
                    if key is None and fn is not None and isinstance(n.args[at], ast.Name):
                        params = [a.arg for a in fn.args.args]
                        key = params.index(n.args[at].id) if n.args[at].id in params else None
                    sites.append((mod, n, key))
    def calls_of(reader: tuple[str, str]):
        """(module, call, the call's own function is the reader) for every call of a reader function: by its name in
        its module, imported (`from m import f`, `m.f`), as `self.f` in its module, or handed to a runner
        (`asyncio.to_thread(f, ...)`)."""
        for m2, calls in all_calls:
            for call in calls:
                for cand in [call.func] + list(call.args):
                    hit = False
                    if isinstance(cand, ast.Name):
                        hit = (m2.module == reader[0] and cand.id == reader[1] and cand.id not in m2.names) or \
                            m2.names.get(cand.id) == reader
                    elif isinstance(cand, ast.Attribute) and cand.attr == reader[1] and isinstance(cand.value, ast.Name):
                        if cand.value.id == 'self':
                            hit = m2.module == reader[0]
                        elif cand.value.id in m2.names:
                            target, attr = m2.names[cand.value.id]
                            hit = (f'{target}.{attr}' if attr else target) == reader[0]
                    if hit:
                        yield m2, call, cand is call.func
                        break

    all_calls = [(m, [n for n in ast.walk(m.tree) if isinstance(n, ast.Call)]) for m in mods.values()]
    out: list[tuple[str, str, str]] = []
    while sites:
        mod, node, key = sites.pop()
        kind, info = _py_use(mod, node)
        targets = [(kind, info)]
        if kind == 'var':
            fn, var = info
            targets = [(lambda k2, i2: ('one' if k2 == 'var' else k2, i2))(*_py_use(mod, n))
                       for n in ast.walk(fn) if isinstance(n, ast.Name) and n.id == var and isinstance(n.ctx, ast.Load)]
        for k, i in targets:
            fn = i if k == 'return' else mod.function_of(node)
            if k == 'return' and i is None:
                k, i = 'one', f'{mod.rel}:<module>'
            if k == 'return' or isinstance(key, int) and fn is not None:
                # the function hands the flag on (its value, or a decision on a key its caller names): its callers read
                reader = (mod.module, fn.name)
                if (reader, k) in readers:
                    continue
                readers[(reader, k)] = key
                found = False
                for m2, call, direct in calls_of(reader):
                    found = True
                    k3 = key_of_call(m2, call, key) if isinstance(key, int) and direct else \
                        (key if not isinstance(key, int) else None)
                    if k == 'return':
                        sites.append((m2, call, k3))
                    else:
                        out.append((k3 if isinstance(k3, str) else '?', k, i))
                if not found:           # nobody this search can see calls it: the read is recorded where it stands
                    out.append((key if isinstance(key, str) else '?', 'one' if k == 'return' else k,
                                f'{mod.rel}:{fn.name}'))
                continue
            out.append((key if isinstance(key, str) else '?', k, i))
    return _guards_joined(out)


def _guards_joined(reads: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    """A flag that guards one step by its value and another by its negation in the same place (`if flag: new()` and
    `if not flag: old()`) is two paths; a guard alone is one."""
    sides = {}
    for key, use, where in reads:
        if use in ('guard+', 'guard-'):
            sides.setdefault((key, where), set()).add(use)
    return list(dict.fromkeys((key, 'two' if use in ('guard+', 'guard-') and len(sides[(key, where)]) == 2 else
                               'one' if use in ('guard+', 'guard-') else use, where) for key, use, where in reads))


def _js_line_end(code: str, i: int) -> str:
    """The last character of the code before position i, where a closed JSX tag (`<X />`, `</X>`, `</>`) ends an
    expression rather than being a `>` that goes on."""
    before = code[:i].rstrip()
    if re.search(r'(?:/>|</[\w.]*>)$', before):
        return ';'
    return before[-1:]


def _js_ternary(code: str, end: int) -> tuple[int, int] | None:
    """Is the expression that ends at `end` the test of a conditional (`... ? a : b`)? (start of a, start of b)."""
    depth, i, n = 0, end, len(code)
    while i < n:
        c = code[i]
        if c in '([{':
            depth += 1
        elif c in ')]}':
            depth -= 1
            if depth < 0:
                return None
        elif depth == 0 and c in ';,:':
            return None
        elif depth == 0 and c == '\n':
            back = _js_line_end(code, i)
            ahead = code[i:].lstrip()[:1]
            if not (ahead and ahead in '?:&|.+-*/%<>=!') and not (back and back in '?:&|(,=+-*/%<>!'):
                return None
        elif depth == 0 and c == '?':
            if code.startswith('?.', i) or code.startswith('??', i) or code[i - 1] == '?':
                i += 2
                continue
            yes, nest, j = i + 1, 0, i + 1
            d = 0
            while j < n:
                cj = code[j]
                if cj in '([{':
                    d += 1
                elif cj in ')]}':
                    d -= 1
                    if d < 0:
                        return None
                elif d == 0 and cj == '?' and not code.startswith('?.', j) and not code.startswith('??', j) \
                        and code[j - 1] != '?':
                    nest += 1
                elif d == 0 and cj == ':':
                    if nest == 0:
                        return (yes, j + 1)
                    nest -= 1
                j += 1
            return None
        i += 1
    return None


def _js_branch_end(code: str, start: int) -> int:
    depth, i, n = 0, start, len(code)
    while i < n:
        c = code[i]
        if c in '([{':
            depth += 1
        elif c in ')]}':
            depth -= 1
            if depth < 0:
                return i
        elif depth == 0 and c in ';,:':
            return i
        elif depth == 0 and c == '\n':
            back = _js_line_end(code, i)
            ahead = code[i:].lstrip()[:1]
            if not (ahead and ahead in '?:&|.+-*/%<>=!') and not (back and back in '?:&|(,=+-*/%<>!'):
                return i
        i += 1
    return n


def _js_if(code: str, at: int) -> tuple | None:
    """Is `at` inside the test of an if statement? (its consequent, its else branch or '', with no else the rest of
    the enclosing block, the span of its test, and where the rest starts)."""
    depth, i = 0, at
    while i > 0:
        i -= 1
        c = code[i]
        if c in ')]}':
            depth += 1
        elif c in '([{':
            if depth == 0:
                if c != '(' or not re.search(r'\bif\s*$', code[:i]):
                    return None
                d, j = 0, i
                while j < len(code):
                    d += {'(': 1, ')': -1}.get(code[j], 0)
                    if d == 0:
                        break
                    j += 1
                k = j + 1
                while k < len(code) and code[k].isspace():
                    k += 1
                if k < len(code) and code[k] == '{':
                    d, e = 0, k
                    while e < len(code):
                        d += {'{': 1, '}': -1}.get(code[e], 0)
                        if d == 0:
                            break
                        e += 1
                    then, rest = code[k + 1:e], code[e + 1:]
                else:
                    e = _js_branch_end(code, k)
                    then, rest = code[k:e], code[e + 1:]
                rest_at = e + 1
                m = re.match(r'\s*else\b', rest)
                if not m:
                    d, e = 0, 0                     # the rest of the enclosing block runs when the if does not leave
                    while e < len(rest):
                        d += {'{': 1, '}': -1}.get(rest[e], 0)
                        if d < 0:
                            break
                        e += 1
                    return (then, '', rest[:e], (i, j), rest_at)
                r = rest[m.end():].lstrip()
                if r.startswith('{'):
                    d, e = 0, 0
                    while e < len(r):
                        d += {'{': 1, '}': -1}.get(r[e], 0)
                        if d == 0:
                            break
                        e += 1
                    return (then, r[1:e], '', (i, j), rest_at)
                return (then, r[:_js_branch_end(r, 0)], '', (i, j), rest_at)
            depth -= 1
    return None


def _js_cases(source: str, t0: int, t1: int, rest_at: int, rest: str) -> str:
    """The rest that can still run on the flag's other side when the test also names a case (`if (people === 'details'
    && flag) return ...`): a later `if` that asks for another case of the same name, with its branch, is left out (the
    words are read from the source: the scan blanks strings)."""
    case = re.search(r"([\w$.]+)\s*===?\s*(['\"])([^'\"]*)\2", source[t0:t1])
    if not case:
        return rest
    text = source[rest_at:rest_at + len(rest)]
    other = re.compile(r"\bif\s*\(\s*" + re.escape(case.group(1)) + r"\s*===?\s*(['\"])([^'\"]*)\1[^)]*\)\s*")
    out, at = [], 0
    for m in other.finditer(text):
        if m.group(2) == case.group(3) or m.start() < at:
            continue
        if rest[m.end():m.end() + 1] == '{':
            stop, d = m.end(), 0
            while stop < len(rest):
                d += {'{': 1, '}': -1}.get(rest[stop], 0)
                stop += 1
                if d == 0:
                    break
        else:
            stop = _js_branch_end(rest, m.end())
        out.append(rest[at:m.start()])
        at = stop
    out.append(rest[at:])
    return ''.join(out)


def _js_trivial(text: str) -> bool:
    t = re.sub(r'\s+', ' ', text).strip().rstrip(';').strip()
    t = re.sub(r'^return\b\s*', '', t).strip()
    return t in _EMPTY_JS or re.fullmatch(r"'x*'|\"x*\"", t) is not None and not t.strip('\'"')


def _js_use(code: str, start: int, end: int, source: str = '') -> str:
    """What depends on the flag read at code[start:end] (with its `.on`), whatever the shape (S18 -
    REGISTRY-SLICE-4-FIX): 'two' for a conditional, an if with an else, an early return (`if (flag) return <New />`
    and the rest of the block), or a handler picked by it (`HANDLERS[flag]`), when both paths do something;
    'guard+' or 'guard-' when it only guards one step by its value or its negation (`flag && <New />`, `if (!flag)
    old()`); else 'one'."""
    if re.match(r'\s*\.\s*ready\b', code[end:end + 12]) or code[start:end].rstrip().endswith('ready'):
        return 'one'                                     # whether the flags have loaded, not the flag's value
    before = code[:start].rstrip()
    if before.endswith('[') and re.search(r'[\w$)\]]\s*\[$', before):
        return 'two'                                     # a handler picked by the flag's value
    t = _js_ternary(code, end)
    if t:
        yes, no = t
        a = code[yes:_js_branch_end(code, yes)]
        b = code[no:_js_branch_end(code, no)]
        if not _js_trivial(a) and not _js_trivial(b):
            return 'two'
        return 'one'
    negated = bool(re.search(r'!\s*\(?\s*$', before))
    branches = _js_if(code, start)
    if branches:
        then, other, rest, (t0, t1), rest_at = branches
        if other:
            return 'two' if not _js_trivial(then) and not _js_trivial(other) else 'one'
        if _js_trivial(then):
            return 'one'
        if re.search(r'\breturn\b', then):              # an early return: the rest of the block is the other path
            rest = _js_cases(source or code, t0, t1, rest_at, rest)
            return 'two' if re.sub(r'[\s;]+', '', rest) and not _js_trivial(rest) else 'one'
        return 'guard-' if negated else 'guard+'
    if re.match(r'\s*&&', code[end:]):
        other = _js_or_after(code, end)
        if other is not None and not _js_trivial(other):
            return 'two'                                 # (flag && <New />) || <Old />
        return 'guard-' if negated else 'guard+'
    return 'one'


def _js_or_after(code: str, end: int) -> str | None:
    """The `|| other` that follows `flag && x` (in its brackets or past them, S18 - REGISTRY-SLICE-4-FIX2, L4), or None."""
    depth, i, n = 0, end, len(code)
    while i < n:
        c = code[i]
        if c in '([{':
            depth += 1
        elif c in ')]}':
            depth -= 1
            if depth < 0:
                if c != ')':
                    return None
                depth = 0                                # out of `(flag && x)`: an `||` may follow it
        elif depth == 0 and code.startswith('||', i):
            return code[i + 2:_js_branch_end(code, i + 2)]
        elif depth == 0 and (c in ';,?:' or code.startswith('??', i)):
            return None
        elif depth == 0 and c == '\n' and _js_line_end(code, i) not in tuple('&|(,=+-*/%<>!'):
            if not code[i:].lstrip().startswith(('||', '&&')):
                return None
        i += 1
    return None


def flag_reads_js(root: Path = ROOT) -> list[tuple[str, str, str]]:
    """(flag key, use, where) of every flag read of the web app: useFlag('key') and the names that keep it (inside
    the component that reads it), and <Flagged flag="key">, whose `fallback` is the second branch."""
    jsx = _jsx_scan()
    out = []
    for path, source in web_files(root):
        if path.endswith(('hooks/useFlag.js', 'release/Flagged.jsx')) or ('useFlag' not in source and
                                                                          'Flagged' not in source):
            continue
        sc = jsx.scan(path, source)
        if sc.error:
            out.append(('?', 'unread', f'{path}: {sc.error}'))
            continue
        code = masked(sc)
        comps = [(m.start(), m.group(1) or m.group(2)) for m in _COMPONENT.finditer(code)]

        def component(at):
            name, start, stop = '<module>', 0, len(code)
            for k, (s, nm) in enumerate(comps):
                if s <= at:
                    name, start = nm, s
                    stop = comps[k + 1][0] if k + 1 < len(comps) else len(code)
            return name, start, stop

        for m in re.finditer(r'\buseFlag\(\s*([\'"])', code):
            q = code.find(m.group(1), m.end())
            key = source[m.end():q]
            close = code.find(')', q)
            name, cstart, cstop = component(m.start())
            where = f'{path}:{name}'
            head = code[:m.start()]
            var = re.search(r'\b(\w+)\s*=\s*$', head)
            on = re.match(r'\s*\.\s*(?:on|comingSoon|ready)\b', code[close + 1:])
            tail = close + 1 + (on.end() if on else 0)
            if var and re.search(r'\b(?:const|let|var)\b[^;\n]*$', head):
                pattern = re.compile(r'(?<![\w.$])' + re.escape(var.group(1)) + r'\b(?:\s*\.\s*(?:on|comingSoon|ready)\b)?')
                uses = [u for u in pattern.finditer(code, tail, cstop)]
                kinds = {_js_use(code, u.start(), u.end(), source) for u in uses} or {'one'}
                out.append((key, 'two' if 'two' in kinds or {'guard+', 'guard-'} <= kinds else 'one', where))
            else:
                out.append((key, _js_use(code, m.start(), tail, source), where))
        for el in sc.elements:
            if el.name != 'Flagged':
                continue
            flag = el.attrs.get('flag')
            key = flag[1] if flag and flag[0] == 'literal' else '?'
            fb = el.attrs.get('fallback')
            second = fb is not None and fb[0] == 'expr' and not _js_trivial(source[fb[1][0]:fb[1][1]])
            out.append((key, 'two' if second else 'one', f'{path}:{component(el.start)[0]}'))
    return _guards_joined(out)


def flag_reads_other(root: Path = ROOT) -> list[tuple[str, str, str]]:
    """Flags read outside code paths that branch: the auth gate's route rules (`flag`: the gate refuses the route while
    the flag is off, a hide by construction) and the database's own flag_on, in the functions and row rules in force."""
    out = []
    auth = (root / 'backend' / 'services' / 'auth.py').read_text(encoding='utf-8')
    for key in re.findall(r"'flag'\s*:\s*'(\w+)'", auth):
        out.append((key, 'one', 'backend/services/auth.py:ROUTE_RULES'))
    abilities = root / 'backend' / 'services' / 'brain' / 'data' / 'abilities.json'
    if abilities.is_file():           # the ability list tells the model what is on (services/brain/abilities.py flags)
        for key in json.loads(abilities.read_text(encoding='utf-8')).get('flags_read') or []:
            out.append((key, 'one', 'backend/services/brain/data/abilities.json:flags_read'))
    for fn, body in sorted(sql_functions(root)[0].items()):      # the body in force: a later file may have replaced it
        for key in _SQL_FLAG.findall(body):
            out.append((key, 'one', f'supabase/migrations {fn}'))
    for name, raw in _migrations(root):                          # and what stands outside a function: a row rule
        for key in _SQL_FLAG.findall(_SQL_BODY.sub('', _no_comments(raw))):
            out.append((key, 'one', f'supabase/migrations/{name}'))
    return out


def g9(reg: dict, root: Path = ROOT, reads: list | None = None) -> list[str]:
    """G9 flags hide, never choose (S18 - REGISTRY-SLICE-4, rule 5; -FIX: judged by what depends on the flag): every
    flag the code reads is listed in the registry's `flags` with what it hides, `use` hide; a read on which two paths
    that both do something depend (an if with an else, an early return, a conditional, a handler picked by it, a
    <Flagged> with a fallback, a guard of each side: the switch between an old and a new way) fails unless an `open`
    line (guard G9) names the flag and the place with why and its step, and then the flag's `use` is open, never hide.
    The lists only shrink: a flag nobody reads, an `open` use with no read that chooses, or an open line whose read
    hides now, fails."""
    reads = reads if reads is not None else flag_reads_py(root) + flag_reads_js(root) + flag_reads_other(root)
    keys = ((reg.get('flags') or {}).get('keys')) or {}
    problems = []
    chooses = {k for k, use, _ in reads if use == 'two'}
    for key, spec in sorted(keys.items()):
        use = (spec or {}).get('use')
        if use not in ('hide', 'open'):
            problems.append(f'G9 flag {key}: a flag only hides a feature that is not finished (`use`: hide); it never '
                            'chooses between two ways of doing one thing')
        elif use == 'hide' and key in chooses:
            problems.append(f'G9 flag {key}: listed as hide, but a read of it chooses between two paths: `use` open, '
                            'with an `open` line (guard G9) for each such read')
        elif use == 'open' and key not in chooses:
            problems.append(f'G9 flag {key}: listed as open, but no read of it chooses any more: `use` hide')
        if not str((spec or {}).get('hides') or '').strip():
            problems.append(f'G9 flag {key}: say what it hides')
    read_keys = {k for k, _, _ in reads}
    for key in sorted(read_keys - set(keys) - {'?'}):
        where = sorted({w for k, _, w in reads if k == key})
        problems.append(f'G9 flag {key}: read by {where} but not in the registry\'s `flags` (as hide, with what it '
                        'hides)')
    for key in sorted(set(keys) - read_keys):
        problems.append(f'G9 flag {key}: listed but read nowhere; remove its line')
    open_ = {(e.get('flag'), e.get('where')): e for e in reg.get('open') or [] if e.get('guard') == 'G9'}
    for e in open_.values():
        if not str(e.get('why') or '').strip() or not str(e.get('step') or '').strip():
            problems.append(f'G9 open {e.get("flag")} {e.get("where")}: say why it still chooses and its step')
    two = {(k, w) for k, use, w in reads if use == 'two'}
    for key, use, where in sorted(set(reads)):
        if use == 'unread':
            problems.append(f'G9 {where}: the file cannot be read')
        elif use == 'two' and (key, where) not in open_:
            problems.append(f'G9 flag {key} at {where}: read in two branches (both do something): a flag hides an '
                            'unfinished feature, it never chooses between an old and a new way (rule 5)')
    for (key, where) in sorted(set(open_) - two):
        problems.append(f'G9 open {key} {where}: no read there chooses any more; remove its open line')
    return problems


# ------------------------------------------------------------------ G10: no literal state on screens

def g10(reg: dict, root: Path = ROOT) -> list[str]:
    """G10 no literal state on screens, its count part (S18 - REGISTRY-SLICE-2, enforced over the whole web app in
    slice 4): no screen part (.jsx) hands a kit part a count it wrote itself (`count={3}`, `{ count: 0 }`): a count on
    a screen is a read, never a literal. Read with tools/guards/lines/jsx_scan.py, so a `count: 0` in a comment, a
    string or the text of a screen is not code; a work's state word is drawn only from its record
    (tools/guards/state_words.py), so G10 does not read it a second time. `live.literal_counts` names an allowed count with why and its step (empty)."""
    jsx = _jsx_scan()
    allowed = {e.get('screen') for e in (reg.get('live') or {}).get('literal_counts') or []}
    problems = []
    for rel, source in web_files(root, ('.jsx',)):
        if rel in allowed:
            continue
        sc = jsx.scan(rel, source)
        if sc.error:
            problems.append(f'G10 {rel}: cannot be read ({sc.error})')
            continue
        code = masked(sc)
        found = set()
        for el in sc.elements:
            attr = el.attrs.get('count')
            if attr and attr[0] == 'expr' and re.fullmatch(r'\s*-?\d[\d_.]*\s*', source[attr[1][0]:attr[1][1]]):
                found.add((sc.line(el.start), f'count={{{source[attr[1][0]:attr[1][1]].strip()}}}'))
            elif attr and attr[0] == 'literal' and re.fullmatch(r'\s*-?\d[\d.]*\s*', attr[1] or ''):
                found.add((sc.line(el.start), f'count="{attr[1]}"'))
        for m in re.finditer(r'(?<![\w$.])count\s*:\s*-?\d', code):
            found.add((sc.line(m.start()), m.group(0)))
        for line, what in sorted(found):
            problems.append(f'G10 {rel}:{line}: a literal count ({what}): a count on a screen is read, never written')
    return problems


def check(reg: dict | None = None) -> tuple[list[str], dict]:
    """Every enforced guard; returns (problems, report)."""
    reg = reg if reg is not None else load()
    routes = app_routes()
    live = live_python()
    reads = flag_reads_py(ROOT, live) + flag_reads_js() + flag_reads_other()
    problems = (g1(reg, ROOT, table_writers(ROOT, live)) + g2(reg) + g2_routes(reg) + g3(reg) + g4(reg) + g5(reg) + g6()
                + g7(reg) + g8(reg, ROOT, routes) + g9(reg, ROOT, reads) + g10(reg) + g11(reg) + g12() + g13(reg)
                + g14(reg) + g15(reg) + g16(ROOT, reg) + g17(reg) + g18(reg))
    from services.registry import look
    keys = ((reg.get('settings') or {}).get('keys')) or {}
    person = person_routes(reg, routes)
    places = placements(reg)
    report = {'G1_unplaced_tables': len(g1_unplaced(reg)), 'tables': len(migration_tables()),
              'tables_in_items': len([t for t, w in places.items() if any(x.startswith('item ') for x in w)]),
              'tables_in_open': len([t for t, w in places.items() if all(x.startswith('open ') for x in w)]),
              'internal': len(reg.get('internal') or {}), 'retire': len(reg.get('retire') or {}),
              'routes_person': len([r for r, p in person.items() if p]),
              'routes_open_G8': len([e for e in reg.get('open') or [] if e.get('guard') == 'G8']),
              'flags': len({k for k, _, _ in reads} - {'?'}),
              'flags_open_G9': len([e for e in reg.get('open') or [] if e.get('guard') == 'G9']),
              'items': len(reg['items']),
              'settings_live': len([k for k in keys.values() if k.get('status') == 'live']),
              'settings_open': len([k for k in keys.values() if k.get('status') == 'open']),
              'look_description_chars': len(look.description()), 'live_kinds': len(live_specs(reg))}
    return problems, report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--write-truth', action='store_true')
    a = ap.parse_args(argv)
    if a.write_truth:
        write_truth(load())
        print('wrote the look:<item> tables of agent/evidence/data/sources.json')
        return 0
    problems, report = check()
    print('registry:', json.dumps(report))
    for p in problems:
        print('  ' + p)
    print('registry guards: ' + ('FAILED' if problems else 'G1, G2, G3 (work), G4, G5, G6, G7, G8, G9, G10 (counts), '
                                 'G11, G12, G13, G14, G15, G16, G17, G18 pass'))
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
