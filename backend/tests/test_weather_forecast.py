"""Four days in local time and country units, never a guessed location."""
import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from services.agent.weather import forecast

BUSINESSES = [('New York', 'US', 'America/New_York', 'F'),
              ('Tel Aviv', 'IL', 'Asia/Jerusalem', 'C'),
              ('Sao Paulo', 'BR', 'America/Sao_Paulo', 'C'),
              ('Mumbai', 'IN', 'Asia/Kolkata', 'C'),
              ('Sydney', 'AU', 'Australia/Sydney', 'C')]


@pytest.mark.parametrize('city,country,zone,unit', BUSINESSES)
def test_four_days_country_units_and_source(city, country, zone, unit):
    def respond(req):
        if 'geocoding' in req.url.host:
            assert req.url.params['countryCode'] == country
            return httpx.Response(200, json={'results': [{'name': city, 'country_code': country,
                                                         'latitude': 1, 'longitude': 2}]})
        assert req.url.params['forecast_days'] == '4' and req.url.params['timezone'] == zone
        assert req.url.params['temperature_unit'] == ('fahrenheit' if unit == 'F' else 'celsius')
        today = datetime.now(ZoneInfo(zone)).date()
        return httpx.Response(200, json={'daily': {
            'time': [(today + timedelta(days=i)).isoformat() for i in range(4)],
            'temperature_2m_max': [25]*4, 'temperature_2m_min': [15]*4,
            'weather_code': [1]*4, 'precipitation_probability_max': [10]*4},
            'daily_units': {'temperature_2m_max': '°'+unit, 'temperature_2m_min': '°'+unit}})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as c:
            return await forecast(city, country, zone, client=c)
    result = asyncio.run(run())
    assert result['status'] == 'ok' and result['temperature_unit'] == unit
    assert result['location']['city'] == city
    assert len(result['days']) == 4 and result['sources'][0]['url'] == 'https://open-meteo.com/'


def test_no_location_makes_no_request():
    assert asyncio.run(forecast('', 'US', 'UTC'))['status'] == 'location_needed'
    assert asyncio.run(forecast('Paris', '', 'UTC'))['status'] == 'location_needed'


def test_unknown_city_does_not_fall_back():
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, json={}))) as c:
            return await forecast('Unknown place', 'US', 'UTC', client=c)
    assert asyncio.run(run())['status'] == 'location_needed'


def test_weather_does_not_infer_the_city_from_an_address_or_zone(monkeypatch):
    from services import workspace_settings
    from services.agent import weather

    async def forbidden(*args, **kwargs):
        pytest.fail('weather requires a known city')

    saved = workspace_settings.Settings(country='IL', timezone='Asia/Jerusalem',
                                        address={'city': 'Sample Town', 'country': 'IL'})
    from services import business_context
    business = business_context.build('ws-1', saved, saved=True, raw={'country': 'IL'}, name=None,
                                      at=business_context._utcnow())
    monkeypatch.setattr(weather, 'forecast', forbidden)
    assert asyncio.run(weather.workspace_forecast('ws-1', business=business))['status'] == 'location_needed'


def test_the_clearly_largest_city_of_a_name_is_meant_and_two_alike_are_asked():
    """Seen on 14 Dec: Berlin and New York had no forecast, because more than one place has the name. Plant: only a single match."""
    from services.agent.weather import _the_city
    town = lambda name, size, code='PPL', key=None: {'name': name, 'population': size, 'feature_code': code, 'id': key}
    berlin = town('Berlin', 3426354, 'PPLC', 1)
    assert _the_city([town('Berlin', None, 'PPL', 2), berlin, town('Berlin Brandenburg', None, 'AIRP', 3)], 'berlin') is berlin
    assert _the_city([town('Springfield', 169176), town('Springfield', 155929)], 'Springfield') is None
    assert _the_city([town('Beer-Sheva', None, 'AIRP')], 'Beer Sheva') is None
    assert _the_city([town('Munich', 1260391)], 'München')['name'] == 'Munich'
    assert _the_city([berlin, town('Berlin', 300, 'PPL', 2)], 'Berlin', 2)['population'] == 300


def test_a_weather_service_that_did_not_answer_once_is_asked_again():
    import asyncio
    import httpx
    from services.agent.weather import _twice
    asks = []

    async def read(fails):
        asks.append(1)
        if len(asks) <= fails:
            raise httpx.ReadTimeout('no answer')
        return 'forecast'
    assert asyncio.run(_twice(lambda: read(1))) == 'forecast' and len(asks) == 2
    asks.clear()
    with pytest.raises(httpx.ReadTimeout):
        asyncio.run(_twice(lambda: read(5)))
    assert len(asks) == 2


def test_a_place_is_one_place_however_it_is_written():
    """Seen on 14 Dec: "Haifa, Israel" was "no data". Plant: send the text to the service as it is."""
    from services.agent.weather import _written
    assert _written('Haifa', 'IL') == _written('Haifa, IL', None) == ('Haifa', 'IL', '')
    assert _written('Haifa, Israel', None) == _written('Haifa', 'Israel') == ('Haifa', None, 'Israel')
    assert _written('Paris, Texas', 'US') == ('Paris', 'US', 'Texas')
    assert _written('Haifa', None) == ('Haifa', None, '')
