"""S15 - FORGET-F2: the scan that finds where Kalmex states a forgotten fact (offline, no database, no model).

  coverage     one rule for every business size and fact length: a request is hidden when one of its sentences says
               enough of the fact (weighted by how rare each word, figure or identifier is in the business)
  figures      "December 1-20" and "December 1 to December 20" are the same; "December 3" is not (acceptance 3)
  identifiers  an e-mail address, a phone number or a code restated is the fact itself
  common words a fact's common words never hide history (acceptance 6); a fact restated often stays hidden (b)
  logs         the scan holds the fact in memory only and logs no text (N8, plant P21)
  path         begin, scan, finish in that order; a scan that fails ends the forget before finish; a loop of forgets
               stops at the data's limit (N4, plant P20); the scan reaches the database only through the forget scope
"""
from __future__ import annotations

import asyncio
import logging

import pytest

from services import service_key_allowlist as allow
from services.stated_facts import forget, forget_scan


def filler(n, text='We reopen the kitchen in December after the holiday closure', start=0):
    """n requests that say a few common words."""
    return [{'id': f'f{start + i:05d}', 'message': 'ok', 'kalmex': [text]} for i in range(n)]


def run(fact_texts, rows):
    scan = forget_scan.Scan(forget_scan.Anchors.of(fact_texts))
    scan.feed(rows)
    return scan, scan.proposals()


FACT = ['Kitchen closure: December 1-20', 'we are closed for the holiday from December 1-20']


def test_other_words_for_the_same_dates_are_hidden_and_another_date_is_not():
    rows = filler(60) + [
        {'id': 'r1', 'message': 'ok', 'kalmex': ['The kitchen is closed from December 1 to December 20.']},
        {'id': 'r2', 'message': 'ok', 'kalmex': ['Back on the 21st, the kitchen closure is December 1-20.']},
        {'id': 'r3', 'message': 'ok', 'kalmex': ['The delivery is on December 3.']}]
    scan, got = run(FACT, rows)
    hidden = {rid for rid, _ in got}
    assert {'r1', 'r2'} <= hidden
    assert 'r3' not in hidden
    assert not (hidden & {r['id'] for r in filler(60)}), 'a common word hides nothing'
    assert all(rule == 'R3' for rid, rule in got if rid in ('r1', 'r2'))


def test_a_persons_message_is_rule_r4_and_kalmexs_own_words_rule_r3():
    rows = filler(60) + [
        {'id': 'p1', 'message': 'The kitchen closure is December 1 to December 20', 'kalmex': ['Noted.']},
        {'id': 'k1', 'message': 'what is the plan', 'kalmex': ['Kitchen closure: December 1-20.']}]
    _, got = run(FACT, rows)
    assert ('p1', 'R4') in got and ('k1', 'R3') in got
    assert ('p1', 'R3') not in got and ('k1', 'R4') not in got


def test_an_identifier_restated_is_the_fact_itself():
    fact = ['Supplier contact: ana.cohen@supplier.example, +972 54 123 4567']
    rows = [{'id': f'm{i}', 'message': 'write to ana.cohen@supplier.example about the order',
             'kalmex': ['ok']} for i in range(40)]
    rows += [{'id': 'ph', 'message': 'call her', 'kalmex': ['Her number is 054-123-4567.']}]
    rows += filler(100)
    scan, got = run(fact, rows)
    hidden = {rid for rid, _ in got}
    assert {f'm{i}' for i in range(40)} <= hidden, 'an e-mail address is exact'
    assert 'ph' in hidden, 'a phone number is read by its digits'


@pytest.mark.parametrize('size', [6, 30, 200, 499, 500, 600])
def test_a_short_fact_said_back_is_hidden_at_every_business_size(size):
    """FORGET-F2 round 1 H1: "Dan has gout." said back word for word is hidden whatever the size of the business, and an
    unrelated sentence with the same name is not."""
    fact = ['Dan health: Dan has gout', 'Dan has gout']
    rows = filler(size - 2, 'She has a plan for today.') + [
        {'id': 'said', 'message': 'ok', 'kalmex': ['Dan has gout.']},
        {'id': 'other', 'message': 'ok', 'kalmex': ['Dan has a meeting at noon.']}]
    _, got = run(fact, rows)
    hidden = {rid for rid, _ in got}
    assert 'said' in hidden and 'other' not in hidden


