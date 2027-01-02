"""Every route file takes the signed-in person from services/auth.py and is on the app. One that is written and never put on the app
answers 404, and one that takes the person from elsewhere stops the server or lets anybody in."""
import ast
import re
from pathlib import Path

from tools.shipped_check import published

BACKEND = Path(__file__).resolve().parents[1]
SHIPPED = published()
ROUTERS = {f.stem: text for f in sorted((BACKEND / 'routers').glob('*.py')) if f'backend/routers/{f.name}' in SHIPPED
           and '\nrouter = APIRouter(' in (text := f.read_text(encoding='utf-8'))}


def imported(text: str) -> list:
    """[(module, name, name here)] of every `from module import name` of a file, also inside a function."""
    return [(n.module or '', a.name, a.asname or a.name) for n in ast.walk(ast.parse(text)) if isinstance(n, ast.ImportFrom) for a in n.names]


def put_on(text: str) -> set:
    """The route files this file puts on the app, or on a router of its own."""
    code = re.sub(r'#.*', '', text)
    return ({name for module, name, here in imported(text) if module == 'routers' and re.search(rf'\b{here}\.router\b', code)}
            | {module.partition('.')[2] for module, _, here in imported(text) if module.startswith('routers.') and f'include_router({here})' in code})


def on_the_app(main: str, routers: dict) -> set:
    first = put_on(main)
    return first | {inner for name in first & set(routers) for inner in put_on(routers[name])}


def test_every_route_file_is_on_the_app():
    main = (BACKEND / 'main.py').read_text(encoding='utf-8')
    assert len(ROUTERS) > 15 and not set(ROUTERS) - on_the_app(main, ROUTERS)
    left_out = main.replace('app.include_router(tasks_router.router)', '# app.include_router(tasks_router.router)')
    assert left_out != main and set(ROUTERS) - on_the_app(left_out, ROUTERS) == {'tasks'}


def test_every_route_file_takes_the_person_from_one_place():
    def elsewhere(routers):
        return [f'{file}: {module}' for file, text in routers.items() for module, name, _ in imported(text)
                if name in ('current_user', 'current_principal') and module != 'services.auth']
    assert elsewhere(ROUTERS) == [] and sum('current_' in text for text in ROUTERS.values()) > 15
    assert elsewhere({'usage': ROUTERS['usage'].replace('from services.auth import', 'from services.tenancy import')})


def test_every_rule_of_the_gate_is_of_a_route_that_is_there_and_says_something():
    import main
    from services.auth import OBJECT_RULES, ROLE_RULES, ROUTE_RULES, object_checks
    routes = {f'{method} {r.path_format}' for r in main.app.routes for method in getattr(r, 'methods', None) or ()}

    def idle(routes, rules, roles, objects):
        """The rules without a route, the ones that say what holds without them, and the rows that are looked up for no route."""
        paths = [(path, dict.fromkeys(re.findall(r'{(\w+)', path), 'x')) for path in {r.split(' ', 1)[1] for r in routes}]
        return sorted({*rules, *roles} - routes) + [k for k, rule in rules.items() if rule == {'kind': 'workspace'}] \
            + [table for prefix, name, table in objects if not any(name in given and (path == prefix or prefix[-1] == '/' and path.startswith(prefix)) for path, given in paths)]
    assert len(routes) > 100 and idle(routes, ROUTE_RULES, ROLE_RULES, OBJECT_RULES) == []
    assert idle(routes, {'GET /gone': {'kind': 'public'}, 'GET /tasks': {'kind': 'workspace'}}, {}, [('/tasks/', 'nobody', 'kalmex_x')]) == ['GET /gone', 'GET /tasks', 'kalmex_x']
    assert object_checks('/tasks/{task_id}', {'task_id': 'x'}) == [('tasks', 'x')]


def asked_by(files: dict) -> set:
    """The addresses the page asks the server for: the first text of each json(...), call(...) and request(...), `{}` for what is filled in."""
    out = set()
    for name, text in files.items():
        for template, plain in re.findall(r"""\b(?:json|call|request)\(\s*(?:`(/[a-z][^`]*)`|'(/[a-z][^'\n]*)')""", text):
            path = re.sub(r'\$\{(?:[^{}]|\{[^{}]*\})*\}', '{}', template or plain).split('?')[0]
            out.add(('/history' if name == 'historyApi.js' and not path.startswith('/history') else '') + path + ('{}' if path[-1] == '/' else ''))
    return out


def test_every_address_the_page_asks_for_is_a_route():
    """A page whose route is gone gets a 404 and mostly goes on without a word: the welcome would come back at every visit."""
    import main
    routes = {re.sub(r'{\w+}', 'x', r.path_format) for r in main.app.routes if hasattr(r, 'path_format')}
    page = {f.name: f.read_text(encoding='utf-8') for f in (BACKEND.parent / 'frontend/src').rglob('*.js*') if '.test.' not in f.name and '/dev/' not in f.as_posix()}

    def missing(addresses, routes):
        return sorted(a for a in addresses if not any(re.fullmatch('[^ ]*'.join(map(re.escape, a.split('{}'))), r) for r in routes))
    assert len(asked_by(page)) > 60 and missing(asked_by(page), routes) == []
    assert missing(asked_by(page), routes - {'/me/preferences'}) == ['/me/preferences']
