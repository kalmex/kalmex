"""Where a sentence ends (services/agent/evidence/sentences.py): the scan of a forget asks how much of a fact one sentence says."""
from __future__ import annotations

import random

from services.agent.evidence import sentences

POOL = [
    'Tip-off is at 11 p.m. ET on Friday.', 'The town has approx. 52,000 residents.', 'Dr. Levi opens at 9 a.m.',
    'J. K. Rowling wrote it in 1997.', 'It weighs 3.5 kg, e.g. about a bag of flour.', 'He said "Stop." ',
    '"Is it open?" she asked.', 'Prices rose 4.2% vs. last year.', 'It ends at 5 p.m. Pacific time.',
    'Meet me at 8.30 a.m. sharp!', 'Is it 9 a.m. Sunday your time?', 'The fee is $1,250.00 per unit.',
    'See https://example.com/a.b for more.', 'It runs 23-25 November.', 'Version 2.4.1 is out.',
    'Call 03-555-1234.', 'Mt. Hermon is 2,814 m high.', 'In Paris that is 10 p.m.', 'It is 24/7.',
    'The call is at 10 a.m. (CET) on Monday.', 'Ask Mr. Cohen about No. 5.', 'On Nov. 3 it rained.',
]
ITEMS = ['- Doors: 18:00', '1. First item at 9 a.m.', '2) Second item, approx. 40 people', '* Third: 3.5 kg']


def _compose(rng):
    parts = []
    listed = False
    for _ in range(rng.randint(1, 7)):
        if rng.random() < 0.25:
            lead = rng.choice(['Here is the list:', 'Times:'])
            parts.append(('\n' if parts else '') + lead)
            for item in rng.sample(ITEMS, rng.randint(1, 3)):
                parts.append('\n' + item)
            listed = True
            continue
        s = rng.choice(POOL).strip()
        sep = rng.choice([' ', ' ', '  ', '\n', '\n\n']) if parts else rng.choice(['', ' '])
        if listed:
            sep, listed = rng.choice(['\n', '\n\n']), False              # a list item ends at its line's end
        parts.append(sep + s)
    return parts


def test_the_splitter_gives_back_the_reply_and_never_a_fragment():
    """Property: for 500 replies built from whole sentences and list items, the units joined give back the reply
    exactly, and every unit is exactly one of the sentences or items it was built from (never a fragment of one)."""
    rng = random.Random(1114)
    for _ in range(500):
        parts = _compose(rng)
        text = ''.join(parts)
        spans = sentences.units(text, 'en')
        assert ''.join(text[a:b] for a, b in spans) == text
        assert [text[a:b].strip() for a, b in spans] == [p.strip() for p in parts], text


def test_a_sentence_is_cut_only_when_its_end_is_known():
    """Of words that still come: "5 p.m." may go on, so nothing is cut there before the next word is there."""
    assert sentences.cut('It ends at 5 p.m.') is None and sentences.split('It ends at 5 p.m.') == ['It ends at 5 p.m.']
    text = 'It ends at 5 p.m. Bring your laptop.'
    assert [s.strip() for s in sentences.split(text)] == ['It ends at 5 p.m.', 'Bring your laptop.']
