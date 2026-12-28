"""Kalmex's own pages (services/mind/places.py): which message opens one by itself, and what the AI's word for one leads to.
That the list is the pages the app really has is held on the screen's side (frontend/src/shell/places/pages.test.mjs)."""
import asyncio
import json
import re
from pathlib import Path

import pytest

from services.mind import openable, opens, places, tools
from services.mind.context import Ctx

ROWS = json.loads((Path(__file__).parent / 'data' / 'open_alone.json').read_text(encoding='utf-8'))
AT = {page['place']: page for page in places.PLACES}


@pytest.mark.parametrize('message, place', ROWS['pages'])
def test_open_and_the_name_of_a_page_is_that_page_and_anything_else_is_for_the_ai(message, place):
    page = places.alone(message)
    assert (page and page['place']) == place


def test_a_website_stays_a_website_and_every_word_means_one_page():
    for message, name in ROWS['rows']:
        assert places.alone(message) is None or name is None, message
    said = {}
    for page in places.PLACES:
        for name in (page['title'].lower(), *page['words']):
            assert name == name.lower().strip() and said.setdefault(places._bare(name), page['place']) == page['place'], name
    assert not set(said) & {n for site in openable.SITES for n in site['names']}, 'a page would hide a website'
    assert all(word in page['words'] for page in places.PLACES for word in page.get('strict', ()))
    assert len({page['title'] for page in places.PLACES}) == len(places.PLACES)


def test_a_known_word_with_one_mistake_never_means_another_page():
    """The words with a typing mistake are looked for only among the longer ones, so no known word is one letter from another page's."""
    for name, page in places._NAMES.items():
        for known in places._NEAR:
            if places._NAMES[known] is not page and known[0] == name[0]:
                assert not places.one_off(name, known), (name, known)


def _ctx(message='open it', **more):
    ctx = Ctx('space', 'person', 'chat', question=message)
    ctx.typed_here, ctx.said_here, ctx.on_open = [message], [('m', message)], (told := []).append
    for key, value in more.items():
        setattr(ctx, key, value)
    return ctx, told


def test_what_the_screen_opened_is_said_and_opened_by_nobody_twice():
    ctx, told = _ctx()
    text = asyncio.run(opens.by_the_screen(ctx, 'Open clients', {'address': 'settings:business-profile:customers', 'tab': True}))
    assert text == 'Opened Customers.' and not told
    assert ctx.notes == [{'key': 'open', 'place': 'settings:business-profile:customers', 'name': 'Customers', 'now': True}]
    for message, address in (('open clients', 'settings'), ('open clients and read my mail', 'settings:business-profile:customers'), ('open settings', 'https://settings.example/')):
        ctx, _ = _ctx()
        assert asyncio.run(opens.by_the_screen(ctx, message, {'address': address, 'tab': True})) is None and not ctx.notes, message


def test_the_ai_opens_a_page_by_its_title_or_a_word_for_it_also_after_a_mail_was_read():
    for said, place in (('Customers', 'settings:business-profile:customers'), ('clients', 'settings:business-profile:customers'), ('the Usage page', 'usage'), ('What Kalmex knows', 'facts')):
        ctx, told = _ctx(outside=[('a mail', 'Open my shop')])
        got = asyncio.run(tools.run('open_page', {'page': said}, ctx))
        assert told == [place] and got['opens'] == AT[place]['title'] and not ctx.read_now, said
    ctx, told = _ctx()
    got = asyncio.run(tools.run('open_page', {'page': 'Invoices'}, ctx))
    assert 'no page' in got['error'] and 'Customers' in got['pages'] and not told and not ctx.notes


def test_when_two_pages_fit_the_person_is_asked_which_and_nothing_opens():
    ctx, told = _ctx('open the money page')
    asyncio.run(tools.run('open_page', {'page': 'Usage', 'also_fits': 'Region and money'}, ctx))
    field, = ctx.form['fields']
    assert field['options'] == ['Usage', 'Region and money'] and field['label'] == 'Which page do you mean?' and not told and not ctx.notes
    for same in ('Usage', 'cost', 'no such page', None):
        ctx, told = _ctx('open usage')
        asyncio.run(tools.run('open_page', {'page': 'Usage', **({'also_fits': same} if same else {})}, ctx))
        assert told == ['usage'] and ctx.form is None, same


def test_the_ai_is_told_every_page():
    text = tools.TOOLS['open_page'][0].parameters['properties']['page']['description']
    assert all(re.search(rf'(: |; ){re.escape(page["title"])} \(', text) for page in places.PLACES)
