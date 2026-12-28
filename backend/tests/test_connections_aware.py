"""The AI knows which accounts are connected, and shows e-mail times on the business's clock."""
from services.agent import connectors
from services.brain import abilities


def google(cid, label, created, services=('mail', 'calendar'), status='connected'):
    from services.connectors.google import GMAIL_READ, GMAIL_COMPOSE, CALENDAR
    scopes = ([GMAIL_READ, GMAIL_COMPOSE] if 'mail' in services else []) + ([CALENDAR] if 'calendar' in services else [])
    return {'id': cid, 'provider': 'google', 'label': label, 'account_name': label, 'services': list(services),
            'scopes': scopes, 'status': status, 'created_at': created}


def test_one_mail_account_is_listed_without_a_note():
    got = abilities.connected_accounts([google('1', 'second.box@example.com', '2026-12-01', ('mail',))])
    assert got == {'mail': ['second.box@example.com']}


def test_two_accounts_are_listed_with_the_calendar_target_and_the_note():
    rows = [google('2', 'owner.mail@example.com', '2026-12-05'), google('1', 'second.box@example.com', '2026-12-01')]
    got = abilities.connected_accounts(rows)
    assert got['mail'] == ['owner.mail@example.com', 'second.box@example.com']
    assert got['calendar'] == got['mail']
    assert got['new_calendar_blocks_go_to'] == 'second.box@example.com'      # the one connected first
    assert 'name the account' in got['note'] and 'options' in got['note']


def test_nothing_connected_gives_nothing_and_a_lost_account_is_listed_as_needing_reconnecting_only():
    assert abilities.connected_accounts([]) == {}
    got = abilities.connected_accounts([google('1', 'a@x.test', '2026-12-01', status='needs_reconnect')])
    assert got == {'needs_reconnecting': {'calendar': ['a@x.test'], 'mail': ['a@x.test']}}      # never as connected


def test_the_accounts_travel_with_the_ability_rows():
    rows = abilities.Rows([])
    rows.accounts = {'mail': ['a@x.test']}
    from copy import deepcopy
    assert deepcopy(rows).accounts == {'mail': ['a@x.test']}


def test_received_is_on_the_business_clock_and_no_raw_date_is_sent():
    m = {'id': 'c:1', 'mailbox': 'a@x.test', 'subject': 'Hi', 'date': 'Wed, 9 Dec 2026 02:40:00 +0000',
         'internal_ms': '1796784000000'}          # 2026-12-09 02:40 UTC
    view = connectors._mail_view(m, zone='Asia/Jerusalem')
    assert view['received'] == '9 Dec 2026, 04:40'
    assert 'date' not in view and 'Jerusalem' not in str(view) and 'UTC' not in str(view)
    assert connectors._mail_view(m, zone='UTC')['received'] == '9 Dec 2026, 02:40'


def test_received_falls_back_to_the_header_when_gmail_gave_no_arrival_time():
    m = {'id': 'c:1', 'date': 'Wed, 9 Dec 2026 02:40:00 +0000'}
    assert connectors._mail_view(m, zone='Asia/Jerusalem')['received'] == '9 Dec 2026, 04:40'
    assert 'received' not in connectors._mail_view({'id': 'c:2', 'date': 'garbage'}, zone='UTC')


def test_an_arrival_time_after_a_context_word_is_not_an_account_number():
    from services.agent import sensitive
    line = '"New sign-in to your Kalmex account" - Received: 2026-12-09 04:40'
    assert sensitive.mask(line, '') == line
    for shown in ('2026-12-09 04:40:08', '2026-12-09', '09/12/2026 04:40', '9.12.2026, 04:40', '9 Dec 2026, 04:40'):
        text = f'Your account mail arrived {shown}.'
        assert sensitive.mask(text, '') == text, shown
    real = sensitive.mask('Your account 12-345-6789012 was used.', '')
    assert '12-345-6789012' not in real and '9012' in real
