"""A mailbox that did not answer, in part or at all, is never an empty mailbox (services/mind/mail.py)."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from services.connectors.base import ConnectionInfo, ConnectionNeedsReconnect, ConnectionUnavailable
from services.mind import mail

INFO = ConnectionInfo(id='conn-1', provider='google', label='Sales mailbox', account_name='sales@example.test',
                      status='needs_reconnect', reason='revoked_or_expired', detail='')
MAIL = {'id': 'c1:m1', 'mailbox': 'sales@example.test', 'from': 'a@example.test', 'subject': 'Quote', 'internal_ms': '1796784000000', 'label_ids': ['UNREAD'],
        'body': 'word ' * 600, 'snippet': '', 'attachments': [], 'confirmed': True}


def search(**args):
    ctx = SimpleNamespace(workspace_id='ws-mail', person_id='owner', timezone='UTC', client=None, addresses=set(), button=lambda target: None)
    return asyncio.run(mail.search_mail(args, ctx))


def test_mails_that_could_not_be_read_are_counted_and_a_long_one_says_it_goes_on(monkeypatch):
    from services.connectors import gmail
    asked = []

    async def partial(ctx, query, limit, mailbox=None, **more):
        asked.append((query, limit))
        return gmail.MailList([MAIL], asked=3, failed=2, answers=[503, 503])
    monkeypatch.setattr(gmail, 'search', partial)
    got = search(unread_only=True, limit=5)
    assert asked == [('in:inbox is:unread', 5)]
    assert got['failed'] == 2 and got['messages'][0]['cut'] is True and got['messages'][0]['unread'] is True


@pytest.mark.parametrize('failure', [ConnectionNeedsReconnect(INFO), ConnectionUnavailable(INFO)])
def test_a_mailbox_that_can_not_be_used_is_an_error_and_never_no_mail(monkeypatch, failure):
    from services.connectors import gmail

    async def lost(*args, **more):
        raise failure
    monkeypatch.setattr(gmail, 'search', lost)
    got = search()
    assert got['error'] and got['try'] and 'messages' not in got
