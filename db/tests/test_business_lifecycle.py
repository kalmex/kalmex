"""Build S06: a business comes only from an explicit action, a person's last business stays, and a restore is
never blocked by a name.

The state "signed in with no business" cannot come from deleting (the last delete is refused), so it comes here
the way it happens for real: a co-owner who has another business deletes the only business of the other owner.
"""
import json
import threading
import time

import psycopg
import pytest


def as_person(conn, person):
    conn.execute('set local role authenticated')
    conn.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(person.claims),))


def live(s, person):
    r = s.call('GET', '/workspaces', person.token)
    assert r.status_code == 200, r.text
    return sorted(w['name'] for w in r.json()['workspaces'])


def add_owner(s, ws, person):
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'owner')", (ws, person.user_id))


def sign_up_business(s, person, name):
    return s.call('POST', '/workspaces', person.token, json={'name': name, 'first': True})


def delete(s, person, ws, name):
    return s.call('DELETE', f'/workspaces/{ws}', person.token, ws, json={'name': name})


def left_with_none(s, name):
    """A person whose only business was deleted by a co-owner; returns (person, business id, the co-owner)."""
    person = s.sign_up()
    made = sign_up_business(s, person, name)
    assert made.status_code == 201, made.text
    ws = made.json()['id']
    co, _ = s.owner_with_workspace(f'{name} co-owner place')
    add_owner(s, ws, co)
    assert delete(s, co, ws, name).status_code == 200
    assert live(s, person) == []
    return person, ws, co


def test_the_whole_sequence_delete_no_silent_creation_screen_create_restore(app_stack):
    s = app_stack
    person, old, _ = left_with_none(s, 'Corner Shop')
    # opening the app asks for the sign-up business again: refused, with its reason, and nothing is made
    again = sign_up_business(s, person, 'Corner Shop')
    assert again.status_code == 409 and again.json()['code'] == 'first_business_used', again.text
    assert live(s, person) == []
    me = s.call('GET', '/account/me', person.token).json()
    assert me['active'] is None and me['workspaces'] == [], 'nothing to open: the client shows the create screen'
    # the person presses Create, with the same name
    made = s.call('POST', '/workspaces', person.token, json={'name': 'Corner Shop'})
    assert made.status_code == 201, made.text
    # and the old one comes back, data and all
    back = s.call('POST', f'/workspaces/{old}/restore', person.token)
    assert back.status_code == 200, back.text
    assert back.json()['restored'] is True and back.json()['name'] == 'Corner Shop (restored)'
    assert back.json()['active']['id'] == old
    assert live(s, person) == ['Corner Shop', 'Corner Shop (restored)']


def test_every_member_is_recorded_and_the_mark_outlives_the_business(app_stack):
    s = app_stack
    person, ws, _ = left_with_none(s, 'Outlives')
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        assert c.execute('select count(*) from kalmex_private.person_had_business where person_id = %s', (person.user_id,)).fetchone()[0] == 1
        c.execute('delete from public.workspaces where id = %s', (ws,))       # a total erase
        assert c.execute('select count(*) from public.workspace_members m left join kalmex_private.person_had_business h on h.person_id = m.user_id where h.person_id is null').fetchone()[0] == 0
    assert sign_up_business(s, person, 'Outlives').status_code == 409, 'not after a total erase either'
    assert live(s, person) == []


def test_a_person_who_only_ever_joined_gets_no_sign_up_business_later(app_stack):
    s = app_stack
    owner, ws = s.owner_with_workspace('Their Place')
    joined = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')", (ws, joined.user_id))
    # a member with a business to open keeps it: the call answers with that business and makes nothing
    r = sign_up_business(s, joined, 'Mine')
    assert r.status_code == 201 and r.json()['id'] == ws, r.text
    assert live(s, joined) == ['Their Place']
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('delete from public.workspace_members where workspace_id = %s and user_id = %s', (ws, joined.user_id))
    assert sign_up_business(s, joined, 'Mine').status_code == 409
    assert live(s, joined) == []


def test_a_new_person_still_gets_the_business_of_the_sign_up_form(app_stack):
    s = app_stack
    person = s.sign_up()
    r = sign_up_business(s, person, 'From The Form')
    assert r.status_code == 201, r.text
    assert live(s, person) == ['From The Form']


