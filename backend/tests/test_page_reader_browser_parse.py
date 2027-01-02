"""The page reader reads a page the way a browser does.

A page can close a comment in its head with a long dash: the comment then runs on and swallows the end of the head and the body
tag. A browser opens the body by itself and shows the page. So the text is walked from the tree an HTML5 parser builds (lexbor,
through selectolax), the same tree a browser builds, broken markup included.

Offline: two invented menu pages with the shape of such a page (tests/invented_pages.py) and small pages of each kind of broken
markup. Each expected text is what a browser shows for the same markup (HTML5 parsing rules).
"""
from __future__ import annotations

import pytest

from services import page_reader
from tests import invented_pages
from tests.test_work_refused_tools_and_redirects import _asked, _read, _web

DASH = invented_pages.DASH              # the long dash the page closed its comment with


@pytest.fixture(autouse=True)
def vault_key(monkeypatch):
    from services import vault
    monkeypatch.setattr(vault, 'key_ring', lambda: (vault.MasterKey('test', bytes(32)),), raising=False)


def read(body, charset=''):
    """(title, text) of a page."""
    return page_reader._read_page(body, 'text/html', charset)[:2]


# ------------------------------------------------------------------ whole pages

def test_the_menu_pages_hold_the_comment_that_broke_the_old_reader():
    for lang in ('he', 'en'):
        page = invented_pages.menu(lang).decode('utf-8')
        start = page.index('<!-- Tag Manager -->', page.index('Site measure'))
        broken = page.index(f'End Tag Manager {DASH}>', start)
        # nothing closes it before the head has ended and the body has begun
        assert page.index('</head>', broken) < page.index('<body', broken) < page.index('-->', broken)


def test_the_hebrew_menu_page_gives_its_menu():
    title, text = read(invented_pages.menu('he'), 'utf-8')
    assert title and 'טוסט הפנס' in text and '52' in text
    assert 'Tag Manager' not in text and 'gtag(' not in text      # head and scripts stay out


def test_the_english_menu_page_gives_its_menu():
    title, text = read(invented_pages.menu('en'), 'utf-8')
    assert title and 'Copper Pan Eggs' in text and '64' in text
    assert 'Tag Manager' not in text


@pytest.mark.parametrize('lang, words', [('he', ('טוסט הפנס', '52')), ('en', ('Copper Pan Eggs', '64'))])
def test_the_tool_reads_the_whole_page_through_the_fenced_reader(monkeypatch, lang, words):
    url = 'https://breakfast.example/menu'
    _web(monkeypatch, {('breakfast.example', '/menu'): invented_pages.menu(lang).decode('utf-8')})
    page = _read(url)
    assert all(w in page['content'] for w in words)


# ------------------------------------------------------------------ broken markup real sites serve

BROKEN = {
    # a comment closed with a long dash runs on to the next end of comment; the body still opens
    'unclosed comment': (f'<html><head><title>Cafe</title><!-- End Tag Manager {DASH}><script>x()</script>'
                         '<!-- tracker --></head><body><h1>Menu</h1><p>Toast 42</p></body></html>',
                         'Cafe', 'Menu\n\nToast 42'),
    'missing body tag': ('<html><head><title>Cafe</title></head><h1>Menu</h1><p>Toast 42</p></html>',
                         'Cafe', 'Menu\n\nToast 42'),
    'head never closed': ('<html><head><title>Cafe</title><meta charset="utf-8"><h1>Menu</h1><p>Toast 42</p>',
                          'Cafe', 'Menu\n\nToast 42'),
    # a script never closed takes the rest of the page as its code: a browser shows nothing after it
    'unclosed script': ('<html><body><p>Toast 42</p><script>var shown = "<p>Hidden 99</p>";</body></html>',
                        '', 'Toast 42'),
    'stray body end': ('<html><body><p>Toast 42</p></body><p>Eggs 38</p></html>', '', 'Toast 42\n\nEggs 38'),
    'nested tables': ('<table><tr><td>Dish<table><tr><td>Toast</td><td>42</td></tr><tr><td>Eggs</td><td>38</td></tr>'
                      '</table></td><td>Notes</td></tr></table>', '', 'Dish\n\nToast | 42\n\nEggs | 38\n\nNotes'),
    'right to left': ('<html dir="rtl" lang="he"><head><title>תפריט</title></head><body><h1>תפריט בוקר</h1>'
                      '<p>טוסט אבוקדו - 150 ש"ח</p></body></html>', 'תפריט', 'תפריט בוקר\n\nטוסט אבוקדו - 150 ש"ח'),
}


@pytest.mark.parametrize('kind', sorted(BROKEN))
def test_broken_markup_gives_the_text_a_browser_shows(kind):
    markup, title, text = BROKEN[kind]
    assert read(markup.encode('utf-8')) == (title, text)


def test_deep_nesting_is_read_without_running_out_of_stack():
    deep = '<div>' * 5000 + 'Deep text' + '</div>' * 5000
    assert read(deep.encode())[1] == 'Deep text'


def test_links_come_from_the_page_even_beyond_forty():
    body = ''.join(f'<a href="/p{i}">P{i}</a>' for i in range(60))
    page = page_reader._document(f'<html><head><!-- x {DASH}><a href="/hidden">h</a> --></head><body>{body}')
    assert page.hrefs[0][0] == '/p0' and len(page.hrefs) == 60
    assert all(href != '/hidden' for href, *_ in page.hrefs)


# ------------------------------------------------------------------ a page with no text says why

@pytest.mark.parametrize('markup', [
    '<html><head><script src="app.js"></script></head><body><div id="root"></div></body></html>',
    '<html><body><img src="menu-1.jpg"><img src="menu-2.jpg"></body></html>',
    '<html><body></body></html>',
])
def test_a_page_that_opens_without_text_says_so(monkeypatch, markup):
    _web(monkeypatch, {('empty.example', '/menu'): markup})
    row = _asked('https://empty.example/menu')
    assert row['text'] == '' and row['read_with'] == 'partial page'
    assert row['missing'].startswith('Little or no visible body text.')
