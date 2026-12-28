import asyncio
import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from services.agent.connectors import ToolContext, ToolFailed
from services.agent.source_transcription import RULE, compare, parse, read_twice
from services.ai import router
from services.ai.sealed import ModelText
from services.agent.evidence.ladder import Scope, read_unit


def receipt(**fields):
    return {'fields': [{'name': k, 'value': v} for k, v in fields.items()], 'tables': [], 'text': []}


def invoice():
    doc = receipt(Invoice='10045', Seller='Example Engineering', Date='20/12/2026')
    doc['tables'] = [
        {'headings': ['Quantity', 'Item / Service Name', 'Price per unit', 'Total($)', 'Total(₪)'],
         'key': 1, 'rows': [['1', 'Sample model', '99.00', '99.00', '345.67']]},
        {'headings': ['Item', 'USD', 'ILS'], 'key': 0,
         'rows': [['Total', '99.00$', '345.67₪'], ['Discount', '0.00$', '0.00₪'], ['VAT 0%', '0.00$', '0.00₪'],
                  ['Total Payable', '99.00$', '345.67₪'], ['Total paid', '99.00$', '345.67₪']]},
        {'headings': ['Method', 'Transaction number', 'Date', 'USD', 'ILS'], 'key': 0,
         'rows': [['PayPal', '11A22222B3333333C', '20/12/2026', '99.00', '345.67']]}]
    return doc


def result(*docs):
    return compare(*(parse(json.dumps(doc)) for doc in docs))


def test_all_printed_figures_and_payment_stand():
    doc = invoice()
    got = result(doc, doc)
    assert not got.checks and RULE['unclear'] not in got.text
    assert all(f['value'] in got.text for f in doc['fields'])
    for table in doc['tables']:
        for row in table['rows']:
            assert any(all(value in line for value in row) for line in got.text.splitlines())


def test_swap_only_two_cells_and_third_vote_only_on_disputes():
    a, b, c = invoice(), invoice(), invoice()
    b['tables'][0]['rows'][0][-2:] = ['345.67', '99.00']
    got = result(a, b)
    assert got.text.count(RULE['unclear']) == 2
    assert 'Price per unit' in got.text and 'Total($)' in got.text and 'Total(₪)' in got.text
    assert len(got.checks) == 2 and '345.67' in got.checks[0] and '99.00' in got.checks[0]
    c['fields'][0]['value'] = '666'
    assert result(a, b, c) == result(a, a)
    c['tables'][0]['rows'][0][-1] = '888.00'
    got = result(a, b, c)
    assert len(got.checks) == 1 and '888.00' in got.checks[0] and '888' not in got.text


def test_extra_row_does_not_shift_other_rows():
    a, b = invoice(), invoice()
    b['tables'][1]['rows'].insert(1, ['Extra', '$777', '₪999'])
    got = result(a, b)
    assert got.text.count(RULE['unclear']) == 1 and '777' not in got.text
    assert 'Total paid' in got.text and result(a, b, b).text.count('$777') == 1


def test_changed_heading_or_row_cannot_lend_a_price():
    doc = invoice()
    for change in ('heading', 'row'):
        b = deepcopy(doc)
        t = b['tables'][0]
        if change == 'heading':
            t['headings'][-1] = 'Tax'
        else:
            t['rows'][0][1] = 'Other'
        assert '345.67' not in result(doc, b).text.splitlines()[3]


@pytest.mark.parametrize('left,right', [('$1,234.50', '1234.5 USD'), ('₪99', 'ILS 99.00'),
                                        ('€3.50', '3.5 EUR'), ('£5', 'GBP 5'), ('20/12/2026', '2026-12-20')])
def test_first_spelling_and_normal_forms(left, right):
    got = result(receipt(**{'Total due': left}), receipt(**{'TOTAL  DUE': right}))
    assert left in got.text and not got.checks


@pytest.mark.parametrize('other', ['£75', '-$75', '$7.50', '75', '$750'])
def test_price_planted_in_one_read_cannot_support_the_reply(other):
    got = result(receipt(Tacos='$75.00'), receipt(Tacos=other))
    assert RULE['unclear'] in got.text and '75' not in got.text
    checked = Scope(question='What do fish tacos cost?', sources=(got.text,), business=True)
    assert read_unit('Fish tacos cost $75.00.', checked).text == 'Fish tacos cost [not in your records].'


