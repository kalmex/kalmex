"""The Business profile as its window reads it, and a service's price as the window and the chat both write it
(services/registry/reads.py business_profile and service_details)."""
from services import business_context, business_profile, locale_format
from services.registry import reads
from tests.registry_fakes import FakeClient

WS = 'ws-1'
CAKE = {'name': 'Wedding cake', 'description': 'Three tiers', 'price': 450, 'price_unit': 'per item', 'duration_minutes': None}
PROFILE = {'user_id': WS, 'services': [CAKE], 'customers': {'kinds': ['families'], 'area': 'city', 'typical_customer': 'couples planning a wedding'},
           'tone': {'style': 'warm', 'address': 'first names', 'sign_off': '', 'words_to_avoid': []}, 'sources': {}, 'updated_at': '2026-12-01T09:00:00+00:00'}


class Business(FakeClient):
    def __init__(self, profile=PROFILE, currency=None):
        super().__init__()
        self.profile = profile
        self.region = {'user_id': WS, 'currency': currency, 'language': 'en', 'country': 'IL', 'timezone': 'Asia/Jerusalem'}

    def rows(self, table):
        if table == 'kalmex_business_profile':
            return [dict(self.profile)] if self.profile else []
        if table == 'workspace_settings':
            return [dict(self.region)] if self.region['currency'] else []
        return super().rows(table)

    def rpc_answer(self, name, p):
        return [{'id': WS, 'name': 'Example Bakery'}] if name == 'kalmex_list_workspaces' else super().rpc_answer(name, p)


def test_the_window_gets_the_row_as_it_is_stored():
    got = reads.business_profile(Business(), WS)
    assert got['services'][0]['price'] == 450 and got['customers']['area'] == 'city' and got['updated_at'] == PROFILE['updated_at']


def test_the_window_of_an_empty_profile_keeps_every_group():
    got = reads.business_profile(Business(profile=None), WS)
    assert {g: got[g] for g in business_profile.GROUPS} == business_profile.EMPTY and got['updated_at'] is None


def test_a_price_is_told_in_the_business_currency_as_the_window_writes_it():
    client = Business(currency='ILS')
    out = reads.service_details(CAKE, 'ILS')
    region = reads.settings_region(client, WS)['settings']
    assert out['price'] == locale_format.fmt_money(450, settings=region, compact=True) and out['price_unit'] == 'per item' and 'priced' not in out
    assert business_context.read(client, WS).for_block()['sells'] == [out]


def test_without_a_currency_there_is_a_price_and_no_amount():
    assert reads.service_details(CAKE, None) == {'name': 'Wedding cake', 'description': 'Three tiers', 'price_unit': 'per item', 'priced': True}
    block = business_context.read(Business(), WS).for_block()
    assert '450' not in str(block)


def test_who_the_business_sells_to_is_told_without_the_private_text():
    block = business_context.read(Business(), WS).for_block()
    assert block['customers'] == {'area': 'city'} and 'couples planning' not in str(block)
