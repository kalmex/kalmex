"""Short dashes only: the whole text, the text in any pieces, and what is written for somebody."""
import random

import pytest

from services.mind import dashes

M, N = '\u2014', '\u2013'
CASES = [
    (f'No problem {M} here is one', 'No problem - here is one'), (f'so{M}well', 'so - well'), (f'5{N}7 days', '5-7 days'),
    (f'5{M}7 days', '5-7 days'), (f'Paris{N}London', 'Paris-London'), (f'today {N} at ten', 'today - at ten'),
    (f'{M} first\n{M} second', '- first\n- second'), (f'  {N} deeper', '  - deeper'), (f'he said {M}', 'he said -'),
    (f'one {M}\ntwo', 'one -\ntwo'), (f'| {M} | 3 |', '| - | 3 |'), (f'a {M}{M} b', 'a - b'),
    ('a - b, 5-7, --flag', 'a - b, 5-7, --flag'), ('', ''), ('  two  spaces  ', '  two  spaces  '),
]


@pytest.mark.parametrize('given,wanted', CASES)
def test_the_whole_text(given, wanted):
    assert dashes.short(given) == wanted
    assert dashes.short(wanted) == wanted


def test_the_words_as_they_come_are_the_whole_text_in_any_pieces():
    rng = random.Random(27)
    long = ' '.join(given for given, _ in CASES) + '\n\n' + '\n'.join(given for given, _ in CASES)
    for text in [given for given, _ in CASES] + [long] * 300 + [
            ''.join(rng.choice([M, N, ' ', ' ', '\n', 'a', '5', '|', '-', '\t']) for _ in range(rng.randrange(1, 24))) for _ in range(4000)]:
        out, at = [], 0
        stream = dashes.Stream(out.append)
        while at < len(text):
            step = rng.randrange(1, 6)
            stream(text[at:at + step])
            at += step
        stream.end()
        assert ''.join(out) == dashes.short(text), repr(text)
        assert not dashes._ANY.search(''.join(out))


def test_only_what_is_written_for_somebody_is_changed():
    got = dashes.texts('write_draft', {'draft_id': f'x{M}y', 'text': f'Hi {M} thanks', 'subject': f'Offer {N} roof', 'to': [f'a{M}@x.co']})
    assert got == {'draft_id': f'x{M}y', 'text': 'Hi - thanks', 'subject': 'Offer - roof', 'to': [f'a{M}@x.co']}
    quote = {'text': f'he wrote {M} no'}
    assert dashes.texts('remember', quote) == quote            # the person's own sentence is compared letter by letter
