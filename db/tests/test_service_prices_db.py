"""Service prices the chat is told, on a database built with every migration, through the real backend and PostgREST.
Fakes only: no model.

    S1  the owner's price, saved on the Business profile window (its own route), stands in what the owner's and a member's
        chat is told of the business, as a price text in the business's currency
    S2  another business is told no price of this one, with its own person and this business's header
    S3  a business that never set its currency gets no amount (priced only), never a price in a currency it did not
        choose
"""
from __future__ import annotations

import pytest

from db.tests.test_request_record import db, team  # noqa: F401


def client_of(person, ws):
    from services.supabase_client import RequestAccess
    return RequestAccess(person.token, ws, '/test').client()


def told(person, ws):
    """What this person's chat is told of the business: (its services, the block the model reads)."""
    from services import business_context
    got = business_context.read(client_of(person, ws), ws)
    return got.sells, got.block()


@pytest.fixture(scope='module')
def priced(team):
    t = team
    s = t['s']
    r = s.call('PUT', '/business/profile', t['owner'].token, t['ws'], json={
        'services': [{'name': 'Wedding cake', 'description': 'Three tiers', 'price': 450, 'price_unit': 'per item'}]})
    assert r.status_code == 200, r.text
    with db(s) as c:
        c.execute("insert into public.workspace_settings (user_id, currency, language) values (%s, 'ILS', 'en') "
                  "on conflict (user_id) do update set currency = 'ILS', language = 'en'", (t['ws'],))
    return t


def test_s1_owner_and_member_are_told_the_windows_price(priced):
    t = priced
    window = t['s'].call('GET', '/business/profile', t['owner'].token, t['ws']).json()['profile']['services'][0]
    assert window['price'] == 450 and window['price_unit'] == 'per item'
    for who in ('owner', 'member'):
        (service,), block = told(t[who], t['ws'])
        assert '450' in service['price'] and (service['price_unit'], service['currency']) == ('per item', 'ILS'), (who, service)
        assert service['price'] in block


def test_s2_another_business_is_told_no_price(priced):
    t = priced
    sells, block = told(t['other'], t['ws'])
    assert sells == () and '450' not in block and 'Wedding cake' not in block


def test_s3_no_currency_no_amount(priced):
    t = priced
    with db(t['s']) as c:
        c.execute('update public.workspace_settings set currency = null where user_id = %s', (t['ws'],))
    try:
        (service,), block = told(t['owner'], t['ws'])
        assert service.get('priced') is True and 'price' not in service and '450' not in block
    finally:
        with db(t['s']) as c:
            c.execute("update public.workspace_settings set currency = 'ILS' where user_id = %s", (t['ws'],))