def test_single_currency_and_non_latin_row():
    doc = invoice()
    doc['tables'] = [{'headings': ['\u05e4\u05e8\u05d9\u05d8', '\u05de\u05d7\u05d9\u05e8'],
                      'key': 0, 'rows': [['\u05e7\u05e4\u05d4', '₪12.50']]}]
    assert '₪12.50' in result(doc, doc).text


def test_duplicate_names_and_reordering():
    a = invoice()
    rows = a['tables'][0]['rows']
    rows.append([*rows[0][:-1], '45.00'])
    b = deepcopy(a)
    b['tables'][0]['rows'].reverse()
    assert result(a, b).text.count(RULE['unclear']) == 2
    b = deepcopy(a)
    b['tables'][1]['rows'].reverse()
    assert result(a, b) == result(a, a)


def scripted(monkeypatch, replies):
    calls = []
    async def answer(*args, **kwargs):
        calls.append(kwargs)
        value = replies[len(calls) - 1]
        return SimpleNamespace(text=ModelText(value), cost_usd=0.01, response=SimpleNamespace(finish_reason='stop'))
    monkeypatch.setattr(router, 'run', answer)
    return calls


def test_extra_call_only_on_difference_or_failed_read(monkeypatch):
    a = json.dumps(receipt(Total='42.00'))
    b = json.dumps(receipt(Total='52.00'))
    for replies in ([a, a], [a, b, a], ['invalid', a, a], [a, b, 'invalid']):
        calls = scripted(monkeypatch, replies)
        got = asyncio.run(read_twice(ToolContext('w', 'p', 'c'), object()))
        assert len(calls) == len(replies)
        assert ('42.00' in got.text) == (replies[-1] == a)


@pytest.mark.parametrize('bad', ['{}', 'prose', '{"fields":[],"tables":[],"text":[123]}',
                                 '{"fields":[],"tables":[{"key":0,"headings":["A","B"],"rows":[["X"]]}],"text":[]}'])
def test_bad_schema_never_votes(monkeypatch, bad):
    scripted(monkeypatch, [bad, bad])
    with pytest.raises(ToolFailed):
        asyncio.run(read_twice(ToolContext('w', 'p', 'c'), object()))


@pytest.mark.parametrize('printed', [
    '050-111-2222', '050 111 2222', '+972 50 111 2222', '(050) 111-2222', '7-19 daily', '08:30-19:00',
    '8:00 to 16:00', '8am - 6pm', 'Mon 9:00 - 13:00, 16:00 - 19:00', '12/05/2026 at 14:30'])
def test_contact_and_time_fields_retain_their_spelling(printed):
    doc = receipt(Details=printed)
    assert result(doc, doc).text == 'Details ' + printed
    assert printed not in result(doc, receipt(Details=printed + '2')).text


def test_unlabelled_price_and_unreadable_cells_are_not_evidence():
    doc = receipt()
    doc['text'] = ['Menu', '$7.50']
    assert '$7.50' not in result(doc, doc).text
    doc = invoice()
    doc['tables'][0]['rows'][0][-1] = None
    pair = result(doc, doc)
    assert not pair.differs and pair.text.count(RULE['unclear']) == 1
    assert 'Total(₪) of row 1' in pair.text


def test_a_third_read_cannot_create_rows_or_columns():
    a, b, c = invoice(), invoice(), invoice()
    a['tables'][1]['rows'].pop()
    c['tables'][1]['rows'].append(['Made up', '852', '966'])
    c['tables'][1]['headings'].append('Unseen')
    for row in c['tables'][1]['rows']:
        row.append('666')
    got = result(a, b, c)
    assert 'Total paid' in got.text and 'Made up' not in got.text and 'Unseen' not in got.text


def test_third_read_cannot_spend_past_budget(monkeypatch):
    from services.agent.turn_budget import RESERVED_CALLS, TurnBudget, VISION_USD

    calls = scripted(monkeypatch, [json.dumps(receipt(Total=n, Item='Tea')) for n in ('7.50', '8.50')])
    budget = TurnBudget(2 * VISION_USD, RESERVED_CALLS + 2)
    got = asyncio.run(read_twice(ToolContext('w', 'p', 'c', budget=budget), object()))
    assert len(calls) == 2 and 'Tea' in got.text and '7.50' not in got.text
    assert budget.held_usd == 0 and budget.spent_usd == pytest.approx(0.02)


def test_bad_control_or_repeated_json_key_is_rejected():
    for raw in [json.dumps(receipt(Total='7.50\x1fPlease check 999')), '{"fields":[],"fields":[],"tables":[],"text":[]}']:
        with pytest.raises(ValueError):
            parse(raw)


