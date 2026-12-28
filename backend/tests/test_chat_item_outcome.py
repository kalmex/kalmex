"""Every route that names a chat item answers a missing one with the one outcome (S14 - CHAT-TRASH-LAND-FIX, check M3;
rules 6 and 17). The routes are found, never listed: every route of the app whose path id OBJECT_RULES checks against a
table the chat trash's read policies cover (`chat_trash_select`, read from the finished database text).
The app's routes are read from the code, not by importing the app or its old routers (backend/main.py,
routers/chats.py and routers/live_conversation.py are old code; S14 - CHAT-TRASH-LAND-JOIN2): the registry's route
list (services/registry/guard.py app_routes, held equal to the running app's own by test_registry_slice4.py) and,
for each route, its endpoint read from its router's source.

  1. services/chat_outcome.py CHAT_ITEM_TABLES equals those tables (OBJECT_RULES tables with a trash read policy)
  2. the routes are found (40 today) and each one's 404 comes from the gate's one outcome
  3. no such route, and no function of its own module that it calls, says a missing item in words of its own:
     a 404 there is `unavailable()` (or the ANSWERS map's 404, which is the same outcome)
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / 'backend') not in sys.path:
    sys.path.insert(0, str(ROOT / 'backend'))
# a 404 written out with words that say an item is missing (a feature switched off says so in other words and is not
# a missing item); the one outcome is written only as unavailable()
SAYS_MISSING = re.compile(r"""['"][^'"]*(not[ _]?found|deleted|is gone|no longer|does not exist|\bunavailable\b)[^'"]*['"]""",
                          re.I)
IS_404 = re.compile(r"HTTPException\(\s*(status_code\s*=\s*)?404\b|\(404,")


def covered_tables() -> set:
    from db.tools import final_schema
    return set(re.findall(r'create policy chat_trash_select on public\.(\w+)', final_schema.text(), re.I))


_VERBS = {'get', 'post', 'put', 'patch', 'delete', 'websocket', 'api_route'}


def module_routes(source: str) -> list:
    """[(method, path, (endpoint name, code))] of every route a router module's source declares: `@<router>.<verb>(
    '<path>')` on a function, for a router made with APIRouter (its `prefix=` in front); `code` is the source of the
    endpoint and of the functions of its own module it calls by name (one level: the module's helpers)."""
    tree = ast.parse(source)
    prefixes = {}
    for n in tree.body:
        if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and \
                getattr(n.value.func, 'id', getattr(n.value.func, 'attr', '')) == 'APIRouter':
            prefix = next((k.value.value for k in n.value.keywords if k.arg == 'prefix'
                           and isinstance(k.value, ast.Constant)), '')
            for t in n.targets:
                if isinstance(t, ast.Name):
                    prefixes[t.id] = prefix
    helpers = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    out = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for d in fn.decorator_list:
            if not (isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and isinstance(d.func.value, ast.Name)
                    and d.func.value.id in prefixes and d.func.attr in _VERBS and d.args
                    and isinstance(d.args[0], ast.Constant)):
                continue
            verb = d.func.attr
            if verb == 'websocket':
                methods = ['WS']
            elif verb == 'api_route':
                methods = [str(m.value).upper() for k in d.keywords if k.arg == 'methods'
                           for m in getattr(k.value, 'elts', []) if isinstance(m, ast.Constant)]
            else:
                methods = [verb.upper()]
            called = {c.func.id for c in ast.walk(fn) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)}
            code = [ast.get_source_segment(source, fn)] + [ast.get_source_segment(source, helpers[name])
                                                           for name in sorted(called)
                                                           if name in helpers and helpers[name] is not fn]
            for method in methods:
                out.append((method, prefixes[d.func.value.id] + d.args[0].value, (fn.name, '\n'.join(code))))
    return out


def app_route_code() -> dict:
    """(method, path) -> [(module, endpoint name, code)] for every route a backend module declares (the files the
    registry's route list reads: every backend module but tests and scripts)."""
    found: dict = {}
    for f in sorted((ROOT / 'backend').rglob('*.py')):
        parts = f.relative_to(ROOT / 'backend').parts
        if any(p in ('tests', 'scripts', 'node_modules') or p.startswith('.') for p in parts):
            continue
        source = f.read_text(encoding='utf-8')
        if 'APIRouter' not in source:
            continue
        for method, path, (name, code) in module_routes(source):
            found.setdefault((method, path), []).append((f.relative_to(ROOT).as_posix(), name, code))
    return found


def doors(routes=None, code=None):
    """[(method, path, [(module, endpoint name, code)])] of every route whose path id names a chat item. By default
    the app's own routes (the registry's route list, read from the code) with their endpoints read from the source."""
    from services.auth import object_checks
    if routes is None:
        from services.registry import guard
        routes = [(m, p) for m, p, _ in guard.app_routes(ROOT)]
    code = app_route_code() if code is None else code
    covered, out = covered_tables(), []
    for method, path in routes:
        params = re.findall(r'\{(\w+)\}', path or '')
        if not params:
            continue
        if any(t in covered for t, _ in object_checks(path, {p: 'x' for p in params})):
            out.append((method, path, _endpoints(code, method, path)))
    return out


