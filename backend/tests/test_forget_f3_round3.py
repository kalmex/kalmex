"""FORGET-F3 round 3 (offline, no database, no model): the forget scan judges only words a person or a source gave, never
Kalmex's own lines (the answer's own_lines spans); the stopped-by-forget line names nothing that was forgotten."""
from services.brain.words import words
from services.stated_facts import forget_scan

FACT = ['Shops: We have 3 shops']


def run(rows):
    scan = forget_scan.Scan(forget_scan.Anchors.of(FACT))
    scan.feed(rows)
    return scan.proposals()


def filler(n):
    return [{'id': f'f{i:04d}', 'message': 'ok', 'kalmex': ['We reopen in December after the holiday']} for i in range(n)]


def test_an_own_line_of_kalmex_is_not_judged():
    line = 'Searched the web (3)'
    answer = 'Two tenders are open in Haifa.\n\n' + line
    own = [[len(answer) - len(line), len(answer)]]
    row = {'id': 'r1', 'message': 'ok', 'kalmex': [], 'answer': answer, 'own': own}
    assert run(filler(40) + [row]) == []


def test_a_real_match_elsewhere_in_the_same_answer_still_counts():
    line = 'Searched the web (3)'
    answer = 'You have 3 shops in the north.\n\n' + line
    own = [[len(answer) - len(line), len(answer)]]
    row = {'id': 'r2', 'message': 'ok', 'kalmex': [], 'answer': answer, 'own': own}
    assert run(filler(40) + [row]) == [('r2', 'R3')]


def test_without_own_cuts_only_the_spans_and_survives_bad_spans():
    assert forget_scan.without_own('abc def ghi', [[4, 8]]) == 'abc ghi'
    assert forget_scan.without_own('abc', [[5, 9], ['x'], None, [2, 1]]) == 'abc'
    assert forget_scan.without_own('abc', None) == 'abc'


def test_the_forgotten_stop_line_names_nothing():
    line = words('work.stopped.forgotten')
    assert line.startswith('Stopped.') and len(line) > len('Stopped.')


def test_a_value_put_into_an_own_line_is_judged():
    """Round 4 (T1): "Read: <address>" is Kalmex's line, but the address is a value the person gave."""
    fact = ['Price list: https://example.org/prices-2026']
    line = 'Read: https://example.org/prices-2026; Searched the web (3)'
    answer = 'Two tenders are open.\n\n' + line
    row = {'id': 'r9', 'message': 'ok', 'kalmex': [], 'answer': answer, 'own': [[len(answer) - len(line), len(answer)]]}
    scan = forget_scan.Scan(forget_scan.Anchors.of(fact))
    scan.feed(filler(40) + [row])
    assert scan.proposals() == [('r9', 'R3')]
