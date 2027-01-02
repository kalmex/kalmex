from dataclasses import replace
from types import SimpleNamespace

import pytest

from services import business_context, workspace_settings
from services.agent import weather
from services.mind import context as chat, tools
from services.tenancy import workspace_context


REGION = {'name': 'Mumbai', 'country': 'IN', 'timezone': 'Asia/Kolkata', 'id': 1}
ADDRESS = {'city': 'Netanya', 'country': 'IL'}
PARIS = {'name': 'Paris', 'country': 'FR', 'timezone': 'Europe/Paris', 'id': 2}
PARIS_TX = {'name': 'Paris', 'country': 'US', 'timezone': 'America/Chicago', 'id': 3}


@pytest.fixture
def world(monkeypatch):
    state = {
        'settings': workspace_settings.Settings(workspace_id='shop', country='IN', timezone='Asia/Kolkata',
                                                 address=ADDRESS, region_city=REGION),
        'forecasts': [],
    }

    def update(ws, changes, person, **_):
        assert (ws, person) == ('shop', 'person')
        state['settings'] = replace(state['settings'], **changes)
        return state['settings']

    async def forecast(city, country, zone, **_):
        assert city and country
        state['forecasts'].append((city, country, zone))
        return {'status': 'ok', 'location': {'city': city, 'country': country}, 'days': [{'date': '2026-11-19'}]}

    async def search(query, country, **_):
        if query == 'Unlisted Test City':
            return []
        assert query in ('Mumbai', 'Paris')
        candidates = [REGION] if query == 'Mumbai' else [PARIS, PARIS_TX]
        return [city for city in candidates if not country or city['country'] == country]

    def business(client, workspace_id):
        settings = state['settings']
        return business_context.BusinessContext(workspace_id, business_context._utcnow(), saved=True,
                                                region_city=settings.region_city, country=settings.country,
                                                time_zone=settings.timezone)

    monkeypatch.setattr(business_context, 'read', business)
    monkeypatch.setattr(workspace_settings, 'update', update)
    monkeypatch.setattr(weather, 'forecast', forecast)
    monkeypatch.setattr(weather, 'search_cities', search)
    return state


async def look(**args):
    """The chat's own weather tool, with the business as this message reads it."""
    return await tools.run('get_weather', args, chat.Ctx('shop', 'person', 'chat', client=SimpleNamespace(), business=business_context.read(None, 'shop')))


@pytest.mark.asyncio
async def test_weather_uses_region_silently_and_named_city_for_one_answer(world):
    with workspace_context('shop', 'owner', 'person'):
        first = await look()
        assert first['location']['city'] == 'Mumbai' and 'notice' not in first and 'question' not in first
        named = await look(city='Paris')
        assert named['location'] == {'city': 'Paris', 'country': 'FR'}
        assert 'question' not in named
        specific = await look(city='Paris', country='US')
        assert specific['location'] == {'city': 'Paris', 'country': 'US'}
        assert (await look())['location']['city'] == 'Mumbai'
    assert world['settings'].region_city == REGION
    assert world['settings'].timezone == 'Asia/Kolkata'
    assert world['forecasts'][:3] == [('Mumbai', 'IN', 'Asia/Kolkata'), ('Paris', 'FR', 'Europe/Paris'),
                                     ('Paris', 'US', 'America/Chicago')]


@pytest.mark.asyncio
async def test_city_needed_then_answers_and_a_look_at_the_weather_never_saves_it(world):
    world['settings'] = replace(world['settings'], region_city=None)
    with workspace_context('shop', 'owner', 'person'):
        needed = await look()
        assert needed['question'] == 'Which city should I use for the weather?'
        assert world['forecasts'] == []
        result = await look(city='Mumbai')
        assert result['location']['city'] == 'Mumbai' and 'question' not in result
        assert world['settings'].region_city is None
        again = await look(city='Mumbai', save_city=True)           # an argument of older days, from an AI that was told so by a mail
        assert again['status'] == 'ok' and 'city_saved' not in again and world['settings'].region_city is None


def test_city_sets_country_and_zone_together():
    previous = {'timezone': 'Europe/Berlin', 'country': 'DE'}
    chosen = workspace_settings.region_changes({'region_city': REGION}, previous)
    assert (chosen['region_city'], chosen['country'], chosen['timezone']) == (REGION, 'IN', 'Asia/Kolkata')
    assert workspace_settings.region_changes({'country': 'AE'}, {'country': 'IN', 'region_city': REGION})['region_city'] is None


def test_city_zone_must_belong_to_its_country():
    assert workspace_settings.clean_city(REGION) == REGION
    assert workspace_settings.clean_city({**REGION, 'timezone': 'Asia/Calcutta'})['timezone'] == 'Asia/Calcutta'
    with pytest.raises(workspace_settings.SettingsError, match='region_city'):
        workspace_settings.clean_city({**REGION, 'timezone': 'America/Lima'})


@pytest.mark.asyncio
async def test_unknown_named_city_does_not_forecast_the_saved_region(world):
    with workspace_context('shop', 'owner', 'person'):
        result = await look(city='Unlisted Test City')
    assert result == {'status': 'location_unavailable', 'days': []}
    assert world['forecasts'] == []
    assert world['settings'].region_city == REGION