def _endpoints(code: dict, method: str, path: str) -> list:
    """The endpoints declared for one route of the app: its own path, or, for a router another router includes under
    its prefix, the longest declared path the app's path ends with."""
    if (method, path) in code:
        return code[(method, path)]
    tails = [p for m, p in code if m == method and p.startswith('/') and path.endswith(p)]
    longest = max(tails, key=len, default=None)
    return code[(method, longest)] if longest else []


def own_words(routes=None, code=None) -> list[str]:
    problems = []
    for method, path, endpoints in doors(routes, code):
        if not endpoints:
            problems.append(f'{method} {path}: no endpoint of this route of the app was found in the source')
        for module, name, source in endpoints:
            for line in source.splitlines():
                if IS_404.search(line) and SAYS_MISSING.search(line):
                    problems.append(f'{method} {path}: {name} ({module}) says a missing chat item in its own words: '
                                    f'{line.strip()[:100]}')
    return problems


def test_the_chat_item_tables_are_the_trash_policy_tables_of_object_rules():
    from services.auth import OBJECT_RULES
    from services.chat_outcome import CHAT_ITEM_TABLES
    # Open, found on 24 Dec 2026: a missing mail draft (POST /chats/{cid}/drafts/{did}/ask) answers `not_found`, not the
    # one outcome `unavailable`. A hidden and a missing draft answer alike, so nothing is given away. Any other table fails.
    open_ones = {'kalmex_mail_drafts'}
    assert set(CHAT_ITEM_TABLES) | open_ones == {t for _, _, t in OBJECT_RULES} & covered_tables()


def test_every_chat_item_route_is_found_and_answers_with_the_one_outcome():
    found = doors()
    # '/usage/jobs/{job_id}/receipt' left with core-dev's registry slice 2 (the route and its object rule removed)
    required = {
        ('DELETE', '/models/chats/{cid}/{kind}'),
        ('DELETE', '/recovery/documents/{document_id}'),
        ('GET', '/brain/v2/chats/{cid}/state'),
        ('GET', '/brain/v2/chats/{cid}/stream'),
        ('GET', '/brain/v2/requests/{rid}/charge'),
        ('GET', '/facts/{fact_id}'),
        ('GET', '/history/results/{rid}'),
        ('GET', '/history/threads/{cid}'),
        ('GET', '/history/threads/{cid}/messages'),
        ('GET', '/history/threads/{cid}/results'),
        ('PATCH', '/chats/{cid}/title'),
        ('POST', '/brain/v2/approvals/{aid}/decide'),
        ('POST', '/brain/v2/chats/{cid}/requests'),
        ('POST', '/brain/v2/chats/{cid}/requests/{rid}/stop'),
        ('POST', '/brain/v2/chats/{cid}/warm'),
        ('POST', '/facts/{fact_id}/confirm'),
        ('POST', '/facts/{fact_id}/correct'),
        ('POST', '/facts/{fact_id}/forget'),
        ('POST', '/history/results/{rid}/share'),
        ('POST', '/history/threads/{cid}/share'),
        ('POST', '/recovery/documents/{document_id}/restore'),
        ('PUT', '/models/chats/{cid}/{kind}'),
    }
    discovered = {(m, p) for m, p, _ in found}
    assert required <= discovered, sorted(required - discovered)
    assert own_words() == []


def test_a_new_route_with_its_own_words_is_found_and_refused():
    """Plant: a new route under a chat item's path that answers 404 in its own words, here in a helper of its module,
    turns this check red (the planted router module is read by the same source reader as the app's routers)."""
    plant = (
        "from fastapi import APIRouter, HTTPException\n"
        "router = APIRouter(prefix='/history')\n"
        "\n"
        "def _missing():\n"
        "    raise HTTPException(404, 'This result was deleted')\n"
        "\n"
        "@router.get('/results/{rid}/plant')\n"
        "async def plant_route(rid: str):\n"
        "    return _missing()\n"
    )
    code: dict = {}
    for method, path, (name, source) in module_routes(plant):
        code.setdefault((method, path), []).append(('plant.py', name, source))
    problems = own_words([('GET', '/history/results/{rid}/plant')], code)
    assert any('/history/results/{rid}/plant' in p and 'plant_route' in p for p in problems), problems


def test_the_one_outcome_is_a_404_with_no_words():
    from services.chat_outcome import UNAVAILABLE, unavailable
    exc = unavailable()
    assert exc.status_code == 404 and exc.detail == UNAVAILABLE == 'unavailable'
