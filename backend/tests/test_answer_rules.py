"""The person's answer rules, as the Facts window lists them (services/brain/answer_rules.py). Offline.

  the reader: the kind and limit read from the person's own quoted words, ordinary words make none
  of(): only the person's own chat styles in force, read from source_quote, never from the AI's value
"""
from __future__ import annotations


import uuid
from datetime import date

import pytest

from services.brain import answer_rules as ar
from services.stated_facts import store

PERSON = 'person-1'


# ------------------------------------------------------------------ the reader (weak point a)

WISHES = [
    ('From now on keep replies short, up to two sentences', {'max_sentences': 2}),
    ('From now on keep your answers short: two sentences at most.', {'max_sentences': 2}),
    ('Keep answers to two sentences.', {'max_sentences': 2}),
    ('Always keep replies brief', {'max_sentences': 3}),
    ('under 50 words', {'max_words': 49}),
    ('no bullet points', {'no_lists': None}),
    ('brief answers please', {'max_sentences': 3}),
    ('one sentence', {'max_sentences': 1}),
    ('short answers from now on', {'max_sentences': 3}),
    ('Keep it short.', {'max_sentences': 3}),
    ('Be concise.', {'max_sentences': 3}),
    ('Answer in one or two sentences max.', {'max_sentences': 2}),
    ('Please keep your replies under 100 words.', {'max_words': 99}),
    ("Don't use lists in your answers.", {'no_lists': None}),
    ('No tables, please.', {'no_tables': None}),
    ('Give me one-liners from now on.', {'max_sentences': 1}),
    ('Keep responses to three sentences or fewer.', {'max_sentences': 3}),
    ('a sentence or two is enough', {'max_sentences': 2}),
    ('Keep it brief and no bullet points.', {'max_sentences': 3, 'no_lists': None}),
    ('Max 2-3 sentences per answer.', {'max_sentences': 3}),
    ('Reply briefly', {'max_sentences': 3}),
    ('Answer concisely from now on.', {'max_sentences': 3}),
    ('Do not write more than 5 lines', {'max_lines': 5}),
    ('Keep answers to three lines.', {'max_lines': 3}),
]
ORDINARY = ['Tell me a story', 'Tell me a short story', 'What is a short rib?', 'Write two sentences about bread',
            'Give me a brief summary of the meeting', 'How long does bread take to rise?',
            'List three bakeries in Tel Aviv', 'Make a table of prices', 'Use short sentences',
            'Keep each sentence short']


@pytest.mark.parametrize('quote,want', WISHES)
def test_a_wish_is_read_as_its_kind_and_limit(quote, want):
    got = {r.kind: r.limit for r in ar.read(quote)}
    assert got == want
    assert all(r.quote == quote for r in ar.read(quote))


@pytest.mark.parametrize('quote', ORDINARY)
def test_ordinary_words_make_no_measured_rule(quote):
    assert [r.kind for r in ar.read(quote)] == ['other']


# ------------------------------------------------------------------ of(): the person's own words only

def _row(person=PERSON, quote='Keep answers to two sentences.', value='two sentences at most', **kw):
    return {'id': kw.get('id', str(uuid.uuid4())), 'user_id': 'ws', 'scope': 'personal', 'person_id': person,
            'subject': 'style.chat.answer_length', 'label': 'answer length', 'value': value,
            'category': 'preference', 'status': kw.get('status', 'active'), 'source_quote': quote,
            'stated_at': '2026-12-06T08:00:00+00:00', 'stated_by_name': 'Dana', 'stated_by_role': 'owner',
            'source_kind': 'chat'}


VIEWER = store.Viewer('ws', PERSON, 'owner', 'Dana')
TODAY = date(2026, 12, 6)


def test_of_reads_the_quote_never_the_models_value():
    got = ar.of(VIEWER, [_row(quote='Call me by my first name, thanks', value='two sentences at most')], TODAY)
    assert [r.kind for r in got] == ['other'], 'a rule read from the model value'
    got = ar.of(VIEWER, [_row()], TODAY)
    assert [(r.kind, r.limit) for r in got] == [('max_sentences', 2)]


def test_another_members_rule_and_an_unconfirmed_one_never_apply():
    other = _row(person='person-2')
    waiting = _row(status='unconfirmed', quote='one sentence')
    assert ar.of(VIEWER, [other, waiting], TODAY) == ()


def test_a_shared_quote_keeps_only_the_active_kind_and_what_the_chat_saves_is_a_kind_there_is():
    from services.mind import facts
    assert {rule for *_, rule in facts.KINDS.values() if rule} <= {ar.identity(k) for k in ar.MEASURED} | {'other'}
    assert {ar.identity(k) for k in ('max_sentences', 'max_lines', 'max_words')} == {'length'}
    rules = ar.of(VIEWER, [dict(_row(quote='Two sentences. No lists.'), rule_kind='no_lists'),
                           dict(_row(quote='Max 100 words.'), rule_kind='length')], TODAY)
    assert [(r.kind, r.limit) for r in rules] == [('max_words', 100), ('no_lists', None)]