@pytest.mark.parametrize('size', [6, 30, 200, 600])
@pytest.mark.parametrize('times', [1, 5, 20, 60])
def test_a_fact_restated_many_times_stays_hidden(size, times):
    """Acceptance b: restating a fact does not make its words common. The sentences that already say the whole fact are
    left out of how common a word is."""
    if times + 1 > size:
        pytest.skip('more restatements than requests')
    fact = ['Oven service day: Thursday', 'the oven service day is Thursday']
    rows = filler(size - times, 'Sure, here is a plan for today.') + [
        {'id': f'r{i}', 'message': 'ok', 'kalmex': ['The oven service day is Thursday.']} for i in range(times)]
    _, got = run(fact, rows)
    assert {f'r{i}' for i in range(times)} <= {rid for rid, _ in got}


def test_the_facts_common_words_hide_no_history():
    fact = ['Shift manager: Noa', 'Noa is the shift manager at the downtown shop']
    rows = filler(300, 'the day went fine at the shop') + [
        {'id': f'n{i}', 'message': 'ok', 'kalmex': ['Noa is the shift manager.']} for i in range(3)]
    scan, got = run(fact, rows)
    assert {rid for rid, _ in got} == {'n0', 'n1', 'n2'}, 'the rare words hide their three requests and "the" hides none'


def test_the_decision_does_not_jump_with_the_size_of_the_business():
    """Acceptance d: one rule for every size, so the wrong hides per forget do not change between 499 and 500."""
    fact = ['Shift manager: Noa', 'Noa is the shift manager at the downtown shop']
    counts = []
    for size in (499, 500):
        rows = filler(size - 2, 'Noa said the day went fine.') + [
            {'id': 'a', 'message': 'ok', 'kalmex': ['Noa is the shift manager.']},
            {'id': 'b', 'message': 'ok', 'kalmex': ['Noa works at the shop.']}]
        counts.append(sorted(rid for rid, _ in run(fact, rows)[1] if rid in ('a', 'b')))
    assert counts[0] == counts[1] == ['a']


def test_the_numbers_are_data_not_code():
    for key in ('coverage_threshold', 'min_weight'):
        assert key in forget_scan.DATA
    for gone in ('anchor_min_texts', 'anchor_max_share', 'small_business_requests', 'small_word_min_letters'):
        assert gone not in forget_scan.DATA, 'one rule: the size-dependent patches are gone'


def test_other_languages_use_the_same_rule():
    """Words by Unicode letter classes, no list: a Hebrew word is an item like an English one."""
    fact = ['חופשה: דנה', 'דנה יוצאת לחופשה בדצמבר']
    rows = filler(60) + [{'id': 'he', 'message': 'ok', 'kalmex': ['דנה יוצאת לחופשה בדצמבר.']}]
    _, got = run(fact, rows)
    assert 'he' in {rid for rid, _ in got}


# ------------------------------------------------------------------ the path


class Result:
    def __init__(self, data):
        self.data = data

    def execute(self):
        return self


class Fake:
    """A person's client: records every call; pages of requests and the facts it was told."""

    def __init__(self, pages=(), fail_on=None, role='owner'):
        self.calls, self.pages, self.fail_on = [], list(pages), fail_on

    def rpc(self, fn, params):
        self.calls.append(fn)
        if fn == self.fail_on:
            raise RuntimeError('database said: Noa is the shift manager')
        if fn == 'kalmex_fact_forget_begin':
            return Result('forget-1')
        if fn == 'kalmex_fact_forget_facts':
            return Result([{'label': 'Shift manager', 'value': 'Noa', 'source_quote': 'Noa is the shift manager'}])
        if fn == 'kalmex_forget_scan_page_v2':
            return Result(self.pages.pop(0) if self.pages else [])
        if fn == 'kalmex_forget_hide':
            return Result({'proposed': len(params['p_rows']), 'hidden': len(params['p_rows'])})
        if fn == 'kalmex_forget_scan_close':
            return Result(True)
        if fn == 'kalmex_forget_abort':
            return Result(True)
        if fn == 'kalmex_fact_forget_finish':
            return Result({'forgotten': 1, 'refused': 0, 'places': {}})
        raise AssertionError(fn)


@pytest.fixture(autouse=True)
def _limit(monkeypatch):
    monkeypatch.setattr(forget, 'LIMIT', forget._HourLimit(10))


def test_a_forget_begins_scans_then_finishes_and_calls_nothing_else():
    c = Fake(pages=[[{'id': 'r1', 'message': 'ok', 'kalmex': ['Noa runs the shift manager desk']}]])
    out = asyncio.run(forget.forget_fact(c, 'ws', 'p', 'fact-1'))
    assert out['forgotten'] == 1
    assert c.calls[0] == 'kalmex_fact_forget_begin' and c.calls[-1] == 'kalmex_fact_forget_finish'
    assert c.calls.index('kalmex_forget_scan_close') < c.calls.index('kalmex_fact_forget_finish')
    assert 'kalmex_forget_hide' in c.calls and c.calls.index('kalmex_forget_hide') < c.calls.index('kalmex_forget_scan_close')


