"""The 503 of a ledger that cannot count. Fakes only; no network, no paid call."""
from __future__ import annotations

import uuid

from services.brain.record import RecordRefused


def test_usage_unavailable_class_and_route(monkeypatch):
    """A refusal with the ledger's hint usage_unavailable is its own final
    class; the route answers 503 {"detail": "usage_unavailable"}; the contract's screen_answers lists it for the send
    routes (send.person and send.retry: its own event `unavailable`, never `again`)."""
    from routers import brain_v2
    from services.brain.record import fault_class
    from tests import chat_frames as contract

    class E(Exception):
        def __init__(self, code, hint):
            self.code, self.hint = code, hint
    assert fault_class(E('55000', 'usage_unavailable')) == 'usage_unavailable'
    assert fault_class(E('P0001', 'usage_unavailable')) == 'usage_unavailable'
    assert brain_v2.ANSWERS.get('usage_unavailable') == (503, 'usage_unavailable'), 'feature missing: the 503 reason'
    from tests.test_conversation_server_part import _mini_app

    class Refusing:
        def writer(self, *a, **kw):
            return self

        async def begin(self):
            raise RecordRefused('usage_unavailable', 'the ledger cannot count', hint='usage_unavailable')
    client = _mini_app(monkeypatch, trip=lambda *a: Refusing())
    r = client.post(f'/brain/v2/chats/{uuid.uuid4()}/requests', json={'id': str(uuid.uuid4()), 'message': 'Hi'})
    assert r.status_code == 503 and r.json() == {'detail': 'usage_unavailable'}
    for route in ('send.person', 'send.retry'):
        rows = [x for x in contract.answers_of(route) if x['status'] == 503 and x['reason'] == 'usage_unavailable']
        assert rows and rows[0]['event'] == 'unavailable', route
