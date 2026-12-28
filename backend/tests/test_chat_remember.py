"""S18 - CHAT-REMEMBER: the conversation's remember and forget say only what the fact store did. Fakes only;
the store's own rights are proven in db/tests/test_chat_remember_db.py."""
from __future__ import annotations

import asyncio
import json
import pytest

from services.stated_facts import chat
from tests import figure_ids


@pytest.fixture
def on(monkeypatch):
    return None


def test_a_failed_save_is_never_said_to_be_kept(on, monkeypatch):
    from services.stated_facts.provider import StatedFactsMemory

    async def broken(self, ctx, fact, **details):
        raise RuntimeError('the database is away')
    monkeypatch.setattr(StatedFactsMemory, 'remember', broken)
    got = json.loads(asyncio.run(chat.remember(object(), 'ws', 'p-1', 'r-1', 'Remember X.', {'label': 'X'})))
    assert got['saved'] is False and 'nothing was saved' in got['note']


def test_the_store_answer_decides_saved(on, monkeypatch):
    from services.stated_facts.provider import StatedFactsMemory
    seen = {}

    async def store(self, ctx, fact, **details):
        seen['ctx'], seen['details'] = ctx, details
        return {'saved': False, 'note': 'Not kept: no quote.'}
    monkeypatch.setattr(StatedFactsMemory, 'remember', store)
    got = json.loads(asyncio.run(chat.remember(object(), 'ws', 'p-1', 'r-1', 'Remember X.', {'label': 'X', 'value': 'Y'})))
    assert got == {'saved': False, 'note': 'Not kept: no quote.'}
    assert seen['ctx'].turn_id == 'r-1' and seen['ctx'].person_id == 'p-1' and seen['ctx'].job_id is None


def test_nothing_is_kept_or_forgotten_without_a_person():
    assert json.loads(asyncio.run(chat.remember(object(), 'ws', 'p-1', 'r-1', 'm', {})))['saved'] is False
    assert json.loads(asyncio.run(chat.forget(object(), 'ws', 'p-1', {'ids': ['abc12345']})))['forgotten'] is False
    assert json.loads(asyncio.run(chat.remember(object(), 'ws', None, 'r-1', 'm', {})))['saved'] is False


@pytest.mark.parametrize('how', ['paused', 'off'])      # ask first asks in the chat: tests/test_forget_in_chat.py
def test_a_forget_runs_only_as_what_kalmex_may_do_allows(on, monkeypatch, how):
    monkeypatch.setattr(chat, '_delete_mode', lambda client, ws: how)

    def never(*_a):
        raise AssertionError('a forget read the facts although deleting is not allowed')
    monkeypatch.setattr(chat, '_forget_ids', never)
    got = json.loads(asyncio.run(chat.forget(object(), 'ws', 'p-1', {'ids': ['abc12345']})))
    assert got['forgotten'] is False and got['note'] == chat.WORDS[how]


def test_an_unreadable_setting_is_a_pause(on, monkeypatch):
    def broken(client, ws):
        raise RuntimeError('unreadable')
    monkeypatch.setattr(chat, '_delete_mode', broken)
    got = json.loads(asyncio.run(chat.forget(object(), 'ws', 'p-1', {'ids': ['abc12345']})))
    assert got['forgotten'] is False and got['note'] == chat.WORDS['paused']


# ------------------------------------------------------------------ CHECK-REMEMBER fix round

def test_rm1_an_amount_the_person_said_is_kept_as_their_words():
    """RM1: the person's amount reaches the model as their quote id; remember takes it back as their own characters,
    in any form the model writes it, and refuses an amount the person did not say."""
    from services.ai import arguments
    from services.agent import figures
    t = figure_ids.table()
    message = 'Remember that a bike wash costs 40 ILS.'
    figures.mark_words(message, t)
    base = {'fact': 'Bike wash price', 'label': 'Bike wash price', 'quote': 'a bike wash costs {{u1}}',
            'scope': 'business'}
    for value in ('{{u1}}', '{{u1:40 ILS}}', '40 ILS'):
        got = asyncio.run(arguments.accept('remember', {**base, 'quote': figure_ids.refs(base['quote'], t),
                                                        'value': figure_ids.refs(value, t)},
                                           question=message, context={'table': t}))
        assert got is not None and str(got['value']) == '40 ILS' and str(got['quote']) == 'a bike wash costs 40 ILS'
    # figures of the turn the person did not say (a business fact, a cost) are real ids of the table: still refused
    figures.mark_money(t, 'm', 40, 'ILS', {'source': 'business'}, cost=False)
    figures.mark_money(t, 'c', 40, 'ILS', {'source': 'look', 'item': 'costs.charges', 'op': 'total'})
    for value in ('50 ILS', '{{m1}}', '{{c1:40 ILS}}'):
        keyed = figure_ids.refs(value, t)
        assert value == '50 ILS' or keyed != value, 'the refused reference names a real figure of the table'
        assert asyncio.run(arguments.accept('remember', {**base, 'value': keyed}, question=message,
                                            context={'table': t})) is None, value


def unrecorded(reply, *done):
    from services.agent import checks
    return checks.unrecorded(reply, set(done)) is not None


KEEP_SAID = ["Got it, it's saved.", 'Both are saved.', 'It is saved.', "That's saved now.", "I've added it to your facts.", 'Kept.',
             'Got it, saved.', "I'll remember that.", "I've saved that.", "It\u2019s saved.", "It's now in your facts."]
