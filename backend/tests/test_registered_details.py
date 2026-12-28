"""Business details stay private until explicitly requested."""
import asyncio
import pytest

from services import business_context
from services.agent import connectors
from tests.test_business_read import Client, ISRAEL, WS_IL


ADDRESS = {'street': '47 Cypress Road', 'unit': 'Suite B', 'city': 'Portland', 'region': 'OR',
           'postal_code': '97205', 'country': 'US'}
ROW = {**ISRAEL, 'address': ADDRESS}
PRIVATE = (ROW['business']['legal_name'], ADDRESS['street'], ROW['business']['phone'])
TOOL = 'get_business_profile'


def read_registered(client, business=None, **args):
    if business is None:
        business = business_context.read(client, WS_IL)
    ctx = connectors.ToolContext(WS_IL, 'person-1', 'chat-br', client=client, business=business)
    return asyncio.run(connectors.LIVE.call(TOOL, args, ctx))


@pytest.mark.parametrize('missing', ['legal_name', 'phone'])
def test_unset_registered_fact_is_null_and_named(missing):
    basics = dict(ROW['business'])
    del basics[missing]
    row = {**ROW, 'business': basics, 'address': {'city': 'Boston', 'country': 'US'}}
    got = read_registered(Client([row]), registered=True)
    assert got['registered'][missing] is None
    assert got['registered']['address']['street'] is None
    assert set(got['not_set']) == {missing, 'address.street', 'address.region', 'address.postal_code', 'address.unit'}
    other = 'phone' if missing == 'legal_name' else 'legal_name'
    assert got['registered'][other] == basics[other]


def test_unreadable_or_invisible_settings_never_supply_registered_values():
    client = Client([ROW])
    assert 'registered' not in read_registered(client, registered='true')
    denied = Client([ROW], allowed=set())
    assert read_registered(Client(error=RuntimeError('offline')), registered=True)['unavailable']
    hidden = read_registered(denied, registered=True)
    assert hidden['registered'] == {'legal_name': None, 'address': None, 'phone': None}
    assert {'legal_name', 'address', 'phone'} <= set(hidden['not_set'])


def test_pre_structured_address_uses_the_settings_parser():
    got = read_registered(Client([ISRAEL]), registered=True)
    assert got['registered']['address']['street'] == ISRAEL['business']['address']
    assert got['registered']['address']['city'] is None


def test_saving_registered_details_leaves_the_everyday_block_byte_identical():
    public = {k: v for k, v in ROW['business'].items() if k not in ('address', 'legal_name', 'phone')}
    before = business_context.read(Client([{**ROW, 'business': public, 'address': None}]), WS_IL)
    after = business_context.read(Client([ROW]), WS_IL)
    assert before.block().encode() == after.block().encode()


def test_invoice_footer_uses_saved_registered_details():
    client = Client([ROW])
    ordinary = read_registered(client)
    assert 'registered' not in ordinary
    reg = read_registered(Client([ROW]), registered=True)['registered']
    assert reg == {'legal_name': PRIVATE[0], 'address': ADDRESS, 'phone': PRIVATE[2]}
    footer = '\n'.join([reg['legal_name'], ', '.join(reg['address'].values()), reg['phone']])
    assert footer == f"{PRIVATE[0]}\n47 Cypress Road, Suite B, Portland, OR, 97205, US\n{PRIVATE[2]}"
