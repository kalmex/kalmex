"""The links and the map of a site, by the reader the chat's page tool uses. Only fake network responses."""
import asyncio

import pytest

from services import page_reader, site_record
from services.mind import pages
from tests.test_work_refused_tools_and_redirects import _asked, _web

HOME = 'https://shop.example/'


def test_a_link_only_a_browser_without_scripts_would_show_is_not_given(monkeypatch):
    _web(monkeypatch, {('shop.example', '/'): '<main>Studio</main><noscript><a href="/x">X</a></noscript>'})
    row = _asked(HOME)
    assert row['links'] == [] and 'Studio' in row['text']


def test_two_mb_and_long_options(monkeypatch):
    start = '<select>' + '<option>Place</option>' * 500 + '</select><main>First</main><footer>End</footer>'
    markup = start + ' ' * (page_reader.MAX_BYTES - len(start))
    _web(monkeypatch, {('shop.example', '/'): markup})
    row = _asked(HOME)
    assert row['text'].startswith('First') and row['text'].count('Place') == 1


def test_big_map_and_unsafe_locations():
    data = b'<urlset>' + b''.join(b'<url><loc>https://a.co/%d</loc></url>' % i for i in range(50000)) + b'</urlset>'
    assert len(data) <= page_reader.MAX_BYTES
    urls, counts = site_record.locations(data, 'https://a.co/')
    assert len(urls) == 50000 and counts == {'refused': 0}
    assert site_record.locations(b'<!DOCTYPE x><urlset/>', HOME)[0] == []
    assert site_record.locations(b'<urlset><url><loc>https://shop.example/a</loc></url><url><loc>https://other.example/b</loc></url>'
                                 b'<url><loc>https://127.0.0.1/x</loc></url></urlset>', HOME) == ([HOME + 'a'], {'refused': 2})


def site_map(monkeypatch, bodies):
    """The addresses the page tool takes from the map of a site, and what it asked for."""
    asked = []

    async def fetch(url, **kw):
        asked.append(url)
        if url not in bodies:
            raise page_reader.PageStatus(404)
        return {'body': bodies[url], 'cut': False}
    monkeypatch.setattr(page_reader, 'fetch', fetch)
    return asyncio.run(pages.Reader(None).sitemap(HOME)), asked


@pytest.mark.parametrize('body', [b'bad', b'', b'<!DOCTYPE x><urlset/>', b'<other/>'])
def test_a_map_that_can_not_be_read_gives_no_address(monkeypatch, body):
    assert site_map(monkeypatch, {HOME + 'sitemap.xml': body}) == ([], [HOME + 'sitemap.xml'])


def test_an_index_never_opens_an_external_or_private_map(monkeypatch):
    children = ['https://127.0.0.1/private.xml', 'https://other.example/map.xml', HOME + 'a.xml', HOME + 'b.xml']
    index = '<sitemapindex>' + ''.join(f'<sitemap><loc>{u}</loc></sitemap>' for u in children) + '</sitemapindex>'
    rows, asked = site_map(monkeypatch, {HOME + 'sitemap.xml': index.encode(),
                                         HOME + 'a.xml': f'<urlset><url><loc>{HOME}a</loc></url></urlset>'.encode()})
    assert rows == [HOME + 'a'] and asked == [HOME + 'sitemap.xml', HOME + 'a.xml']


def test_an_index_inside_an_index_is_not_followed(monkeypatch):
    index = f'<sitemapindex><sitemap><loc>{HOME}a.xml</loc></sitemap></sitemapindex>'.encode()
    rows, asked = site_map(monkeypatch, {HOME + 'sitemap.xml': index, HOME + 'a.xml': index})
    assert rows == [] and asked == [HOME + 'sitemap.xml', HOME + 'a.xml']


def test_country_redirect_and_one_page_site(monkeypatch):
    calls = _web(monkeypatch, {('shop.example', '/'): (302, '/en-il'),
                                ('shop.example', '/en-il'): '<main>Studio</main><a href="#studio">Top</a>'})
    row = _asked(HOME)
    assert row['source'] == HOME + 'en-il' and row['links'] == []
    assert calls == [('shop.example', '/robots.txt'), ('shop.example', '/'), ('shop.example', '/en-il')]
