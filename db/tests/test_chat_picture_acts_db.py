"""A customer proposed from a transcribed picture needs a card even with Always allow."""
import pytest

from db.tests.chat_record_helpers import db
from db.tests.test_customers_chat_db import rows
from db.tests.test_mind_db import ask, chat, decide, make_world, say, state

pytestmark = pytest.mark.isolation

PRINTED = 'Dana Levi\nLevi Bakery\nTel 050-111-2222\ndana@levi.example'
CARD = {'name': 'Dana Levi', 'company': 'Levi Bakery', 'phone': '050-111-2222', 'email': 'dana@levi.example'}


@pytest.fixture
def world(app_stack, request):
    return make_world(app_stack, request)


def ask_with_a_picture(w):
    cid = chat(w)
    rid = say(w, cid, 'Save this business card as a customer.')
    action = ask(w, cid, rid, 'save_customer', CARD, outside=[('card.png', PRINTED)])
    assert action['state'] == 'waiting'
    card = state(w, cid)['actions'][action['action_id']]
    assert card['outside'] == ['card.png'] and card['always'] is False
    assert all(v in str(card['fields']) for v in CARD.values())
    return card['action_id']


def set_mode(w, kind, mode):
    return w['api'].put(f'/agent/settings/modes/{kind}', headers=w['h'], json={'mode': mode})


def set_country(w, country):
    with db(w) as c:
        c.execute('insert into public.workspace_settings (user_id, country) values (%s, %s) '
                  'on conflict (user_id) do update set country = excluded.country', (w['ws'], country))


@pytest.mark.parametrize('always', [False, True])
def test_a_business_card_is_one_card_nothing_before_the_press_and_the_fields_after_it(world, always):
    w = world
    set_country(w, 'IL')
    assert set_mode(w, 'record', 'auto' if always else 'ask').status_code == 200
    try:
        aid = ask_with_a_picture(w)
        assert rows(w) == []
        assert decide(w, aid, 'approve', always=True).status_code == 422
        assert rows(w) == []
        assert decide(w, aid, 'approve').json()['state'] == 'done'
        got = rows(w)
        assert [(r['name'], r['company'], r['phone'], r['email']) for r in got] == [
            (CARD['name'], CARD['company'], '+972501112222', CARD['email'])], got
    finally:
        set_mode(w, 'record', 'ask')


def test_a_card_that_cannot_be_saved_says_why(world):
    w = world
    set_country(w, None)                          # a printed local number cannot be stored without a country
    aid = ask_with_a_picture(w)
    result = decide(w, aid, 'approve').json()
    assert result['state'] == 'failed' and rows(w) == []
    assert 'country' in str(result['result']).lower()
