"""A customer's card is shown only with what can be saved, and never with a model's fillers (owner's test, 27 Dec 2026)."""
from types import SimpleNamespace

import pytest

from services import customers
from services.mind import sources, tools


def ctx(question='add him', facts=(), **business):
    return SimpleNamespace(question=question, said_here=[], facts=list(facts), business=SimpleNamespace(**business))


def test_what_a_model_writes_for_nothing_is_left_out_and_what_the_person_said_stays():
    args = {'name': 'Dana', 'email': 'unknown', 'phone': '0', 'company': 'TBD', 'notes': 'Invoice 10045'}
    assert tools._no_fillers(ctx(), args) == {'name': 'Dana', 'notes': 'Invoice 10045'}
    assert tools._no_fillers(ctx('company is TBD'), args)['company'] == 'TBD'


def test_the_own_details_are_no_customers():
    own = {'about': 'company ownership', 'value': "Oakline Works is the user's own business. Contact: me@own.example, phone 0500000123."}
    args = {'name': 'Dana', 'company': 'Oakline Works', 'phone': '050-000-0123', 'email': 'me@own.example', 'address': 'Rome 1'}
    assert tools._not_ours(ctx(facts=[own]), args) == ({'name': 'Dana', 'address': 'Rome 1'}, ['company', 'phone', 'email'])
    other = {'about': 'supplier', 'value': 'Oakline Works delivers on Mondays.'}
    assert tools._not_ours(ctx(facts=[other]), args)[1] == []
    assert tools._not_ours(ctx(legal_name='Oakline Works'), args)[1] == ['company']


def test_what_can_not_be_saved_is_known_before_the_card(monkeypatch):
    client = SimpleNamespace()
    good, wrong = customers.checked(client, 'w', {'name': 'Dana', 'email': 'dana at home'})
    assert good == {'name': 'Dana'} and wrong == {'email': '"dana at home" is no email address'}
    assert customers.checked(client, 'w', {'name': 'Dana', 'email': 'dana@example.com'}) == ({'name': 'Dana', 'email': 'dana@example.com'}, {})


@pytest.mark.parametrize('names,once', [
    (['the file a, the file a, an earlier answer here', 'the file a'], ['the file a', 'an earlier answer here']),
    (['Smith, John <j@example.com>'], ['Smith, John <j@example.com>']), ([], [])])
def test_a_source_is_named_once(names, once):
    assert sources._once(names) == once
