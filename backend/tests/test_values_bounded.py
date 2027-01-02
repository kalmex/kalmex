"""The reader of values never raises on any text and reads a source in linear time inside its limits
(services/agent/evidence/values.py): the scan of a forget reads every stored message with it. The fuzz cases are seeded."""
from __future__ import annotations

import json
import random
import time
from datetime import datetime, timezone

import pytest

from services.agent.evidence import limits, sentences, values, zones

NOW = datetime(2026, 11, 14, 10, 0, tzinfo=timezone.utc)          # Saturday 14 Nov 2026
CHI, TYO, LON = 'America/Chicago', 'Asia/Tokyo', 'Europe/London'


def clear():
    for c in (values._read, values._read_source, values._sources, zones.mentions, zones.places_named,
              zones.site_zones, sentences._units):
        c.cache_clear()


def compared(reply, sources, tz=LON):
    """Every value of the reply held against the sources, as the scan holds a stored sentence against a forgotten fact."""
    src = values.sources_of(tuple(sources), 'en', tz, NOW)
    out = []
    for sentence in sentences.split(reply):
        out += [values.given(v, src, tz, now=NOW) for v in values.values_in(sentence[:4000], 'en', tz, NOW)]
    return out


def deep(n, leaf='1'):
    return '{"a": ' * n + leaf + '}' * n


HOSTILE = [
    'It has 40 lines. ' + '[' * 3000, 'x: ' + deep(1200), 'x: ' + deep(5000), 'x: ' + '[' * 5000 + '1' + ']' * 5000,
    '{"big": 123456789012345678901234567890}', '{"x": 1e30}', '{"x": 1e300}', '{"amount": Infinity}', '{"amount": NaN, "total": -Infinity}',
    '{"amount": "12345678901234567890123456789012345678901234567890", "currency": "USD"}', 'The total was ' + '9' * 5000 + ' dollars.',
]


@pytest.mark.parametrize('source', HOSTILE, ids=[s[:24] + f' {len(s)}' for s in HOSTILE])
def test_hostile_text_is_read_and_compared_without_an_error(source):
    clear()
    assert len(compared('The amount is $1. It has 40 lines.', [source])) == 2
    clear()
    compared(source, ['The amount is $1.'])


KEYS = ['amount', 'amount_cents', 'price', 'total_usd', 'weight_kg', 'duration_ms', 'events', 'a', 'x', 'currency',
        'timezone', 'due_date', 'start', 'phone', 'id', 'number', 'name', 'title', '\u00e9t\u00e9', '\u65e5\u4ed8',
        'spots_left', 'capacity', '']
ODD = ['\u200b', '\u202e', '\ufeff', '\u0000', '\ud7ff', '\U0001f600', '\u0663', '\uff11', '\u2013', '\u00a0', '\u2028',
       '\\', '"', '{', '[', ']', '}']


def _json_value(rng, depth):
    pick = rng.random()
    if depth > 0 and pick < 0.3:
        return {rng.choice(KEYS): _json_value(rng, depth - 1) for _ in range(rng.randint(0, 3))}
    if depth > 0 and pick < 0.45:
        return [_json_value(rng, depth - 1) for _ in range(rng.randint(0, 3))]
    if pick < 0.6:
        return rng.choice([0, -1, 7, 10 ** rng.randint(1, 60), rng.random() * 10 ** rng.randint(-30, 30),
                           2 ** 63, -(10 ** 25)])
    if pick < 0.8:
        return ''.join(rng.choice(['1', '2', '.', ',', ' ', '-', ':', 'T', 'Z', '$', '\u20ac', 'kg', 'th', 'st',
                                   *ODD]) for _ in range(rng.randint(0, 20)))
    return rng.choice([None, True, False, '2026-11-19T08:15:00-06:00', '4.2', '129900', '+44 20 7946 0958'])


