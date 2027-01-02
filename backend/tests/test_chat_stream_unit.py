"""Approval registration validates the payload and the right to decide."""
import pytest


@pytest.fixture(autouse=True)
def offline_supabase(monkeypatch):
    monkeypatch.setenv('SUPABASE_URL', 'http://127.0.0.1:9')


def test_the_registry_checks_kinds_and_the_view_says_who_may_decide():
    from services import chat_approvals

    async def run(ctx, payload):
        return {}
    with pytest.raises(ValueError):
        chat_approvals.register('Not A Kind', run, title='x')
    chat_approvals.register('unit.test', run, title='Run the unit test')
    try:
        row = {'id': 'a1', 'conversation_id': 'c1', 'author_id': 'p1', 'kind': 'unit.test', 'status': 'pending',
               'expires_at': '2999-01-01T00:00:00+00:00', 'title': 'T'}
        mine, theirs = chat_approvals.view(row, 'p1'), chat_approvals.view(row, 'p2')
        assert mine['can_decide'] and not theirs['can_decide'] and mine['action'] == 'Run the unit test'
        old = chat_approvals.view({**row, 'expires_at': '2000-01-01T00:00:00+00:00'}, 'p1')
        assert old['state'] == 'expired' and not old['can_decide']
        stuck = chat_approvals.view({**row, 'status': 'approved', 'decided_at': '2000-01-01T00:00:00+00:00'}, 'p1')
        assert stuck['state'] == 'unknown'
    finally:
        chat_approvals.HANDLERS.pop('unit.test')
    gone = chat_approvals.view({'id': 'a2', 'author_id': 'p1', 'kind': 'nobody.handles', 'status': 'pending',
                                'expires_at': '2999-01-01T00:00:00+00:00'}, 'p1')
    assert not gone['can_decide']                          # no handler: nothing could run it
