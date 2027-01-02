"""Replay anonymised replies through the product parser and matcher."""

import json
from pathlib import Path

from services.agent.source_transcription import RULE, compare, parse

CASES = json.loads(Path(__file__).with_name('picture_match.json').read_text(encoding='utf8'))


def picture(fields=(), text=(), rows=(), headings=()):
    tables = [{'headings': list(headings), 'key': 0, 'rows': list(rows)}] if rows else []
    return parse(json.dumps({'fields': [dict(name=n, value=v) for n, v in fields], 'tables': tables, 'text': list(text)}))


def test_recorded_invoice():
    got = compare(*map(parse, CASES['invoice']))
    lines = got.text.splitlines()
    for label, values in [('Total Payable', ['99.00$', '345.67₪']), ('Discount', ['0.00$', '0.00₪']),
                          ('10045', []), ('Paypal', ['20/12/2026']), ('Sample item', ['99.00', '345.67'])]:
        matches = [line for line in lines if label in line]
        assert len(matches) == 1 and all(v in matches[0] for v in values)
    assert sum('20/12/2026' in line and 'Paypal' not in line for line in lines) == 1
    assert got.text.count('99.00$') == 3
    assert 'Example Company' in got.text and '0500000000' in got.text
    assert got.text.count('Example Company') == 1 and got.text.count('Copy') == 1
    assert 'field 3 ' + RULE['unclear'] in lines and 'Phone continuation' not in got.text, 'what one reading alone saw is not told as read'


def test_recorded_till():
    a, b, c = map(parse, CASES['till'])
    assert compare(a, b, c) == compare(a, b)
    for first, second in [(a, b), (a, c), (c, b)]:
        got = compare(first, second)
        assert not got.differs and RULE['unclear'] not in got.text
        for label, amount in a.tables[0].rows:
            assert sum(label in line and amount in line for line in got.text.splitlines()) == 1


def test_shared_words_and_typo():
    a, b = map(parse, CASES['quote'])
    assert not compare(a, b).differs
    rows = a.tables[0].rows
    fields = picture(fields=[rows[2], rows[1], rows[0], rows[3]])
    assert compare(a, fields).text.splitlines()[:4] == [' '.join(row) for row in rows]
    fields.fields[0].value, fields.fields[2].value = '38.00', '41.00'
    got = compare(a, fields)
    assert '38.00' not in got.text and '41.00' not in got.text and '52.00' in got.text
    b.tables[0].rows[0][0] += 't'
    assert '38.00' not in compare(a, b).text


def test_lines_repeats_and_votes():
    a = picture(fields=[('Tea', '$4'), ('Tea', '$6'), ('Date', '20/12/2026'), ('City', 'New York')])
    b = picture(text=['Tea: $6', 'Tea 5 USD', 'Date 2026-12-20', 'City: New York', 'Milk 7.50'])
    got = compare(a, b)
    # two lines of the same name are compared in their order: $6 stands second in one reading and first in the other
    assert '$4' not in got.text and '$6' not in got.text and '7.50' not in got.text
    assert '20/12/2026' in got.text and 'City New York' in got.text
    assert [line for line in got.text.splitlines() if RULE['unclear'] in line] == [f'{what} ' + RULE['unclear'] for what in ('Tea', 'Tea', 'line 5')]
    c = picture(rows=[['Tea', '$4'], ['Milk', '7.50'], ['New', '888']])
    got = compare(a, b, c)
    assert '$4' in got.text and 'Milk 7.50' in got.text and '888' not in got.text


def test_no_single_read_can_vote_twice():
    a = picture(fields=[('Bread', '7.90')], rows=[['Bread', '7.90']])
    assert '7.90' not in compare(a, picture()).text
    assert compare(a, picture(text=['Bread 7.90'])).text == 'Bread 7.90'


def test_positional_columns_and_numeric_orphans():
    for price in ('$ 7.50', '7.50 USD', '1,000.00'):
        doc = picture(text=[price])
        assert price not in compare(doc, doc).text
    a = picture(rows=[['Bread', '2', '7.90']])
    b = picture(rows=[['Bread', '7.90', '2']], headings=['Item', 'Qty', 'Amount'])
    got = compare(a, b)
    assert got.text.count(RULE['unclear']) == 2 and '7.90' not in got.text


def test_multicolumn_fields_and_header_lines():
    a = picture(fields=[('Ship to', 'Example Street 8'), ('Document', '10045')],
                rows=[['Cut', '20', '30']], headings=['Item', 'Unit', 'Total'])
    b = picture(fields=[('Cut Total', '30'), ('Cut Unit', '20')],
                text=['Ship to: Example Street 8', 'Document 10045'])
    got = compare(a, b)
    assert got.text.splitlines() == ['Ship to Example Street 8', 'Document 10045', 'Cut Unit 20', 'Cut Total 30']
    assert not got.differs


def test_repeated_amount_keeps_each_whole_label():
    doc = picture(fields=[('Total', '99.00')], rows=[['Order', '99.00']], headings=['Item', 'Total'])
    assert compare(doc, doc).text.count('99.00') == 2
    a = picture(rows=[['Cut', '20', '30']], headings=['Item', 'Unit ($)', 'Total ($)'])
    b = picture(fields=[('Cut USD', '20')])
    assert '20' not in compare(a, b).text


def test_third_cannot_confirm_a_heading_that_only_one_read_printed():
    a = picture(rows=[['Cut', '20']], headings=['Item', 'Cost 987'])
    b = picture()
    c = picture(rows=[['Cut', '20']])
    got = compare(a, b, c)
    assert '20' in got.text and '987' not in got.text
