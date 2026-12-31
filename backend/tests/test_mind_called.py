"""Which customers a chat calls by name (services/mind/near.py): only their names go to the AI. No database, no model."""
from __future__ import annotations

import re

import pytest

from services import customers
from services.mind import near
from services.mind.context import EVERYDAY

NAMES = ('Juniper Lantern 725', 'Noa Levi', 'Noa Goldstein', 'The Green Door', 'Salt and Pepper Catering', 'Zoë Müller', "Sean O'Brien",
         'Lester Young', 'White', 'Callum Baker', 'Slater', 'Lumenworks', 'Dana Price')
ROWS = [{'id': str(n), 'name': name} for n, name in enumerate(NAMES)]


def called(message, *written, rows=ROWS):
    return [r['name'] for r in near.called(near.spoken(message), list(written), rows, EVERYDAY)]


@pytest.mark.parametrize('message', [
    'What is the capital of France? Answer in one word.',
    'Count three business days after Friday 8 May 2026. Monday 11 May is a holiday.',
    'A supplier says the approval was signed, but I have no copy. What should I do?',
    'Write a short letter and call it done, later we add the 725 euro.',            # white, Lester, Callum, Slater and a number are near, and nobody is meant
])
def test_a_message_that_calls_nobody_carries_no_name(message):
    assert called(message) == []


@pytest.mark.parametrize('message, name', [
    ('write to juniper lantern about Friday', 'Juniper Lantern 725'),
    ('Write to JUNIPER about Friday', 'Juniper Lantern 725'),
    ('write to junper lantern', 'Juniper Lantern 725'), ('write to juniper lantren', 'Juniper Lantern 725'),
    ("what is juniper's address", 'Juniper Lantern 725'), ('is lumenwerks a customer', 'Lumenworks'),
    ('call zoe muller', 'Zoë Müller'), ('mail to obrien', "Sean O'Brien"), ("mail to O'Brien", "Sean O'Brien"),
    ('the offer for the green door', 'The Green Door'), ('order from Salt and Pepper', 'Salt and Pepper Catering'),
])
def test_a_name_is_known_however_it_was_typed(message, name):
    assert called(message) == [name]


def test_a_first_name_that_two_have_carries_both_and_one_that_many_have_carries_none():
    assert called('write to Noa') == ['Noa Levi', 'Noa Goldstein'] and called('write to Noa Levi')[0] == 'Noa Levi'
    many = [{'id': str(n), 'name': f'Noa {chr(97 + n) * 6}'} for n in range(near.MANY + 1)]
    assert called('write to Noa', rows=many) == [] and called('write to Noa cccccc', rows=many) == ['Noa cccccc']


def test_an_answer_calls_somebody_by_the_whole_name_only():
    assert called('save a task to call them', 'Juniper Lantern 725 wrote about the price of the door.') == ['Juniper Lantern 725']


def through(message):
    """The rough net of the database, as this computer reads the pattern."""
    pattern = customers._net([w for w in near.spoken(message) if w not in EVERYDAY])
    return [n for n in NAMES if pattern and re.search(pattern, n, re.IGNORECASE)]


@pytest.mark.parametrize('message, name', [('junper', 'Juniper Lantern 725'), ('lantren', 'Juniper Lantern 725'), ('zoe', 'Zoë Müller'),
                                           ('muller', 'Zoë Müller'), ('lumenwerks', 'Lumenworks'), ('noa', 'Noa Levi')])
def test_the_net_lets_through_what_the_match_would_take(message, name):
    assert name in through(message)


def test_no_sign_a_person_types_reaches_the_pattern_and_a_long_text_stays_short():
    strange = 'x' * 3000 + '\u3220 \u2474 a.*b (x|y) [z] \\d+ "quoted" ' + ' '.join(f'word{chr(97 + n % 26)}{chr(97 + n // 26)}' for n in range(600))
    pattern = customers._net(near.spoken(strange))
    re.compile(pattern)
    assert '|wo' in pattern                                 # a mark of three thousand signs does not end the search for the rest
    assert len(pattern) < 1200 and '\\' not in pattern and '*' not in pattern and customers._net([]) == ''
