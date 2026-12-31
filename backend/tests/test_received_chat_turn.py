"""A stored request id cannot be reused for a different message on the current chat route."""
import uuid

import pytest

from tests.test_message_delivery_server import _post, route
from tests.chat_record_fixtures import run


def test_resending_a_request_does_not_start_another_writer(route):
    value = route.brain_v2.NewRequest(id=uuid.uuid4(), message='Hello')
    assert run(_post(route, value))[0] == 202
    code, replay = run(_post(route, value))
    assert code == 202 and replay['replay'] is True
    assert route.started == [str(value.id)]


def test_reusing_a_request_id_does_not_bypass_the_message_identity_check(route):
    rid = uuid.uuid4()
    make = route.brain_v2.NewRequest
    assert run(_post(route, make(id=rid, message='Hello')))[0] == 202
    code, _ = run(_post(route, make(id=rid, message='Changed')))
    assert code == 409
    assert route.started == [str(rid)]

def test_a_sender_cannot_supply_another_business_funding_session(route):
    from pydantic import ValidationError
    with pytest.raises(ValidationError) as refused:
        route.brain_v2.NewRequest.model_validate({'id': str(uuid.uuid4()), 'message': 'Hello',
                                                  'cost_session': {'user_id': 'another-business'}})
    assert refused.value.errors()[0]['type'] == 'extra_forbidden'
    assert not route.started
