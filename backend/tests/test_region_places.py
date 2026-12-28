from dataclasses import replace

import pytest

from services import business_context, workspace_settings
from services.agent import tool_context, weather
from services.agent.connectors import LiveConnectors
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


def context():
    # a turn's context from the one builder, with the person's database client (no tool runs without one)
    return tool_context.build('shop', 'person', 'chat', client=object(), turn_id='turn',
                              business=business_context.read(None, 'shop'))


@pytest.mark.asyncio
async def test_weather_uses_region_silently_and_named_city_for_one_answer(world):
    connector = LiveConnectors()
    with workspace_context('shop', 'owner', 'person'):
        first = await connector.call('get_weather', {}, context())
        assert first['location']['city'] == 'Mumbai' and 'notice' not in first and 'question' not in first
        named = await connector.call('get_weather', {'city': 'Paris'}, context())
        assert named['location'] == {'city': 'Paris', 'country': 'FR'}
        assert 'question' not in named
        specific = await connector.call('get_weather', {'city': 'Paris', 'country': 'US'}, context())
        assert specific['location'] == {'city': 'Paris', 'country': 'US'}
        assert (await connector.call('get_weather', {}, context()))['location']['city'] == 'Mumbai'
        place = await connector.call('get_local_place', {}, context())
        assert (place['city'], place['schedule_timezone']) == ('Mumbai', 'Asia/Kolkata')
    assert world['settings'].region_city == REGION
    assert world['settings'].timezone == 'Asia/Kolkata'
    assert world['forecasts'][:3] == [('Mumbai', 'IN', 'Asia/Kolkata'), ('Paris', 'FR', 'Europe/Paris'),
                                     ('Paris', 'US', 'America/Chicago')]


@pytest.mark.asyncio
async def test_city_needed_then_answers_and_a_look_at_the_weather_never_saves_it(world):
    world['settings'] = replace(world['settings'], region_city=None)
    connector = LiveConnectors()
    with workspace_context('shop', 'owner', 'person'):
        needed = await connector.call('get_weather', {}, context())
        assert needed['question'] == 'Which city should I use for the weather?'
        assert world['forecasts'] == []
        given = context()
        result = await connector.call('get_weather', {'city': 'Mumbai'}, given)
        assert result['location']['city'] == 'Mumbai' and 'question' not in result
        assert world['settings'].region_city is None
        for tool in ('get_weather', 'get_local_place'):             # an argument of older days, from an AI that was told so by a mail
            again = await connector.call(tool, {'city': 'Mumbai', 'save_city': True}, context())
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
    connector = LiveConnectors()
    with workspace_context('shop', 'owner', 'person'):
        result = await connector.call('get_weather', {'city': 'Unlisted Test City'}, context())
    assert result == {'status': 'location_unavailable', 'days': []}
    assert world['forecasts'] == []
    assert world['settings'].region_city == REGION
