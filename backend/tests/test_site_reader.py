"""Only fake network responses. Exercise the existing call and the actual evidence projection."""
import asyncio

import pytest

from services import page_reader, site_record, tenancy
from services.agent import connectors, work_read
from services.site_record import RESULT_CHARS
from tests.older_rows import envelope
from services.agent.tools import BY_NAME
from tests.test_work_refused_tools_and_redirects import _ledger, _read, _web

HOME = 'https://shop.example/'
SPEC = BY_NAME['browse_page']


def test_inert_links_are_counted_without_giving_authority(monkeypatch):
    _web(monkeypatch, {('shop.example', '/'): '<main>Studio</main><noscript><a href="/x">X</a></noscript>'})
    ledger = _ledger(HOME)
    page = _read(HOME, ledger, work=False)
    assert page['more_links'] == page['links_present'] == 1
    assert not ledger.allows(HOME + 'x')


def test_two_mb_and_long_options(monkeypatch):
    start = '<select>' + '<option>Place</option>' * 500 + '</select><main>First</main><footer>End</footer>'
    markup = start + ' ' * (page_reader.MAX_BYTES - len(start))
    _web(monkeypatch, {('shop.example', '/'): markup})
    page = _read(HOME, _ledger(HOME), work=False)
    assert page['content'].startswith('First') and page['content'].count('Place') == 1
    assert len(envelope(SPEC.name, page)) <= RESULT_CHARS


def test_big_map_and_unsafe_locations():
    data = b'<urlset>' + b''.join(b'<url><loc>https://a.co/%d</loc></url>' % i for i in range(50000)) + b'</urlset>'
    assert len(data) <= page_reader.MAX_BYTES
    urls, counts = site_record.locations(data, 'https://a.co/')
    assert len(urls) == 50000 and counts == {'refused': 0}
    page = dict(title='', content='Hi', sitemap=urls, cut=False)
    site_record.fit(page, '', page_reader._Page())
    assert len(page['sitemap']) + page['omitted']['sitemap'] == 50000
    assert len(envelope(SPEC.name, page)) <= RESULT_CHARS
    assert site_record.locations(b'<!DOCTYPE x><urlset/>', HOME)[0] == []


@pytest.mark.parametrize('xml', [b'bad', b'', b'<urlset><url><loc>https://shop.example/a</loc></url>'
                                b'<url><loc>https://other.example/b</loc></url>'
                                b'<url><loc>https://127.0.0.1/x</loc></url></urlset>'])
def test_map_once_ledger_and_repeated_navigation(monkeypatch, xml):
    calls = []

    async def fetch(url, **kw):
        calls.append(url)
        if url.endswith('.xml'):
            body = xml
        else:
            body = b'<nav>Menu</nav><main>Article</main>'
        return dict(body=body, final_url=url, type='text/html', charset='', cut=False)

    monkeypatch.setattr(page_reader, 'fetch', fetch)
    monkeypatch.setattr(page_reader, 'switched_on', lambda _: True)
    ctx = connectors.ToolContext('ws', 'person', 'chat', client=object())
    links = _ledger(HOME)

    async def read(url):
        with tenancy.workspace_context('ws'):
            return await work_read.read(SPEC, {'url': url}, links, conn=connectors.LIVE, ctx=ctx)

    first = asyncio.run(read(HOME))
    assert first['content'].count('Menu') == 1 and ctx.outside_read
    assert calls == [HOME, HOME + 'sitemap.xml']
    assert not links.allows('https://other.example/b') and not links.allows('https://127.0.0.1/x')
    if xml.startswith(b'<urlset>'):
        assert first['map_status'] == {'refused': 2}
        second = asyncio.run(read(HOME + 'a'))
        assert second['content'] == 'Article' and second['repeated_navigation_chars'] == 4
        assert calls[-1] == HOME + 'a' and len(calls) == 3
    else:
        assert first['map_status'] == 'unavailable' and not links.allows(HOME + 'a')


def test_index_is_bounded_and_never_opens_an_external_or_private_map(monkeypatch):
    requested = []
    children = ['https://127.0.0.1/private.xml', 'https://other.example/map.xml',
                HOME + 'a.xml', HOME + 'b.xml', HOME + 'c.xml']

    async def fetch(url, **kw):
        requested.append(url)
        if url.endswith('sitemap.xml'):
            xml = '<sitemapindex>' + ''.join(f'<sitemap><loc>{u}</loc></sitemap>' for u in children) + '</sitemapindex>'
        else:
            xml = f'<urlset><url><loc>{url[:-4]}</loc></url></urlset>'
        return {'body': xml.encode(), 'cut': False}

    monkeypatch.setattr(page_reader, 'fetch', fetch)
    ctx = connectors.ToolContext('ws', 'person', 'chat', client=object())
    page = {'url': HOME, 'links': []}
    asyncio.run(site_record.discover(ctx, page, HOME))
    assert requested == [HOME + 'sitemap.xml', HOME + 'a.xml', HOME + 'b.xml']
    assert page['sitemap'] == [HOME + 'a', HOME + 'b']
    assert page['map_status'] == {'index': 3, 'refused': 2, 'unread_maps': 1}


def test_country_redirect_and_one_page_site(monkeypatch):
    calls = _web(monkeypatch, {('shop.example', '/'): (302, '/en-il'),
                                ('shop.example', '/en-il'): '<main>Studio</main><a href="#studio">Top</a>'})
    page = _read(HOME, _ledger(HOME), work=False)
    assert page['final_url'] == HOME + 'en-il' and page['links'] == [] and page['more_links'] == 1
    assert calls == [('shop.example', '/'), ('shop.example', '/en-il'), ('shop.example', '/sitemap.xml')]
