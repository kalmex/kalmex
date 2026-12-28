import json
import re
from pathlib import Path
from datetime import datetime, timezone
from hashlib import sha256
from importlib.resources import files
from types import SimpleNamespace

import pytest

from routers import account_security
from services import account_security as security, addresses, geo, locale_defaults as defaults, workspace_settings as settings
from services.agent.weather import forecast
from services.agent.evidence import zones
from services.metrics_catalog import bounds


@pytest.mark.parametrize(('country', 'expected'), [
    ('IL', 'sunday'), ('DE', 'monday'), ('US', 'sunday'), ('AE', 'monday'),
    ('MV', 'friday'), ('IN', 'sunday'), ('SA', 'sunday'), ('AF', 'saturday'),
])
def test_new_business_uses_the_country_calendar(country, expected):
    assert settings.starting_settings({'country': country}) == ({'country': country, 'week_start': expected}, [])
    wrong = 'monday' if expected != 'monday' else 'sunday'
    assert settings.starting_settings({'country': country, 'week_start': wrong}) == (
        {'country': country, 'week_start': expected}, ['week_start'])


def test_countries_are_the_product_snapshot(monkeypatch):
    served = settings.options()['countries']
    assert served == sorted(defaults.COUNTRY_CODES)
    assert len(served) == 248
    assert sha256(' '.join(served).encode()).hexdigest() == '13cb6c30f559df3a49bb8bedbd3e0b39a2a3842a69441acc87091496cbe5f4cf'
    monkeypatch.setattr('importlib.resources.files', lambda package: pytest.fail('country choices depend on a package'))
    assert settings.known_countries() == frozenset(served)
    for code in served:
        assert settings.clean_changes({'country': code}) == {'country': code}


@pytest.mark.parametrize(('stored', 'value'), [(None, 'sunday'), (False, 'sunday'), (True, 'monday')])
def test_country_changes_follow_the_calendar_until_a_manual_choice(stored, value):
    row = {'country': 'DE', 'week_start': 'monday', 'week_start_manual': stored}
    assert settings.region_changes({'country': 'IL'}, row).get('week_start', row['week_start']) == (
        value)
    assert settings.region_changes({'country': 'IL', 'week_start': 'friday'}, row) == {
        'country': 'IL', 'week_start': 'friday', 'week_start_manual': True}


@pytest.mark.asyncio
async def test_unlisted_country_is_omitted_everywhere(monkeypatch, tmp_path):
    forbidden = 'PS'
    source = (files('tzdata') / 'zoneinfo' / 'iso3166.tab').read_text(encoding='utf-8')
    original = dict(line.split('\t', 1) for line in source.splitlines() if line and not line.startswith('#'))
    assert forbidden not in settings.options()['countries']

    for code in (forbidden, 'ZZ'):
        zone = 'Asia/Gaza'
        assert settings.starting_settings({'country': code, 'timezone': zone}) == ({'timezone': zone}, ['country'])
        with pytest.raises(settings.SettingsError):
            settings.clean_changes({'country': code})
        assert settings.from_row('test', {'country': code}).country is None
        assert not addresses.read({'country': code})
        assert addresses.one_line({'city': 'Sample City', 'country': code}) == 'Sample City'
        assert security._country_name(code) == ''
        assert (await forecast('Sample City', code, zone, client=object()))['status'] == 'location_needed'
        assert not defaults.location_country(code)
        assert code not in zones._countries()[0]

    assert 'Gaza' in zones.places()
    assert original[forbidden] not in zones.places()
    geo_file = tmp_path / 'geo.csv'
    geo_file.write_text(f'203.0.113.1,203.0.113.1,{forbidden}\n', encoding='utf-8')
    monkeypatch.setenv('KALMEX_GEOIP_CSV', str(geo_file))
    assert geo.country_of('203.0.113.1') is None

    async def rpc(*args):
        return [{'id': 'fake', 'created_at': None, 'last_seen': None, 'country': forbidden}]

    monkeypatch.setattr(account_security, '_rpc', rpc)
    history = await account_security.sign_ins(limit=20, offset=0, who=SimpleNamespace(aal='aal2'))
    assert history['sign_ins'][0]['country'] is None


def test_friday_boundary():
    now = datetime(2026, 11, 21, 12, tzinfo=timezone.utc)
    assert bounds(now, 'UTC', 'week', 4) == (
        datetime(2026, 11, 20, tzinfo=timezone.utc), datetime(2026, 11, 27, tzinfo=timezone.utc))


def test_week_catalog_matches_pinned_cldr():
    reference = json.loads(Path(__file__).with_name('region_cldr48.json').read_text(encoding='utf-8'))
    assert settings.options()['country_week_starts'] == reference['countries']
    assert {code: defaults.week_start(code) for code in defaults.COUNTRY_CODES} == reference['countries']


def test_zone_country_names_filter_independently(monkeypatch):
    rows = {'zone.tab': [['ZZ', '0', 'Asia/Hebron'], ['DE', '0', 'Europe/Berlin']],
            'iso3166.tab': [['ZZ', 'Outside catalog'], ['DE', 'Germany']]}
    zones._countries.cache_clear()
    monkeypatch.setattr(zones, '_tab', rows.__getitem__)
    try:
        by_zone, names = zones._countries()
        assert by_zone == {'DE': ['Europe/Berlin']}
        assert names == {'DE': ['Germany']}
    finally:
        zones._countries.cache_clear()

def test_new_currency_options_have_display_names_and_signs():
    currencies = {row['code']: row for row in settings.options()['currencies']}
    for code, sign in {'SLE': 'Le', 'XCG': 'Cg', 'ZWG': 'ZiG'}.items():
        assert currencies[code]['name'] and currencies[code]['name'] != code
        assert currencies[code]['sign'] == sign


@pytest.mark.needs_source('supabase/migrations/20261122130500_region_week_backfill.sql')
def test_backfill_sql_week_table_matches_the_runtime_for_every_country():
    path = Path(__file__).resolve().parents[2] / 'supabase/migrations/20261122130500_region_week_backfill.sql'
    sql = path.read_text(encoding='utf-8')
    case, = re.findall(r"set week_start = case\s+(.*?)\bend\s*,", sql, re.DOTALL)
    rules = re.findall(r"when country in \(([^)]*)\) then '([a-z]+)'", case)
    backfill = {}
    for countries, day in rules:
        for country in re.findall(r"'([A-Z]{2})'", countries):
            assert country not in backfill
            backfill[country] = day
    fallback, = re.findall(r"else '([a-z]+)'", case)
    assert backfill == defaults.FIRST_DAY
    assert {code: backfill.get(code, fallback) for code in defaults.COUNTRY_CODES} == {
        code: defaults.week_start(code) for code in defaults.COUNTRY_CODES
    }


def test_dialing_codes_match_exactly_the_region_picker():
    from services.phones import international, PhoneError
    options = settings.options()
    codes = options['dialing_codes']
    assert sorted(codes) == options['countries']
    assert all(re.fullmatch(r'\+[1-9]\d{0,2}', value) for value in codes.values())
    assert codes['US'] == codes['CA'] == '+1'
    for number in ('025550100', '25550100', '+972 2 555 0100'):
        assert international(number, 'IL', 60) == '+97225550100'
    assert international('025550100 x12', 'IL', 60) == international('+97225550100 ext 12', 'CA', 60)
    assert international('+1 416 555 0101', 'IL', 40) == '+14165550101'
    with pytest.raises(PhoneError, match='country'):
        international('025550100', None, 60)
    with pytest.raises(PhoneError, match='digits'):
        international('call 123', 'IL', 60)
