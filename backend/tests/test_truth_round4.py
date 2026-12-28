"""B2 part A fix round 4: the check can never take the reply down, its time is linear and bounded and off the event
loop, ordinal days are dates, and tool fields are read by their type.

Check 3 (the merge gate) blocked the merge on four things, each fixed at its cause:
  BL-1 deep JSON, a run of brackets, huge or infinite numbers raised out of the check into the reply's stream;
  BL-2 reading a source was quadratic, the whole conversation was one source with no cap, and the check ran on the
       event loop;
  BL-3 "on the 18th" was never compared with a typed date;
  BL-4 units in field names, numbers as strings, nested list counts and tied subjects held true sentences.
Each test below fails on ebb90ff5. Offline, no model call; the fuzz cases are seeded.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from datetime import datetime, timezone

import pytest

from services.agent import release as release_mod
from services.agent.evidence import ladder, sentences, values, zones

try:
    from services.agent.evidence import limits
except ImportError:         # before fix round 4: the same numbers, so each test fails on what it checks
    from types import SimpleNamespace
    limits = SimpleNamespace(SOURCE_CHARS=50_000, TOTAL_CHARS=250_000, UNIT_CHARS=4_000, HARD_S=5.0)

NOW = datetime(2026, 11, 14, 10, 0, tzinfo=timezone.utc)          # Saturday 14 Nov 2026
CHI, TYO, SYD, MEX, LON, ATH, TOR = ('America/Chicago', 'Asia/Tokyo', 'Australia/Sydney', 'America/Mexico_City',
                                     'Europe/London', 'Europe/Athens', 'America/Toronto')

CAL = ['calendar: {"events": [{"title": "Quarterly planning", "start": "2026-11-17T13:00:00-06:00", '
       '"end": "2026-11-17T14:30:00-06:00", "attendees": ["ana", "ben", "cho", "dev", "eli"]}, '
       '{"title": "Dentist", "start": "2026-11-19T08:15:00-06:00", "end": "2026-11-19T09:00:00-06:00"}]}']
INV = ['invoices: {"items": [{"number": "2026-0412", "amount": "185000", "currency": "JPY", "due_date": "2026-12-05", '
       '"status": "unpaid"}]}']
SHIP = ['shipment: {"tracking": "TBA318840022", "weight_kg": "4.2", "eta": "2026-11-18", "transit_business_days": 3}']
ROOM = ['bookings: {"room": "Garden suite", "nights": 3, "guests": 2, "check_in": "2026-11-27"}']


def clear():
    for c in (values._read, values._read_source, values._sources, values.zone_context,
              values.month_context, zones.mentions, zones.places_named,
              zones.site_zones, sentences._units):
        c.cache_clear()


def run(reply, sources, tz=LON, mode='t', currency=None, question='', check=None):
    more = {'check': check} if check is not None else {}
    scope = ladder.Scope(question=question, sources=tuple(([question] if question else []) + list(sources)), tz=tz,
                         now=NOW, currency=currency, business=(mode != 'n'), **more)
    return ladder.check_reply(reply, scope)


def held(reply, sources, **kw):
    got = run(reply, sources, **kw)
    return bool(got.missing or got.step.lines)


def roomy():
    """A check with a budget no test reaches: what is measured is the reading itself."""
    return ladder.Check('test')


# ------------------------------------------------------------------ BL-1: the check never takes the reply down

def deep(n, leaf='1'):
    return '{"a": ' * n + leaf + '}' * n


@pytest.mark.parametrize('sources, mode, question', [
    ([], 'n', 'Can you check this log for me? It has 40 lines. ' + '[' * 3000),
    (['x: ' + deep(1200)], 't', ''),
    (['x: ' + deep(5000)], 't', ''),
    (['x: ' + '[' * 5000 + '1' + ']' * 5000], 't', ''),
    (['{"big": 123456789012345678901234567890}'], 't', ''),
    (['{"x": 1e30}'], 't', ''),
    (['{"x": 1e300}'], 't', ''),
    (['{"amount": Infinity}'], 't', ''),
    (['{"amount": NaN, "total": -Infinity}'], 't', ''),
    (['{"amount": "12345678901234567890123456789012345678901234567890", "currency": "USD"}'], 't', ''),
    (['The total was ' + '9' * 5000 + ' dollars.'], 'w', ''),
])
def test_hostile_inputs_never_raise_and_are_read_inside_the_limits(sources, mode, question):
    clear()
    check = roomy()
    reply = 'It has 40 lines.' if question else 'The amount is $1. It has 40 lines.'
    got = run(reply, sources, mode=mode, question=question, currency='USD', check=check)
    assert 'check_failed' not in check.codes, 'the reading itself stays inside the limits; nothing is caught'
    assert len(got.said) == len(sentences.split(reply))


def test_space_grouping_preserves_counts_currency_and_separate_numbers():
    def numeric(text):
        return [(v.kind, v.amount) for v in values.values_in(text) if v.kind in {'number', 'money'}]

    assert numeric('Annual visitors: 35 000.') == [('number', 35000)]
    assert numeric('Annual visitors: 35 001.') == [('number', 35001)]
    assert numeric('The annual budget is USD 35 000.') == [('money', 35000)]
    assert numeric('Attendance: 1 234 567.') == [('number', 1234567)]
    assert numeric('Group sizes: 3 25.') == [('number', 3), ('number', 25)]
    assert numeric('Group sizes: 3  125.') == [('number', 3), ('number', 125)]
    assert numeric('Attendance: 35 and 000.') == [('number', 35), ('number', 0)]


def test_numbers_past_the_limits_are_no_value_and_equal_nothing():
    for text in ('123456789012345678901234567890', '1e30', 'Infinity'):
        clear()
        assert values._sources(('{"amount": %s, "currency": "USD"}' % text,), 'en', LON, NOW.date()).by_kind.get(
            'money', []) == []
    v = values.values_in('It costs $1.', 'en', LON, NOW)[0]
    assert not values._same_amount(v, values.Decimal('Infinity'))
    assert values._round(values.Decimal('1' * 24), values.Decimal('1e-24')) == values.Decimal('1' * 24)


def test_the_outer_boundary_catches_what_no_inner_guard_does(monkeypatch, caplog):
    def broken(*a, **k):
        raise MemoryError('planted')
    monkeypatch.setattr(ladder, 'ungiven', broken)
    check = ladder.Check('req-9')
    caplog.set_level(logging.WARNING, logger='services.agent.evidence.ladder')
    # S18.316 fix round 1, point 5: an amount that could not be checked is shown with the line under general figures
    assert ladder.read_unit('It costs $5.', ladder.Scope(check=check, business=True)) == ladder.Unit(
        'It costs $5.', general=True, names=('$5',))
    assert check.codes == ['check_failed'] and 'req-9' in caplog.text and 'MemoryError' in caplog.text


def test_a_failed_reader_of_private_numbers_hides_every_long_one(monkeypatch):
    from services.agent import sensitive

    def broken(*a, **k):
        raise ValueError('planted')
    monkeypatch.setattr(sensitive, 'mask_after', broken)
    got = run('Your card is 4580 1234 5678 9010. Call me later.', [], mode='n')
    assert got.said == ['Your card is \u2022\u2022\u2022\u2022.', 'Call me later.']
    assert {'kind': 'reply', 'code': 'check_failed'} in got.step.notes


# ------------------------------------------------------------------ BL-1: fuzz and properties (seeded)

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


def test_fuzz_the_check_never_raises_and_never_needs_its_boundary():
    """A few thousand seeded cases: random deep and broken JSON, bracket runs, huge and special numbers, odd Unicode,
    empty and enormous replies. Nothing leaves the boundary, and nothing inside the check fails either (the
    boundary is a guard, never a crutch)."""
    rng = random.Random(20261114)
    began = time.perf_counter()
    tzs = (LON, CHI, TYO, 'UTC', 'Asia/Kolkata')
    for case in range(2500):
        sources = [_source(rng) for _ in range(rng.randint(0, 3))]
        reply = _reply(rng)
        check = roomy()
        try:
            run(reply, sources, tz=rng.choice(tzs), mode=rng.choice('twn'), currency=rng.choice([None, 'USD', 'JPY']),
                check=check)
        except Exception as exc:  # noqa: BLE001
            pytest.fail(f'case {case} raised {type(exc).__name__} out of the boundary')
        assert 'check_failed' not in check.codes, f'case {case}: the check failed inside its boundary'
    assert time.perf_counter() - began < 60


def test_property_values_read_any_text_without_raising():
    rng = random.Random(7)
    for _ in range(1500):
        text = _source(rng) + ' ' + _reply(rng)[:2000]
        clear()
        values.values_in(text[:limits.UNIT_CHARS], 'en', LON, NOW)
        values._sources((text,), 'en', LON, NOW.date())


# ------------------------------------------------------------------ BL-2: linear, bounded, off the event loop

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
    assert sum(len(t) for t in src.texts) <= limits.TOTAL_CHARS and src.partial


def test_the_release_keeps_its_own_limit_when_a_check_ignores_its_budget(monkeypatch):
    monkeypatch.setattr(limits, 'HARD_S', 0.05)

    def stuck(sentence, before, written=None):
        time.sleep(0.3)
        return {}

    async def go():
        r = release_mod.Release(None)
        r.bind(stuck)
        await r.piece('Your card is 4111 1111 1111 1111. Thanks. ')
        await r.close()
        return r, await ladder.finish(r, 'en')
    r, step = asyncio.run(go())
    assert r.unchecked == ['over_budget']
    assert r.said == 'Your card is \u2022\u2022\u2022\u20221111. Thanks.', 'a private number is hidden also when nothing else was read'
    assert {'kind': 'reply', 'code': 'over_budget'} in step.notes


# ------------------------------------------------------------------ BL-3: ordinal days are dates


@pytest.mark.parametrize('reply', ['Take the 2nd option.', 'The office is on the 3rd floor.',
                                   'She finished in 1st place.', 'This is the 4th time on the 2nd floor.'])
def test_an_ordinal_that_is_no_date_stays_an_ordinal(reply):
    assert not any(v.kind == 'date' for v in values.values_in(reply, 'en', LON, NOW))
    assert not held(reply, CAL, tz=CHI)
