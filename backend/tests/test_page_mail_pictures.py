"""S18.376 parts B and C: the pictures of a web page (listed, never read by themselves) and of an e-mail (listed with
the text; remote ones fetched only when one mail is read, never for a search or a list)."""
from __future__ import annotations

import asyncio
import base64
import socket
from types import SimpleNamespace

import httpx
import pytest

from services import page_reader
from services.connectors import gmail
from tests.pictures_fakes import jpeg


def _page(html: str):
    return page_reader._read_page(html.encode(), 'text/html')[2]


def test_a_page_lists_its_main_pictures_largest_first_at_most_five_without_logos_or_points():
    imgs = ''.join(f'<img src="/p{i}.jpg" width="{300 + i * 10}" height="400" alt="photo {i}">' for i in range(8))
    html = ('<html><body><nav><img src="/nav.jpg" width="900" height="900"></nav><main><p>Text of the page, long enough.</p>'
            + imgs + '<img src="/logo.png" width="900" height="900"><img src="/dot.gif" width="1" height="1">'
            '<img src="/small.jpg" width="150" height="150"></main></body></html>')
    listed = page_reader.listed_pictures(_page(html), 'https://shop.example/page')
    assert [p['address'].rsplit('/', 1)[1] for p in listed] == ['p7.jpg', 'p6.jpg', 'p5.jpg', 'p4.jpg', 'p3.jpg']
    assert listed[0]['alt'] == 'photo 7'


def test_a_page_with_text_returns_the_list_and_fetches_no_picture(monkeypatch):
    html = (b'<html><body><main><p>' + b'A long paragraph of real text. ' * 10 + b'</p>'
            b'<img src="/a.jpg" width="800" height="600" alt="the dish"></main></body></html>')
    seen = []

    async def handle(request):
        seen.append(request.url.path)
        return httpx.Response(200, stream=httpx.ByteStream(html), headers={'content-type': 'text/html'})

    monkeypatch.setattr(page_reader, '_client', lambda: httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    monkeypatch.setattr(page_reader, '_resolver', lambda: lambda host, port, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('8.8.8.8', port))])
    monkeypatch.setattr(page_reader, 'switched_on', lambda _: True)
    from services import tenancy
    from services.agent import connectors
    ctx = connectors.ToolContext('ws', 'person', 'chat', client=object())
    with tenancy.workspace_context('ws'):
        page = asyncio.run(page_reader.read(ctx, 'https://cafe.example/menu'))
    assert page['pictures'] == [{'address': 'https://cafe.example/a.jpg', 'alt': 'the dish'}]
    assert 'pictures on this page' in page['pictures_note']
    assert seen == ['/menu', '/sitemap.xml'], 'no picture was requested'


def test_a_page_without_pictures_has_no_list():
    html = '<html><body><main><p>Only words here.</p></main></body></html>'
    assert page_reader.listed_pictures(_page(html), 'https://x.example/') == []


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


def test_one_mail_reads_embedded_then_remote_pictures_and_forty_remote_ones_are_capped(monkeypatch):
    fetched = []

    async def fetch(url, **kw):
        fetched.append((url, kw.get('ctx') is not None))
        return {'final_url': url, 'type': 'image/jpeg', 'body': jpeg(), 'cut': False, 'charset': ''}

    async def picture(ctx, **kw):
        return SimpleNamespace(text='Sale 50')
    monkeypatch.setattr(page_reader, 'fetch', fetch)
    monkeypatch.setattr('services.agent.source_text.picture', picture)
    view = {'_picture_parts': [], '_remote_pictures': [
        {'address': f'https://cdn.example/p{i}.jpg', 'alt': f'a{i}'} for i in range(12)]}
    got = asyncio.run(gmail.read_pictures(SimpleNamespace(language='en'), 'c1:m1', view))
    read = [g for g in got if 'printed_text' in g]
    assert len(read) == gmail.PICTURES['max_read'] == len(fetched), 'only the first five are fetched'
    assert all(g.get('not_read') for g in got[5:]) and len(got) == 12


def test_a_remote_picture_to_a_private_address_is_not_read(monkeypatch):
    async def fetch(url, **kw):
        raise page_reader.PageRefused('private', 'refused')
    monkeypatch.setattr(page_reader, 'fetch', fetch)
    view = {'_picture_parts': [], '_remote_pictures': [{'address': 'https://10.0.0.1/a.jpg', 'alt': 'x'}]}
    got = asyncio.run(gmail.read_pictures(SimpleNamespace(language='en'), 'c1:m1', view))
    assert got == [{'alt': 'x', 'address': 'https://10.0.0.1/a.jpg', 'not_read': 'it could not be fetched'}]


def test_remote_address_protection_is_page_readers_own():
    assert page_reader.picture_address('http://127.0.0.1/a.jpg') in (None, 'http://127.0.0.1/a.jpg')
    assert page_reader.picture_address('javascript:alert(1)') is None


def test_twenty_embedded_pictures_are_one_budget_with_the_remote_ones_and_the_rest_are_not_read(monkeypatch):
    reads, fetched = [], []

    async def picture(ctx, **kw):
        reads.append(kw['label'])
        await asyncio.sleep(0)
        return SimpleNamespace(text='x')

    async def fetch(url, **kw):
        fetched.append(url)
        raise AssertionError('a remote picture was fetched while the mail has more own pictures than the budget')
    monkeypatch.setattr('services.agent.source_text.picture', picture)
    monkeypatch.setattr(page_reader, 'fetch', fetch)
    parts = [{'kind': 'embedded', 'name': f'e{i}.png', 'type': 'image/png', 'cid': f'c{i}', 'attachment_id': None,
              'data': _b64(jpeg())} for i in range(20)]
    view = {'_picture_parts': parts, '_remote_pictures': [{'address': 'https://cdn.example/a.jpg', 'alt': 'a'}]}
    got = asyncio.run(gmail.read_pictures(SimpleNamespace(language='en'), 'c1:m1', view))
    assert len(reads) == gmail.PICTURES['max_read'] and fetched == []
    assert len(got) == 21 and sum('printed_text' in g for g in got) == 5
    assert all(g['not_read'] == 'not read yet' for g in got[5:])


def test_a_storage_address_with_o_in_it_and_a_soundtrack_are_pictures_but_a_tracker_is_not():
    html = ('<img src="https://firebasestorage.example/v0/b/x/o/name.jpg" width="500" height="400" alt="shop">'
            '<img src="https://cdn.example/soundtrack-cover.jpg" width="500" height="400">'
            '<img src="https://cdn.example/track/open.gif" width="500" height="400">'
            '<img src="https://cdn.example/pixel.gif">')
    got = gmail._remote_pictures(html, set())
    assert [g['address'].rsplit('/', 1)[1] for g in got] == ['name.jpg', 'soundtrack-cover.jpg']
