"""NO UNDEFINED NAMES - a static sweep of every service and router.

WHY THIS EXISTS. Twice in one night a name that doesn't exist shipped to the owner's live server:

  · `log_activity(..., title=)` - the argument isn't called that. The TypeError was swallowed by an
    `except`, so the Kalmex inbox surfaced nothing for eleven days and looked healthy.
  · `LOOP_KEY` used in morning_brief.py after a cleanup deleted the line that defined it. The
    NameError was swallowed the same way, so "Good morning, Kalmex" quietly answered with something
    else entirely on the first morning that mattered.

Both compile fine. `python -m py_compile` only checks SYNTAX - it is perfectly happy with a name
that will explode the moment the line runs. And this codebase catches broadly on purpose (a loop
must not die because one number is missing), which means a NameError looks exactly like "no data".
That combination is the single most expensive failure mode here: silent, invisible, and it only
shows up in front of him.

WHAT IT DOES. Walks every module's syntax tree and, for each name being READ, asks whether anything
could have defined it: a module-level assignment, an import, a function/class, a parameter, a local
assignment anywhere in the enclosing scopes, a comprehension variable, an except-as, a with-as, a
global/nonlocal declaration, or a builtin. If nothing could have, it is reported.

DELIBERATELY CONSERVATIVE - a guard that cries wolf is one people learn to ignore. It resolves names
against ALL enclosing scopes without caring about order (so a name assigned later in a function is
accepted), and it skips attributes entirely. It catches the class that actually bit: a name no scope
defines at all.
"""
import ast
import builtins
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIRS = ["services", "routers"]

BUILTINS = set(dir(builtins)) | {"__name__", "__file__", "__doc__", "__package__", "__spec__",
                                 "__loader__", "__builtins__", "__annotations__", "_"}


class Scope:
    """Every name this scope could possibly define, order ignored on purpose."""

    def __init__(self, parent=None):
        self.parent = parent
        self.names = set()

    def defines(self, name):
        s = self
        while s:
            if name in s.names:
                return True
            s = s.parent
        return False


def _bind_target(node, scope):
    """Names bound by an assignment target, a for-loop, a with-as, a comprehension…"""
    if isinstance(node, ast.Name):
        scope.names.add(node.id)
    elif isinstance(node, (ast.Tuple, ast.List)):
        for e in node.elts:
            _bind_target(e, scope)
    elif isinstance(node, ast.Starred):
        _bind_target(node.value, scope)
    # ast.Attribute / ast.Subscript bind nothing new


def _collect(node, scope):
    """Everything this scope binds, at any depth that doesn't open a new scope."""
    for child in ast.walk(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            scope.names.add(child.name)
        elif isinstance(child, (ast.Import, ast.ImportFrom)):
            for a in child.names:
                scope.names.add((a.asname or a.name).split(".")[0])
        elif isinstance(child, ast.Assign):
            for t in child.targets:
                _bind_target(t, scope)
        elif isinstance(child, (ast.AugAssign, ast.AnnAssign)):
            _bind_target(child.target, scope)
        elif isinstance(child, (ast.For, ast.AsyncFor)):
            _bind_target(child.target, scope)
        elif isinstance(child, (ast.With, ast.AsyncWith)):
            for item in child.items:
                if item.optional_vars is not None:
                    _bind_target(item.optional_vars, scope)
        elif isinstance(child, ast.ExceptHandler) and child.name:
            scope.names.add(child.name)
        elif isinstance(child, (ast.Global, ast.Nonlocal)):
            scope.names.update(child.names)
        elif isinstance(child, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            for gen in child.generators:
                _bind_target(gen.target, scope)
        elif isinstance(child, ast.Lambda):
            for a in (child.args.posonlyargs + child.args.args + child.args.kwonlyargs):
                scope.names.add(a.arg)
            for a in (child.args.vararg, child.args.kwarg):
                if a:
                    scope.names.add(a.arg)
        elif isinstance(child, ast.NamedExpr):
            _bind_target(child.target, scope)


def _walk(node, scope, found, path):
    """Descend, opening a child scope at each function/class."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            inner = Scope(scope)
            for a in (child.args.posonlyargs + child.args.args + child.args.kwonlyargs):
                inner.names.add(a.arg)
            for a in (child.args.vararg, child.args.kwarg):
                if a:
                    inner.names.add(a.arg)
            _collect(child, inner)
            _walk(child, inner, found, path)
        elif isinstance(child, ast.ClassDef):
            inner = Scope(scope)
            _collect(child, inner)
            _walk(child, inner, found, path)
        else:
            if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load):
                if child.id not in BUILTINS and not scope.defines(child.id):
                    found.append((path, child.lineno, child.id))
            _walk(child, scope, found, path)


def scan(path):
    src = open(path, encoding="utf-8").read()
    tree = ast.parse(src, filename=path)
    top = Scope()
    _collect(tree, top)
    found = []
    _walk(tree, top, found, os.path.relpath(path, ROOT))
    return found


bad = []
files = 0
for d in DIRS:
    folder = os.path.join(ROOT, d)
    if not os.path.isdir(folder):
        continue
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".py"):
            continue
        files += 1
        try:
            bad.extend(scan(os.path.join(folder, name)))
        except SyntaxError as e:
            bad.append((os.path.join(d, name), e.lineno or 0, f"SYNTAX: {e.msg}"))

print(f"scanned {files} files in {', '.join(DIRS)}")
if bad:
    print(f"\n  {len(bad)} name(s) used that nothing defines - each one is a crash waiting for the")
    print("  line to run, and this codebase's broad excepts will hide it as 'no data':\n")
    for path, line, name in bad:
        print(f"  FAIL {path}:{line} - '{name}'")
    print("\n  (If one of these is a false positive, fix THIS check - do not delete the line it flags.)")
    sys.exit(1)

print("  OK   every name used is defined somewhere it can be reached")
print("\n✅ no undefined names")
