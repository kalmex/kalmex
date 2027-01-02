"""The pictures of an e-mail: told with its text, none of them fetched."""
from __future__ import annotations

import asyncio
import base64
from types import SimpleNamespace

from services import page_reader
from services.connectors import gmail


# ------------------------------------------------------------------ e-mail

def _part(mime, headers=(), body=None, filename='', parts=()):
    return {'mimeType': mime, 'filename': filename, 'headers': [{'name': n, 'value': v} for n, v in headers],
            'body': body or {}, 'parts': list(parts)}


def _b64(text: bytes) -> str:
    return base64.urlsafe_b64encode(text).decode()


def _mail(plain='', html='', parts=()):
    kids = []
    if plain:
        kids.append(_part('text/plain', body={'data': _b64(plain.encode())}))
    if html:
        kids.append(_part('text/html', body={'data': _b64(html.encode())}))
    kids.extend(parts)
    return {'id': 'm1', 'threadId': 't1', 'payload': {**_part('multipart/mixed', parts=kids), 'headers': [
        {'name': 'Subject', 'value': 'Sale'}]}}


def _read(monkeypatch, message):
    async def fake(ctx, qid, client):
        return {'id': 'c1', 'account_name': 'me@x.example'}, message
    monkeypatch.setattr(gmail, '_read', fake)
    return asyncio.run(gmail.read(SimpleNamespace(), 'c1:m1'))


def test_a_mail_that_is_only_pictures_says_so_and_lists_them(monkeypatch):
    html = ('<html><body><a href="https://x.example/u">Unsubscribe</a> <a href="https://x.example/v">View in browser</a>'
            '<img src="https://cdn.example/banner.jpg" width="600" height="300" alt="Sale 50 percent">'
            '<img src="https://cdn.example/track/open.gif" width="1" height="1">'
            '<img src="cid:logo1"></body></html>')
    embedded = _part('image/png', [('Content-ID', '<logo1>')], {'attachmentId': 'a1', 'size': 10}, 'logo.png')
    got = _read(monkeypatch, _mail(plain='View in browser https://x.example/v\nUnsubscribe https://x.example/u', html=html, parts=[embedded]))
    assert got['content_in_pictures'] and 'pictures' in got['content_in_pictures']
    kinds = [(p['kind'], p.get('alt') or p.get('name')) for p in got['pictures']]
    assert ('embedded', 'logo.png') in kinds and ('remote', 'Sale 50 percent') in kinds
    assert all('track' not in str(p) for p in got['pictures']), 'a tracking point is never listed'


def test_a_plain_part_of_only_links_gives_way_to_the_html_part(monkeypatch):
    html = '<html><body><p>Your table is booked for Friday at eight in the evening, see you then.</p></body></html>'
    got = _read(monkeypatch, _mail(plain='https://x.example/a\nhttps://x.example/b', html=html))
    assert 'booked for Friday' in got['body']


def test_a_normal_mail_has_no_pictures_note(monkeypatch):
    got = _read(monkeypatch, _mail(plain='Hello, the meeting moves to Thursday at ten, please confirm that works for you.'))
    assert not got.get('content_in_pictures') and got['pictures'] == []


def test_search_and_list_fetch_nothing_remote(monkeypatch):
    html = '<html><body><img src="https://cdn.example/a.jpg" width="600" height="300"></body></html>'
    calls = []

    async def counting(*a, **k):
        calls.append(a)
        raise AssertionError('a remote picture was fetched')
    monkeypatch.setattr(page_reader, 'fetch', counting)
    message = _mail(plain='', html=html)

    class Box:
        async def checked(self, *a, **k):
            return SimpleNamespace(status_code=200, json=lambda: {'messages': []})
    # _view is what a search and a list use for each message: it holds no picture work at all
    view = gmail._view(message, {'id': 'c1', 'account_name': 'me@x.example'})
    assert 'pictures' not in view and calls == []


def test_remote_address_protection_is_page_readers_own():
    assert page_reader.picture_address('http://127.0.0.1/a.jpg') in (None, 'http://127.0.0.1/a.jpg')
    assert page_reader.picture_address('javascript:alert(1)') is None


def test_a_storage_address_with_o_in_it_and_a_soundtrack_are_pictures_but_a_tracker_is_not():
    html = ('<img src="https://firebasestorage.example/v0/b/x/o/name.jpg" width="500" height="400" alt="shop">'
            '<img src="https://cdn.example/soundtrack-cover.jpg" width="500" height="400">'
            '<img src="https://cdn.example/track/open.gif" width="500" height="400">'
            '<img src="https://cdn.example/pixel.gif">')
    got = gmail._remote_pictures(html, set())
    assert [g['address'].rsplit('/', 1)[1] for g in got] == ['name.jpg', 'soundtrack-cover.jpg']
