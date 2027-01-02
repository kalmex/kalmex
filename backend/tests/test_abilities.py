"""What Kalmex can do for a person right now (services/brain/abilities.py): the one rule of each ability's state, and that a switch or
an account changed a moment ago counts. No database, no AI."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from services.agent import kinds
from services.brain import abilities

CONNECTED = {'read_email', 'calendar_read', 'send_email'}                     # what needs an account
CHANGES = {'create_task', 'customer_save', 'send_email'}                      # what leaves Kalmex or changes records


def state(**over) -> dict:
    """{ability: (status, reason)} for an owner with everything connected and on."""
    given = {'owner': True, 'modes': kinds.default_modes(), 'paused': False, 'missing': set(), 'searches': True, **over}
    rows = {key: abilities._state(key, **given) for key in abilities.ABILITIES}
    return {key: (row['status'], row['reason_code']) for key, row in rows.items()}


def modes(**changed):
    return {**kinds.default_modes(), **changed}


YES = ('yes', None)
OWNER_ONLY = {key: ('switched_off', 'owner_only') for key in CONNECTED}
CASES = [
    # (what, the inputs, what differs from yes)
    ('everything on', {}, {}),
    ('no mailbox', {'missing': {'mail', 'drafts'}}, {'read_email': ('needs_connection', 'not_connected'), 'send_email': ('needs_connection', 'not_connected')}),
    ('a mailbox that may only be read', {'missing': {'drafts'}}, {'send_email': ('needs_connection', 'not_connected')}),
    ('no calendar', {'missing': {'calendar'}}, {'calendar_read': ('needs_connection', 'not_connected')}),
    ('not an owner, everything connected', {'owner': False}, OWNER_ONLY),
    ('not an owner is told that before what is missing or off', {'owner': False, 'missing': {'mail', 'drafts', 'calendar'}, 'modes': modes(send='off')}, OWNER_ONLY),
    ('the operator took the search off', {'searches': False}, {'web_search': ('switched_off', 'operator_off')}),
    ('changing records switched off', {'modes': modes(record='off')}, {key: ('switched_off', 'mode_off') for key in ('create_task', 'customer_save')}),
    ('sending switched off, no mailbox', {'modes': modes(send='off'), 'missing': {'mail', 'drafts'}},
     {'send_email': ('switched_off', 'mode_off'), 'read_email': ('needs_connection', 'not_connected')}),
    ('reading switched off', {'modes': modes(read='off')},
     {key: ('switched_off', 'mode_off') for key in ('read_email', 'calendar_read', 'web_search', 'look_up')}),
    # a fact the person says is kept all the same, and a job may do what needs no text of Kalmex
    ('drafting switched off', {'modes': modes(draft='off')}, {'draft': ('switched_off', 'mode_off')}),
    ('paused', {'paused': True}, {key: ('switched_off', 'paused') for key in CHANGES}),
    ('paused, no mailbox', {'paused': True, 'missing': {'mail', 'drafts'}},
     {'read_email': ('needs_connection', 'not_connected'), 'send_email': ('needs_connection', 'not_connected'),
      'create_task': ('switched_off', 'paused'), 'customer_save': ('switched_off', 'paused')}),
]


@pytest.mark.parametrize('what, given, differs', CASES, ids=[c[0] for c in CASES])
def test_the_state_of_each_ability(what, given, differs):
    assert state(**given) == {key: differs.get(key, YES) for key in abilities.ABILITIES}


def test_every_ability_is_of_a_kind_there_is_and_a_pause_stops_what_acts():
    of = {key: kind for key, (kind, _) in abilities.ABILITIES.items() if kind}
    assert set(of.values()) <= set(kinds.KINDS)
    assert {key for key, kind in of.items() if kinds.KINDS[kind].outward} == CHANGES
    assert {key for key, (_, service) in abilities.ABILITIES.items() if service} == CONNECTED


def test_a_mode_nobody_stored_counts_as_its_default():
    assert state(modes={}) == state()


@pytest.fixture
def business(monkeypatch):
    """Two businesses whose switches, accounts and people the test changes; every read is asked of this alone."""
    from services import feature_flags, private_account_access, supabase_client
    from services.agent import autonomy
    held = {ws: {'modes': kinds.default_modes(), 'paused': False, 'missing': {'mail', 'drafts', 'calendar'}, 'searches': True,
                 'accounts': [], 'owners': {'owner-1'}} for ws in ('ws-a', 'ws-b')}

    async def settings(ws, client):
        return {'modes': held[ws]['modes']}, held[ws]['paused']
    monkeypatch.setattr(autonomy, 'ability_settings', settings)
    monkeypatch.setattr(supabase_client, 'get_supabase', lambda: SimpleNamespace())
    monkeypatch.setattr(feature_flags, 'flag_on', lambda key, ws: key == 'agent_web_search' and held[ws]['searches'])
    monkeypatch.setattr(private_account_access, 'is_owner', lambda ws, person: person in held[ws]['owners'])
    monkeypatch.setattr(abilities, '_missing', lambda ws, person: held[ws]['missing'])
    monkeypatch.setattr(abilities, '_connections', lambda ws: held[ws]['accounts'])
    return held


def built(ws='ws-a', person='owner-1'):
    rows = asyncio.run(abilities.build(ws, person))
    assert all(set(row) == {'key', 'status', 'reason_code'} for row in rows) and [r['key'] for r in rows] == list(abilities.ABILITIES)
    return {r['key']: r['status'] for r in rows}, rows.accounts


ACCOUNT = {'id': 'c-1', 'provider': 'google', 'label': 'office@example.com', 'account_name': 'office@example.com', 'services': ['mail'],
           'scopes': ['https://www.googleapis.com/auth/gmail.readonly'], 'status': 'connected', 'created_at': '2026-12-01'}


@pytest.mark.parametrize('change, key, before, after', [
    ({'missing': set(), 'accounts': [ACCOUNT]}, 'read_email', 'needs_connection', 'yes'),
    ({'modes': modes(record='off')}, 'create_task', 'yes', 'switched_off'),
    ({'paused': True}, 'create_task', 'yes', 'switched_off'),
    ({'searches': False}, 'web_search', 'yes', 'switched_off'),
    ({'owners': set()}, 'calendar_read', 'needs_connection', 'switched_off'),
])
def test_what_changed_a_moment_ago_counts_at_once_and_only_in_that_business(business, change, key, before, after):
    assert built()[0][key] == before
    business['ws-a'].update(change)
    assert built()[0][key] == after and built('ws-b')[0][key] == before


def test_the_accounts_come_with_the_abilities_and_only_an_owner_is_told_there_may_be_others(business):
    business['ws-a'].update(missing=set(), accounts=[ACCOUNT])
    assert built()[1] == {'mail': ['office@example.com']}
    business['ws-a']['accounts'] = []
    assert built(person='member-1')[1] == {'not_shown': abilities.OWNER_ONLY}
