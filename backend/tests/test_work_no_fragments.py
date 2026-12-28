"""No fragments: a work answer about real mail stands whole.

Why it failed: on the test site (9 Dec) "what are my 3 newest emails?" twice showed a fragment. The check held units it
should not have held, and removed them silently: (1) a time written before a colon ("9 Dec, 12:37: Kalmex") was read as
the two numbers 12 and 37, which no source holds; (2) the connected mailboxes the work model is told about
(<connected_accounts>, abilities.connected_accounts) were no source of the check. Nothing is held any more; the time
reader and the scope are tested here on the same mails, so nothing true is marked as missing or not checked.

The e-mails are built the way search_email returns them now (services/agent/connectors.py `_mail_view`); the
answers are in the shapes the real work model wrote for these e-mails (recorded 9 Dec against the two runs' own tool
results). Fakes only for the engine; the check is the real one.
"""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace


from services.agent.connectors import _mail_view
from tests.older_rows import envelope
from services.ai import Message, Text, ToolCall, ToolResult
from services.agent.evidence import values

ZONE = 'Asia/Jerusalem'
AT = datetime(2026, 12, 9, 12, 10, tzinfo=timezone.utc)          # 14:10 on the business's clock
MAILBOX, OTHER = 'owner.alt@mailbox.example', 'owner@mailbox.example'


def _ms(hour, minute):
    return int(datetime(2026, 12, 9, hour, minute, tzinfo=timezone.utc).timestamp() * 1000)


RAW = [
    {'id': 'm1', 'thread_id': 't1', 'mailbox': MAILBOX, 'from': 'Kalmex <hello@mail.kalmex.ai>', 'to': MAILBOX,
     'subject': 'New sign-in to your Kalmex account', 'internal_ms': _ms(10, 37),
     'snippet': 'Your Kalmex account was signed in to from somewhere that is not the Kalmex app.',
     'body': 'Your Kalmex account was signed in to from somewhere that is not the Kalmex app.\r\n\r\n'
             'Device: python-httpx/0.28.1\r\nPlace (from the network address, country only): an unknown place\r\n'
             'When: 2026-12-09 10:37 UTC\r\n\r\nIf this was not you, open the link below. It signs out every device '
             'of your account at once and sends you an e-mail to choose a new password.\r\n\r\nThe link works once, '
             'for 7 days.\r\n\r\nThis was not me:\r\nhttps://test.kalmex.ai/not-me#alert=AbC123xYz\r\n\r\n'
             'If this was you, there is nothing to do.'},
    {'id': 'm2', 'thread_id': 't2', 'mailbox': MAILBOX, 'from': 'Google <no-reply@accounts.google.com>',
     'to': MAILBOX, 'subject': 'התראת אבטחה', 'internal_ms': _ms(9, 5),
     'snippet': 'נמצאה כניסה חדשה לחשבון Google שלך במכשיר Windows.',
     'body': 'נמצאה כניסה חדשה לחשבון Google שלך במכשיר Windows. אם זה לא היית אתה, כדאי לבדוק את החשבון.'},
    {'id': 'm3', 'thread_id': 't3', 'mailbox': MAILBOX, 'from': '"מרפאת השקד" <no-reply@clinic.example>',
     'to': MAILBOX, 'subject': 'עדכון תור', 'internal_ms': _ms(8, 18),
     'attachments': [{'name': 'appointment.ics', 'type': 'text/calendar', 'size': 812}],
     'snippet': 'שלום, נקבע לך תור אצל ד"ר נועה כהן לתאריך 29/12/2026 יום שלישי בשעה 14:00.',
     'body': 'שלום,\nנקבע לך תור אצל ד"ר נועה כהן לתאריך 29/12/2026 יום שלישי בשעה 14:00.\nבברכה,\nמרפאת השקד'},
]
ACCOUNTS = {'mail': [OTHER, MAILBOX], 'calendar': [OTHER, MAILBOX], 'new_calendar_blocks_go_to': MAILBOX,
            'note': 'name the account'}

