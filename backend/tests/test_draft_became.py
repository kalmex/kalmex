"""What became of a draft Kalmex saved, once the person deleted or sent it in Gmail itself (owner's test, 27 Dec 2026)."""
import asyncio
from types import SimpleNamespace

import httpx
import pytest

from services.connectors import gmail
from services.mind import mail

SAVED = {'id': 'c1:d1', 'mailbox': 'info@example.com'}


@pytest.fixture
def box(monkeypatch):
    """Gmail as each test sets it: whether the draft is there, and the mails in Sent as (time, subject)."""
    state = SimpleNamespace(draft=404, sent=[], status=200, asked=[], marked=None)

    def answer(request):
        state.asked.append(request)
        if '/drafts/' in request.url.path:
            return httpx.Response(state.draft, json={})
        query = request.url.params['q']
        since = int(query.split('after:')[1].split(' ')[0])
        words = query.split('subject:(')[1].rstrip(')')
        found = [{'id': str(at)} for at, subject in state.sent if at > since and words in subject]
        return httpx.Response(state.status, json={'messages': found} if found else {})

    class Asked:
        def __init__(self, *_):
            pass

        async def open(self):
            return self

        async def request(self, client, method, url, **kw):
            return await client.request(method, url, **kw)

    real = httpx.AsyncClient
    monkeypatch.setattr(gmail.httpx, 'AsyncClient', lambda **k: real(transport=httpx.MockTransport(answer)))
    monkeypatch.setattr(gmail.tools, 'GoogleRequest', Asked)
    monkeypatch.setattr(gmail.tools, 'parse', lambda ref, ctx: ({'id': 'c1', 'services': ['mail']}, ref.split(':')[1]))

    async def found(ctx, key, rows):
        return state.marked
    monkeypatch.setattr(gmail, '_found_in_sent', found)
    return state


def now(since=1000, subject='Pickup on Friday'):
    return asyncio.run(gmail.draft_now(SimpleNamespace(), SAVED, 'a1', 'dana@example.com, x@example.com', subject, since))


def test_a_draft_that_is_there_is_there(box):
    box.draft = 200
    assert now() == 'there' and len(box.asked) == 1


def test_a_deleted_draft_is_gone_also_when_an_older_mail_had_its_subject(box):
    assert now() == 'gone'
    box.sent = [(900, 'Pickup on Friday')]
    assert now() == 'gone'


def test_a_draft_sent_from_gmail_is_sent(box):
    box.sent = [(1200, 'Pickup on Friday')]
    assert now() == 'sent'
    box.sent, box.marked = [], {'id': 'c1:m9'}
    assert now(subject='changed there') == 'sent'


@pytest.mark.parametrize('draft,status', [(500, 200), (403, 200), (404, 500)])
def test_what_gmail_does_not_say_is_not_told(box, draft, status):
    box.draft, box.status = draft, status
    assert now() is None


@pytest.mark.parametrize('found,kept', [('gone', 'gone'), ('sent', 'sent'), ('there', None), (None, None)])
def test_what_is_known_for_good_is_kept_and_not_asked_again(monkeypatch, found, kept):
    draft, asked = {'id': 'd', 'revision': 1, 'saved': dict(SAVED)}, []

    async def answer(*a):
        asked.append(a)
        return found
    monkeypatch.setattr(mail.gmail, 'draft_now', answer)
    monkeypatch.setattr(mail.records, 'get', lambda ctx, ref: draft)
    monkeypatch.setattr(mail.records, 'note_saved', lambda ctx, d, saved: draft.update(saved=saved))
    content = {'draft_id': 'd', 'to': 'dana@example.com', 'subject': 'Pickup'}
    for _ in range(2):
        assert asyncio.run(mail.became(SimpleNamespace(), content, 'a1', 5)) == kept
    assert draft['saved'].get('became') == kept and len(asked) == (1 if kept else 2)
    assert asked[0][-1] == 5


def test_a_draft_that_was_never_saved_is_not_looked_for(monkeypatch):
    monkeypatch.setattr(mail.records, 'get', lambda ctx, ref: {'id': 'd', 'revision': 1, 'saved': None})
    assert asyncio.run(mail.became(SimpleNamespace(), {'draft_id': 'd'}, 'a1', 5)) is None