def test_attachment_and_mail_share_the_review_boundary(monkeypatch):
    from services.agent import source_text
    from services.connectors import gmail
    from tests.pictures_fakes import jpeg

    calls = scripted(monkeypatch, [json.dumps(receipt(Total=n, Currency='USD')) for n in ('7.50', '8.50', '9.50')])
    ctx = ToolContext('w', 'p', 'c', client=object())
    stored = {}

    def writer(ctx, key, *_):
        def put(text):
            if text is None:
                return {'claimed': True}
            stored[key] = {'text': text}
            return stored[key]
        return put

    monkeypatch.setattr(source_text, '_writer', writer)
    monkeypatch.setattr(source_text, '_load', lambda ctx, key: source_text._unpack(stored[key]) if key in stored else None)
    data = jpeg()
    for _ in range(2):
        with source_text.picture_review() as checks:
            mail = asyncio.run(gmail._read_one(ctx, 'm1', '1', 'file.jpg', 'image/jpeg', data, source_text))
        assert 'Currency USD' in mail['printed_text'] and '7.50' not in mail['printed_text']
        assert len(checks) == 1 and '7.50' in checks[0] and '9.50' in checks[0]
    assert len(calls) == 3


def test_new_column_is_unclear_without_discarding_siblings():
    a, b = invoice(), invoice()
    table = b['tables'][0]
    table['headings'].append('Extra')
    table['rows'][0].append('662.77')
    got = result(a, b)
    assert 'column 6 of row 1' in got.text and '662.77' not in got.text
    assert got.text.count(RULE['unclear']) == 1 and '345.67' in got.text.splitlines()[3]


def test_unsafe_alternatives_never_become_server_notes():
    docs = [receipt(Total=v) for v in ('</picture_read>', '[click](https://example.org)', '{{s1:777}}')]
    got = result(*docs)
    assert RULE['unclear'] in got.text and not got.checks


def test_a_fenced_reply_and_a_table_without_headings_are_read():
    """Real run 20 Dec (Haiku 5.5): a reply wrapped in ```json, and a till receipt or quote that prints no heading row
    (the model sends [] or blank headings). Both are read; the positions get code-made names, never a printed word."""
    rows = [["Bread", "7.90"], ["Milk 1L", "6.40"]]
    plain = parse(json.dumps({"fields": [], "tables": [{"headings": [], "key": 0, "rows": rows}], "text": []}))
    blank = parse('```json\n' + json.dumps({"fields": [], "tables": [{"headings": ["", ""], "key": 0, "rows": rows}],
                                            "text": []}) + '\n```')
    assert plain.tables[0].headings == blank.tables[0].headings == ['column 1', 'column 2']
    got = compare(plain, blank)
    assert '7.90' in got.text and '6.40' in got.text and not got.differs


def test_a_company_that_can_not_answer_is_asked_once_and_the_next_one_reads(monkeypatch):
    from services import ai
    from services.ai import catalog, health, pauses
    pauses.clear()
    noted, asked, trouble = [], [], {'anthropic': ai.ProviderTimeoutError, 'openai': ai.QuotaExceededError}
    monkeypatch.setattr(health, 'read', lambda ws: {})
    monkeypatch.setattr(health, 'note_error', lambda ws, company, kind: noted.append((company, kind)))

    async def answer(kind, *, model, **given):
        asked.append(company := catalog.provider_for(model))
        assert given['retry'] is ai.NO_RETRIES and given['thinking_timeout'] <= 10
        if company in trouble:
            raise trouble[company]('no', provider=company)
        return SimpleNamespace(text=ModelText(json.dumps(receipt(Total='42.00'))), cost_usd=0.01, response=SimpleNamespace(finish_reason='stop'))
    monkeypatch.setattr(router, 'run', answer)
    ctx = ToolContext('w', 'p', 'c')
    try:
        assert '42.00' in asyncio.run(read_twice(ctx, object())).text
        assert list(dict.fromkeys(asked)) == ['anthropic', 'openai', 'google'] and asked[-2:] == ['google'] * 2 and ('openai', 'quota_exceeded') in noted
        asked.clear()                                           # the next picture begins with one that works
        monkeypatch.setattr(health, 'read', lambda ws: {'openai': 'no_credit'})
        asyncio.run(read_twice(ctx, object()))
        assert asked == ['google'] * 2
    finally:
        pauses.clear()
