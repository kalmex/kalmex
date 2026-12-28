"""The route inventory: every HTTP route and WebSocket of the backend, with how the auth
gate treats it. Generated from the app itself, so a new route is in the inventory the moment it exists.

    python -m db.tools.route_inventory            # writes docs/evidence/s06/route-inventory.json

Each entry: method, path, kind (workspace | account | public | admin | callback, from ROUTE_RULES in
backend/services/auth.py), the path / query / body parameters, the router module, and for public and
callback routes the reviewed reason.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / 'backend'
OUT = ROOT / 'docs' / 'evidence' / 's06' / 'route-inventory.json'


def fill_path(path: str, name: str, value) -> str:
    """Put `value` into the path parameter `name` of a route path. A typed parameter (`{cid:uuid}`, `{rest:path}`)
    is filled like a plain one: its converter is part of the slot, so a plain replace of `{cid}` finds nothing and the
    request reaches the router's 404 instead of the gate (S35, N35 of the 10 Dec re-measure)."""
    return re.sub(r'\{' + re.escape(name) + r'(?::[^}]*)?\}', lambda _: str(value), path)


def inventory(app) -> list[dict]:
    from fastapi.routing import APIRoute, APIWebSocketRoute
    from starlette.routing import Route
    from services.auth import route_rule
    out = []
    for r in app.routes:
        if isinstance(r, APIRoute):
            for method in sorted(r.methods - {'HEAD', 'OPTIONS'}):
                rule = route_rule(method, r.path)
                out.append({
                    'method': method, 'path': r.path, 'kind': rule['kind'], 'why': rule.get('why', ''),
                    'module': r.endpoint.__module__, 'function': r.endpoint.__name__,
                    'path_params': [p.name for p in r.dependant.path_params],
                    'query_params': [{'name': p.name, 'required': p.field_info.is_required()} for p in r.dependant.query_params],
                    'body': bool(r.dependant.body_params),
                })
        elif isinstance(r, APIWebSocketRoute):
            rule = route_rule('WS', r.path)
            out.append({'method': 'WS', 'path': r.path, 'kind': rule['kind'], 'why': rule.get('why', ''),
                        'module': r.endpoint.__module__, 'function': r.endpoint.__name__,
                        'path_params': [p.name for p in r.dependant.path_params],
                        'query_params': [{'name': p.name, 'required': p.field_info.is_required()} for p in r.dependant.query_params],
                        'body': False})
        elif isinstance(r, Route):
            # FastAPI's own pages (/openapi.json, /docs, /docs/oauth2-redirect, /redoc): gated like any route
            for method in sorted((r.methods or {'GET'}) - {'HEAD', 'OPTIONS'}):
                rule = route_rule(method, r.path)
                out.append({'method': method, 'path': r.path, 'kind': rule['kind'], 'why': rule.get('why', ''),
                            'module': 'fastapi (built in)', 'function': getattr(r.endpoint, '__name__', ''),
                            'path_params': [], 'query_params': [], 'body': False})
    return sorted(out, key=lambda e: (e['path'], e['method']))


def load_app():
    os.environ.setdefault('SUPABASE_URL', 'http://127.0.0.1:9')
    os.environ.setdefault('SUPABASE_ANON_KEY', 'inventory')
    os.environ.setdefault('SUPABASE_SERVICE_ROLE_KEY', 'inventory')
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))
    cwd = os.getcwd()
    os.chdir(BACKEND)
    try:
        import main
    finally:
        os.chdir(cwd)
    return main.app


def main_cli():
    rows = inventory(load_app())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(rows, indent=1) + '\n', encoding='utf-8', newline='\n')
    kinds = {}
    for r in rows:
        kinds[r['kind']] = kinds.get(r['kind'], 0) + 1
    print(f'{len(rows)} routes: {kinds} -> {OUT.relative_to(ROOT)}')


if __name__ == '__main__':
    main_cli()
