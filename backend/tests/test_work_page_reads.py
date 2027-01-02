"""Who may read a page, offline. Page I/O always uses the injected reader transport and resolver."""
from __future__ import annotations

import asyncio
import socket

import httpx
import pytest

from services import page_reader, tenancy
from services.agent.trusted_links import PersonMessage
from services.mind import pages
from services.mind.context import Ctx

MENU = 'https://cafe.example/menu'


@pytest.fixture
def web(monkeypatch):
    opened = []

    async def handle(request):
        opened.append((request.headers['host'], request.url.path))
        if request.url.path == '/menu':
            html = (
                '<main><p>Tea: 4 USD</p><a href="/cakes">Cakes</a>'
                '<p>https://cafe.example/unrelated</p>'
                '<a href="https://outside.example/">Other site</a></main>')
        elif request.url.path == '/cakes':
            html = '<main><p>Lemon cake: 8 USD</p></main>'
        else:
            return httpx.Response(404)
        return httpx.Response(200, stream=httpx.ByteStream(html.encode()), headers={'content-type': 'text/html; charset=utf-8'})

    def resolve(host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('8.8.8.8', port))]

    monkeypatch.setattr(page_reader, '_client', lambda: httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    monkeypatch.setattr(page_reader, '_resolver', lambda: resolve)
    monkeypatch.setattr(page_reader, 'switched_on', lambda _: True)
    return opened


def test_operator_switch_blocks_a_read_at_use(web, monkeypatch):
    monkeypatch.setattr(page_reader, 'switched_on', lambda _: False)
    ctx = Ctx('ws', 'person', 'chat', question=f'Read {MENU}')
    ctx.links.add_person_message(PersonMessage(ctx.question))

    async def go():
        with tenancy.workspace_context('ws'):
            return await pages.run({'url': MENU}, ctx)
    assert asyncio.run(go())['error'] == 'Page reading unavailable.'
    assert web == []
    monkeypatch.setattr(page_reader, 'switched_on', lambda _: True)
    assert 'Tea: 4 USD' in asyncio.run(go())['text'], 'switched on it is read'
