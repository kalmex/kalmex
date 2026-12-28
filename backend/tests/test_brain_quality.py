"""BRAIN-QUALITY (12 Nov 2026): the approved rules, the tool texts and notes written the same way, the reply check
split into safety and quality, the two styles with a confirm before one is replaced, a receipt for every action, and
the blind side by side made ready. Offline: a scripted model, the fictional business, no AI call.

  the rules        prompt.SYSTEM is the text the owner approved, byte for byte, and names only tools that exist
  the context      which model wrote the last reply and what it cost, after the person's words, for a plain answer
  two styles       the chat style and the customers style are kept apart, in both directions
  no silent swap   a style that would replace a saved one waits for the person's word, in a later turn
  receipts         every tool call that does something leaves a receipt
  the side by side 20 off-script conversations played whole, an arm with the rules of before, every stop logged
"""
from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from services.agent.connectors import ToolContext
from services.stated_facts import provider as provider_mod, store

DATA = Path(__file__).with_name('data')
APPROVED = DATA / 'brain_rules_approved.txt'
BEFORE = DATA / 'brain_rules_before.txt'
# the text the owner approved on 12 Nov 2026 (codex evidence BRAIN-RULES-DRAFT, "The draft"), as one hash
APPROVED_SHA256 = '9f6b75faf28aea76db2ba1b916088f0c908651db06088ecf37e106aabf3ec17f'
TODAY = date(2026, 11, 12)


# ------------------------------------------------------------------ the rules

# ------------------------------------------------------------------ the tool texts and the notes

# ------------------------------------------------------------------ two styles, kept apart

WS, ME, OTHER = 'ws-style', 'owner', 'p-other'
CHAT_ID, CUST_ID = 'aaaa1111-0000-0000-0000-000000000001', 'bbbb2222-0000-0000-0000-000000000002'
CHAT_STYLE, CUSTOMER_STYLE = 'Short answers, no emojis', 'Formal, full sentences, signed Daniel Oren'


def fact(fid, *, scope, subject, label, value, category, person=None, by=ME, role='owner', status='active', **kw):
    return {'id': fid, 'user_id': WS, 'scope': scope, 'person_id': person, 'shared': kw.get('shared', False),
            'status': status,
            'unconfirmed_reason': None, 'stated_by': by, 'stated_by_name': by, 'stated_by_role': role, 'label': label,
            'value': value, 'subject': subject, 'category': category, 'valid_from': None, 'valid_until': None,
            'stated_at': '2026-11-10T09:00:00+00:00', 'source_quote': kw.get('quote', value), 'replaces_id': None,
            'replaced_by_id': None, 'source_kind': 'chat'}


def chat_style(value=CHAT_STYLE, fid=CHAT_ID, person=ME, subject='style.chat.length'):
    return fact(fid, scope='personal', person=person, by=person, subject=subject, label='How to answer me',
                value=value, category='preference')


def customers_style(value=CUSTOMER_STYLE, fid=CUST_ID):
    return fact(fid, scope='business', subject='style.customers.tone', label='How to write to customers', value=value,
                category='policy')


class Query:
    def __init__(self, rows):
        self.rows = rows

    def __getattr__(self, name):
        return lambda *a, **k: self

    def execute(self):
        return SimpleNamespace(data=self.rows)


class Client:
    """The person's client: the facts, the chat's earlier turns, and every rpc kept."""

    def __init__(self, rows=(), turns=()):
        self.rows, self.turns, self.calls = list(rows), list(turns), []

    def table(self, name):
        return Query(self.turns if name == 'kalmex_chat_turns' else [])

    def rpc(self, fn, params):
        if fn == 'kalmex_fact_read_v3':        # the one reader of the facts (a read: not kept with the writes)
            return Query(self.rows)
        if fn == 'kalmex_model_visible_ids':   # the model's filter (F3): every id is visible here, a read
            return Query(list(params['p_ids']))
        if fn == 'kalmex_fact_trail':       # F1: an explicit answer's trail, the ids still visible
            return Query(list(params['p_facts']))
        self.calls.append((fn, params))
        return Query([{'id': 'abcdef12-0000', 'status': 'active'}])


@pytest.fixture
def facts_on(monkeypatch):
    state = {'mode': 'automatic'}
    monkeypatch.setattr(provider_mod, 'mode', lambda ws: state['mode'])
    monkeypatch.setattr(provider_mod, '_viewer', lambda client, ws, person: store.Viewer(ws, person, 'owner', 'owner'))
    monkeypatch.setattr(provider_mod, '_today', lambda ws: TODAY)
    return state


