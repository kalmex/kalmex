"""Which mailboxes a search looks in, and how many mails it gives. No Gmail, no AI call."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from services.agent import connectors
from services.mind import tools


def test_one_mail_asked_is_one_mail_returned(monkeypatch):
    from services.connectors import gmail
    from services.mind import mail
    seen = {}
    rows = [{'id': f'c1:m{n}', 'mailbox': 'shop@example.test', 'from': 'Dana <dana@example.test>', 'subject': f'Mail {n}', 'internal_ms': '1796784000000', 'body': 'Hi', 'snippet': '', 'label_ids': [], 'attachments': [], 'confirmed': True} for n in range(5)]

    async def search(ctx, query, limit, mailbox=None, **more):
        seen['limit'] = limit
        return gmail.MailList(rows[:limit], asked=limit)
    monkeypatch.setattr(gmail, 'search', search)
    got = asyncio.run(mail.search_mail({'limit': 1}, SimpleNamespace(timezone='Asia/Jerusalem', workspace_id='ws', person_id='p', addresses=set(), mails_read={}, mail_links={}, client=None)))
    assert seen['limit'] == 1 and [m['subject'] for m in got['messages']] == ['Mail 0'] and got['messages'][0]['time'] == '9 Dec 2026, 04:40'


# ------------------------------------------------------------------ one mailbox or all


def _two_boxes(monkeypatch):
    from services.connectors import gmail
    rows = [{'id': 'r1', 'label': 'second.box@example.com'}, {'id': 'r2', 'label': 'Owner.Mail@example.com'}]
    asked = []

    async def box(client, ctx, row, query, limit, slots, whole=True):
        asked.append(row['label'])
        return gmail.MailList([{'id': row['id'], 'mailbox': row['label'], 'internal_ms': '1'}], asked=1)
    monkeypatch.setattr(gmail.tools, 'connections', lambda ctx, service: rows)
    monkeypatch.setattr(gmail, '_search_box', box)
    return gmail, asked


def test_one_mailbox_chosen_reads_only_that_mailbox(monkeypatch):
    gmail, asked = _two_boxes(monkeypatch)
    got = asyncio.run(gmail.search(None, 'x', 10, ' owner.mail@EXAMPLE.com '))
    assert asked == ['Owner.Mail@example.com'] and [m['mailbox'] for m in got] == ['Owner.Mail@example.com']


def test_unknown_mailbox_names_the_connected_ones(monkeypatch):
    gmail, asked = _two_boxes(monkeypatch)
    with pytest.raises(connectors.ToolFailed) as raised:
        asyncio.run(gmail.search(None, 'x', 10, 'nobody@mailbox.example'))
    assert str(raised.value) == ('No connected mailbox is called nobody@mailbox.example. '
                                 'Connected: second.box@example.com, Owner.Mail@example.com.')
    assert asked == []


def test_a_named_mailbox_is_found_by_its_address_and_by_its_name(monkeypatch):
    """The chat calls an account by its address; an older account also has a name of its own."""
    gmail, asked = _two_boxes(monkeypatch)
    rows = [{'id': 'a', 'label': 'Main mailbox', 'account_name': 'main@x.test'}, {'id': 'b', 'label': 'second@x.test', 'account_name': 'second@x.test'}]
    monkeypatch.setattr(gmail.tools, 'connections', lambda ctx, service: rows)
    for name in ('main@x.test', 'Main mailbox'):
        asyncio.run(gmail.search(None, 'x', 10, name))
    assert asked == ['Main mailbox', 'Main mailbox']


def test_no_mailbox_chosen_searches_all(monkeypatch):
    gmail, asked = _two_boxes(monkeypatch)
    got = asyncio.run(gmail.search(None, 'x', 10))
    assert sorted(asked) == ['Owner.Mail@example.com', 'second.box@example.com'] and len(got) == 2


def test_the_tool_declares_the_optional_mailbox():
    params = tools.TOOLS['search_mail'][0].parameters
    assert 'mailbox' in params['properties'] and 'mailbox' not in params['required']
