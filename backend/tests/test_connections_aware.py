"""The AI knows which accounts are connected, and shows e-mail times on the business's clock."""
from services.brain import abilities
from services.connectors import gmail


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


def test_received_is_on_the_business_clock_and_names_no_zone():
    m = {'date': 'Wed, 9 Dec 2026 02:40:00 +0000', 'internal_ms': '1796784000000'}          # 2026-12-09 02:40 UTC
    assert gmail.received_local(m, 'Asia/Jerusalem') == '9 Dec 2026, 04:40'
    assert gmail.received_local(m, 'UTC') == '9 Dec 2026, 02:40'


def test_received_falls_back_to_the_header_when_gmail_gave_no_arrival_time():
    assert gmail.received_local({'date': 'Wed, 9 Dec 2026 02:40:00 +0000'}, 'Asia/Jerusalem') == '9 Dec 2026, 04:40'
    assert not gmail.received_local({'date': 'garbage'}, 'UTC')


def test_what_is_wrong_with_the_app_is_said_to_whoever_set_it_up_and_nobody_was_told():
    import json
    from pathlib import Path

    from services.connectors import chat, google
    screen = json.loads((Path(__file__).parents[2] / 'frontend/src/shell/i18n/locales/en.json').read_text(encoding='utf-8'))
    for reason, helps in (('api_disabled', ('Google Cloud', 'Gmail API', 'Google Calendar API')), ('app_refused', ('secret', 'Add Google account', 'same account', '.env'))):
        said = chat.sentence({'provider': 'google', 'label': 'a@x.test', 'kind': 'unavailable', 'reason': reason}, 'mail')
        for text in (said, screen['ws.conn.reason.' + reason]):
            assert all(part in text for part in helps) and 'team' not in text and 'told' not in text, text
        assert 'team' not in google.REFUSAL_DETAIL[reason]


def test_an_action_that_an_account_kept_from_happening_says_what_was_not_done():
    from services.connectors import chat
    box = {'provider': 'google', 'label': 'a@x.test'}
    for how, said in (({'kind': 'needs_reconnect', 'reason': 'unauthorized'},
                       'Your Google connection "a@x.test" needs reconnecting (Google keeps refusing it), so nothing was sent. Reconnect it in Connections.'),
                      ({'kind': 'unavailable', 'reason': 'rate_limited'},
                       'Google is limiting how often Kalmex may use "a@x.test" just now, so nothing was sent. Try again in a few minutes.'),
                      ({'kind': 'unavailable', 'reason': 'provider_unavailable'},
                       'I could not reach Google for "a@x.test" just now, so nothing was sent. Try again in a few minutes.')):
        assert chat.sentence({**box, **how}, 'drafts', 'nothing was sent') == said
    assert chat.sentence({**box, 'kind': 'unavailable'}, 'calendar') == (
        'I could not reach Google for "a@x.test" just now, so I could not read your calendar; that does not mean it is empty. Kalmex will try again.')
