import json
from pathlib import Path


def test_every_route_has_an_effective_limit(app_stack,monkeypatch):
    from fastapi import FastAPI
    from db.tools.route_inventory import inventory
    from services.auth import ROUTE_RULES
    from services.security_rates import route_limit
    routes=inventory(app_stack.main.app)
    assert len(routes)>100
    hosted_site=(Path(__file__).resolve().parents[2]/'backend/hosted.py').exists()
    if hosted_site:
        # the routes the hosted test site adds (Core 0 has none of them), read from the adapter itself
        import hosted
        monkeypatch.setattr(hosted,'ROUTE_RULES',rules:=dict(ROUTE_RULES))
        site=hosted.configure(FastAPI(openapi_url=None),lambda:{})
        for key in rules.keys()-ROUTE_RULES.keys():
            monkeypatch.setitem(ROUTE_RULES,key,rules[key])
        added=inventory(site)
        assert added and not {(r['method'],r['path']) for r in added}&{(r['method'],r['path']) for r in routes}
        routes=sorted(routes+added,key=lambda r:(r['path'],r['method']))
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from services import auth, security_rates, rate_limits
    who=SimpleNamespace(person_id='person',workspace_id='business',access_token='fake')
    monkeypatch.setattr(auth,'authenticate',AsyncMock(return_value=who))
    monkeypatch.setattr(security_rates,'edge_limited',AsyncMock(return_value=True))
    monkeypatch.setattr(rate_limits,'enabled',lambda:False)
    monkeypatch.setattr(rate_limits,'check',AsyncMock(return_value=SimpleNamespace(
        limited=True,scope='business',retry_after=60)))
    child=AsyncMock()
    gate=auth.AuthGate(child)
    counted_by_route=[]
    for route in routes:
        assert route_limit(route['kind'])>0, (route['method'],route['path'])
        if f"{route['method']} {route['path']}" in security_rates.COUNTED_BY_ROUTE:
            counted_by_route.append(route)      # S87 - SECURITY-LAND: counts itself, below
            continue
        monkeypatch.setattr(gate,'_match',lambda scope,r=route:(object(),r['path'],{}))
        scope={'type':'websocket' if route['method']=='WS' else 'http',
               'method':route['method'],'path':route['path'],'headers':[], 'query_string':b''}
        send=AsyncMock()
        asyncio.run(gate(scope,AsyncMock(return_value={"type":"websocket.connect"}),send))
        child.assert_not_called()
        frames=[call.args[0] for call in send.call_args_list]
        assert any(f.get('status')==429 or f.get('type')=='websocket.close' for f in frames),route
    # the routes that count their own requests (the password route: password tries and status reads apart, the one
    # per-address sign-in count of security_rates.SIGN_IN) are refused by that count before they do anything
    expected=set(security_rates.COUNTED_BY_ROUTE)-(set() if hosted_site else {'POST /gate/check'})
    assert [f"{r['method']} {r['path']}" for r in counted_by_route]==sorted(expected)
    from services import security_login
    refused=SimpleNamespace(retry_after=lambda identity: 17)
    for kind in security_rates.SIGN_IN:
        monkeypatch.setitem(security_rates.SIGN_IN,kind,refused)
    for body in (security_login.LoginRequest(email='a@example.com',password='x'),
                 security_login.LoginStatusRequest(email='a@example.com',status_only=True)):
        answer=asyncio.run(security_login.password_login(body,{'client':('192.0.2.1',1)}))
        assert (answer.status_code,answer.headers['retry-after'])==(429,'17')


def test_account_counter_is_per_person_and_public_cannot_use_it(app_stack):
    import psycopg
    import pytest

    first, second = app_stack.sign_up(), app_stack.sign_up()
    with psycopg.connect(app_stack.stack.dsn(), autocommit=True) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute('set local role anon')
            conn.execute('select public.kalmex_security_account_hit()')
        for person, count in ((first, 1), (second, 1), (first, 2)):
            with conn.transaction():
                conn.execute('set local role authenticated')
                conn.execute("select set_config('request.jwt.claims', %s, true)",
                             (json.dumps(person.claims),))
                assert conn.execute('select public.kalmex_security_account_hit()').fetchone() == (count,)
