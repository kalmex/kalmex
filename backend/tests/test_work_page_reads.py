"""Pages a work reads, offline. Page I/O always uses the injected reader transport and resolver."""
from __future__ import annotations

import asyncio
import socket

import httpx
import pytest

from services import page_reader
from services.agent import connectors, work_read
from services.agent.tools import BY_NAME
from services.agent.trusted_links import PersonMessage, TrustedLinks

MENU = 'https://cafe.example/menu'
CAKES = 'https://cafe.example/cakes'


@pytest.fixture(autouse=True)
def vault_key(monkeypatch):
    """A test master key, so a checkpoint is sealed as the engine keeps it."""
    from services import vault
    monkeypatch.setattr(vault, 'key_ring', lambda: (vault.MasterKey('test', bytes(32)),))


def _sealed(e, cp):
    """A checkpoint as the engine keeps it: sealed for this item (services/vault.py seal_resume)."""
    from services.vault import seal_resume
    return seal_resume(e.db.ws, 'work', e.wid, 'checkpoint', cp)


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
    monkeypatch.setattr(connectors, '_web_search_on', lambda _: True)
    return opened




@pytest.mark.needs_source('tools/guards/work_read.py')
def test_guard_refuses_a_second_page_read_door():
    from importlib.util import module_from_spec, spec_from_file_location
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / 'tools' / 'guards' / 'work_read.py'
    spec = spec_from_file_location('work_read_guard', path)
    guard = module_from_spec(spec)
    spec.loader.exec_module(guard)
    violations = guard.violations
    assert violations("from services import page_reader as p\nawait p.read(ctx, url)", "elsewhere.py")
    assert violations("links.opens(url)", "elsewhere.py")
    assert violations("await conn.call('browse_page', args, ctx)", "elsewhere.py")


def test_operator_switch_blocks_a_read_at_use(web, monkeypatch):
    monkeypatch.setattr(page_reader, 'switched_on', lambda _: False)
    links = TrustedLinks()
    links.add_person_message(PersonMessage(MENU))
    ctx = connectors.ToolContext('ws', 'person', 'chat', client=object())
    with pytest.raises(connectors.NotConnected):
        asyncio.run(work_read.read(BY_NAME['browse_page'], {'url': MENU}, links, conn=connectors.LIVE, ctx=ctx))
    assert web == []
