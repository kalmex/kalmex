"""Feature 1.2: the external callbacks (services/service_key_allowlist.CALLBACKS).

The callbacks may use the service key as their own reviewed category only if every one of them verifies its caller
before it touches any data, and writes only into the workspace the verified caller belongs to. Every reviewed
callback is called here by an unverified caller (no signature, a wrong secret, an unsigned or edited link, a malformed
code) and must be refused without the service key reading or writing any data (only a routing lookup, scope
"lookup:...", may run first).

S111: the imported product's callbacks (inbound mail, Meta data deletion, calls, website leads and analytics, mailing
list sign-up, the voice-lab worker) went with their routes, so none is reviewed today. A new callback is reviewed in
CALLBACKS and gets its unverified call below, or this test fails.
"""
import time

from starlette.websockets import WebSocketDisconnect


def untouched(s, call):
    """Run one call and return (result, service-key uses other than the routing lookup, lookups)."""
    from services import supabase_client as db
    from services import vault, workspace_settings
    vault.forget()
    workspace_settings.forget()
    db.reset_service_key_uses()
    try:
        result = call()
    except WebSocketDisconnect as e:
        result = e
    time.sleep(0.05)       # a background task started by the route would count here too
    uses = db.service_key_uses()
    return (result, sum(n for k, n in uses.items() if not k.startswith('lookup:')),
            sum(n for k, n in uses.items() if k.startswith('lookup:')))


def test_every_callback_refuses_an_unverified_caller_before_any_data(app_stack):
    s = app_stack
    calls = {}      # route -> a call by an unverified caller (none is reviewed since S111)
    from services.auth import ROUTE_RULES
    from services.service_key_allowlist import CALLBACKS   # the backend is on the path once the stack runs
    assert set(calls) == set(CALLBACKS), set(calls) ^ set(CALLBACKS)
    assert {k for k, r in ROUTE_RULES.items() if r['kind'] == 'callback'} == set(CALLBACKS)
    report = {}
    for route, call in calls.items():
        r, uses, _lookups = untouched(s, call)
        if isinstance(r, WebSocketDisconnect):
            refused, shown = True, f'socket closed {r.code}'
        else:
            body = r.text
            refused = (r.status_code >= 400 or '"ok":false' in body.replace(' ', '') or "isn't valid" in body)
            shown = f'{r.status_code} {body[:60]}'
        report[route] = (refused, uses, shown)
    print('\n[callbacks] ' + '\n[callbacks] '.join(f'{k}: {v[2]} (service key uses {v[1]})' for k, v in report.items()))
    assert all(v[0] for v in report.values()), {k: v for k, v in report.items() if not v[0]}
    assert all(v[1] == 0 for v in report.values()), {k: v for k, v in report.items() if v[1]}