def _source(rng):
    kind = rng.randrange(7)
    if kind == 0:
        text = json.dumps(_json_value(rng, rng.randint(0, 8)), ensure_ascii=rng.random() < 0.5)
        return 'tool: ' + text
    if kind == 1:                                       # broken JSON: cut anywhere, specials written by hand
        text = json.dumps(_json_value(rng, 6))
        return text[:rng.randint(0, len(text))] + rng.choice(['', 'Infinity', 'NaN', '1e999', '-0', '{', '"'])
    if kind == 2:                                       # deep, past the depth limit
        n = rng.randint(30, 3000)
        return rng.choice(['{"a": ' * n + '1' + '}' * n, '[' * n + '2' + ']' * n, '[' * n, '{' * n])
    if kind == 3:                                       # a run of brackets in plain words
        return 'Some words ' + ''.join(rng.choice('[]{}') for _ in range(rng.randint(1, 3000))) + ' 12 items.'
    if kind == 4:                                       # huge and special numbers in text
        return ' '.join(rng.choice(['9' * rng.randint(20, 400), '1e308', '0.' + '0' * 300 + '1', '$' + '1' * 50,
                                    'Infinity', 'NaN', '12:12:12:12', '31st', '2026-13-45', '99/99/99', '4 of 20',
                                    '\u0661\u0662\u0663', '\uff11\uff12']) for _ in range(rng.randint(1, 30)))
    if kind == 5:
        return ''.join(rng.choice(ODD + list('0123456789 .,:;-ap') + ['PM', 'EST', 'on the ', 'th'])
                       for _ in range(rng.randint(0, 400)))
    return ''


def _reply(rng):
    pick = rng.random()
    if pick < 0.03:
        return ''
    if pick < 0.05:
        return 'The total is ' + '1' * rng.randint(5000, 60000) + '.'       # a unit far past the limit
    if pick < 0.07:
        return ' '.join(['IST CST EST PST BST'] * rng.randint(100, 2000))
    parts = []
    for _ in range(rng.randint(1, 4)):
        parts.append(rng.choice([
            'The amount is $%s.' % rng.choice(['1', '1,299.00', '9' * 40, '1e300', 'Infinity']),
            'It is on the %s%s.' % (rng.randint(0, 40), rng.choice(['st', 'nd', 'rd', 'th'])),
            'It took %s minutes.' % rng.choice(['90', '0.000001', '1' * 30]),
            'You have %d events on your calendar.' % rng.randint(0, 10),
            'The parcel weighs %s kg.' % rng.choice(['4.2', '-1', '1e5']),
            'Call %s.' % rng.choice(['020 7946 0958', '+1 (555) 000 0000']),
            ''.join(rng.choice(ODD + list('0123456789 .$%:')) for _ in range(rng.randint(0, 80))),
            '- item %d: %s' % (rng.randint(1, 9), rng.choice(['12', '$3', 'on the 2nd'])),
            '| a | b |\n|---|---|\n| %d | %d |' % (rng.randint(0, 9), rng.randint(0, 9)),
        ]))
    return ' '.join(parts)


def test_fuzz_reading_and_comparing_never_raises():
    """A few thousand seeded cases: random deep and broken JSON, bracket runs, huge and special numbers, odd Unicode, empty and enormous
    texts."""
    rng = random.Random(20261114)
    began = time.perf_counter()
    tzs = (LON, CHI, TYO, 'UTC', 'Asia/Kolkata')
    for case in range(2500):
        sources = [_source(rng) for _ in range(rng.randint(0, 3))]
        try:
            compared(_reply(rng), sources, tz=rng.choice(tzs))
        except Exception as exc:  # noqa: BLE001
            pytest.fail(f'case {case} raised {type(exc).__name__}')
    assert time.perf_counter() - began < 60


# ------------------------------------------------------------------ linear and bounded

def _web(n):
    s, i = '', 0
    while len(s) < n:
        s += (f'Item {i} costs ${i}.{i % 100:02d} and ships in {i % 9 + 1} days from 2026-11-{1 + i % 28:02d} '
              f'at {i % 24:02d}:00. ')
        i += 1
    return s[:n]


def _read_ms(n):
    clear()
    t0 = time.perf_counter()
    values._sources((_web(n),), 'en', LON, NOW.date())
    return (time.perf_counter() - t0) * 1000


def test_reading_a_source_is_linear_in_its_length():
    _read_ms(3000)                                      # warm the language tables
    small = min(_read_ms(12_000) for _ in range(2))
    large = min(_read_ms(48_000) for _ in range(2))
    assert large < 7 * small, (small, large)            # 4 times the text: linear about 4, quadratic about 16


def test_all_sources_together_are_read_up_to_the_total_cap():
    clear()
    texts = tuple(_web(limits.SOURCE_CHARS) for _ in range(limits.TOTAL_CHARS // limits.SOURCE_CHARS + 2))
    src = values._sources(texts, 'en', LON, NOW.date())
    assert sum(len(t) for t in src.texts) <= limits.TOTAL_CHARS
