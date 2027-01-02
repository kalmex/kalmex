"""The registered details of a business (its legal name, its whole address, its phone) are read when something asks for them, as
the page that opens its own place or number does (services/mind/open_places.py), and never stand in what every answer is told."""
import pytest

from services import business_context
from tests.test_business_read import Client, ISRAEL, WS_IL


ADDRESS = {'street': '47 Cypress Road', 'unit': 'Suite B', 'city': 'Portland', 'region': 'OR',
           'postal_code': '97205', 'country': 'US'}
ROW = {**ISRAEL, 'address': ADDRESS}
PRIVATE = (ROW['business']['legal_name'], ADDRESS['street'], ROW['business']['phone'])


def registered(client):
    return business_context.read(client, WS_IL).registered


@pytest.mark.parametrize('missing', ['legal_name', 'phone'])
def test_a_registered_detail_nobody_set_is_empty_and_the_others_stand(missing):
    basics = dict(ROW['business'])
    del basics[missing]
    got = registered(Client([{**ROW, 'business': basics, 'address': {'city': 'Boston', 'country': 'US'}}]))
    assert got[missing] is None
    assert got['address'] == {'street': None, 'unit': None, 'city': 'Boston', 'region': None, 'postal_code': None, 'country': 'US'}
    other = 'phone' if missing == 'legal_name' else 'legal_name'
    assert got[other] == basics[other]


def test_unreadable_or_invisible_settings_never_supply_registered_details():
    assert not registered(Client(error=RuntimeError('offline')))
    assert registered(Client([ROW], allowed=set())) == {'legal_name': None, 'address': None, 'phone': None}


def test_an_address_kept_as_one_line_is_read_by_the_settings_parser():
    got = registered(Client([ISRAEL]))
    assert got['address']['street'] == ISRAEL['business']['address'] and got['address']['city'] is None


def test_all_of_them_as_they_are_saved():
    assert registered(Client([ROW])) == {'legal_name': PRIVATE[0], 'address': ADDRESS, 'phone': PRIVATE[2]}


def test_saving_registered_details_leaves_the_everyday_block_byte_identical():
    public = {k: v for k, v in ROW['business'].items() if k not in ('address', 'legal_name', 'phone')}
    before = business_context.read(Client([{**ROW, 'business': public, 'address': None}]), WS_IL)
    after = business_context.read(Client([ROW]), WS_IL)
    assert before.block().encode() == after.block().encode()
    assert not [value for value in PRIVATE if value in after.block()]
