"""The running text of a picture is compared by its words: other line ends and one wrong letter cost that word, not the clause or the page."""
import json
import random
import re
import time
from pathlib import Path

import pytest

from services.agent.page_words import _key
from services.agent.source_transcription import RULE, Picture, compare

REAL = json.loads((Path(__file__).parent / 'fixtures/page_readings.json').read_text(encoding='utf-8'))
MARK = '[' + RULE['unclear'] + ']'


def page(*lines):
    return Picture(fields=[], tables=[], text=list(lines))


def said(*readings):
    return compare(*(page(*r) for r in readings))


def flat(lines):
    return ' '.join(' '.join(lines).split())


def test_other_line_ends_cost_nothing_and_ask_for_no_third_reading():
    whole, broken = REAL['letter']
    assert len(whole) != len(broken)
    got = said(whole, broken)
    assert flat(got.text.splitlines()) == flat(whole) and not got.differs and RULE['unclear'] not in got.text


def test_one_wrong_letter_costs_one_word():
    first, second, third = REAL['contract']
    got = said(first, second)
    assert got.differs and got.text.count(RULE['unclear']) == 1
    shown, whole = flat(got.text.splitlines()).replace(MARK, '@').split(), flat(first).split()
    assert len(shown) == len(whole) and [w for g, w in zip(shown, whole) if g != w] == ['month']
    settled = said(first, second, third)
    assert RULE['unclear'] not in settled.text and flat(settled.text.splitlines()) == flat(third)


@pytest.mark.parametrize('first, second, third, text', [
    (['The lease does not end in May'], ['The lease does end in May'], None, f'The lease does {MARK} end in May'),
    (['The lease does end in May'], ['The lease does not end in May'], None, f'The lease does {MARK} end in May'),
    (['The lease does end in May'], ['The lease does not end in May'], ['The lease does not end in May'], 'The lease does not end in May'),
    # each of the first two has another word right: the third has both
    (['The lease does not xnd in May of that year'], ['The lease does end in May of that year'], ['The lease does not end in May of that year'], 'The lease does not end in May of that year'),
    # a sum in a sentence: right only where two have it
    (['Late rent costs 20.00 EUR for each week'], ['Late rent costs 30.00 EUR for each week'], None, f'Late rent costs {MARK} EUR for each week'),
    (['Late rent costs 20.00 EUR for each week'], ['Late rent costs 30.00 EUR for each week'], ['Late rent costs 30.00 EUR for each week'], 'Late rent costs 30.00 EUR for each week'),
    # a word only the third has is no fact
    (['The key lies under the mat'], ['The key lies under the mat', 'and more'], ['The key lies under the mat', 'and other'], 'The key lies under the mat\nand ' + MARK)])
def test_a_word_stands_when_two_readings_have_it_there(first, second, third, text):
    got = said(first, second, *([third] if third else []))
    assert got.text.replace(' ' + MARK, '\n' + MARK) == text.replace(' ' + MARK, '\n' + MARK)


@pytest.mark.parametrize('first, second', [
    (['The tenant pays for dam-', 'age in the back room'], ['The tenant pays for damage in the back room']),
    (['The tenant pays for damage in the back room'], ['The tenant pays for dam-', 'age in the back room'])])
def test_a_word_broken_at_a_line_end_is_one_word(first, second):
    got = said(first, second)
    assert not got.differs and flat(got.text.splitlines()) == 'The tenant pays for damage in the back room'


def test_a_hyphen_that_belongs_to_the_word_stays_and_a_figure_is_never_joined():
    got = said(['It runs for twenty-', 'four months from May'], ['It runs for twenty-four months from May'])
    assert not got.differs and flat(got.text.splitlines()) == 'It runs for twenty-four months from May'
    got = said(['They re-sign the lease', 'in the month of May'], ['They resign the lease in the month of May'])
    assert got.differs and 're-sign' not in got.text and 'resign' not in got.text
    got = said(['It costs from 100-', '200 EUR for each day'], ['It costs from 100200 EUR for each day'])
    assert got.differs and '100200' not in got.text and '100-200' not in got.text


