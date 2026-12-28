"""CHAT-KNOWS. Exercise the real conversation and registry boundaries with local fixtures."""
import asyncio
import json
from pathlib import Path
import re
from types import SimpleNamespace

import pytest

from services import web_search
from services.ai import router
from services.agent import figures
from services.brain import abilities
from services.registry import look
from tests.test_business_read import PROFILE, SOLO, context
from tests.test_registry_team_profile import Business


def profile():
    return context((SOLO,), profiles=[dict(PROFILE, services=[
        dict(name='Visit', price=250, price_unit='per session', duration_minutes=45),
        dict(name='Audit', price=350, starting_price='yes', price_unit='per job'),
        dict(name='Intro')])])


def test_fact_percent_date_and_count_reach_the_answer():
    table = figures.Table('test')
    slip = dict(item='business.facts', op='list')
    result = look.shape(slip, dict(recorded=True, count=1, rows=[{'said': 'Rate 15%', 'from': '2026-12-12'}]),
                        table=table)
    given = json.loads(result.content)
    assert all(x.startswith('{{n_') for x in [given['count'], given['rows'][0]['said'][5:], given['rows'][0]['from']])
    assert {f.kind for f in table.figures.values()} == {'count', 'percent', 'date'}


def test_member_and_unavailable_reads_do_not_expose_omissions():
    out = look.run(dict(item='team.members', op='list'), look.Context(Business(role='member'), 'ws-1'))
    assert out.record['recorded']
    assert 'invited' not in out.content and 'omitted' not in out.content
    for why in ('owner_only', 'unavailable'):
        failed = look.shape(dict(item='business.facts', op='list'), dict(recorded=False, why=why))
        assert 'view' not in json.loads(failed.content)


def test_windows_and_features():
    root = Path(__file__).resolve().parents[2] / 'frontend' / 'src'
    ids = set()
    for file in root.rglob('*.jsx'):
        if 'dev' not in file.parts and not file.name.endswith('.test.jsx'):
            ids.update(re.findall(r"""<Window\b[^>]*?\bid=["']([^"']+)""", file.read_text(encoding='utf8')))
    assert ids and ids <= abilities.SCREENS.keys()
    rows = abilities.derive(dict(owner=False, modes={}, absent=[], flags={}, paused=False))
    catalog = list(abilities.features(rows))
    assert all(x['purpose'] and x['mode'] in ('open', 'do', 'only you') for x in catalog)
    assert {x['name'] for x in catalog} >= look.askable().keys()
    # a full page is a place too: the chat names it, and its button opens the page's own address
    app = (root / 'shell' / 'App.jsx').read_text(encoding='utf8')
    pages = {path for path in re.findall(r'<Route path="(/[a-z]+)" element={<RequireAuth>', app) if path != '/chat'}
    doors = dict(re.findall(r"(\w+): '(/[a-z]+)'", (root / 'hud/chat2/rows/RequestRow.jsx').read_text(encoding='utf8')))
    assert {'/tasks', '/deck', '/history'} <= pages and pages <= set(doors.values())
    for key in ids | doors.keys():
        assert abilities.window_note(abilities.SCREENS[key]['name'])['screen'] == key
    assert abilities.window_note('Where are my tasks?')['screen'] == 'tasks'


@pytest.mark.parametrize('item', look.askable())
def test_record_or_marker(item):
    op = look.items()[item]['ops'][0]
    samples = dict(text='Example', number=45, count=2, flag=True, words='Example', time='2026-12-15',
                   list=['Example'], object={'detail': 'Example'})
    row = {key: samples.get(kind, 2.50) for key, kind in look.items()[item]['kinds'].items()}
    if 'models' in row:
        row['models'] = [{'model': 'Example'}]
    body = dict(recorded=True, rows=[row]) if op == 'list' else dict(recorded=True, row=row)
    result = json.loads(look.shape(dict(item=item, op=op), body, table=figures.Table('test')).content)
    shown = result['rows'][0] if op == 'list' else result['row']
    assert shown.keys() - {'report', 'citation'} == row.keys()       # a row of the action record also gives its own line
    for key, kind in look.items()[item]['kinds'].items():
        if kind in ('number', 'count', 'time') or ':' in kind:
            assert figures.REF.fullmatch(shown[key]), (item, key)
        else:
            assert shown[key] == row[key]
    if 'list' in look.items()[item]['ops']:
        body = dict(recorded=True, count=5, cut=True, rows=[row])
        view = json.loads(look.shape(dict(item=item, op='list'), body).content)['view']
        assert view['more'] == 4 and item in view['read'] and view['omits']


