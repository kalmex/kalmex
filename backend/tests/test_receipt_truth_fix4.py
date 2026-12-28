"""A charge outside a turn belongs to the person who made it."""
import uuid


def test_a_charge_in_a_persons_request_outside_a_turn_carries_that_person():
    from services.supabase_client import RequestAccess, request_access
    from services.tenancy import workspace_context
    from services.usage.tags import resolve, usage_tag
    ws, person = str(uuid.uuid4()), str(uuid.uuid4())
    with request_access(RequestAccess('token', ws, route='/brain/v2/chats/{cid}/requests')), workspace_context(ws, 'member', person):
        assert resolve()['build'] == f'person:{person}'
        with usage_tag(build='turn:abc'):
            assert resolve()['build'] == 'turn:abc', 'a turn, a receipt or a job names its own cause'
    with workspace_context(ws):
        assert resolve()['build'] == '', 'no request, no job: the platform'
