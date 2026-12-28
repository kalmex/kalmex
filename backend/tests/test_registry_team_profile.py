"""2.20 part 1: the team and the business profile as registry items (team.members, business.profile).

Each is read by ONE function (services/registry/reads.py), the one its screen route calls (GET /workspaces/{id}/members,
GET /business/profile), so the chat's `look` and the screen show the same rows. Stand-ins only (the automatic code
checks of rule 43); the feature itself is proven on the real AI.
"""
from __future__ import annotations

import json
import pytest

from services.registry import look, reads
from tests.registry_fakes import FakeClient, Raising
from tests import figure_ids

WS = 'ws-1'
MEMBERS = [
    {'user_id': 'p-1', 'email': 'owner@example.test', 'role': 'owner', 'joined_at': '2026-11-01T08:00:00+00:00'},
    {'user_id': 'p-2', 'email': 'dana@example.test', 'role': 'admin', 'joined_at': '2026-11-10T08:00:00+00:00'},
    {'user_id': 'p-3', 'email': 'noa@example.test', 'role': 'member', 'joined_at': '2026-11-20T08:00:00+00:00'},
]
INVITED = [
    {'id': 'i-1', 'email': 'lior@example.test', 'role': 'member', 'created_at': '2026-12-10T08:00:00+00:00',
     'expires_at': '2026-12-17T08:00:00+00:00'},
]
PROFILE = {
    'user_id': WS,
    'services': [{'name': 'Wedding cake', 'description': 'Three tiers', 'price': 450, 'price_unit': 'per item',
                  'duration_minutes': None}],
    'customers': {'kinds': ['families'], 'area': 'city', 'typical_customer': 'couples planning a wedding'},
    'tone': {'style': 'warm', 'address': 'first names', 'sign_off': '', 'words_to_avoid': []},
    'tools': {'selected': ['Gmail', 'Canva'], 'other_names': []},
    'goals': [],
    'sources': {},
    'updated_at': '2026-12-01T09:00:00+00:00',
}


class Business(FakeClient):
    """The business's members (the database's members function) and its profile row, as the caller's client reads
    them."""

    def __init__(self, members=MEMBERS, profile=PROFILE, invited=INVITED, role='owner'):
        super().__init__()
        self.members, self.profile, self.invited, self.role = [dict(m) for m in members], profile, invited, role

    def rows(self, table):
        if table == 'kalmex_business_profile':
            return [dict(self.profile)] if self.profile else []
        return super().rows(table)

    def rpc_answer(self, name, p):
        if name == 'kalmex_workspace_members':
            assert p == {'p_workspace': WS}
            return [dict(m) for m in self.members]
        if name == 'kalmex_workspace_invites':
            assert p == {'p_workspace': WS}
            if self.role == 'member':       # the database's own refusal of a member (require_role admin)
                from postgrest.exceptions import APIError
                raise APIError({'message': 'not allowed', 'code': '42501', 'details': '', 'hint': ''})
            return [dict(i) for i in self.invited]
        return super().rpc_answer(name, p)


def looked(slip, client):
    got = look.run(slip, look.Context(client=client, workspace_id=WS))
    assert not got.is_error, got.content
    return json.loads(got.content), got


def test_who_is_on_my_team_lists_the_rows_the_team_window_shows():
    client = Business()
    out, got = looked({'item': 'team.members', 'op': 'list'}, client)
    assert out['recorded'] is True and out['count'] == 3
    assert [(r['email'], r['role']) for r in out['rows'][:3]] == [(m['email'], m['role']) for m in MEMBERS]
    assert [r['status'] for r in out['rows']] == ['member', 'member', 'member', 'invited']
    screen = reads.team_members(client, WS, 'screen')['members']
    assert [m['email'] for m in screen] == [r['email'] for r in out['rows'][:3]], 'the screen and the chat read the same rows'
    assert got.record['figures'] == {'count': 3, 'cut': False, 'rows': 4}
    assert not got.outside, 'the team list is not outside content'


def test_how_many_of_a_role_is_a_list_that_names_them():
    """"How many admins?" reads the people too: a bare count let the model name people from the chat's earlier words,
    which the truth check holds (seen on the real model, 3 Dec)."""
    out, _ = looked({'item': 'team.members', 'op': 'list', 'filter': {'role': 'admin'}}, Business())
    assert out['count'] == 1 and [r['email'] for r in out['rows']] == ['dana@example.test']
    out, _ = looked({'item': 'team.members', 'op': 'list', 'filter': {'role': 'member'}}, Business())
    assert [(r['email'], r['status']) for r in out['rows']] == [('noa@example.test', 'member'), ('lior@example.test', 'invited')]


def test_an_invited_address_is_not_a_member_and_is_not_counted():
    out, _ = looked({'item': 'team.members', 'op': 'list'}, Business())
    assert out['count'] == 3, 'the invited are not members'
    invited = [r for r in out['rows'] if r['status'] == 'invited']
    assert [r['email'] for r in invited] == ['lior@example.test'] and 'joined' not in invited[0]
    assert 'lior@example.test' not in [r['email'] for r in out['rows'] if r['status'] == 'member']


def test_a_member_is_shown_the_members_and_no_invitation():
    """What the Team window showed a member: the people on the team. The invited are an owner's or admin's."""
    out, _ = looked({'item': 'team.members', 'op': 'list'}, Business(role='member'))
    assert out['count'] == 3 and {r['status'] for r in out['rows']} == {'member'}
    assert 'lior@example.test' not in json.dumps(out)


