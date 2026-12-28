"""Core 0 route inventory exercised through the real middleware and router."""
import sys
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]


def test_parked_endpoints_are_absent():
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from db.tools.route_inventory import load_app
    client = TestClient(load_app())
    item = '00000000-0000-4000-8000-000000000001'
    routes = {
        'GET': ['/agent/schedules', '/product-analytics/consent', '/product-analytics/report',
                '/me/birthday', '/research', f'/research/{item}'],
        'POST': [f'/agent/schedules/{item}/stop', '/product-analytics/events', '/push/register', '/push/unregister',
                 '/gate/check',
                 '/me/birthday/skip', '/me/birthday/greeting'],
        'PUT': ['/product-analytics/consent', '/me/birthday'],
    }
    for method, paths in routes.items():
        for path in paths:
            assert client.request(method, path).status_code == 404, (method, path)
    assert client.get('/health').json()['status'] == 'ok'
