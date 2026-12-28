"""What a stranger's mail can hold, and what of it reaches the rest (connectors/gmail.py)."""
import asyncio
import base64
from types import SimpleNamespace

import httpx
import pytest

from services.connectors import gmail, use

ROW = {'id': 'g1', 'account_name': 'a@x.example', 'services': ['mail']}


def part(text, charset='', mime='text/plain'):
    data = text if isinstance(text, bytes) else text.encode()
    return {'mimeType': mime, 'headers': [{'name': 'Content-Type', 'value': f'{mime}; charset="{charset}"'}] if charset else [],
            'body': {'data': base64.urlsafe_b64encode(data).decode().rstrip('=')}}


def a_mail(mid, payload=None, **headers):
    payload = dict(payload or part('Hello, this is the text of the mail and it says enough.'))
    payload['headers'] = [*(payload.get('headers') or []), *({'name': k.replace('_', '-'), 'value': v} for k, v in headers.items())]
    return {'id': mid, 'threadId': 't', 'payload': payload, 'internalDate': '1', 'snippet': 'x\0y'}


@pytest.mark.parametrize('charset, text', [('windows-1252', 'Caf\u00e9 at 5'), ('windows-1251', '\u041f\u0440\u0438\u0432\u0435\u0442'),
                                           ('windows-1255', '\u05e9\u05dc\u05d5\u05dd'), ('iso-8859-2', 'P\u0159\u00edloha'), ('gb18030', '\u4f60\u597d')])
def test_a_mail_in_its_own_encoding_keeps_its_letters(charset, text):
    assert gmail._walk(part(text.encode(charset), charset), 'text/plain') == text


@pytest.mark.parametrize('charset', ['punycode', 'unicode_escape', 'nonsense', 'utf-7', ''])
def test_a_name_that_is_no_encoding_breaks_nothing(charset):
    assert gmail._walk(part(b'plain \xe9 text', charset), 'text/plain').startswith('plain')


@pytest.mark.parametrize('charset', ['utf-8', '', 'windows-1252'])
@pytest.mark.parametrize('text', ['Gr\u00fc\u00dfe aus K\u00f6ln, bis bald', '\u041f\u0440\u0438\u0432\u0435\u0442 \u0438\u0437 \u041a\u0438\u0435\u0432\u0430', '\u05e9\u05dc\u05d5\u05dd \u05dc\u05db\u05d5\u05dc\u05dd'])
def test_one_broken_byte_costs_only_itself(text, charset):
    raw = text.encode()
    assert gmail._walk(part(raw + b'\xff', charset), 'text/plain') == text
    assert gmail._walk(part(raw[:-1], charset), 'text/plain') == text[:-1]              # cut in the middle of a sign, as a long mail can be


def test_a_mail_that_says_utf_8_is_read_as_what_it_is():
    text = 'Gr\u00fc\u00dfe aus K\u00f6ln, der Preis ist 40 \u20ac'
    raw = text.encode()
    for at in range(len(raw) + 1):
        for bad in (b'\xff', b'\xe2', b'\xff\xff\xff'):
            for charset in ('UTF-8', ''):
                got = gmail._walk(part(raw[:at] + bad + raw[at:], charset), 'text/plain')
                assert '\u00c3' not in got and got.startswith('Gr'), (at, charset, got)
    for old in (text, 'Caf\u00e9', 'Se\u00f1or, 5 \u20ac'):                          # an old program: it says UTF-8 and writes Latin-1
        assert gmail._walk(part(old.encode('cp1252'), 'utf-8'), 'text/plain') == old


def test_what_no_database_keeps_is_taken_out():
    view = gmail._view(a_mail('1', part('a\0b'), Subject='x\0y\ud800z', From='D\0ana <d@y.example>'), ROW)
    assert view['subject'].startswith('xy') and '\0' not in str(view) and view['from'] == 'Dana <d@y.example>'
    str(view).encode('utf-8')


def test_parts_in_parts_without_an_end_are_not_followed():
    deep = part('found')
    for _ in range(5000):
        deep = {'mimeType': 'multipart/mixed', 'parts': [deep]}
    assert list(gmail._attachments(deep)) == [] and gmail._walk(deep, 'text/plain') == ''


def test_one_mail_that_can_not_be_read_costs_only_itself(monkeypatch):
    mails = {'1': a_mail('1', Subject='Good'), '2': {'id': '2', 'payload': {'headers': [{'name': None}]}}, '3': a_mail('3', Subject='Good too')}

    def answer(request):
        mid = request.url.path.rsplit('/', 1)[-1]
        return httpx.Response(200, json=mails[mid] if mid in mails else {'messages': [{'id': m} for m in mails]})

    async def opened(self):
        self.token = 't'
        return self
    told = []
    monkeypatch.setattr(gmail.tools.GoogleRequest, 'open', opened)
    monkeypatch.setattr(use, 'worked', lambda *a: None)
    monkeypatch.setattr(use, 'partial', lambda row, **k: told.append(k))

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
            return await gmail._search_box(client, SimpleNamespace(workspace_id='w'), ROW, 'in:inbox', 10, asyncio.Semaphore(3))
    got = asyncio.run(run())
    assert sorted(m['subject'] for m in got) == ['Good', 'Good too'] and got.failed == 1 and told[0]['read'] == 2


@pytest.mark.parametrize('charset', ['windows-1251', 'windows-1255', 'iso-8859-2', 'windows-1254', 'gb18030', 'big5', 'euc-kr', 'shift_jis', 'koi8-r'])
def test_a_real_text_in_another_encoding_is_not_taken_for_utf_8(charset):
    texts = {'windows-1251': 'Здравствуйте, цена за сорок стульев 450 евро', 'windows-1255': 'שלום, המחיר לארבעים כיסאות הוא 450', 'iso-8859-2': 'Dobrý den, cena za čtyřicet židlí je 450',
             'windows-1254': 'Merhaba, kırk sandalye için fiyat 450, teşekkürler', 'gb18030': '您好，四十把椅子的价格是四百五十元，谢谢', 'big5': '您好，四十把椅子的價格是四百五十元，謝謝',
             'euc-kr': '안녕하세요, 의자 마흔 개의 가격은 450입니다', 'shift_jis': 'こんにちは、椅子四十脚の値段は450です', 'koi8-r': 'Здравствуйте, цена за сорок стульев 450 евро'}
    assert gmail._walk(part(texts[charset].encode(charset), charset), 'text/plain') == texts[charset]