def test_an_unreadable_invitation_list_is_not_answered_as_none():
    class Down(Business):
        def rpc_answer(self, name, p):
            if name == 'kalmex_workspace_invites':
                raise RuntimeError('database stalled')
            return super().rpc_answer(name, p)
    got = look.run({'item': 'team.members', 'op': 'list'}, look.Context(client=Down(), workspace_id=WS))
    assert got.is_error or json.loads(got.content)['recorded'] is False, 'a failed read is not a team of three'


def test_a_removed_member_does_not_come_back():
    members = [m for m in MEMBERS if m['email'] != 'noa@example.test']
    out, _ = looked({'item': 'team.members', 'op': 'list'}, Business(members=members))
    assert out['count'] == 2 and 'noa@example.test' not in json.dumps(out)


def test_an_invitation_filtered_by_role():
    out, _ = looked({'item': 'team.members', 'op': 'list', 'filter': {'role': 'admin'}}, Business())
    assert [r['status'] for r in out['rows']] == ['member'], 'the invitation is a member-role one, not an admin'


@pytest.mark.parametrize('slip, field', [
    ({'item': 'team.members', 'op': 'one'}, 'op'),
    ({'item': 'team.members', 'op': 'total'}, 'op'),
    ({'item': 'team.members', 'op': 'list', 'filter': {'role': 'boss'}}, 'filter.role'),
    ({'item': 'team.members', 'op': 'list', 'filter': {'email': 'x'}}, 'filter'),
    ({'item': 'team.members', 'op': 'list', 'period': 'today'}, 'period'),
    ({'item': 'business.profile', 'op': 'list'}, 'op'),
])
def test_a_slip_these_items_do_not_allow_is_refused_before_any_read(slip, field):
    got = look.run(slip, look.Context(client=Raising(), workspace_id=WS))
    assert got.is_error and json.loads(got.content)['refused'] == field


def test_a_read_that_saw_no_member_is_no_record_never_0():
    out, _ = looked({'item': 'team.members', 'op': 'list'}, Business(members=[]))
    assert out['recorded'] is False and out['why'] == 'none' and 'count' not in out


def test_background_work_does_not_read_the_team():
    """The members function checks the caller's own sign-in; work runs on the business's bound client (no person), so
    work is refused the item (jobs false), never given an empty team."""
    got = look.run({'item': 'team.members', 'op': 'list'},
                   look.Context(client=Raising(), workspace_id=WS, reader='work'))
    assert json.loads(got.content)['recorded'] is False


def test_the_profile_reads_what_the_window_shows_without_prices():
    client = Business()
    out, got = looked({'item': 'business.profile', 'op': 'one'}, client)
    row = out['row']
    assert out['recorded'] is True
    assert 'tools' not in row and 'goals' not in row, 'parked groups are never read (docs/PARKED.md)'
    assert row['customers'] == {'area': 'city'}, 'the typical customer text reaches no model (S18.375)'
    assert row['services'] == [{'name': 'Wedding cake', 'description': 'Three tiers', 'price_unit': 'per item', 'priced': True}], \
        'a price the window shows is said to exist, never as no price'
    assert '450' not in got.content, 'a price is an amount: it reaches the model only once it is marked'
    screen = reads.business_profile(client, WS, 'screen')
    assert screen['services'][0]['price'] == 450


def test_a_profile_never_filled_in_is_no_record():
    out, _ = looked({'item': 'business.profile', 'op': 'one'}, Business(profile=None))
    assert out == {**out, 'recorded': False, 'why': 'none'}
    assert 'row' not in out


def test_the_screen_view_of_an_empty_profile_keeps_every_group():
    from services import business_profile as profile
    got = reads.business_profile(Business(profile=None), WS, 'screen')
    assert {g: got[g] for g in profile.GROUPS} == profile.EMPTY and got['updated_at'] is None


def test_both_items_are_in_the_tool_and_its_words():
    words = look.description()
    assert '- team.members:' in words and '- business.profile:' in words
    assert 'team: ' in words and 'business: ' in words


# ------------------------------------------------------------------ 2.20 part 1b: service prices

class Priced(Business):
    """The business with its Region saved (currency ILS, English)."""

    def __init__(self, currency='ILS', **kw):
        super().__init__(**kw)
        self.region = {'user_id': WS, 'currency': currency, 'language': 'en', 'country': 'IL',
                       'timezone': 'Asia/Jerusalem'}

    def rows(self, table):
        if table == 'workspace_settings':
            return [dict(self.region)] if self.region.get('currency') else []
        return super().rows(table)


def test_p1b_a_price_is_given_in_the_business_currency_as_a_reference():
    table = figure_ids.table()
    got = look.run({'item': 'business.profile', 'op': 'one'}, look.Context(client=Priced(), workspace_id=WS,
                                                                            figures=table))
    row = json.loads(got.content)['row']
    service = row['services'][0]
    assert service['price'].startswith('{{c') and service['price_unit'] == 'per item', service
    fig = table.get(service['price'][2:].split(':')[0].rstrip('}'))
    assert fig is not None and fig.kind == 'money' and str(fig.value) == '450' and fig.currency == 'ILS'
    assert 'priced' not in service


def test_p1b_the_price_is_the_windows_own():
    """Without a figure table (the screen's view and the plain read) the same price text the window's formatter makes."""
    from services import locale_format
    out = reads.business_profile(Priced(), WS, 'one')['row']['services'][0]
    region = reads.settings_region(Priced(), WS)['settings']
    assert out['price'] == locale_format.fmt_money(450, settings=region, compact=True)


def test_p1b_no_currency_set_no_amount():
    out, got = looked({'item': 'business.profile', 'op': 'one'}, Business())
    assert out['row']['services'][0] == {'name': 'Wedding cake', 'description': 'Three tiers', 'price_unit': 'per item', 'priced': True}
    assert '450' not in got.content