def test_two_columns_read_the_other_way_round():
    left = 'The left side tells how the roof is mended and when the roofer comes'
    right = 'The right side tells what the tenant has to do until the work is over'
    one, two = [left, right, 'Best regards from all'], [right, left, 'Best regards from', 'all']
    got = said(one, two)                                # shown, but where it belongs is open
    assert left in got.text and right in got.text and got.differs and got.text.count(RULE['unclear']) == 1
    for third, first in ((one, left), (two, right)):
        got = said(one, two, third)
        assert RULE['unclear'] not in got.text and got.text.startswith(first) and left in got.text and right in got.text


def test_a_short_line_with_a_sum_stays_a_fact_with_a_name():
    got = said(['Deposit 50.00 EUR', 'Thank you for your visit today'], ['Deposit 60.00 EUR', 'Thank you for your', 'visit today'])
    assert got.checks and 'Thank you for your visit today' in got.text and '50.00' not in got.text and got.differs


@pytest.mark.parametrize('readings', [
    ('The tenant not keep pets', 'The tenant may not pets', 'The tenant may keep pets'),        # each left another word out
    ('The tenant may keep pets', 'The tenant may not kecp pets', 'The tenant mag not keep pets'),
    ('The tenant may keep pets', 'The tenant mag not keep pets', 'The tenant may not kecp pets')])
def test_not_stands_when_two_of_three_have_it(readings):
    assert said(*([r + ' in the garden'] for r in readings)).text == 'The tenant may not keep pets in the garden'


@pytest.mark.parametrize('first, second, never', [
    (['Flat A', 'Rent 500 GBP', 'Flat B', 'Rent 700 GBP'], ['Flat A', 'Rent 700 GBP', 'Flat B', 'Rent 500 GBP'], ['500', '700']),
    (['The tenant pays:', 'Water', 'The landlord pays:', 'Roof'], ['The tenant pays:', 'Roof', 'The landlord pays:', 'Water'], ['Water', 'Roof']),
    (['Seller:', 'Helen Marsh', 'Buyer:', 'Samuel Ashdown'], ['Seller:', 'Samuel Ashdown', 'Buyer:', 'Helen Marsh'], ['Helen', 'Samuel'])])
def test_lines_that_changed_places_are_not_sure_and_the_third_decides(first, second, never):
    got = said(first, second)
    assert got.differs and not any(word in got.text for word in never)
    assert said(first, second, first).text.splitlines() == first and said(first, second, second).text.splitlines() == second


@pytest.mark.parametrize('first, second', [
    ("The beam is 6' long and stands in the hall", 'The beam is 6" long and stands in the hall'),
    ('The balance is -420.00 EUR at the end', 'The balance is 420.00 EUR at the end'),
    ('The balance is (420.00) EUR at the end', 'The balance is 420.00 EUR at the end'),
    ('The balance is GBP-\n420.00 at the end', 'The balance is GBP420.00 at the end')])
def test_a_sign_at_a_figure_counts(first, second):
    got = said(first.split('\n'), [second])
    assert got.differs and '6' not in got.text and (MARK + ' at the end' in got.text or MARK + ' EUR' in got.text or MARK + ' long' in got.text)


@pytest.mark.parametrize('one, two', [('250.000', '250.00'), ('5.000', '5'), ('12.500', '12.50'), ('1.450', '1.45')])
def test_a_quarter_of_a_million_is_not_two_hundred_and_fifty(one, two):
    got = said([f'The buyer pays {one} EUR for the house in May'], [f'The buyer pays {two} EUR for the house in May'])
    assert got.differs and one not in got.text and two + ' ' not in got.text
    fields = [Picture(fields=[{'name': 'Price', 'value': f'{x} EUR'}], tables=[], text=[]) for x in (one, two)]
    got = compare(*fields)
    assert got.differs and got.text == 'Price ' + RULE['unclear']