FORGET_SAID = ['Done. I forgot the oven service fact.', 'Done. I deleted that from your facts.', "It's forgotten.", 'Removed.',
               "It's gone from your facts.", "I've forgotten it.", 'I removed the bike wash fact.']


@pytest.mark.parametrize('reply', KEEP_SAID + FORGET_SAID)
def test_rm2_keeping_and_forgetting_words_need_the_stores_answer(reply):
    assert unrecorded(reply), reply
    assert not unrecorded(reply, 'draft') and not unrecorded(reply, 'remember') and not unrecorded(reply, 'forget')


@pytest.mark.parametrize('reply', ['I forgot to mention the price.', 'I kept the summary short.', 'Nothing was forgotten.',
                                   'I removed duplicates from the list.', "Got it, I'll keep that in mind.", 'I kept it short.'])
def test_rm2_other_uses_of_the_same_words_are_no_report(reply):
    assert not unrecorded(reply)


def test_rl6_the_older_pause_switch_holds_a_forget_too(on, monkeypatch):
    monkeypatch.setattr(chat, '_delete_mode', lambda client, ws: 'auto')

    async def paused(ws, client=None):
        return True
    from services.agent import autonomy
    monkeypatch.setattr(autonomy, 'is_paused', paused)
    monkeypatch.setattr(chat, '_forget_ids', lambda *a: (_ for _ in ()).throw(AssertionError('read while paused')))
    got = json.loads(asyncio.run(chat.forget(object(), 'ws', 'p-1', {'ids': ['abc12345']})))
    assert got['forgotten'] is False and got['note'] == chat.WORDS['paused']


def test_rl2_a_retry_of_the_same_request_keeps_one_fact(on, monkeypatch):
    from services.stated_facts import provider, store
    row = dict(id='abc12345-0000', source_turn_id='r-1', scope='business', status='active',
               subject='fact.x', label='X', value='Y')
    monkeypatch.setattr(provider, '_viewer', lambda *a: None)
    monkeypatch.setattr(provider, 'mode', lambda ws: 'automatic')
    monkeypatch.setattr(store, 'read', lambda *a, **kw: [row])
    got = json.loads(asyncio.run(chat.remember(object(), 'ws', 'p-1', 'r-1', 'm',
                                                {'label': 'X', 'value': 'Y', 'quote': 'm'})))
    assert got['saved'] is True and got['id'] == 'abc12345'


# ------------------------------------------------------------------ CHECK-REMEMBER-FIX (fix round 2)

def _rows(*facts):
    return [{'id': f'{n:08d}-0000-0000-0000-000000000000', 'scope': scope, 'label': label, 'value': value,
             'source_turn_id': rid, 'status': 'active'} for n, (scope, label, value, rid) in enumerate(facts, 1)]


def test_rm3_the_retry_key_is_the_whole_fact_not_its_value(monkeypatch):
    """RM3 (class: an identity narrower than the thing it identifies): what this request already kept is found by the
    whole fact (scope, label, value), so a second fact of the same message with the same price is another fact; the
    same fact asked again is the one already kept."""
    from services.stated_facts import provider, store
    rows = _rows(('business', 'Gift wrapping price', '40 ILS', 'r-1'))
    monkeypatch.setattr(provider, '_viewer', lambda *a: None)
    monkeypatch.setattr(store, 'read', lambda client, viewer, statuses=(): rows)
    monkeypatch.setattr(provider, 'mode', lambda ws: 'automatic')

    def kept(fact, details, rid='r-1'):
        result = asyncio.run(chat.remember(object(), 'ws', 'p-1', rid, 'm', dict(details, fact=fact, quote='m')))
        return json.loads(result).get('id')

    assert kept('', {'label': 'Cleaning fee', 'value': '40 ILS'}) is None
    assert kept('', {'label': 'Gift wrapping price', 'value': '40 ILS', 'scope': 'personal'}) is None
    assert kept('', {'label': 'gift  wrapping price', 'value': '40 ils'}) == '00000001'
    assert kept('', {'label': 'Gift wrapping price', 'value': '40 ILS'}, rid='r-2') is None


def test_rm4_an_amount_is_kept_only_in_the_currency_the_person_said():
    """RM4 (class: an amount compared without its unit): 40 ILS said is never 40 USD kept; a sign several currencies
    share stays any of them."""
    from services.ai import arguments
    from services.agent import calculator
    from services.agent import figures
    t = figure_ids.table()
    message = 'Remember that a bike wash costs 40 ILS.'
    figures.mark_words(message, t)
    base = {'fact': 'Bike wash price', 'label': 'Bike wash price', 'quote': 'a bike wash costs {{u1}}',
            'scope': 'business'}
    for value in ('40 USD', '$40', '40 EUR', '40 kg'):
        assert asyncio.run(arguments.accept('remember', {**base, 'value': value}, question=message,
                                            context={'table': t})) is None, value
    for value in ('40 ILS', '40 shekels', '40 NIS'):
        assert asyncio.run(arguments.accept('remember', {**base, 'value': value}, question=message,
                                            context={'table': t})) is not None, value
    assert calculator.same_amounts('12.5 USD', 'It costs $12.50.')
    assert not calculator.same_amounts('5 lb', 'Use 5 kg of flour.')
