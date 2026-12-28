"""The structured business address (services/addresses.py): cleaning, the one-line copy per country, the old
single line, and the format table the web app holds too (frontend/src/shell/workspace/addresses.js)."""
import json
import re
from pathlib import Path

import pytest

from services import addresses
from services.workspace_settings import SettingsError, clean_changes, from_row

ROOT = Path(__file__).resolve().parents[2]


def test_clean_keeps_fixed_keys_trimmed():
    got = addresses.clean({'street': '  1  Main   St ', 'unit': '', 'city': 'Austin', 'region': 'TX', 'postal_code': ' 78701 ', 'country': 'us'})
    assert got == {'street': '1 Main St', 'city': 'Austin', 'region': 'TX', 'postal_code': '78701', 'country': 'US'}
    assert addresses.clean(None) == {} and addresses.clean({'street': ' ', 'country': ''}) == {}


@pytest.mark.parametrize('raw, field', [
    ({'street': 'x', 'country': 'US'}, 'address.city'),
    ({'street': 'x', 'city': 'Austin'}, 'address.country'),
    ({'postal_code': '1', 'city': 'A', 'country': 'USA'}, 'address.country'),
    ({'city': 'A', 'country': 'ZZ'}, 'address.country'),
    ({'city': 'A', 'country': 'US', 'floor': '2'}, 'address.floor'),
    ({'city': 'A' * 121, 'country': 'US'}, 'address.city'),
    ('1 Main St', 'address'),
])
def test_clean_refuses(raw, field):
    with pytest.raises(addresses.AddressError, match=re.escape(field)):
        addresses.clean(raw)
    with pytest.raises(SettingsError, match=re.escape(field)):
        clean_changes({'address': raw})


def test_no_postal_code_format_and_regions_only_where_used():
    assert addresses.clean({'city': 'Leeds', 'postal_code': 'LS1 4AP', 'country': 'GB', 'region': 'Yorkshire'}) == \
        {'city': 'Leeds', 'postal_code': 'LS1 4AP', 'country': 'GB'}
    assert addresses.clean({'city': 'X', 'postal_code': 'anything 12', 'country': 'KE'})['postal_code'] == 'anything 12'


@pytest.mark.parametrize('address, line', [
    ({'street': '1 Main St', 'unit': 'Apt 4', 'city': 'Springfield', 'region': 'IL', 'postal_code': '62701', 'country': 'US'},
     '1 Main St, Apt 4, Springfield, IL 62701, United States'),
    ({'street': 'Herzl 10', 'city': 'Tel Aviv', 'postal_code': '6100000', 'country': 'IL'}, 'Herzl 10, 6100000 Tel Aviv, Israel'),
    ({'street': '10 Downing St', 'city': 'London', 'postal_code': 'SW1A 2AA', 'country': 'GB'}, '10 Downing St, London SW1A 2AA, United Kingdom'),
    ({'street': 'Av. Reforma 1', 'city': 'Ciudad de Mexico', 'region': 'CDMX', 'postal_code': '06600', 'country': 'MX'},
     'Av. Reforma 1, 06600 Ciudad de Mexico, CDMX, Mexico'),
    ({'city': 'Nairobi', 'country': 'KE'}, 'Nairobi, KE'),
    ({}, ''),
])
def test_one_line_follows_the_country(address, line):
    assert addresses.one_line(address) == line


def test_an_old_single_line_is_the_street():
    s = from_row('w', {'country': 'US', 'business': {'address': '12 Harbor Rd', 'city': 'Boston'}})
    assert s.address == {'street': '12 Harbor Rd', 'city': 'Boston', 'country': 'US'}
    assert s.public()['address'] == s.address and s.city == 'Boston'
    s = from_row('w', {'business': {'address': 'old'}, 'address': {'street': 'new', 'city': 'C', 'country': 'DE', 'x': 1}})
    assert s.address == {'street': 'new', 'city': 'C', 'country': 'DE'}


def test_the_web_app_holds_the_same_format_table():
    src = (ROOT / 'frontend' / 'src' / 'shell' / 'workspace' / 'addresses.js').read_text(encoding='utf-8')
    table = json.loads(re.search(r'// FORMATS-START\n(.*?)\n// FORMATS-END', src, re.S).group(1).split('=', 1)[1].strip().rstrip(';'))
    assert table['default'] == addresses.DEFAULT
    assert table['formats'] == addresses.FORMATS
    assert table['fields'] == addresses.FIELDS
