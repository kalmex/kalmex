"""S18.316 fix round 1: everything a work writes is judged with one scope, through one door.

Why it failed (the independent check of 3c147802): the rule "a figure is checked only when the turn read business
data" needs the list of what was read. The answer got that list, the fields a work writes (a document, a mail, a task)
got a poorer one or none, so a wrong invoice was saved without a check and a right delivery time was refused.

The engine, its dispatch, its release and its save path are the real ones; the model's calls are written here and the
database records what it is asked to save (tests/test_work_life_s1.py).
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest

from services.agent import connectors, release
from tests.older_rows import envelope
from services.ai.arguments import accept
from services.ai.sealed import ModelText
from services.agent.fields import field_scope
from services.agent.evidence import ladder, limits

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc)
MAIL = envelope('search_email', {'messages': [
    {'from': 'Dana Reed <dana@reed.example>', 'subject': 'Cake', 'body': 'How much is a birthday cake?'}]}, available=True)
ACCOUNTS = envelope('get_invoices', {'invoices': [
    {'customer': 'Harbor Cafe', 'amount': 2140.00, 'currency': 'USD'},
    {'customer': 'Harbor Cafe', 'amount': 312.50, 'currency': 'USD'}], 'revenue': {'amount': 18250, 'currency': 'USD'},
    'orders': 143}, available=True)
INVOICE = {'title': 'Invoice for $4,900', 'format': 'report',
           'content': 'Dana Reed owes $4,900 for 2 cakes.\n\nDeposit paid: $700.\n\nBalance: $4,200.'}


# ------------------------------------------------------------------ 1. a document is held as the answer is


@pytest.mark.parametrize('door', [
    lambda: release.field('Call Dana', None),
    lambda: accept('create_task', {'title': 'Call Dana'}, question='Call Dana'),
])
def test_a_door_without_the_scope_of_the_work_is_an_error(door):
    with pytest.raises(TypeError):
        asyncio.run(door())


# ------------------------------------------------------------------ 2. every field has the scope of the answer


def work_answer(work, text):
    return str(asyncio.run(work.e._checked(text))[0])


def test_an_approved_task_is_written_as_it_was_approved(monkeypatch):
    """The phone number came from the mail the work read. The approved task was judged again with the person's words
    alone, so it failed after the person said yes."""
    written = []
    monkeypatch.setattr(connectors, '_create_task', lambda ctx, title, note, due, key=None: written.append((title, note)) or {
        'task_id': 't-1'})
    ctx = connectors.ToolContext('ws', 'p', 'c', client=object(), question='Remind me to get back to Dana.')
    live = connectors.LiveConnectors()
    content = {'title': 'Call Dana at +1 503 555 0142', 'note': 'She asked about the cake.'}
    assert asyncio.run(live.act('create_task', content, 'approval:1', ctx)).outcome == 'done'
    assert written == [('Call Dana at +1 503 555 0142', 'She asked about the cake.')]
    with pytest.raises(TypeError):
        asyncio.run(live.act('create_task', {'title': ModelText('Call Dana')}, 'approval:2', ctx))


# ------------------------------------------------------------------ 3. a limit is a figure of its own


# ------------------------------------------------------------------ 4. the answer: one retry, and the general line


# ------------------------------------------------------------------ 5. a cut result, and a check that ran out of time


@pytest.mark.parametrize('business', [True, False])
def test_an_amount_the_check_had_no_time_for_is_never_shown_as_a_fact(business):
    spent = ladder.Check('r', unit_ms=0)
    unit = ladder.read_unit('Revenue was $77,777.', ladder.Scope(question='Revenue?', business=business, check=spent))
    assert unit.text == 'Revenue was $77,777.' and unit.general and spent.codes == ['over_budget']
    plain = ladder.read_unit('All 3 mails are read.', ladder.Scope(business=business, check=ladder.Check('r', unit_ms=0)))
    assert not plain.general, 'the line is about amounts'


def test_the_same_holds_for_a_source_a_unit_and_a_failure_the_check_could_not_read(monkeypatch):
    huge = tuple(f'Order {i} ' + 'word ' * 9_000 for i in range(7))
    unit = ladder.read_unit('Revenue was $77,777.', ladder.Scope(sources=huge, business=True,
                                                                check=ladder.Check('r', 60_000, 60_000)))
    assert unit.general and unit.text == 'Revenue was $77,777.'
    long = 'Revenue was $77,777 ' + 'and so on ' * (limits.UNIT_CHARS // 8)
    assert ladder.read_unit(long, ladder.Scope(business=True)).general
    monkeypatch.setattr(ladder, 'ungiven', lambda *a, **k: 1 / 0)
    assert ladder.read_unit('Revenue was $77,777.', ladder.Scope(business=True)).general
    assert ladder.unread('Revenue was $77,777.', ladder.Scope(business=True)).general


def test_the_chat_keeps_its_own_time_limit():
    scope = field_scope('Hi')
    assert (scope.check.unit_ms, scope.check.reply_ms) == (limits.UNIT_MS, limits.REPLY_MS)
    assert (scope.check.fresh().unit_ms, scope.check.fresh().spent_ms) == (limits.UNIT_MS, 0.0)
