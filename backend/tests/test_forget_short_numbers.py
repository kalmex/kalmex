"""A short number that was forgotten is found only beside the words it was a number of (services/stated_facts/forget_scan.py)."""
import pytest

from services.stated_facts.forget_scan import Anchors, Quote, Scan

# the name of the fact, its value, a stored text that says it, one that only holds the same number or the same name
NUMBERS = [
    ('Gate code', '41', 'Use gate code 41.', 'Invoice for 41 EUR.'),
    ('Gate code', '41', 'Gate code is 41', '41'),
    ('Gate code', '41', '41 is the gate code', 'Gate code 42'),
    ('Locker pin', '005', 'Locker PIN: 005', 'Box 005'),
    ('Table', '7 for Dana', 'Dana has table 7', 'Invoice 7'),
    ('Table', '7 for Dana', 'Reserved table 7 for Dana', 'Dana ordered 7 chairs'),
    ('Bay', '8', 'Bay 8', 'Bay 80'),
    ('Room', '123', 'ROOM #123', 'Pay 123.50'),
    ('Safe combination', '19', 'Safe combination 19', 'Combination of 19 colors'),
    ('Door code', '2', 'The door code is 2', 'The gate code is 2'),
    ('Seat', '9', 'Seat 9 is taken', 'Seat 19'),
    ('Warehouse section', '31', 'Warehouse section 31', 'Warehouse section 32 costs 31 EUR'),
]


@pytest.mark.parametrize('label, value, says, other', NUMBERS)
def test_a_short_number_is_the_facts_only_beside_its_words(label, value, says, other):
    scan = Scan(Anchors.of([f'{label}: {value}', Quote(value)]))
    scan.feed([{'id': 'says', 'kalmex': [says]}, {'id': 'other', 'message': other}])
    assert set(dict(scan.proposals())) == {'says'}


def test_contextual_number_with_linking_words_and_own_line():
    scan = Scan(Anchors.of(['The gate code is 41', Quote('41')]))
    text = 'Read: Gate code 41'
    scan.feed([{'id': 'title', 'answer': text, 'own': [[0, len(text)]]},
               {'id': 'total', 'answer': 'We checked the gate code. Invoice 41 EUR.'},
               {'id': 'change', 'answer': 'Gate code is 410.'}])
    assert scan.proposals() == [('title', 'R3')]
