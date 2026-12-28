"""EVERY ROUTER MUST BE IMPORTABLE, OR THERE IS NO SERVER.

2026-08-29. routers/money.py did `from routers.auth import current_user`. It lives in services.auth.
Railway deployed it, uvicorn could not load the app, and EVERY endpoint went down - chat, the desk,
the mail round, all of it - because of one wrong module name in one new file.

⚠ WHY NOTHING CAUGHT IT: fastapi is not installed on the machine this was written on, so the router
cannot simply be imported here. That is exactly the gap this file fills - it reads the imports
STATICALLY, with no dependency on the packages being present, and asks one question of each:

    does the name this file imports actually exist in the module it names?

A wrong module name, a renamed function, a helper that moved - all of them look like this, and all of
them take the whole server down rather than just their own feature. The blast radius is what earns
this a guard: a broken endpoint is a bug, a broken import is an outage.

Run:  python tests/test_router_imports.py
"""

import ast
import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"PASS {label}")
    else:
        FAIL += 1
        print(f"FAIL {label}")


def top_level_names(path: str) -> set:
    """What a module offers: functions, classes, assignments, and anything it imports itself."""
    try:
        tree = ast.parse(io.open(path, encoding="utf-8").read())
    except Exception:
        return set()
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                names.update(n.id for n in (t.elts if isinstance(t, ast.Tuple) else [t]) if isinstance(n, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, ast.Import):
            for a in node.names:
                names.add(a.asname or a.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                names.add(a.asname or a.name)
    return names


def module_path(dotted: str) -> str:
    return os.path.join(ROOT, *dotted.split(".")) + ".py"


def offered_by(dotted: str):
    """What `from <dotted> import X` can legally give you, or None if there is no such module.

    ⚠ A PACKAGE IS NOT A FILE. `from services import leads` names a FOLDER, and the thing being
    imported is a file inside it - so the names it offers are its .py files plus whatever its
    __init__ defines. The first version of this check knew only about files and called every
    `from services import ...` in the codebase broken, which is the failure mode a guard must not
    have: crying wolf teaches people to ignore it.
    """
    f = module_path(dotted)
    if os.path.exists(f):
        return top_level_names(f)
    d = os.path.join(ROOT, *dotted.split("."))
    if os.path.isdir(d):
        names = {n[:-3] for n in os.listdir(d) if n.endswith(".py")}
        names |= {n for n in os.listdir(d) if os.path.isdir(os.path.join(d, n))}
        init = os.path.join(d, "__init__.py")
        if os.path.exists(init):
            names |= top_level_names(init)
        return names
    return None


# ── EVERY OUR-OWN IMPORT IN EVERY ROUTER AND SERVICE ─────────────────────────────────────────────
bad = []
checked = 0
for folder in ("routers", "services"):
    d = os.path.join(ROOT, folder)
    for fn in sorted(os.listdir(d)):
        if not fn.endswith(".py"):
            continue
        src = os.path.join(d, fn)
        try:
            tree = ast.parse(io.open(src, encoding="utf-8").read())
        except SyntaxError as e:
            bad.append(f"{folder}/{fn} does not parse: {e}")
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom) or not node.module:
                continue
            if not node.module.startswith(("routers", "services")):
                continue          # third-party and stdlib are the package manager's problem
            offered = offered_by(node.module)
            if offered is None:
                bad.append(f"{folder}/{fn} imports from '{node.module}', which does not exist")
                continue
            for a in node.names:
                if a.name == "*":
                    continue
                checked += 1
                if a.name not in offered:
                    bad.append(f"{folder}/{fn} imports '{a.name}' from '{node.module}', "
                               f"which does not define it")

check(f"every name imported from our own modules exists ({checked} imports checked)", not bad)
for line in bad[:20]:
    print("   ⚠", line)

# ── AND THE EXACT SHAPE THAT CAUSED THE OUTAGE ──────────────────────────────────────────────────
# current_user is the one every authed router needs, and the wrong home for it is an outage rather
# than a 500 on one route.
auth_names = offered_by("services.auth")
check("current_user lives in services.auth", "current_user" in auth_names)
check("...and routers.auth does not offer it, which is why the wrong import is fatal",
      "current_user" not in offered_by("routers.auth"))

money_src = io.open(os.path.join(ROOT, "routers", "money.py"), encoding="utf-8").read()
check("the rate route imports it from the right place",
      "from services.auth import current_user" in money_src)

# ── AND MAIN REGISTERS WHAT IT IMPORTS ──────────────────────────────────────────────────────────
# A router that is written, imported and never registered answers 404 - which is how the panel spent
# an afternoon falling back to shekels (2026-08-29). Cheaper to assert than to notice.
main_src = io.open(os.path.join(ROOT, "main.py"), encoding="utf-8").read()
check("the rate route is registered on the app", "money_router.router" in main_src)

print(f"\n{PASS} passed, {FAIL} failed")
if FAIL:
    sys.exit(1)
print("\nOK - nothing in routers or services imports a name that is not there.")
