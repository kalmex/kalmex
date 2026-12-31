"""The business's postal address, structured, for every country (Settings > Business profile).

Stored in workspace_settings.address as one JSON object with fixed keys (FIELDS); the business basics keep a
formatted one-line copy in business['address'] for every place that prints it (one_line()). Each country
writes its address its own way: FORMATS holds the main markets (which region word it uses, if any, whether
the postal code comes before the city, what the postal code is called); every other country gets DEFAULT.
The web app holds the same table (frontend/src/shell/workspace/addresses.js); a test keeps them equal.

    clean(raw)                      -> {key: trimmed text}; raises AddressError naming the field
    one_line(address)               -> '1 Main St, Apt 4, Springfield, IL 62701, United States'
    from_line(business, country)    -> the structured address of a business that saved its address as one line
"""
from __future__ import annotations

import re

from services import locale_defaults as defaults

# key: the most characters it may hold
FIELDS = {'street': 200, 'unit': 100, 'city': 120, 'region': 120, 'postal_code': 20, 'country': 2}

# region: the word for the part of the country ('state', 'province', 'region'), None when the country uses none;
# postal_first: the postal code goes before the city; postal: what the postal code is called ('postal' or 'zip')
DEFAULT = {'region': None, 'postal_first': False, 'postal': 'postal'}
FORMATS = {
    'US': {'region': 'state', 'postal_first': False, 'postal': 'zip'},
    'CA': {'region': 'province', 'postal_first': False, 'postal': 'postal'},
    'BR': {'region': 'state', 'postal_first': False, 'postal': 'postal'},
    'IN': {'region': 'state', 'postal_first': False, 'postal': 'postal'},
    'MX': {'region': 'state', 'postal_first': True, 'postal': 'postal'},
    'AU': {'region': 'state', 'postal_first': False, 'postal': 'postal'},
    **{c: {'region': None, 'postal_first': True, 'postal': 'postal'} for c in
       ('IL', 'DE', 'FR', 'ES', 'IT', 'NL', 'BE', 'AT', 'CH', 'SE', 'NO', 'DK', 'FI', 'PL', 'PT', 'CZ')},
    **{c: {'region': None, 'postal_first': False, 'postal': 'postal'} for c in ('GB', 'IE', 'NZ', 'SG', 'ZA', 'AE')},
}

# country names for the printed line: the defaults table (services/locale_defaults.py ADDRESS_COUNTRY_NAMES)
NAMES = defaults.ADDRESS_COUNTRY_NAMES


class AddressError(ValueError):
    pass


def format_of(country) -> dict:
    return FORMATS.get(str(country or '').upper(), DEFAULT)


def clean(raw) -> dict:
    """The address to store: only the fixed keys, each trimmed text; empty keys are left out. City and
    country are needed only once anything is filled in; a postal code is kept as written (trimmed)."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise AddressError('address: an object of text fields')
    out = {}
    for key, value in raw.items():
        if key not in FIELDS:
            raise AddressError(f'address.{key}: not an address field')
        text = '' if value is None else re.sub(r'\s+', ' ', str(value)).strip()
        if len(text) > FIELDS[key]:
            raise AddressError(f'address.{key}: at most {FIELDS[key]} characters')
        if text:
            out[key] = text
    if 'country' in out:
        out['country'] = out['country'].upper()
        if defaults.location_country(out['country']) is None:
            raise AddressError('address.country: choose a country from the list')
    if out and not out.get('city'):
        raise AddressError('address.city: needed with an address')
    if out and not out.get('country'):
        raise AddressError('address.country: needed with an address')
    if out.get('region') and not format_of(out.get('country'))['region']:
        out.pop('region')     # a country without regions keeps none (one picked before the country changed)
    return out


def read(value) -> dict:
    """A stored address, as saved (unknown keys and non-text values dropped)."""
    if not isinstance(value, dict):
        return {}
    out = {k: v.strip() for k, v in value.items() if k in FIELDS and isinstance(v, str) and v.strip()}
    country = defaults.location_country(out.pop('country', None))
    if country:
        out['country'] = country
    return out


def from_line(business: dict, country=None) -> dict:
    """A business saved with one address line (and maybe a city): the line becomes the street, nothing lost."""
    business = business or {}
    out = {}
    if str(business.get('address') or '').strip():
        out['street'] = str(business['address']).strip()
    if str(business.get('city') or '').strip():
        out['city'] = str(business['city']).strip()
    code = defaults.location_country(country)
    if out and code:
        out['country'] = code
    return out


def one_line(address: dict) -> str:
    """The address on one line, in its country's order, for the places that print it."""
    a = read(address)
    if not a:
        return ''
    f = format_of(a.get('country'))
    city, postal, region = a.get('city', ''), a.get('postal_code', ''), a.get('region', '') if f['region'] else ''
    if f['postal_first']:
        place = ' '.join(x for x in (postal, city) if x)
        if region:
            place = ', '.join(x for x in (place, region) if x)
    else:
        tail = ' '.join(x for x in (region, postal) if x)
        place = ', '.join(x for x in (city, tail) if x) if region else ' '.join(x for x in (city, postal) if x)
    country = a.get('country')
    return ', '.join(x for x in (a.get('street'), a.get('unit'), place, NAMES.get(country, country) if country else '') if x)
