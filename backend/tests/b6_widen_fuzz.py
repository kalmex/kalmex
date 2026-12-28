"""The independent check's differential fuzz (checks/check-b6-p0-p2/probe/widen_fuzz.py, M2) as a fixed generator: random
messages of address and number pieces, each with the recipients a model could ask for. Pure: it imports nothing of the
backend, so the same messages are read by the code of f14c6f3f (docs/evidence/b6/p2-redesign-base-pin.py records its
verdicts) and by the head (tests/test_b6_p2_redesign.py compares them)."""
from __future__ import annotations

import random

LOCAL = ['ruth', 'r.uth', 'ru%th', 'ru_th', 'r-uth', 'ruth+x', '12', 'r', 'a.b-c', "o'b", 'ru%', '%ruth']
DOMAIN = ['example.com', 'ex-ample.co.il', 'x.io', '1.2.3.4', 'a.b', 'example.c', 'example.com-', 'xn--p1ai.com',
          'sub.example.museum', 'e.x.a.m.p.l.e.com', 'a-.com', '-a.com', 'a.com.', 'ex_ample.com']
NUM = ['1234567', '123-4567', '12 345 67', '+1234567', '0501234567', '050-123-4567', '050 123 4567', '123456',
       '+972 50 123 4567', '1-2-3-4-5-6-7', '12345678901234', '123456789012345', '1234567890123456', '(050)1234567',
       '050-1234-567', '0-5-0-1-2-3-4-5-6-7']
AROUND = [' ', ', ', ': ', '\t', ' (', ') ', '. ', '; ', '\n']
SEED, COUNT = 7, 4000


def messages(seed: int = SEED, count: int = COUNT):
    """[(message, [recipients asked])]: every piece put in the message, as written and as its digits."""
    rng = random.Random(seed)
    out = []
    for _ in range(count):
        parts, asked = [], []
        for _ in range(rng.randint(1, 4)):
            parts.append(rng.choice(['send to', 'call', 'order', 'x']))
            parts.append(rng.choice(AROUND))
            piece = rng.choice(LOCAL) + '@' + rng.choice(DOMAIN) if rng.random() < .5 else rng.choice(NUM)
            parts.append(piece)
            parts.append(rng.choice(AROUND))
            asked.append(piece)
            digits = ''.join(c for c in piece if c.isdigit())
            if '@' not in piece and digits != piece:
                asked.append(digits)
        out.append((''.join(parts), list(dict.fromkeys(asked))))
    return out


def refused_bits(allows, matches, known) -> str:
    """'1' where the old flow's gate refuses the recipient (in neither the request's wide reading nor the owner's
    word), '0' where it lets it through to a card or a send, for every (message, recipient) in order."""
    from services.agent import owner_word
    bits = []
    for message, asked in messages():
        owner = owner_word.of_person(message)
        seen = known([message])
        for r in asked:
            bits.append('0' if (matches(r, seen) or allows(owner, r)) else '1')
    return ''.join(bits)
