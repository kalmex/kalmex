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
from services.agent import connectors, source_text, work_read
from services.agent.tools import BY_NAME
from tests.test_work_refused_tools_and_redirects import _ledger

FIXTURES = Path(__file__).parent / 'fixtures' / 'pages'
MENU = (FIXTURES / 'picture-menu.html').read_bytes()
PAGE = 'https://cafe.example/menu'
BASE = 'https://cafe.example/new/'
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


def read(ctx, *, work=False):
    async def go():
        with tenancy.workspace_context(ctx.workspace_id):
            return await work_read.read(BY_NAME['browse_page'], {'url': PAGE}, _ledger(PAGE), conn=connectors.LIVE,
                                        ctx=ctx, work=work)
    return asyncio.run(go())


@pytest.mark.parametrize('script', [False, True])
def test_pictures_run_only_after_empty_html_with_no_text_images(web, script):
    requests, routes, _ = web
    html = MENU.replace(b'</main>', b'<script src="draw.js"></script></main>') if script else MENU + b'<p>Menu text</p>'
    routes['cafe.example', '/menu'] = ('text/html', html)
    ctx = connectors.ToolContext('ws', 'person', 'chat', client=object())
    if script:
        with pytest.raises(work_read.ReadRefused) as exc:
            read(ctx)
        assert exc.value.code == 'no_text_script'
    else:
        assert read(ctx)['content'] == 'Menu text'
    assert requests == [('cafe.example', '/menu')] + ([] if script else [('cafe.example', '/sitemap.xml')])


def test_four_distinct_largest_pictures_and_size_cap(web):
    requests, routes, _ = web
    html = '<main><img src="6.png#duplicate" width="7" height="7">'
    html += ''.join(f'<img src="{i}.png" width="{i}" height="{i}">' for i in range(1, 7)) + '</main>'
    routes['cafe.example', '/menu'] = ('text/html', html.encode())
    for i in range(1, 7):
        routes['cafe.example', f'/{i}.png'] = ('image/png', b'x' * (page_reader.MAX_BYTES + 1))
    with pytest.raises(work_read.ReadRefused) as exc:
        read(connectors.ToolContext('ws', 'person', 'chat', client=object()))
    assert exc.value.code == 'no_text_images' and 'size limit' in str(exc.value)
    assert {path for _, path in requests} == {'/menu', '/6.png', '/5.png', '/4.png', '/3.png'}
    assert len(requests) == 5


@pytest.mark.parametrize('location', ['https://127.0.0.1/local.png', 'https://www.cafe.example/local.png'])
def test_private_image_redirect_is_refused_before_opening_it(web, location):
    requests, routes, addresses = web
    routes['cafe.example', '/menu'] = ('text/html', b'<main><img src="image.png"></main>')
    routes['cafe.example', '/image.png'] = httpx.Response(302, headers={'location': location})
    addresses['www.cafe.example'] = '10.0.0.2'
    with pytest.raises(work_read.ReadRefused) as exc:
        read(connectors.ToolContext('ws', 'person', 'chat', client=object()))
    assert exc.value.code == 'no_text_images' and 'address was refused' in str(exc.value)
    assert requests == [('cafe.example', '/menu'), ('cafe.example', '/image.png')]


def test_disagreeing_picture_is_left_out(web, readings):
    _, routes, _ = web
    _, _, _, responses = readings
    responses[SIDES] = iter(['Sambal mayo $1.50', 'Sambal mayo $9.00', 'Sambal mayo $8.00'])
    routes['cafe.example', '/menu'] = ('text/html', MENU)
    routes['cafe.example', '/menu-tacos.png'] = ('image/png', TACOS)
    routes['cafe.example', '/menu-sides.png'] = ('image/png', SIDES)
    ctx = connectors.ToolContext('ws', 'person', 'chat', client=object())
    with source_text.picture_review() as checks:
        source = read(ctx)
    assert len(checks) == 1 and '$9.00' in checks[0] and '$8.00' in checks[0]
    with source_text.picture_review() as cached_checks:
        assert read(ctx).text == source.text
    assert cached_checks == checks and '$9.00' not in source.grounded()
    assert 'menu-tacos.png' in source.text and 'menu-sides.png' not in source.text
    assert 'did not agree' in source.picture_failures[0]


def test_bad_types_and_timeout_do_not_reach_the_model(web, readings, monkeypatch):
    requests, routes, _ = web
    _, calls, _, _ = readings
    routes['cafe.example', '/menu'] = ('text/html', b'<img src="vector.svg"><img src="wrong.png"><img src="slow.png">')
    routes['cafe.example', '/vector.svg'] = ('image/svg+xml', b'<svg/>')
    routes['cafe.example', '/wrong.png'] = ('image/png', b'<svg/>')
    fetch = page_reader.fetch

    async def delayed(url, **kwargs):
        if url.endswith('/slow.png'):
            await asyncio.Future()
        return await fetch(url, **kwargs)

    monkeypatch.setattr(page_reader, 'fetch', delayed)
    monkeypatch.setattr(page_reader, 'READ_SECONDS', 0.25)
    with pytest.raises(work_read.ReadRefused) as exc:
        read(connectors.ToolContext('ws', 'person', 'chat', client=object()))
    assert exc.value.code == 'no_text_images' and 'did not answer in time' in str(exc.value)
    assert {path for _, path in requests} == {'/menu', '/vector.svg', '/wrong.png'}
    assert not calls
