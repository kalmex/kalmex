"""S18 - GMAIL-ANSWER-SCOPE: an answer says what was asked, the checker is silent and never breaks text, and a
follow-up can say where a line came from (the owner's Gmail test of 7 Dec 2026, faults F1 to F3).

No model call, no database: the rules the answer writers read, the reads' count, the ladder's whole-unit cut, the
silent record and its read-back, on the shape of the owner's own mailbox read."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest

from services.agent import connectors, tools
from tests.older_rows import envelope
from services.agent.evidence import ladder, origins, projection

NOW = datetime(2026, 12, 7, 7, 55, tzinfo=timezone.utc)
G = 'Google <no-reply@accounts.google.com>'
MAIL = [
    {'id': 'c1:m5', 'from': 'Dana Levin <dana@example.test>', 'to': 'shop@example.test',
     'date': 'Mon, 7 Dec 2026 09:52:10 +0200', 'subject': 'HI Kalmex',
     'body': 'this is an email testing your ability to read my emails'},
    {'id': 'c1:m4', 'from': G, 'to': 'shop@example.test', 'date': 'Sun, 06 Dec 2026 13:21:43 GMT',
     'subject': 'Security alert', 'body': 'The password for your Google Account was changed.'},
    {'id': 'c1:m3', 'from': G, 'to': 'shop@example.test', 'date': 'Sun, 06 Dec 2026 13:21:05 GMT',
     'subject': 'Your Google Account was recovered successfully', 'body': 'Your account was recovered.'},
    {'id': 'c1:m2', 'from': G, 'to': 'shop@example.test', 'date': 'Sun, 06 Dec 2026 13:19:30 GMT',
     'subject': 'A new passkey was added to your account', 'body': 'A new passkey was added to your account.'},
]


def _read(messages=MAIL):
    env = envelope('search_email', {'query': 'in:inbox', 'messages': messages})
    return projection.project_text(env, 'en', None, {'query': 'in:inbox', 'limit': len(messages)})


def _scope(sources, reads=()):
    return ladder.Scope(question='what is my last email?', sources=tuple(sources), tz='Asia/Jerusalem', now=NOW,
                        currency='ILS', lang='en', business=True, reads=tuple(reads))


# ------------------------------------------------------------------ 1. scope: one rule, one home; the read's count


def test_every_list_read_takes_its_count_from_the_request_with_one_description():
    for name in ('search_email', 'get_calendar'):
        params = tools.BY_NAME[name].params
        assert params['properties']['limit'] is tools.COUNT and 'limit' in params['required']
    assert tools.BY_NAME['get_recent_posts'].params['properties']['limit'] is tools.COUNT


def test_one_email_asked_one_email_returned(monkeypatch):
    from services.connectors import gmail
    seen = {}

    async def search(ctx, query, limit, mailbox=None):
        seen['limit'] = limit
        return gmail.MailList([dict(m, internal_ms='1') for m in MAIL][:limit], asked=limit)
    monkeypatch.setattr(gmail, 'search', search)
    out = asyncio.run(connectors._google_call('search_email', {'limit': 1}, ctx=None))
    assert seen['limit'] == 1 and len(out['messages']) == 1


def test_the_next_meeting_is_one_meeting_not_the_day(monkeypatch):
    from services.connectors import calendar

    async def events(ctx, start, end):
        return {'timezone': 'Asia/Jerusalem', 'events': [{'summary': f'Meeting {i}', 'start': f'2026-12-07T{9 + i}:00'}
                                                         for i in range(4)]}
    monkeypatch.setattr(calendar, 'events', events)
    one = asyncio.run(connectors._google_call('get_calendar', {'start': '2026-12-07T10:00', 'end': '2026-12-14',
                                                               'limit': 1}, ctx=None))
    assert [e['summary'] for e in one['events']] == ['Meeting 0']
    day = asyncio.run(connectors._google_call('get_calendar', {'start': '2026-12-07', 'end': '2026-12-07',
                                                               'limit': 20}, ctx=None))
    assert len(day['events']) == 4


# ------------------------------------------------------------------ 2. sources: a read of this turn is a source

def test_what_a_read_returned_supports_the_answer_and_has_an_id():
    read = _read()
    reads = origins.reads_of(read, 1)
    assert [r.id for r in reads] == ['r1.1', 'r1.2', 'r1.3', 'r1.4'] and reads[0].label.startswith('inbox: ')
    scope = _scope(['what is my last email?', read], reads)
    got = ladder.check_reply('Three security emails came from Google on 06/12/2026 between 15:19 and 15:21.', scope)
    assert got.said and not got.missing


# ------------------------------------------------------------------ 3. silent; a cut never breaks a structure

ANSWER_3 = ('Your latest email is the test message you sent this morning.\n\n'
            'The test worked. Four security emails came from Google on 05/12/2026:\n'
            '- The password was changed.\n- The account was recovered.\n- A new passkey was added.\n\n'
            'Nothing else came in.')


def test_a_figure_no_read_gave_is_named_in_its_line_and_the_list_it_opens_stays():
    # the owner's answer 3: the lead-in carried a date no read holds; S18.316: the line and its items stay
    got = ladder.check_reply(ANSWER_3, _scope(['what is my last email?', _read()]))
    assert 'Four security emails came from Google on [not in your records]:' in got.said
    assert sum(s.startswith('- ') for s in got.said) == 3 and got.said[-1] == 'Nothing else came in.'
    assert got.missing == [('not_given_date', '05/12/2026')]


def test_an_answer_stored_while_lines_were_still_left_out_opens_as_it_did():
    old = [{'origins': {'lines': [['A.', ['r1.1']]], 'reads': {'r1.1': 'inbox: Dana'},
                        'left_out': [{'kind': 'link', 'code': ['link_not_given']},
                                     {'kind': 'reply', 'code': ['went_with_held'], 'words': '- B.'}]}}]
    assert origins.for_reader(old) == (['A. <- inbox: Dana'], ['link_not_given', 'went_with_held: - B.'])


# ------------------------------------------------------------------ 4. the record kept with the answer, read back


@pytest.mark.parametrize('n', [0, 1, 7])
def test_reads_of_never_fails_on_an_empty_or_plain_read(n):
    assert origins.reads_of('', n) == []
    assert origins.reads_of('plain words of a page', n)[0].id == f'r{n}.1'
    assert origins.for_reader(None) == ([], [])


def _two_boxes(monkeypatch):
    from services.connectors import gmail
    rows = [{'id': 'r1', 'label': 'second.box@example.com'}, {'id': 'r2', 'label': 'Owner.Mail@example.com'}]
    asked = []

    async def box(client, ctx, row, query, limit, slots, whole=True):
        asked.append(row['label'])
        return gmail.MailList([{'id': row['id'], 'mailbox': row['label'], 'internal_ms': '1'}], asked=1)
    monkeypatch.setattr(gmail.tools, 'connections', lambda ctx, service: rows)
    monkeypatch.setattr(gmail, '_search_box', box)
    return gmail, asked


def test_one_mailbox_chosen_reads_only_that_mailbox(monkeypatch):
    gmail, asked = _two_boxes(monkeypatch)
    got = asyncio.run(gmail.search(None, 'x', 10, ' owner.mail@EXAMPLE.com '))
    assert asked == ['Owner.Mail@example.com'] and [m['mailbox'] for m in got] == ['Owner.Mail@example.com']


def test_unknown_mailbox_names_the_connected_ones(monkeypatch):
    gmail, asked = _two_boxes(monkeypatch)
    with pytest.raises(connectors.ToolFailed) as raised:
        asyncio.run(gmail.search(None, 'x', 10, 'nobody@mailbox.example'))
    assert str(raised.value) == ('No connected mailbox is called nobody@mailbox.example. '
                                 'Connected: second.box@example.com, Owner.Mail@example.com.')
    assert asked == []


def test_a_named_mailbox_is_found_by_its_address_and_by_its_name(monkeypatch):
    """The chat calls an account by its address; an older account also has a name of its own (S18.315, R2)."""
    gmail, asked = _two_boxes(monkeypatch)
    rows = [{'id': 'a', 'label': 'Main mailbox', 'account_name': 'main@x.test'}, {'id': 'b', 'label': 'second@x.test', 'account_name': 'second@x.test'}]
    monkeypatch.setattr(gmail.tools, 'connections', lambda ctx, service: rows)
    for name in ('main@x.test', 'Main mailbox'):
        asyncio.run(gmail.search(None, 'x', 10, name))
    assert asked == ['Main mailbox', 'Main mailbox']


def test_no_mailbox_chosen_searches_all(monkeypatch):
    gmail, asked = _two_boxes(monkeypatch)
    got = asyncio.run(gmail.search(None, 'x', 10))
    assert sorted(asked) == ['Owner.Mail@example.com', 'second.box@example.com'] and len(got) == 2


def test_the_tool_declares_the_optional_mailbox():
    params = tools.BY_NAME['search_email'].params
    assert params['properties']['mailbox'] is tools.S and 'mailbox' not in params['required']