def test_the_same_name_twice_is_compared_in_its_order():
    def page(*values):
        return Picture(fields=[{'name': 'Light', 'value': f'{v} EUR'} for v in values], tables=[], text=[])
    got = compare(page(900, 500), page(500, 900))
    assert got.differs and '900' not in got.text and '500' not in got.text
    got = compare(page(900, 500), page(500, 900), page(500, 500))
    assert got.text.splitlines() == ['Light 500 EUR', 'Light 500 EUR']
    lines = Picture(fields=[], tables=[], text=['Flat A', 'Light 700 EUR', 'Flat B', 'Light 500 EUR'])
    got = compare(page(500, 700), lines)
    assert got.differs and '700' not in got.text and '500' not in got.text
    assert compare(page(500, 700), page(500, 700)).text.splitlines() == ['Light 500 EUR', 'Light 700 EUR']


def test_a_page_number_stands_and_a_bare_sum_asks_for_no_third_reading():
    got = said(['Clause one is agreed by both', '3'], ['Clause one is agreed by both', '3'])
    assert got.text.splitlines()[-1] == '3' and not got.differs
    got = said(['Total to pay', '1,450.00 EUR'], ['Total to pay', '1,450.00 EUR'])
    assert '1,450' not in got.text and not got.differs
    assert said(['Clause one is agreed by both', '3'], ['Clause one is agreed by both', '8']).differs


@pytest.mark.parametrize('first, second', [
    (['Total to pay', '1,450.00 EUR', 'Paid'], ['Total to pay', '1,450.00 EUR', 'Unpaid']),
    (['Total to pay', '1,450.00 EUR', 'Thank you for your order'], ['Total to pay', '1,450.00 EUR', 'VAT not included', 'Thank you for your order'])])
def test_a_difference_behind_a_bare_sum_is_one(first, second):
    got = said(first, second)
    assert got.differs and got.text.count(RULE['unclear']) == 2 and not said(first, second, first).differs


def test_a_question_is_no_answer():
    assert said(['The rent for May: paid?'], ['The rent for May: paid.']).differs


def test_a_word_joined_at_a_line_end_needs_its_whole_form_at_that_place():
    lines = ['The tenant may re-', 'sign the lease in May', 'The director may resign at any time']
    got = said(lines, [*lines[:2], 'The director may resign at any', 'time'])
    assert got.text.splitlines()[:2] == lines[:2] and not got.differs
    got = said(['Signed by Anna Smith-', 'Jones for all'], ['Signed by Anna Smith-Jones for all'])
    assert got.text == 'Signed by Anna Smith-Jones for all'


def test_an_amount_over_two_lines_and_two_apostrophes_are_the_same():
    got = said(['Late rent costs 30', 'EUR for each day', "You don\u2019t pay more"], ['Late rent costs 30 EUR for each day', "You don't pay more"])
    assert not got.differs and '30\nEUR' in got.text


def test_a_long_page_is_compared_in_a_few_seconds():
    r = random.Random(1)
    base = [r.choice('the of and to in is for on by with at from this that'.split()) for _ in range(2000)]
    pages = [[w if r.random() > .05 else f'zz{r.randrange(999)}' for w in base] for _ in range(3)]
    began = time.monotonic()
    got = said(*([' '.join(p[i:i + n]) for i in range(0, 2000, n)] for p, n in zip(pages, (12, 11, 13))))
    assert time.monotonic() - began < 20 and len(got.text.replace(MARK, '').split()) > 1500


def fits(shown, true):
    """Whether the words that stand, each mark for any words at all, can be this page."""
    at = {0}
    for word in shown:
        at = set(range(min(at), len(true) + 1)) if word is None else {i + 1 for i in at if i < len(true) and true[i] == word}
        if not at:
            return False
    return len(true) in at