LONGER = 'From now on give me long detailed answers.'
NEW_STYLE = dict(fact='Long answers', label='How to answer me', value='Long, detailed answers',
                 quote='give me long detailed answers', scope='personal', style='chat')


def remember(client, message, turn='t-2', **details):
    ctx = ToolContext(WS, ME, 'thread', turn_id=turn, client=client, question=message)
    return asyncio.run(provider_mod.StatedFactsMemory().remember(ctx, details.pop('fact', 'x'), **details))


def asked_turn(confirm, turn='t-2', author=ME, message=LONGER):
    return {'id': turn, 'message': message, 'author_id': author, 'status': 'done', 'asked': [confirm]}


def test_a_contradicting_style_is_held_and_the_saved_one_is_returned(facts_on):
    c = Client([chat_style()])
    out = remember(c, LONGER, replaces=CHAT_ID[:8], **NEW_STYLE)
    assert out['saved'] is False and out['needs_confirmation'] is True and c.calls == [], 'nothing was written'
    assert out['would_replace'] == {'id': CHAT_ID[:8], 'what': 'How to answer me', 'value': CHAT_STYLE,
                                    'style_for': 'this person, in chat', 'said_on': '2026-11-10 09:00'}
    assert CHAT_STYLE in out['note'] and 'ask them to confirm' in out['note']
    assert out['confirm']['replaces'] == CHAT_ID


def test_a_new_value_of_a_saved_style_is_held_however_the_call_names_it(facts_on):
    c = Client([chat_style()])
    by_subject = remember(c, LONGER, **{**NEW_STYLE, 'subject': 'style.chat.length'})
    unnamed = remember(c, LONGER, replaces=CHAT_ID[:8], **{k: v for k, v in NEW_STYLE.items() if k != 'style'})
    assert by_subject['needs_confirmation'] and unnamed['needs_confirmation'] and c.calls == []


def test_planted_asking_twice_in_one_turn_never_replaces_the_style(facts_on):
    c = Client([chat_style()])
    first = remember(c, LONGER, replaces=CHAT_ID[:8], **NEW_STYLE)
    c.turns = [asked_turn(first['confirm'], turn='t-2')]          # the running turn's own record: not a later turn
    again = remember(c, LONGER, turn='t-2', replaces=CHAT_ID[:8], **NEW_STYLE)
    assert again['needs_confirmation'] and c.calls == []


def test_after_the_person_confirms_in_a_later_turn_the_style_is_replaced_with_the_words_of_the_turn_that_stated_it(facts_on):
    c = Client([chat_style()])
    held = remember(c, LONGER, replaces=CHAT_ID[:8], **NEW_STYLE)
    c.turns = [asked_turn(held['confirm'])]
    out = remember(c, 'Yes, do that.', turn='t-3', replaces=CHAT_ID[:8], **NEW_STYLE)
    (fn, params), = c.calls
    assert out['saved'] is True and fn == 'kalmex_fact_remember_v2'
    assert params['p_turn'] == 't-2', 'the fact keeps the turn whose words state it'
    sent = params['p_facts'][0]
    assert sent['replaces'] == CHAT_ID and sent['quote'] == 'give me long detailed answers'
    assert (sent['scope'], sent['category'], sent['subject']) == ('personal', 'preference', 'style.chat.length')


@pytest.mark.parametrize('turns', [
    [],                                                                               # nobody was asked
    [asked_turn({'replaces': CUST_ID, 'style': 'chat'})],                             # asked about another entry
    [asked_turn({'replaces': CHAT_ID, 'style': 'chat'}, author=OTHER)],               # another person was asked
])
def test_planted_a_yes_without_the_question_replaces_nothing(facts_on, turns):
    c = Client([chat_style()], turns)
    out = remember(c, 'Yes, do that.', turn='t-3', replaces=CHAT_ID[:8], **NEW_STYLE)
    assert out.get('needs_confirmation') or out == {'saved': False, 'note': provider_mod.NO_QUOTE}
    assert c.calls == [], 'the saved style stays as it is'


def test_a_confirmed_style_is_kept_also_where_facts_are_kept_only_when_asked(facts_on):
    facts_on['mode'] = 'when_asked'
    c = Client([chat_style()], [asked_turn({'replaces': CHAT_ID, 'style': 'chat', 'quote': 'give me long detailed answers'})])
    out = remember(c, 'Yes.', turn='t-3', replaces=CHAT_ID[:8], **NEW_STYLE)
    assert out['saved'] is True and len(c.calls) == 1


