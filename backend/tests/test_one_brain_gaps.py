"""Request attribution, mailbox scope and connection failures on the shared services."""
from __future__ import annotations
import asyncio
import pytest
from services.agent import connectors
from services.connectors.base import ConnectionInfo, ConnectionNeedsReconnect


INFO = ConnectionInfo(id='conn-1', provider='google', label='Sales mailbox', account_name='sales@example.test',
                      status='needs_reconnect', reason='revoked_or_expired', detail='')


def test_the_live_mail_tools_read_through_the_mailbox_and_never_answer_empty(monkeypatch):
    from services.connectors import gmail, google_tools
    ctx = connectors.ToolContext('ws-mail', 'owner', 'thread', client=object())
    monkeypatch.setattr(google_tools, 'allowed', lambda *_: 'not_connected')
    assert 'search_email' in connectors.LIVE.absent(ctx)          # no mailbox: the tool is not offered
    monkeypatch.setattr(google_tools, 'allowed', lambda *_: None)
    assert 'search_email' not in connectors.LIVE.absent(ctx) and 'read_email' not in connectors.LIVE.absent(ctx)

    async def partial(ctx, q, n):
        assert (q, n, ctx.workspace_id) == ('in:inbox is:unread', 5, 'ws-mail')
        return gmail.MailList([{'id': 'm1', 'subject': 'Quote', 'from': 'a@example.test', 'body': 'x' * 3000}],
                                    asked=3, failed=2, answers=[503, 503])
    monkeypatch.setattr(gmail, 'search', partial)
    got = asyncio.run(connectors.LIVE.call('search_email', {'unread_only': True, 'limit': 5}, ctx))
    assert got['complete'] is False and '2 of 3' in got['not_read'] and got['messages'][0]['body'].endswith('[cut]')

    async def lost(ctx, q, n):
        raise ConnectionNeedsReconnect(INFO)
    monkeypatch.setattr(gmail, 'search', lost)
    with pytest.raises(connectors.ConnectionProblem) as caught:
        asyncio.run(connectors.LIVE.call('search_email', {}, ctx))
    assert caught.value.notice['kind'] == 'needs_reconnect' and 'needs reconnecting' in str(caught.value)
