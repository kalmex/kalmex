"""City selection and Open-Meteo forecasts for the business's operating place."""
from __future__ import annotations

import asyncio
import json
from functools import lru_cache
from pathlib import Path
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

import httpx

from services import workspace_settings as settings_service
from services.locale_defaults import location_country
from services.provider_http import tls

FORECAST_URL = 'https://api.open-meteo.com/v1/forecast'
GEOCODE_URL = 'https://geocoding-api.open-meteo.com/v1/search'
FAHRENHEIT_COUNTRIES = frozenset({'US', 'BS', 'BZ', 'KY', 'PW', 'FM', 'MH', 'LR'})
FIELDS = ('temperature_2m_max', 'temperature_2m_min', 'weather_code', 'precipitation_probability_max')


@lru_cache(maxsize=1)
def _copy() -> dict:
    return json.loads(Path(__file__).with_name('region_words.json').read_text(encoding='utf-8'))


def _key(value: str) -> str:
    return ' '.join(value.casefold().replace('-', ' ').split())


def _written(query: str, country: str | None) -> tuple[str, str | None, str]:
    """A place as people write it: (the city, the country's code, else the words that say where it is). "Haifa, Israel",
    "Haifa" with the country "Israel" and "Haifa" with "IL" are one place."""
    city, _, where = str(query or '').partition(',')
    code = location_country(country)
    where = where.strip() or ('' if code else str(country or '').strip())
    return city.strip(), code or location_country(where), '' if location_country(where) else where


async def _geocode(client, query, country):
    query, country, where = _written(query, country)
    params = {'name': query, 'count': 10, 'language': 'en'}
    if country:
        params['countryCode'] = country
    response = await client.get(GEOCODE_URL, params=params)
    response.raise_for_status()
    return [p for p in response.json().get('results', [])
            if isinstance(p, dict) and location_country(p.get('country_code'))
            and (not country or p['country_code'] == country)
            and (not where or any(_key(str(p.get(k) or '')) == _key(part) for k in ('country', 'admin1')
                                  for part in where.split(',')))]


def _the_city(places, city, city_id=None):
    """The one place a person means by a city's name, or None to ask: the saved id; else, among the populated places with
    that name (or found by another spelling of it), the only one or the one at least ten times as large as the next."""
    if city_id:
        return next((p for p in places if p.get('id') == city_id), None)
    towns = [p for p in places if str(p.get('feature_code') or 'PPL').startswith('PP')]
    named = [p for p in towns if _key(str(p.get('name') or '')) == _key(city)] or towns
    ranked = sorted(named, key=lambda p: p.get('population') or 0, reverse=True)
    if len(ranked) < 2 or (ranked[0].get('population') or 0) >= 10 * max(1, ranked[1].get('population') or 0):
        return ranked[0] if ranked else None
    return None


async def _twice(read):
    """An outside service that did not answer once is asked a second time before the person hears "no data"."""
    try:
        return await read()
    except (httpx.HTTPError, asyncio.TimeoutError):
        return await read()


async def search_cities(query: str, country: str | None, *, client=None) -> list[dict]:
    if not 2 <= len(query) <= 120:
        return []

    async def search(c):
        rows = {}
        for place in await _geocode(c, query, country):
            try:
                city = settings_service.clean_city({'name': place.get('name'), 'country': place['country_code'],
                                                   'timezone': place.get('timezone'), 'id': place.get('id'),
                                                   'area': place.get('admin1')})
            except settings_service.SettingsError:
                continue
            rows[city['id']] = city
        return list(rows.values())

    try:
        if client is not None:
            return await _twice(lambda: search(client))
        async with httpx.AsyncClient(verify=tls(), timeout=5, follow_redirects=False) as c:
            return await asyncio.wait_for(_twice(lambda: search(c)), 13)
    except (httpx.HTTPError, asyncio.TimeoutError, ValueError, KeyError, TypeError):
        return []


