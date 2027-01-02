import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

from services import business_context, business_profile as profile, workspace_settings
from services.registry.reads import service_details


FIXTURES = sorted((Path(__file__).parents[1] / 'data' / 'business_profiles').glob('*.json'))


def told(data) -> dict:
    """What the AI is told of a business with this profile (services/business_context.py)."""
    return business_context.build('workspace', workspace_settings.DEFAULT, saved=True, raw={'currency': 'USD'}, name='Shop',
                                  at=datetime(2026, 12, 21, tzinfo=timezone.utc), profile=data).for_block()


@pytest.mark.parametrize('path', FIXTURES, ids=lambda path: path.stem)
def test_a_whole_profile_is_valid_and_its_services_and_tone_reach_the_ai(path):
    data = json.loads(path.read_text(encoding='utf-8'))['profile']
    profile.validate(data)
    got = told(data)
    assert [s['name'] for s in got['sells']] == [s['name'] for s in data['services']]
    assert got['writing_style'] == {k: v for k, v in data['tone'].items() if v}
    private = (data.get('customers') or {}).get('typical_customer')
    assert not private or private not in json.dumps(got, ensure_ascii=False)


def test_only_what_is_filled_is_told():
    assert told({'tone': {'style': 'calm', 'address': None}})['writing_style'] == {'style': 'calm'}
    empty = told({'services': [], 'customers': {}, 'tone': {'style': None}})
    assert not {'sells', 'customers', 'writing_style'} & set(empty)


@pytest.mark.parametrize('patch', [
    {'opening': {}}, {'services': [{'name': ''}]}, {'services': [{'name': 'x' * 121}]},
    {'services': [{'name': 'x', 'description': 'x' * 501}]}, {'services': [{'name': 'x', 'price': '50'}]},
    {'services': [{'name': 'x', 'price': False}]}, {'services': [{'name': 'x', 'price': -1}]},
    {'services': [{'name': 'x', 'price': 10000001}]}, {'services': [{'name': 'x', 'price_unit': 'weekly'}]},
    {'services': [{'name': 'x', 'duration_minutes': 17}]}, {'services': [{'name': 'x'}] * 51},
    {'customers': {'kinds': ['families', 'families']}}, {'customers': {'kinds': ['unknown']}},
    {'customers': {'area': 'planet'}}, {'customers': {'typical_customer': 'x' * 301}},
    {'tone': {'style': 'unknown'}}, {'tone': {'address': 'unknown'}}, {'tone': {'sign_off': 'x' * 121}},
    {'tone': {'words_to_avoid': ['a'] * 21}}, {'tone': {'words_to_avoid': ['x' * 41]}},
    {'goals': [{'goal': 'x'}]}, {'tools': {'selected': ['Gmail']}},      # said in chat, no form
])
def test_rejects_invalid_fields(patch):
    with pytest.raises(ValueError):
        profile.validate(patch)


def test_at_every_limit_each_service_stays_whole():
    service = {'name': 'A' * 120, 'description': 'B' * 500, 'price': 10000000, 'price_unit': 'per year', 'duration_minutes': 480}
    data = {
        'services': [service] * 50,
        'customers': {'area': 'online worldwide', 'typical_customer': 'C' * 300},
        'tone': {'style': 'formal', 'address': 'first names', 'sign_off': 'D' * 120, 'words_to_avoid': ['W' * 40] * 20},
    }
    profile.validate(data)
    sells = told(data)['sells']
    assert len(sells) == 50 and all(s == sells[0] for s in sells)
    assert (sells[0]['name'], sells[0]['description'], sells[0]['price'], sells[0]['price_unit']) == ('A' * 120, 'B' * 500, '$10,000,000', 'per year')


def test_partial_services_and_empty_rows():
    data = {'services': [{}, {'price': 5}, {'name': 'Repair'}], 'tone': {'words_to_avoid': [' ', 'urgent']}}
    clean, errors = profile.prepare(data, profile.EMPTY, {})
    assert clean == {'services': [{'name': 'Repair'}], 'tone': {'words_to_avoid': ['urgent']}}
    assert errors == [dict(group='services', index=0, field='name', retained=False)]


def test_a_starting_price_and_how_it_is_charged_are_told_with_the_price():
    row = {'name': 'Studio', 'price': 10.5, 'starting_price': 'yes', 'price_unit': 'per job'}
    got = service_details(row, 'USD')
    assert (got['price'], got['starting_price'], got['price_unit']) == ('$10.50', 'yes', 'per job')
    assert 'starting_price' not in service_details({'name': 'Studio', 'price': 10.5, 'price_unit': 'per job'}, 'USD')


def test_a_service_keeps_its_own_currency():
    """Seen in use: the currency beside a price belongs to that service alone; none: the business's."""
    profile.validate({'services': [{'name': 'Consulting', 'price': 120, 'currency': 'EUR'}, {'name': 'Visit', 'currency': None}]})
    with pytest.raises(ValueError):
        profile.validate({'services': [{'name': 'Consulting', 'currency': 'shekel'}]})
    own = service_details({'name': 'Consulting', 'price': 120, 'currency': 'EUR'}, 'ILS')
    assert own['currency'] == 'EUR' and '120' in own['price'] and '\u20ac' in own['price']
    assert service_details({'name': 'Visit', 'price': 120}, 'ILS')['currency'] == 'ILS'
    assert service_details({'name': 'Visit', 'price': 120, 'currency': 'USD'}, None)['currency'] == 'USD'


def test_the_database_holds_the_same_schema():
    """The check constant in the newest database file that writes it is this schema (the database test reads it live),
    beside the two parked groups whose columns keep what was saved. The start file (supabase/baseline)
    holds what the migrations before it wrote; a published copy has only the newer ones beside it."""
    import json
    from pathlib import Path
    folder = Path(__file__).resolve().parents[3] / 'supabase'
    files = sorted([*folder.glob('baseline/*.sql'), *folder.glob('migrations/*.sql')], key=lambda f: f.name)
    last = [f for f in files if re.search(r'(?i)create (or replace )?function kalmex_private\.business_profile_schema\(',
                                          f.read_text(encoding='utf-8'))][-1]
    held = json.loads(last.read_text(encoding='utf-8').split('$schema$')[1])
    assert {k: v for k, v in held.items() if k not in ('goals', 'tools')} == profile.SCHEMA


def test_retired_customer_tags_never_reach_the_ai():
    assert told({'customers': {'area': 'city', 'kinds': ['companies']}})['customers'] == {'area': 'city'}
