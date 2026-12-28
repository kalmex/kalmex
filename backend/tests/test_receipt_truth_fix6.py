import contextlib
import uuid


@contextlib.contextmanager
def _as(role, ws, person):
    from services.supabase_client import RequestAccess, request_access
    from services.tenancy import workspace_context
    with request_access(RequestAccess('token', ws, route='/ai/requests')), workspace_context(ws, role, person):
        yield


def test_sees_figures_is_decided_per_business_never_remembered_per_person():
    """Check 6, N1 (P2c): a member of A who owns B, after a request in B, reads no figure of A."""
    from services.usage.ledger import caller_sees_figures
    person, a, b = str(uuid.uuid4()), 'fix6-a-' + uuid.uuid4().hex[:6], 'fix6-b-' + uuid.uuid4().hex[:6]
    with _as('owner', b, person):
        assert caller_sees_figures() is True
    with _as('member', a, person):
        assert caller_sees_figures() is False, "the person's role in another business decided"
    with _as('owner', b, person):
        assert caller_sees_figures() is True
    stranger = str(uuid.uuid4())
    with _as('member', a, stranger):
        assert caller_sees_figures() is False
    with _as('admin', a, stranger):
        assert caller_sees_figures() is True, 'a role changed in the same business counts at once'
