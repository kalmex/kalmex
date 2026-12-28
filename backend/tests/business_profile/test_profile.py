import json
import re
from pathlib import Path

import pytest

from services import business_profile as profile
from services.usage.estimate import tokens_of


FIXTURES = sorted((Path(__file__).parents[1] / 'data' / 'business_profiles').glob('*.json'))


@pytest.mark.parametrize('path', FIXTURES, ids=lambda path: path.stem)
def test_fixture_fields_and_lean_text(monkeypatch, path):
    data = json.loads(path.read_text(encoding='utf-8'))['profile']
    profile.validate(data)
    monkeypatch.setattr(profile, '_fetch', lambda workspace, groups: {g: data[g] for g in groups})
    monkeypatch.setattr(profile, '_money_for', lambda workspace: lambda amount, code=None: f'{amount:.2f}')
    for group in data:
        assert profile.read('workspace', [group]) == {group: data[group]}
        result = profile.text_for('workspace', [group])
        assert result and tokens_of(result) < 800
        assert not any(f'{other.title()}:' in result for other in data if other != group)
    assert tokens_of(profile.text_for('workspace', list(data))) < 800


def test_unknown_field_and_partial(monkeypatch):
    monkeypatch.setattr(profile, '_fetch', lambda workspace, groups: {'tone': {'style': 'calm', 'address': None}})
    assert profile.read('workspace', ['tone.style']) == {'tone.style': 'calm'}
    assert profile.text_for('workspace', ['tone.address']) == ''
    assert profile.text_for('workspace', ['tone']) == 'Tone: Style: Calm'
    assert profile.missing('workspace', ['tone.address', 'services', 'tone.style']) == ['tone.address', 'services']
    with pytest.raises(ValueError):
        profile.read('workspace', ['*'])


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


def test_at_every_limit_keeps_whole_items(monkeypatch):
    service = {'name': 'A' * 120, 'description': 'B' * 500, 'price': 10000000, 'price_unit': 'per year', 'duration_minutes': 480}
    data = {
        'services': [service] * 50,
        'customers': {'area': 'online worldwide', 'typical_customer': 'C' * 300},
        'tone': {'style': 'formal', 'address': 'first names', 'sign_off': 'D' * 120, 'words_to_avoid': ['W' * 40] * 20},
    }
    profile.validate(data)
    monkeypatch.setattr(profile, '_fetch', lambda workspace, groups: {g: data[g] for g in groups})
    monkeypatch.setattr(profile, '_money_for', lambda workspace: lambda amount, code=None: f'{amount:.2f}')
    full_item = profile.text_for('workspace', ['services'], max_tokens=250)
    assert full_item.endswith('per year')
    assert len(full_item.splitlines()) == 1
    assert profile.text_for('workspace', ['services'], max_tokens=10) == ''
    combined = profile.text_for('workspace', list(data))
    assert 0 < tokens_of(combined) < 800
    assert all(line.endswith('per year') for line in combined.splitlines() if line.startswith('Service:'))


def test_partial_services_and_empty_rows():
    data = {'services': [{}, {'price': 5}, {'name': 'Repair'}], 'tone': {'words_to_avoid': [' ', 'urgent']}}
    clean, errors = profile.prepare(data, profile.EMPTY, {})
    assert clean == {'services': [{'name': 'Repair'}], 'tone': {'words_to_avoid': ['urgent']}}
    assert errors == [dict(group='services', index=0, field='name', retained=False)]


def test_only_current_duration_is_read(monkeypatch):
    monkeypatch.setattr(profile, '_money_for', lambda _: lambda amount, code=None: str(amount))
    row = {'name': 'Studio', 'price': 10.5, 'starting_price': 'yes', 'duration_minutes': 45,
           'job_time': 3, 'job_unit': 'days'}
    def line(unit):
        return next(profile._lines({'services': [{**row, 'price_unit': unit}]}, 'workspace'))
    assert 'from 10.5 per job | usually 3 days' in line('per job')
    assert '45 min' in line('per session')
    for unit in ('per hour', 'per year', 'per month', 'per item'):
        assert '45 min' not in line(unit) and '3 days' not in line(unit)


def test_a_service_keeps_its_own_currency():
    """Owner, 16 Dec: the currency beside a price belongs to that service alone; none: the business's."""
    from services.registry.reads import service_details
    profile.validate({'services': [{'name': 'Consulting', 'price': 120, 'currency': 'EUR'}, {'name': 'Visit', 'currency': None}]})
    with pytest.raises(ValueError):
        profile.validate({'services': [{'name': 'Consulting', 'currency': 'shekel'}]})
    own = service_details({'name': 'Consulting', 'price': 120, 'currency': 'EUR'}, 'ILS')
    assert own['currency'] == 'EUR' and '120' in own['price'] and '\u20ac' in own['price']
    assert service_details({'name': 'Visit', 'price': 120}, 'ILS')['currency'] == 'ILS'
    assert service_details({'name': 'Visit', 'price': 120, 'currency': 'USD'}, None)['currency'] == 'USD'


def test_the_database_holds_the_same_schema():
    """The check constant in the newest database file that writes it is this schema (the database test reads it live),
    beside the two parked groups whose columns keep what was saved (docs/PARKED.md). The start file (supabase/baseline)
    holds what the migrations before it wrote; a published copy has only the newer ones beside it."""
    import json
    from pathlib import Path
    folder = Path(__file__).resolve().parents[3] / 'supabase'
    files = sorted([*folder.glob('baseline/*.sql'), *folder.glob('migrations/*.sql')], key=lambda f: f.name)
    last = [f for f in files if re.search(r'(?i)create (or replace )?function kalmex_private\.business_profile_schema\(',
                                          f.read_text(encoding='utf-8'))][-1]
    held = json.loads(last.read_text(encoding='utf-8').split('$schema$')[1])
    assert {k: v for k, v in held.items() if k not in ('goals', 'tools')} == profile.SCHEMA


def test_retired_customer_tags_never_reach_profile_text(monkeypatch):
    monkeypatch.setattr(profile, '_fetch', lambda *_: {'customers': {'area': 'city', 'kinds': ['companies']}})
    assert profile.text_for('workspace', ['customers']) == 'Customers: Area: city'
    assert 'customers.kinds' not in profile.FIELDS
