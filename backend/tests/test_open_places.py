"""The open places of a mail besides the customer's name ("[due date]", "[amount]"): which brackets are one, what can stand in it, and that the AI
sends no mail that still has one (services/mind/open_places.py, owner 28 Dec 2026)."""
import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from services import business_context, customers
from services.agent.connectors import ToolFailed
from services.connectors import google_tools, mail_records
from services.mind import open_places

CASES = json.loads((Path(__file__).parents[2] / 'frontend/src/hud/chat2/openPlaces.cases.json').read_text(encoding='utf-8'))


@pytest.mark.parametrize('case', CASES, ids=[c['text'][:40] for c in CASES])
def test_the_places_are_the_ones_the_screen_finds(case):
    assert [open_places.name(p[1:-1]) for p in open_places.left(case.get('subject'), case['text'])] == case['places']


@pytest.mark.parametrize('text, nothing', [('Hi Dana,\n\n[message]\n\nBest regards', True), ('Hi,\n[Your message here]', True), ('[Insert message]', True), ('[email body]', True), ('[Content]', True),
                                           ('\u05d4\u05d9\u05d9,\n[\u05d4\u05d5\u05d3\u05e2\u05d4]', True), ('Your order [order number] is ready.', False), ('Call [phone number] or leave a [message type].', False), ('Your message arrived.', False)])
def test_a_mail_whose_message_is_open_says_nothing(text, nothing):
    assert open_places.says_nothing(text) is nothing


def test_a_long_text_of_open_brackets_takes_no_time():
    began = time.perf_counter()
    for words in ('[' * 100_000, '[due date' * 10_000, '[due date] ' * 9_000, '[' + 'a ' * 50_000):
        open_places.left('', words)
    assert time.perf_counter() - began < 5


BUSINESS = SimpleNamespace(name='Noa Studio', website='https://studio.example', city='Haifa', today=lambda: datetime(2026, 12, 28, 9, tzinfo=UTC).date(),
                           sells=({'name': 'Logo', 'price': '$400'}, {'name': 'Website'}),
                           registered={'phone': '050 000 0000', 'address': {'street': '1 Main St', 'city': 'Haifa', 'country': 'IL'}})
ROWS = [{'name': 'Dana Levi', 'company': 'Levi Ltd', 'phone': '050 111 1111', 'email': 'dana@example.com'}, {'name': 'Tal', 'company': '', 'phone': '', 'email': ''}]


def offered(monkeypatch, label, lang='en', before=(), business=BUSINESS):
    monkeypatch.setattr(business_context, 'read', lambda *_: business)
    monkeypatch.setattr(mail_records, 'filled', lambda ctx, place: list(before))
    monkeypatch.setattr(customers, 'list_page', lambda *_: {'customers': ROWS})
    monkeypatch.setattr(google_tools, 'connections', lambda *_: (_ for _ in ()).throw(ToolFailed('none')))
    ctx = SimpleNamespace(client=None, workspace_id='w')
    return asyncio.run(open_places.options(ctx, label, lang, 'Noa Levi'))


def values(*args, **more):
    return [o['value'] for o in offered(*args, **more)]


def test_a_date_is_counted_by_code_and_the_later_ones_come_first_for_what_is_due(monkeypatch):
    assert offered(monkeypatch, 'Due date') == [
        {'value': '4 January 2027', 'note': 'In 7 days'}, {'value': '11 January 2027', 'note': 'In 14 days'}, {'value': '27 January 2027', 'note': 'In 30 days'},
        {'value': '31 December 2026', 'note': 'End of this month'}, {'value': '28 December 2026', 'note': 'Today'}, {'value': '29 December 2026', 'note': 'Tomorrow'}]
    assert values(monkeypatch, 'date')[0] == '28 December 2026'
    assert values(monkeypatch, 'day')[0] == 'Monday, 28 December 2026'
    assert values(monkeypatch, '\u05ea\u05d0\u05e8\u05d9\u05da', 'he')[0] == '28 \u05d1\u05d3\u05e6\u05de\u05d1\u05e8 2026'


@pytest.mark.parametrize('label, first', [
    ('amount', '$400'), ('Total amount due', '$400'), ('price', '$400'), ('any service mentioned', 'Logo'), ('product name', 'Logo'), ('discount', '10%'), ('discount percentage', '10%'),
    ('number of days', '3'), ('days', '3'), ('number of weeks', '1'), ('time', '09:00'), ('your phone number', '050 000 0000'), ('phone', '050 000 0000'), ('Client phone', '050 111 1111'),
    ('customer email', 'dana@example.com'), ('website', 'https://studio.example'), ('link', 'https://studio.example'), ('your business address', '1 Main St, Haifa, Israel'), ('your name', 'Noa Levi'),
    ('sender name', 'Noa Levi'), ('Company name', 'Noa Studio'), ('client company', 'Levi Ltd')])
def test_every_kind_of_place_offers_what_kalmex_knows(monkeypatch, label, first):
    assert values(monkeypatch, label)[0].startswith(first.split(',')[0]), values(monkeypatch, label)


def test_a_place_nobody_knows_offers_what_was_put_there_before(monkeypatch):
    assert values(monkeypatch, 'reason for the delay') == []
    assert values(monkeypatch, 'reason for the delay', before=['a strike']) == ['a strike']
    assert values(monkeypatch, 'amount', before=['$250', '$400']) == ['$250', '$400'], 'each once, the last one used before the prices'
    assert values(monkeypatch, 'invoice number', before=['INV-0099', '12']) == ['INV-0100', 'INV-0099', '12']
    assert values(monkeypatch, 'invoice number') == []


def test_a_business_that_says_nothing_or_can_not_be_read_offers_what_code_can_count(monkeypatch):
    nobody = business_context.unavailable('w')
    for label in ('amount', 'phone', 'address', 'website', 'service', 'your name', 'company name', 'date', 'email'):
        assert None not in values(monkeypatch, label, business=nobody)
    assert len(values(monkeypatch, 'date', business=nobody)) >= 5