def test_what_stands_without_a_mark_is_the_page_when_no_place_is_wrong_twice():
    """One fault in each reading, never at the same word: left out, misread, a word more, a word twice."""
    def faults(words):
        for i, w in enumerate(words):
            wrong = re.sub(r'\d', lambda m: str((int(m[0]) + 1) % 10), w, count=1) if re.search(r'\d', w) else w[:-1] + 'xz'
            for new in ([], [wrong], [w, 'extra'], [w, w]):
                yield i, [*words[:i], *new, *words[i + 1:]]
    r = random.Random(3)
    for sentence in ('The tenant may not keep pets in the garden', 'The client does not pay the fee of 300 EUR for each week'):
        words = sentence.split()
        every = list(faults(words))
        for _ in range(700):
            (i, a), (j, b), (k, c) = r.sample(every, 3)
            if len({i, j, k}) == 3:
                for readings in ((a, b, c), (a, b), (a, b, words)):
                    shown = said(*([' '.join(x)] for x in readings)).text.replace(MARK, '\0').replace('line 1 ' + RULE['unclear'], '\0')
                    assert fits([None if w == '\0' else _key(w) for w in shown.split()], [_key(w) for w in words]), '\n'.join([*map(' '.join, readings), shown])


def test_a_page_nobody_reads_alike_says_nothing():
    got = said(['Green hills are far away'], ['Seven boats lie in port'])
    assert got.differs and all(RULE['unclear'] in line for line in got.text.splitlines())


def damaged(line, r, rate):
    out = []
    for word in line.split():
        if r.random() < rate:
            if re.search(r'\d', word):
                word = re.sub(r'\d', lambda m: str((int(m[0]) + r.randint(1, 9)) % 10), word, count=1)
            elif r.random() < .4:
                continue
            else:
                word = word[:1] + r.choice('aeiou') + word[2:] + 'x'
        out.append(word)
    return ' '.join(out)


def broken(lines, r):
    out = []
    for line in lines:
        words = line.split()
        while words:
            n = len(words) if r.random() < .5 else r.randint(3, max(4, len(words)))
            out.append(' '.join(words[:n]))
            words = words[n:]
    return out


def test_nothing_one_reading_alone_has_ever_stands_and_little_is_lost():
    """120 pages with random faults: other line ends, wrong letters and figures, words left out, a line at another place."""
    lost = joined = 0
    began = time.monotonic()
    for seed in range(120):
        r = random.Random(seed)
        base = r.choice([REAL['contract'][2], REAL['letter'][0]])
        docs = []
        for _ in range(r.choice([2, 3, 3])):
            lines = [damaged(line, r, r.choice([0, .01, .05])) for line in base]
            if r.random() < .2:
                lines.insert(r.randrange(len(lines)), lines.pop(r.randrange(len(lines))))
            docs.append(broken([line for line in lines if line], r))
        keys = [[_key(w) for w in flat(d).split()] for d in docs]
        true = [_key(w) for w in flat(base).split()]
        beside = set(zip(true, true[1:]))
        words = []
        for line in said(*docs).text.splitlines():
            if line.endswith(' ' + RULE['unclear']):
                continue
            shown = [None if w == '@' else _key(w) for w in line.replace(MARK, '@').split()]
            words += [w for w in shown if w]
            assert all(sum(w in k for k in keys) >= 2 for w in shown if w), seed
            joined += sum((a, b) not in beside and sum((a, b) in set(zip(k, k[1:])) for k in keys) < 2 for a, b in zip(shown, shown[1:]) if a and b)
        have = list(words)
        for w in true:
            if w in have:
                have.remove(w)
            else:
                lost += 1 / len(true) / 120
    assert lost < .04 and joined <= 3, (lost, joined)
    assert time.monotonic() - began < 40