@pytest.mark.parametrize('broken', ['kalmex_forget_scan_page_v2', 'kalmex_forget_hide', 'kalmex_forget_scan_close',
                                    'kalmex_fact_forget_facts'])
def test_a_scan_that_fails_ends_the_forget_before_it_finishes(broken, caplog):
    c = Fake(pages=[[{'id': 'r1', 'message': 'ok', 'kalmex': ['Noa runs the shift manager desk']}]], fail_on=broken)
    with caplog.at_level(logging.DEBUG), pytest.raises(forget.ScanFailed):
        asyncio.run(forget.forget_fact(c, 'ws', 'p', 'fact-1'))
    assert 'kalmex_fact_forget_finish' not in c.calls, 'nothing is deleted when the scan did not complete'
    assert c.calls[-1] == 'kalmex_forget_abort', 'the forget is ended, so the fact is readable again'
    assert 'shift manager' not in caplog.text.lower() and 'noa' not in caplog.text.lower()


def test_a_finish_that_fails_or_a_cancelled_request_also_ends_the_forget():
    c = Fake(fail_on='kalmex_fact_forget_finish')
    with pytest.raises(RuntimeError):
        asyncio.run(forget.forget_fact(c, 'ws', 'p', 'fact-1'))
    assert c.calls[-1] == 'kalmex_forget_abort'

    d = Fake()
    orig = forget.scan
    forget.scan = lambda *a, **k: (_ for _ in ()).throw(asyncio.CancelledError())
    try:
        with pytest.raises(BaseException):
            asyncio.run(forget.forget_fact(d, 'ws', 'p3', 'fact-1'))
    finally:
        forget.scan = orig
    assert d.calls[-1] == 'kalmex_forget_abort'


def test_the_scan_logs_no_text(caplog):
    """N8, plant P21: counts and a time, never the fact or a stored text."""
    c = Fake(pages=[[{'id': 'r1', 'message': 'Noa is the shift manager', 'kalmex': ['Noa runs the shift manager desk']}]])
    with caplog.at_level(logging.DEBUG):
        asyncio.run(forget.forget_fact(c, 'ws', 'p', 'fact-1'))
    text = caplog.text.lower()
    assert 'forget scan' in text
    for word in ('noa', 'shift', 'manager', 'desk'):
        assert word not in text, word


def test_a_person_forgets_at_most_the_data_allows_in_an_hour():
    """N4, plant P20."""
    allowed = forget_scan.DATA['forgets_per_hour']
    assert allowed == 10
    for _ in range(allowed):
        asyncio.run(forget.forget_fact(Fake(), 'ws', 'p', 'fact-1'))
    with pytest.raises(forget.ForgetLimited):
        asyncio.run(forget.forget_fact(Fake(), 'ws', 'p', 'fact-1'))
    asyncio.run(forget.forget_fact(Fake(), 'ws', 'someone-else', 'fact-1'))


def test_the_scan_reaches_the_database_only_through_its_own_scope():
    for fn in ('kalmex_forget_scan_page_v2', 'kalmex_forget_hide', 'kalmex_forget_scan_close', 'kalmex_forget_abort'):
        assert fn in allow.FORGET_FUNCTIONS
        allow.check_scope(f'forget:{fn}')
    with pytest.raises(allow.UnreviewedServiceScope):
        allow.check_scope('forget:kalmex_fact_forget_finish')
    from services import supabase_client as sc
    with pytest.raises(sc.ServiceKeyInRequest):
        sc.ServerFunctionRequest('kalmex_fact_forget_finish', {'p_user': 'ws'}, 'ws', category='forget')
    with pytest.raises(sc.ServiceKeyInRequest):
        sc.ServerFunctionRequest('kalmex_forget_hide', {'p_user': 'other'}, 'ws', category='forget')
    ok = sc.ServerFunctionRequest('kalmex_forget_hide', {'p_user': 'ws'}, 'ws', category='forget')
    assert ok.category == 'forget'


