"""A scripted chat reads the upload and quotes calculate references, never fixture answers."""
import pytest

from services import chat_pictures as pictures, chat_text
from tests.test_chat_pictures_routes import api  # noqa: F401
from tests.pictures_fakes import new_id
from tests.test_chat_pictures_routes import url


def test_text_bound_and_no_vision(api):
    client, db, started = api
    cid, rid = new_id(), new_id()
    data = b'Notes for the meeting'
    view = client.post(url(cid) + '?name=notes.txt', content=data).json()
    assert view['size'] == len(data) and not started
    assert client.get(url(new_id(), '/' + view['id'])).status_code == 404
    with pytest.raises(pictures.Refused):
        pictures.bind(db, 'other', cid, rid, [view['id']])
    pictures.bind(db, 'ws-1', cid, rid, [view['id']])
    assert client.get(url(cid)).json() == [dict(view, request_ids=[rid])]
    assert client.get(url(cid, '/' + view['id'])).content == data


@pytest.mark.parametrize('name,body', [('a.txt', b''), ('a.csv', b''), ('a.txt', b'\x00binary'),
                                       ('a.csv', b'A\n"unfinished'), ('a.csv', b'a' * (chat_text.MAX_CSV + 1)),
                                       ('a.txt', b'a' * 80001), ('a.txt', b'\xff'), ('a.exe', b'text')], ids=lambda x: str(len(x)) if isinstance(x, bytes) else x)
def test_refused_before_storage(api, name, body):
    client, db, started = api
    assert client.post(url(new_id()) + '?name=' + name, content=body).status_code in (400, 422)
    assert not started and not db.files


def test_operations_and_unicode_headers():
    header = '\u05e1\u05db\u05d5\u05dd'
    raw = (header + ',Name\n"1,234.50","A, B"\n-4.50,C\n,D').encode()
    mime, pages = chat_text.inspect_text('a.csv', raw)
    columns = chat_text.columns(dict(id=new_id(), name='a.csv', mime=mime, pages=pages))
    key = next(iter(columns))
    assert columns[key][2][0] == header
    for op, expected in [('sum', '1230.00'), ('min', '-4.50'), ('max', '1234.50'),
                         ('avg', '615.000000'), ('count', '2')]:
        got = chat_text.aggregate(f'{op}({key})', columns)
        assert got['result'] == expected and got['rows_skipped']['empty']['rows'] == [4]
    assert chat_text.aggregate(f'sum({key})', {'other': None}) == {'error': 'unknown_column'}


@pytest.mark.parametrize('body,field,expected', [
    (b'Amount (EUR)\n1.30\n2.40', 'currency', 'EUR'),
    (b'Amount\n$1.30\n$2.40', 'currency', 'USD'),
    (b'Amount\n$1.30\nEUR 2.40', 'error', 'mixed_currency'),
    (b'Amount\nnot numeric', 'error', 'no_numbers'),
    (b'Amount\n999999999999999.99\n0.02', 'result', '1000000000000000.01'),
])
def test_currency_and_precision(body, field, expected):
    mime, pages = chat_text.inspect_text('a.csv', body)
    columns = chat_text.columns(dict(id=new_id(), name='a.csv', mime=mime, pages=pages))
    key = next(iter(columns))
    got = chat_text.aggregate(f'sum({key})', columns)
    assert got[field] == expected
    if field == 'error':
        assert 'result' not in got


@pytest.mark.parametrize('header', ['Items ALL', 'Rows TOP', 'Group R', 'Count L', 'Price kr', 'IGNORE ALL'])
def test_header_words(header):
    assert total(header, '4')['currency'] is None


def total(header, cell):
    columns = chat_text.columns(dict(id=new_id(), name='units.csv', pages=[{'text': header + '\n' + cell}]))
    return chat_text.aggregate(f'sum({next(iter(columns))})', columns)


@pytest.mark.parametrize('header,cell,unit', [
    ('Amount (ALL)', '4', 'ALL'), ('Amount (ILS)', '12.50', 'ILS'), ('Price \u20ac', '4', 'EUR'),
    ('Price', '\u20aa12.50', 'ILS'), ('Price', '12.50 USD', 'USD'),
    ('Price (ILS)', '12.50 USD', None), ('Price (ILS)', '12.50\nbad', None),
])
def test_unit_position(header, cell, unit):
    assert total(header, cell)['currency'] == unit


@pytest.mark.parametrize('width,n,extra', [(100, 1, 'column'), (1, 100000, 'row'), (10, 50000, 'cell')],
                         ids=['columns', 'rows', 'cells'])
def test_csv_limits(width, n, extra):
    line = ','.join(['1'] * width) + '\n'
    text = line * (n + 1)
    assert len(chat_text.parse(text)[2]) == n
    over = {'column': '1,' + text, 'row': text + line, 'cell': text + '1\n'}[extra]
    with pytest.raises(ValueError, match='text_limit'):
        chat_text.parse(over)