@pytest.mark.parametrize('provider', ['anthropic', 'google', 'openai'])
def test_search_location(monkeypatch, provider):
    class Captured(Exception):
        pass

    async def capture(*args, **kw):
        assert all(x in kw['prompt'] for x in ('Paris', 'Haifa', 'israel'))
        raise Captured

    choice = SimpleNamespace(model='test', provider=provider, effort=None, layer=None)
    monkeypatch.setattr(web_search, 'search_choice', lambda: choice)
    monkeypatch.setattr(web_search, 'google_search_enabled', lambda: True)
    monkeypatch.setattr(router, 'run', capture)
    async def go():
        web_search._search_city.set('Haifa')
        web_search._search_country.set('IL')
        with pytest.raises(Captured):
            await web_search.PROVIDERS[provider].search('Paris weather', '')
    asyncio.run(go())


def _begin(ctx, recent):
    """What a search may carry of the business: its place and what it sells; its prices stay held."""
    from services.agent import search_privacy
    search_privacy.context(ctx, [], recent, [{'price': x['price']} for x in ctx.business.sells])
    ctx.private_search.add('name', search_privacy.compact(ctx.business.name), 'connected account')      # its whole name
    place = ctx.business.region_city or {}
    search_privacy.public(ctx, place.get('name'), place.get('area'), getattr(ctx.business, 'city', None), ctx.business.country_name,
                          *[x['name'] for x in ctx.business.sells])


def test_public_names_may_stand_in_an_address_and_private_ones_not():
    from services.agent import search_privacy
    business = SimpleNamespace(name='Round Bakery', sells=({'name': 'Wedding cake', 'price': '$900'},), country_name='United States',
                               region_city={'name': 'Austin', 'area': 'Texas'})

    def asked(query, earlier):
        query = 'https://example.org/?q=' + query
        ctx = SimpleNamespace(private_search=search_privacy.PrivateReads(), question='near me?', business=business,
                              language='en', conversation_id=None, timezone=None, now=None)
        _begin(ctx, earlier)
        return search_privacy.sanitize(ctx, query)[1]
    said = 'I wrote to Sam Altman from Austin.'
    assert asked('flour suppliers Austin Texas', [said]) is None
    assert asked('wholesale flour for a wedding bakery', []) is None       # words of the name and the services
    assert asked('Round Bakery reviews', [])      # its whole name stays here
    assert asked('Sam Altman company', [said]) is not None          # an answer that read private data guards its names


def test_background_work_may_open_an_address_with_the_city_of_the_address_and_the_service_names():
    """Found 15 Dec on the test site: a marketing plan read the business profile, then "Haifa" and "wedding" were kept
    out of its search for local partners. The address, the phone and the prices stay held."""
    from services.agent import search_privacy
    business = SimpleNamespace(name='Golden Crust Bakery', city='Haifa', region_city=None, country_name='Israel',
                               sells=({'name': 'Wedding cake', 'price': '900 ILS'},))
    ctx = SimpleNamespace(private_search=search_privacy.PrivateReads(), question='Write a marketing plan', business=business,
                          language='en', conversation_id=None, timezone=None, now=None)
    _begin(ctx, [])
    search_privacy.record(ctx, 'get_business_profile', {
        'operating_city': 'Haifa', 'sells': [{'name': 'Wedding cake'}], 'phone': '04-555-1234',
        'registered': {'address': {'street': '24 Cedar Lane', 'city': 'Haifa'}}})
    for free, value in ((True, 'Wedding planners in Haifa'), (False, '24 Cedar Lane'), (False, '04-555-1234')):
        assert (search_privacy.sanitize(ctx, 'https://example.org/?q=' + value)[1] is None) is free, value


def test_the_ending_of_a_site_name_is_no_private_word_but_a_private_name_in_the_address_is():
    """Found 16 Dec on the test site: "il" came from the profile's country, so every .co.il page was refused."""
    from services.agent import search_privacy
    ctx = SimpleNamespace(private_search=search_privacy.PrivateReads(), question='Find venues', language='en',
                          conversation_id=None, turn_id=None, background=False, timezone=None, now=None)
    for word in ('IL', 'Co', 'Moshe'):
        search_privacy._words(ctx.private_search, word, 'connected account')

    def held(address):
        return search_privacy.sanitize(ctx, address)[1]
    for free in ('https://www.venue.co.il/about', 'https://venue.co.il', 'venue.com', 'https://venue.co.il:443/x?y=1'):
        assert held(free) is None, free
    for private in ('https://moshe.co.il/', 'https://venue.co.il/moshe', 'https://venue.co.il/?q=il', 'https://il.venue.com/'):
        assert held(private) is not None, private


def test_an_answer_that_opens_a_window_gets_its_button():
    from services.brain.abilities import window_note
    assert window_note('Where do I change it?', answer='Open AI models and keys in Settings.')['screen'] == 'ai-models'
    assert window_note('How is work?', answer='Your work is going well, facts and usage too.') is None
