from __future__ import annotations

import asyncio
import json
import socket
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from services import ai, page_reader, tenancy
from services.agent import source_text
from services.agent.trusted_links import PersonMessage
from services.mind import pages
from services.mind.context import Ctx

FIXTURES = Path(__file__).parent / 'fixtures' / 'pages'
MENU = (FIXTURES / 'picture-menu.html').read_bytes()
PAGE = 'https://cafe.example/menu'
TACOS = (FIXTURES / 'menu-tacos.png').read_bytes()
SIDES = (FIXTURES / 'menu-sides.png').read_bytes()


@pytest.fixture
def web(monkeypatch):
    requests = []
    routes = {}
    addresses = defaultdict(lambda: '8.8.8.8')

    async def handle(request):
        assert request.url.host == '8.8.8.8'
        route = (request.headers['host'], request.url.path)
        requests.append(route)
        response = routes.get(route)
        if isinstance(response, tuple):
            return httpx.Response(200, stream=httpx.ByteStream(response[1]), headers={'content-type': response[0]})
        return response if response is not None else httpx.Response(404)

    def resolve(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (addresses[host], port))]

    monkeypatch.setattr(page_reader, '_client', lambda: httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    monkeypatch.setattr(page_reader, '_resolver', lambda: resolve)
    monkeypatch.setattr(page_reader, 'switched_on', lambda _: True)
    return requests, routes, addresses


@pytest.fixture
def readings(monkeypatch):
    rows, calls, writes = {}, [], []
    responses = {
        TACOS: iter(['Fish taco $7.50', 'Fish taco $7.50']),
        SIDES: iter(['Sambal mayo $1.50', 'Sambal mayo $1.50']),
    }

    def load(ctx, key):
        row = rows.get((ctx.workspace_id, ctx.person_id, key))
        return source_text._unpack(row) if row else None

    def writer(ctx, key, label, kind, attachment, _claim):
        def put(value):
            if value is None:
                return {'claimed': True}
            row = {'label': label, 'kind': kind, 'attachment_id': attachment, 'text': value}
            rows[ctx.workspace_id, ctx.person_id, key] = row
            writes.append(key)
            return row
        return put

    async def model(*args, **kwargs):
        from base64 import b64decode

        assert kwargs['feature'] == 'agent_read_image'
        calls.append(kwargs['feature'])
        item, price = next(responses[b64decode(kwargs['image'].data)]).rsplit(' ', 1)
        text = json.dumps({'fields': [{'name': item, 'value': price}], 'tables': [], 'text': []})
        return SimpleNamespace(text=ai.Message.assistant(text).parts[0].text, cost_usd=0.01,
                               response=SimpleNamespace(finish_reason='stop'))

    monkeypatch.setattr(source_text, '_load', load)
    monkeypatch.setattr(source_text, '_writer', writer)
    monkeypatch.setattr('services.ai.router.run', model)
    return rows, calls, writes, responses


def read():
    """The page as the chat's own tool reads it for a person who gave its address."""
    ctx = Ctx('ws', 'person', 'chat', question=PAGE, client=SimpleNamespace())
    ctx.links.add_person_message(PersonMessage(PAGE))
    with tenancy.workspace_context('ws'):
        return asyncio.run(pages.run({'url': PAGE}, ctx))


def asked(requests):
    return [path for _, path in requests if path not in ('/robots.txt', '/sitemap.xml')]


def test_no_picture_is_opened_of_a_page_that_has_text(web, readings):
    requests, routes, _ = web
    routes['cafe.example', '/menu'] = ('text/html', MENU + b'<p>Menu text</p>')
    assert 'Menu text' in read()['text']
    assert asked(requests) == ['/menu'] and not readings[1]


def test_the_largest_picture_of_a_page_of_pictures_is_read_for_its_text(web, readings):
    requests, routes, _ = web
    routes['cafe.example', '/menu'] = ('text/html', b'<main><img src="menu-sides.png" width="90" height="90">'
                                                    b'<img src="menu-tacos.png" width="400" height="400"></main>')
    routes['cafe.example', '/menu-tacos.png'] = ('image/png', TACOS)
    routes['cafe.example', '/menu-sides.png'] = ('image/png', SIDES)
    row = read()
    assert row['read_with'] == 'picture' and 'Fish taco' in row['text'] and '$7.50' in row['text']
    assert asked(requests) == ['/menu', '/menu-tacos.png'] and len(readings[1]) == 2


def test_a_picture_past_the_size_limit_is_not_read(web, readings):
    requests, routes, _ = web
    routes['cafe.example', '/menu'] = ('text/html', b'<main><img src="1.png" width="1" height="1"><img src="6.png" width="6" height="6"></main>')
    routes['cafe.example', '/6.png'] = ('image/png', b'x' * (page_reader.MAX_BYTES + 1))
    assert read()['error'] and asked(requests) == ['/menu', '/6.png'] and not readings[1]


@pytest.mark.parametrize('location', ['https://127.0.0.1/local.png', 'https://www.cafe.example/local.png'])
def test_private_image_redirect_is_refused_before_opening_it(web, readings, location):
    requests, routes, addresses = web
    routes['cafe.example', '/menu'] = ('text/html', b'<main><img src="image.png"></main>')
    routes['cafe.example', '/image.png'] = httpx.Response(302, headers={'location': location})
    addresses['www.cafe.example'] = '10.0.0.2'
    assert read()['error']
    assert asked(requests) == ['/menu', '/image.png'] and not readings[1]


def test_what_two_readings_of_a_picture_do_not_agree_on_is_left_out(web, readings):
    _, routes, _ = web
    _, _, _, responses = readings
    responses[SIDES] = iter(['Sambal mayo $1.50', 'Sambal mayo $9.00', 'Sambal mayo $8.00'])
    routes['cafe.example', '/menu'] = ('text/html', b'<main><img src="menu-sides.png"></main>')
    routes['cafe.example', '/menu-sides.png'] = ('image/png', SIDES)
    row = read()
    assert '$' not in row['text'] and 'unclear' in row['missing']
    assert read()['text'] == row['text']


@pytest.mark.parametrize('name,served', [('vector.svg', ('image/svg+xml', b'<svg/>')), ('wrong.png', ('image/png', b'<svg/>'))])
def test_a_picture_that_is_none_does_not_reach_the_model(web, readings, name, served):
    requests, routes, _ = web
    routes['cafe.example', '/menu'] = ('text/html', f'<img src="{name}">'.encode())
    routes['cafe.example', '/' + name] = served
    assert read()['error'] and asked(requests) == ['/menu', '/' + name] and not readings[1]


def test_a_slow_picture_ends_with_the_page(web, readings, monkeypatch):
    _, routes, _ = web
    routes['cafe.example', '/menu'] = ('text/html', b'<img src="slow.png">')
    fetch = page_reader.fetch

    async def delayed(url, **kwargs):
        if url.endswith('/slow.png'):
            await asyncio.Future()
        return await fetch(url, **kwargs)
    monkeypatch.setattr(page_reader, 'fetch', delayed)
    monkeypatch.setattr(page_reader, 'READ_SECONDS', 0.5)
    row = read()
    assert row['error'] and row['read_with'] == 'unavailable' and not readings[1]