# the run-1 shape (a header line per e-mail, its summary set under it) and the run-2 shape (a time first, then a
# colon), as the real work model wrote them for these e-mails
RUN1 = ('Here are your 3 newest emails. All three are in **owner.alt@mailbox.example**:\n\n'
        '1. **Today at 12:37, from Kalmex: "New sign-in to your Kalmex account"**\n'
        '   Someone signed in to your Kalmex account from outside the Kalmex app. The device was python-httpx/0.28.1 '
        'and the place is unknown. The "This was not me" link works once, for 7 days.\n\n'
        '2. **Today at 11:05, from Google: "התראת אבטחה" (security alert)**\n'
        '   Google saw a new sign-in to your Google account on a Windows device.\n\n'
        '3. **Today at 10:18, from the clinic: "עדכון תור"**\n'
        '   Your appointment with Dr. Noa Cohen is on Tuesday 29/12/2026 at 14:00. A calendar file '
        '(appointment.ics) is attached.')
RUN2 = ("I couldn't get the 3 newest emails from your other mailbox, **owner@mailbox.example**. When I searched that "
        "mailbox on its own, the search failed. That doesn't mean owner@mailbox.example is empty.\n\n"
        'Your 3 newest emails in **owner.alt@mailbox.example** are:\n'
        '1. 9 Dec, 12:37: **Kalmex**, "New sign-in to your Kalmex account"\n'
        '2. 9 Dec, 11:05: **Google**, "התראת אבטחה"\n'
        '3. 9 Dec, 10:18: **the clinic**, "עדכון תור"')


# one result text for the whole module (its observed_at fixed), so the check's reading of the sources is shared
FOUND = envelope('search_email', {'query': 'in:inbox', 'messages': [_mail_view(m, 2000, ZONE) for m in RAW]})


def mail_engine(*, accounts=ACCOUNTS):
    """The engine as work_truth.scope_of reads it: the opening, one search_email call and its result as the
    connector writes it (`_mail_view` on the business's clock), the accounts the work's system text named."""
    call = ToolCall('c1', 'search_email', {'limit': 3})
    messages = [Message('user', (Text('{"request": "what are my 3 newest emails?"}'),)),
                Message('assistant', (call,)),
                Message('user', (ToolResult('c1', 'search_email', FOUND),))]
    business = SimpleNamespace(currency='ILS', zone=ZONE, language='en', now=lambda: AT)
    return SimpleNamespace(request={'message': 'what are my 3 newest emails?'},
                           item={'title': 'Read 3 newest emails', 'brief': 'what are my 3 newest emails?'},
                           messages=messages, accepted={'c1': {'limit': 3}},
                           steps=[{'n': 1, 'title': 'Read 3 newest emails', 'tools': []}], tools=['search_email'],
                           actions=[], business=business, rid='r-mail', sources={},
                           abilities=SimpleNamespace(accounts=accounts) if accounts is not None else None)


# ------------------------------------------------------------------ the reproduction of the two runs


def test_the_received_times_come_on_the_business_clock_as_search_email_writes_them():
    views = [_mail_view(m, 2000, ZONE) for m in RAW]
    assert [v['received'] for v in views] == ['9 Dec 2026, 12:37', '9 Dec 2026, 11:05', '9 Dec 2026, 10:18']
    assert views[2]['attachments'][0]['name'] == 'appointment.ics'


# ------------------------------------------------------------------ cause 1: a time before a colon


def test_a_time_before_a_colon_is_one_time_never_two_numbers():
    got = [(v.kind, '9 Dec, 12:37: Kalmex'[v.at:v.end]) for v in
           values.reply_values('', '9 Dec, 12:37: Kalmex', 'en', ZONE, AT)]
    assert got == [('date', '9 Dec'), ('time', '12:37')], got
    # a colon with a digit after it is still part of a longer clock reading, never a second time
    assert [v.kind for v in values.reply_values('', 'at 12:37:45 sharp', 'en', ZONE, AT)] == ['time']


# ------------------------------------------------------------------ cause 2: the connected accounts


def test_every_service_a_connection_can_have_is_a_system_field_of_the_context_table():
    """connected_accounts is keyed by the connection's service keys (abilities.connected_accounts): each must be a
    system field of the context table, or its account labels would be model text again (held as not given)."""
    from services.agent.evidence import projection
    from services.connectors import registry
    tab = projection.table('context', 'en')
    keys = {k for p in registry.ADAPTERS for k in registry.adapter(p).services}
    assert keys and all(tab.get(k) == 'system' for k in keys | {'connected_accounts', 'new_calendar_blocks_go_to'}),         keys


# ------------------------------------------------------------------ the answer as the engine stores it


# ------------------------------------------------------------------ which read switches the figure check on

INVENTED = 'The flour order comes to 9,314 ILS.'