async def forecast(city: str, country: str, timezone_name: str, *, client=None, city_id=None) -> dict:
    country = location_country(country)
    if not city.strip() or not country:
        return {'status': 'location_needed', 'required': ['region_city', 'country'], 'days': []}
    unit = 'fahrenheit' if country in FAHRENHEIT_COUNTRIES else 'celsius'

    async def fetch(c):
        place = _the_city(await _geocode(c, city, country), city, city_id)
        if place is None:
            return {'status': 'location_needed', 'required': ['region_city'], 'days': []}
        forecast_zone = place.get('timezone')
        if not settings_service.valid_zone(forecast_zone):
            forecast_zone = timezone_name
        r = await c.get(FORECAST_URL, params={'latitude': place['latitude'], 'longitude': place['longitude'],
                                              'timezone': forecast_zone, 'forecast_days': 4,
                                              'temperature_unit': unit, 'daily': ','.join(FIELDS)})
        r.raise_for_status()
        raw = r.json()
        daily, units = raw['daily'], raw['daily_units']
        dates = daily['time']
        today = datetime.now(ZoneInfo(forecast_zone)).date()
        expected = [(today + timedelta(days=i)).isoformat() for i in range(4)]
        if dates != expected or any(len(daily[f]) != 4 for f in FIELDS):
            raise ValueError('incomplete_forecast')
        if any(units[f] != ('°F' if unit == 'fahrenheit' else '°C')
               for f in ('temperature_2m_max', 'temperature_2m_min')):
            raise ValueError('wrong_forecast_units')
        days = [{'date': d, **{f: daily[f][i] for f in FIELDS}} for i, d in enumerate(dates)]
        if any(day[f] is None for day in days for f in FIELDS):
            raise ValueError('missing_forecast_value')
        return {'status': 'ok', 'location': {'city': place['name'], 'region': place.get('admin1'),
                                            'country': country, 'latitude': place['latitude'],
                                            'longitude': place['longitude']},
                'timezone': forecast_zone, 'temperature_unit': 'F' if unit == 'fahrenheit' else 'C',
                'units': units, 'days': days, 'checked_at': datetime.now(timezone.utc).isoformat(),
                'sources': [{'title': 'Open-Meteo', 'url': 'https://open-meteo.com/'}]}

    try:
        if client is not None:
            return await _twice(lambda: fetch(client))
        async with httpx.AsyncClient(verify=tls(), timeout=5, follow_redirects=False) as c:
            return await asyncio.wait_for(_twice(lambda: fetch(c)), 13)
    except (httpx.HTTPError, asyncio.TimeoutError, ValueError, KeyError, TypeError):
        return {'status': 'weather_unavailable', 'days': []}


async def _requested_city(name: str, country: str | None) -> dict | None:
    candidates = await search_cities(name, country)
    # The provider ranks results. Use its first exact match unless the caller supplied a country.
    named = _key(_written(name, country)[0])
    return next((city for city in candidates if _key(city['name']) == named), None)


async def _place(ctx, city, country, business):
    name = str(city or '').strip()
    selected = await _requested_city(name, country or None) if name else None
    if name and not selected:
        return None
    if selected and ctx:
        ctx.selected_city = selected
    return selected or getattr(business, 'region_city', None)


def _missing_city(city, question):
    if city:
        return {'status': 'location_unavailable'}
    return {'status': 'location_needed', 'question': _copy()[question]}


async def operating_place(ctx, *, city='', country=None) -> dict:
    business = ctx.business
    place = await _place(ctx, city, country, business)
    if not place:
        return _missing_city(city, 'place_question')
    return {'status': 'ok', 'city': place['name'], 'country': place['country'],
            'schedule_timezone': business.zone if business else ctx.timezone}


async def workspace_forecast(workspace_id: str, *, ctx=None, city='', country=None, business=None) -> dict:
    place = await _place(ctx, city, country, ctx.business if ctx else business)
    if not place:
        return {**_missing_city(city, 'weather_question'), 'days': []}
    return await forecast(place['name'], place['country'], place['timezone'], city_id=place['id'])
