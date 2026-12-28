"""Private identifiers must be stopped before a page request Kalmex composes; a link as it was given opens."""
import asyncio

import pytest

from services import page_reader, tenancy
from services.agent import search_privacy as privacy
from services.agent.tool_context import ToolContext
from tests.test_work_handoff_s2_fix import _web


@pytest.mark.parametrize('body', [
    'The code is 77314. Order 5826.',
    'קוד 77314. הזמנה 5826.',
    'Le code est 77314. Commande 5826.',
], ids=['english', 'hebrew', 'french'])
def test_private_mail_link(monkeypatch, body):
    ctx = ToolContext('a', 'one', 'chat', question='Check delivery', client=object())
    privacy.record(ctx, 'read_email', {'message': {'body': body}})
    for number in ('77314', '5826'):
        url = f'https://example.org/track?q={number}'
        assert privacy.sanitize(ctx, url)[0] == ''
        assert any(number in line for line in ctx.private_search.notices)


def test_public_only_links_open(monkeypatch):
    ctx = ToolContext('a', 'one', 'chat', question='Look up 55117')
    privacy.record(ctx, 'read_email', {'body': '77314'})
    privacy.record(ctx, 'web_search', {'results': [{'snippet': 'Delivery 68229', 'url': 'https://example.org/68229'}]})
    privacy.record(ctx, 'browse_page', {'content': 'Delivery 93001'})
    routes = {('example.org', '/' + number): 'Delivery details' for number in ('68229', '93001', '55117')}
    hits = _web(monkeypatch, routes)
    for host, path in routes:
        url = f'https://{host}{path}'
        privacy.given_site(ctx, url)
        with tenancy.workspace_context('a'):
            asyncio.run(page_reader.fetch(url, ctx=ctx))
    assert hits == list(routes)


def test_a_given_link_opens_as_given_even_when_a_mail_shares_its_numbers():
    # owner 16 Dec: an address the person, a search or a page gave carries nothing Kalmex put in it; a year or a number
    # a private mail happens to share (a date "2026", a phone part) never blocks it
    ctx = ToolContext('a', 'one', 'chat', question='Read the article')
    privacy.record(ctx, 'read_email', {'body': 'Meeting on 12.03.2026, call 0541234567, code 77314.'})
    url = 'https://news.example.org/2026/03/12/story-77314'
    privacy.given_site(ctx, url)
    assert privacy.sanitize(ctx, url) == (url, None)
    composed = 'https://news.example.org/search?q=2026'
    assert privacy.sanitize(ctx, composed)[0] == ''


@pytest.mark.parametrize('text, key', [
    ('12-34', '1234'), ('12.34', '1234'), ('12/34', '1234'), ('1 2 3 4', '1234'),
    ('١٢/٣٤', '1234'), ('ab7', 'ab7'), ('אב-7', 'אב7'), ('pin 23', '23'), ('order 12', '12'),
    ('77314 5826', '77314'), ('x0012', '0012'),
])
def test_identifier_shapes_and_short_cues(text, key):
    ctx = ToolContext('a', 'one', 'chat', question='Check delivery')
    privacy.record(ctx, 'read_email', {'body': text})
    sent, held = privacy.sanitize(ctx, f'https://example.org/{key}')
    assert not sent and held.kind == 'id' and held.source == 'email'


@pytest.mark.parametrize('field, value, key', [('name', 'x7', 'x7'), ('value', 4422, '4422')])
def test_private_fields_without_prose(field, value, key):
    ctx = ToolContext('a', 'one', 'chat', question='Check delivery')
    privacy.record(ctx, 'read_document', {field: value})
    assert ctx.private_search.words[key].kind == 'id'
    url = f'https://example.org/{key}'
    assert privacy.sanitize(ctx, url)[0] == ''