def test_the_last_business_cannot_be_deleted(app_stack):
    s = app_stack
    person, ws = s.owner_with_workspace('Only One')
    r = delete(s, person, ws, 'Only One')
    assert r.status_code == 409 and r.json()['code'] == 'last_business', r.text
    assert live(s, person) == ['Only One']
    # straight to the database too
    with psycopg.connect(s.stack.dsn()) as c:
        as_person(c, person)
        with pytest.raises(psycopg.errors.CheckViolation) as e:
            c.execute('select public.kalmex_delete_workspace(%s, %s)', (ws, 'Only One'))
        assert e.value.diag.message_detail == 'last_business'
    # renaming it is the way
    assert s.call('PATCH', f'/workspaces/{ws}', person.token, ws, json={'name': 'Renamed One'}).status_code == 200


def test_a_membership_elsewhere_counts_as_a_business_to_open(app_stack):
    s = app_stack
    person, mine = s.owner_with_workspace('My Own')
    _, theirs = s.owner_with_workspace('Elsewhere')
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')", (theirs, person.user_id))
    assert delete(s, person, mine, 'My Own').status_code == 200
    assert live(s, person) == ['Elsewhere']


def race(s, first, second):
    """Run two (person, business, name) deletes at the same moment; returns how the second one ended."""
    dsn, result = s.stack.dsn(), {}
    sql = 'select public.kalmex_delete_workspace(%s, %s)'
    with psycopg.connect(dsn) as c1:
        as_person(c1, first[0])
        c1.execute(sql, first[1:])

        def other():
            try:
                with psycopg.connect(dsn) as c2:
                    as_person(c2, second[0])
                    c2.execute(sql, second[1:])
                    c2.commit()
                    result['second'] = 'passed'
            except psycopg.Error as e:
                result['second'] = e.diag.message_detail or e.diag.message_primary

        thread = threading.Thread(target=other)
        thread.start()
        time.sleep(1.0)
        assert thread.is_alive(), f'the second delete did not wait: {result}'
        c1.commit()
        thread.join(20)
    return result['second']


def test_two_parallel_deletes_leave_one_business(app_stack):
    s = app_stack
    person, a = s.owner_with_workspace('Race A')
    b = s.new_workspace(person, 'Race B')
    assert race(s, (person, a, 'Race A'), (person, b, 'Race B')) == 'last_business'
    assert live(s, person) == ['Race B']


def test_two_co_owners_deleting_one_each_keep_a_business(app_stack):
    s = app_stack
    one, a = s.owner_with_workspace('Shared A')
    b = s.new_workspace(one, 'Shared B')
    two = s.sign_up()
    add_owner(s, a, two)
    add_owner(s, b, two)
    assert race(s, (one, a, 'Shared A'), (two, b, 'Shared B')) == 'last_business'
    assert live(s, one) == ['Shared B'] and live(s, two) == ['Shared B']


def restorable(s, name):
    person, ws = s.owner_with_workspace(name)
    s.new_workspace(person, f'{name[:70]} spare')
    assert delete(s, person, ws, name).status_code == 200
    return person, ws


def restore(s, person, ws):
    r = s.call('POST', f'/workspaces/{ws}/restore', person.token)
    assert r.status_code == 200, r.text
    return r.json()


def test_a_free_name_comes_back_unchanged(app_stack):
    s = app_stack
    person, ws = restorable(s, 'Free Name')
    back = restore(s, person, ws)
    assert back['name'] == 'Free Name' and back['renamed'] is False


def test_repeated_clashes_each_get_their_own_label(app_stack):
    s = app_stack
    person, first = restorable(s, 'Twice')
    newest = s.new_workspace(person, 'Twice')
    assert restore(s, person, first)['name'] == 'Twice (restored)'
    # the same name deleted and made again: the next one is numbered, none is stranded
    assert delete(s, person, newest, 'Twice').status_code == 200
    s.new_workspace(person, 'Twice')
    assert restore(s, person, newest)['name'] == 'Twice (restored 2)'


def test_a_full_length_name_still_fits_and_the_label_follows_the_language(app_stack):
    s = app_stack
    long_name = 'L' * 80
    person, ws = restorable(s, long_name)
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.workspace_settings (user_id, language) values (%s, 'he') on conflict (user_id) do update set language = 'he'", (ws,))
    s.new_workspace(person, long_name)
    back = restore(s, person, ws)
    assert back['name'].endswith(' (משוחזר)') and len(back['name']) == 80, back['name']


def test_a_co_owner_can_restore_over_the_creators_name(app_stack):
    s = app_stack
    creator, ws = restorable(s, 'Created By One')
    co = s.sign_up()
    add_owner(s, ws, co)
    s.new_workspace(creator, 'Created By One')
    assert restore(s, co, ws)['name'] == 'Created By One (restored)'