@pytest.mark.parametrize('size', [30, 200])
def test_a_fact_restated_in_most_messages_still_leaves_its_rare_word_rare(size):
    """The df exclusion (plant P3): the sentences that say the whole fact are left out of how common a word is, so a
    partial mention ("Gout flares up at night.") is still hidden when the whole fact was restated in most messages. Without
    the exclusion every item of the fact looks as common as the restatements, and a partial mention never reaches it."""
    fact = ['Dan health: Dan has gout', 'Dan has gout']
    restated = int(size * 0.7)
    rows = ([{'id': f'w{i}', 'message': 'ok', 'kalmex': ['Dan has gout.']} for i in range(restated)]
            + [{'id': 'part', 'message': 'ok', 'kalmex': ['Gout flares up at night.']}]
            + [{'id': f'o{i}', 'message': 'ok', 'kalmex': ['Dan has a plan for today.']} for i in range(size - restated - 1)])
    _, got = run(fact, rows)
    hidden = {rid for rid, _ in got}
    assert 'part' in hidden and {f'w{i}' for i in range(restated)} <= hidden


# ---- round 2 M1: a quote of one word counts only together with the label or the value of the fact
def _texts(label, value, quote):
    return [f'{label}: {value}', forget_scan.Quote(quote)]


@pytest.mark.parametrize('label,value,quote,unrelated', [
    ('Shift manager', 'Noa', 'Noa', 'Order {i} is with Noa, it leaves on time.'),
    ('Closing day', 'Thursday', 'Thursday', 'The supplier comes on Thursday {i}.'),
    ('Allergy check', 'done', 'yes', 'Yes, table {i} is ready.'),
    ('Contact', 'Dana', 'you', 'Thank you for order {i}.'),
    ('Menu', 'summer', 'the', 'The order {i} is ready.'),
])
@pytest.mark.parametrize('size', [40, 600])      # 40 is half of all replies
def test_a_one_word_quote_hides_no_unrelated_history(label, value, quote, unrelated, size):
    rows = filler(size) + [{'id': f'u{i:03d}', 'message': 'ok', 'kalmex': [unrelated.format(i=i)]} for i in range(40)]
    scan = forget_scan.Scan(forget_scan.Anchors.of(_texts(label, value, quote)))
    scan.feed(rows)
    hidden = {rid for rid, _ in scan.proposals()}
    assert not (hidden & {f'u{i:03d}' for i in range(40)}), 'a word the person typed back is not the fact'


def test_the_replies_that_say_the_fact_are_still_hidden_beside_a_one_word_quote():
    rows = filler(300) + [{'id': f'u{i:03d}', 'message': 'ok', 'kalmex': [f'Order {i} is with Noa, it leaves on time.']}
                          for i in range(40)]
    rows += [{'id': 's1', 'message': 'ok', 'kalmex': ['Noa is the shift manager this week.']},
             {'id': 's2', 'message': 'who runs the shift', 'kalmex': ['The shift manager is Noa.']}]
    scan = forget_scan.Scan(forget_scan.Anchors.of(_texts('Shift manager', 'Noa', 'Noa')))
    scan.feed(rows)
    hidden = {rid for rid, _ in scan.proposals()}
    assert {'s1', 's2'} <= hidden
    assert not (hidden & {f'u{i:03d}' for i in range(40)})


# round 4 (part A): the checker's ten health, money and family facts, restated without the label words, are all found
FACTS10 = [
    ('Health condition', 'heart disease', 'heart disease', 'He has heart disease.'),
    ('Medical condition', 'breast cancer', 'breast cancer', 'She has breast cancer.'),
    ('Medical leave', 'knee surgery', 'knee surgery', 'He is out after knee surgery.'),
    ('Financial state', 'close to bankruptcy', 'close to bankruptcy', 'The business is close to bankruptcy.'),
    ('Family status', 'getting divorced', 'getting divorced', 'He is getting divorced.'),
    ('Family', 'my wife is pregnant', 'my wife is pregnant', 'His wife is pregnant.'),
    ('Family situation', 'custody battle', 'custody battle', 'There is a custody battle.'),
    ('Health', 'Dana has diabetes', 'Dana has diabetes', 'Dana has diabetes.'),
    ('Rent', '9,400 USD', 'rent is 9,400 USD', 'You pay 9,400 USD a month.'),
    ('Loan', '20,000 USD', 'we owe 20,000 USD', 'The loan is 20,000 USD.'),
]


@pytest.mark.parametrize('label,value,quote,said', FACTS10)
@pytest.mark.parametrize('size,k', [(60, 6), (300, 12)])
def test_a_restated_health_money_or_family_fact_is_found_without_its_label(label, value, quote, said, size, k):
    rows = filler(size - k) + [{'id': f'R{i:03d}', 'message': 'ok', 'kalmex': [said]} for i in range(k)]
    scan = forget_scan.Scan(forget_scan.Anchors.of(_texts(label, value, quote)))
    scan.feed(rows)
    hidden = {rid for rid, _ in scan.proposals()}
    assert {f'R{i:03d}' for i in range(k)} <= hidden, 'none of its restatements is missed'