def test_a_style_beside_saved_ones_waits_until_the_model_says_whether_it_replaces_one(facts_on):
    c = Client([chat_style()])
    hebrew = dict(fact='Hebrew', label='Language', value='Answer in Hebrew', quote='answer me in Hebrew',
                  scope='personal', style='chat', subject='language')
    out = remember(c, 'Please answer me in Hebrew.', **hebrew)
    assert out['compare_first'] and out['saved_styles'] == [{'id': CHAT_ID[:8], 'what': 'How to answer me',
                                                            'value': CHAT_STYLE}] and c.calls == []
    out = remember(c, 'Please answer me in Hebrew.', beside=True, **hebrew)
    assert out['saved'] is True
    sent = c.calls[0][1]['p_facts'][0]
    assert (sent['scope'], sent['category'], sent['subject']) == ('personal', 'preference', 'style.chat.language')


def test_a_customers_style_is_the_business_s_whatever_scope_the_call_gave(facts_on):
    c = Client([])
    out = remember(c, 'Write to my customers formally.', fact='Formal', label='Tone for customers',
                   value='Formal', quote='Write to my customers formally', scope='personal', style='customers')
    assert out['saved'] is True
    sent = c.calls[0][1]['p_facts'][0]
    assert (sent['scope'], sent['category']) == ('business', 'policy') and sent['subject'].startswith('style.customers.')


def test_a_fact_that_is_no_style_is_corrected_as_before(facts_on):
    price = fact('99990000-0000-0000-0000-000000000009', scope='business', subject='bike_wash.price',
                 label='Bike wash price', value='40 ILS', category='price')
    c = Client([price])
    out = remember(c, 'A bike wash is 45 ILS now.', fact='x', label='Bike wash price', value='45 ILS',
                   quote='A bike wash is 45 ILS now', scope='business', subject='bike_wash.price', category='price')
    assert out['saved'] is True and len(c.calls) == 1, 'only a style waits for a confirmation'


# ------------------------------------------------------------------ every action leaves a receipt

BOOKKEEPING = {'note_plan', 'what_is_available', 'calculate'}        # the turn's own notes: nothing is done


def _no_row(at):
    """A business with no Region row at the instant `at` (S18 - BUSINESS-READ-S1-FIX: the old context block reads the
    step's one business snapshot)."""
    from services import business_context, workspace_settings
    return business_context.build('ws', workspace_settings.DEFAULT, saved=False, raw={}, name=None, at=at)


def test_typed_rule_beats_label_value_subject_and_beside(facts_on):
    old = dict(chat_style(value='Five sentences'), rule_kind='length')
    c = Client([old])
    args = dict(style='chat', rule_kind='length', label='No lists', value='100 words',
                subject='another', quote='Max 100 words', beside=True)
    result = remember(c, args['quote'], **args)
    assert result['needs_confirmation'] and result['would_replace']['value'] == 'Five sentences'
    held = result['confirm']
    assert held['rule_kind'] == 'length' and held['replaces'] == CHAT_ID
    assert remember(c, 'Five sentences', **dict(args, quote='Five sentences', value='Five sentences'))['already']
    assert not remember(c, args['quote'], **dict(args, rule_kind='invented'))['saved']
    assert c.calls == []
    assert remember(c, args['quote'], **dict(args, rule_kind='no_tables'))['saved']
    assert c.calls[0][1]['p_facts'][0]['rule_kind'] == 'no_tables'
    assert remember(c, args['quote'], **dict(args, rule_kind='other', beside=False))['compare_first']
    c.rows = [dict(old, id=CUST_ID)]
    assert remember(c, 'Yes', **held)['conflict']
    assert len(c.calls) == 1


@pytest.mark.parametrize('code', ['23505', '40001'])
def test_rule_race_has_a_plain_receipt(facts_on, monkeypatch, code):
    def refused(*args):
        error = RuntimeError('private detail')
        error.code = code
        raise error

    monkeypatch.setattr(provider_mod, '_rpc', refused)
    result = remember(Client(), LONGER, rule_kind='length', **NEW_STYLE)
    assert not result['saved'] and result['conflict'] and 'not saved' in result['note']
    assert 'private detail' not in result['note']


def test_the_same_limit_in_other_words_is_already_saved_and_asks_nothing(facts_on):
    c = Client([dict(chat_style(value='Five sentences'), rule_kind='length')])
    args = dict(style='chat', rule_kind='length', label='Answer length')
    assert remember(c, '5 sentences', **dict(args, value='5 sentences', quote='5 sentences'))['already']
    assert remember(c, '5 words', **dict(args, value='5 words', quote='5 words'))['needs_confirmation'], 'another unit'
    assert c.calls == []
