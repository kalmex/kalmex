"""2.20 part 1b (level A, money): service prices readable by the chat, on a database built with every migration,
through the real backend and PostgREST. Fakes only: no model.

    S1  the owner's price, saved on the Business profile window (its own route), reaches the owner's and a member's
        `look business.profile` as the window's own price text, in the business's currency, written as a reference
        when the look marks its figures
    S2  another business reads no price of this one, with its own person and this business's header
    S3  a business that never set its currency gets no amount (priced only), never a price in a currency it did not
        choose
"""
from __future__ import annotations

import json

import pytest

from db.tests.test_request_record import db, team  # noqa: F401


def client_of(person, ws):
    from services.supabase_client import RequestAccess
    return RequestAccess(person.token, ws, '/test').client()


def look(person, ws, table=None):
    from services.registry import look as lk
    got = lk.run({'item': 'business.profile', 'op': 'one'},
                 lk.Context(client=client_of(person, ws), workspace_id=ws, figures=table))
    return json.loads(got.content), got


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


def test_s1_owner_and_member_read_the_windows_price_by_reference(priced):
    from services.agent import figures
    t = priced
    window = t['s'].call('GET', '/business/profile', t['owner'].token, t['ws']).json()['profile']['services'][0]
    assert window['price'] == 450 and window['price_unit'] == 'per item'
    for who in ('owner', 'member'):
        plain, _ = look(t[who], t['ws'])
        service = plain['row']['services'][0]
        assert '450' in service['price'] and service['price_unit'] == 'per item', (who, service)
        table = figures.Table(figures.chat_scope(f'service-prices-{who}'))
        marked, got = look(t[who], t['ws'], table)
        price = marked['row']['services'][0]['price']
        assert price.startswith('{{c'), price
        fig = next(f for f in table.figures.values() if f.kind == 'money')
        assert str(fig.value) == '450' and fig.currency == 'ILS'


def test_s2_another_business_reads_no_price(priced):
    t = priced
    out, got = look(t['other'], t['ws'])
    assert out['recorded'] is False and '450' not in got.content


def test_s3_no_currency_no_amount(priced):
    t = priced
    with db(t['s']) as c:
        c.execute('update public.workspace_settings set currency = null where user_id = %s', (t['ws'],))
    try:
        out, got = look(t['owner'], t['ws'])
        assert out['row']['services'][0].get('priced') is True and '450' not in got.content
    finally:
        with db(t['s']) as c:
            c.execute("update public.workspace_settings set currency = 'ILS' where user_id = %s", (t['ws'],))
