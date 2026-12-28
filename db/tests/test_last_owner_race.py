"""Feature 1.2: a business always keeps at least one owner, also when two owners act at the same moment.

Two owners demote (or remove) each other in two database sessions at the same time. Without a lock
each would still see the other as an owner and both changes would pass, leaving a business with no
owner. The functions lock the business row first, so the second change waits for the first and is
then refused; a deferred constraint trigger backs this up for any other path.
"""
import json
import threading
import time

import psycopg
import pytest


def as_person(conn, person):
    conn.execute('set local role authenticated')
    conn.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(person.claims),))


def two_owners(s, name):
    o1, ws = s.owner_with_workspace(name)
    o2 = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'owner')",
                  (ws, o2.user_id))
    return o1, o2, ws


def owners(s, ws):
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        return c.execute("select count(*) from public.workspace_members where workspace_id = %s and role = 'owner'",
                         (ws,)).fetchone()[0]


SQL = {
    'demote': "select public.kalmex_set_member_role(%s, %s, 'member')",
    'remove': 'select public.kalmex_remove_member(%s, %s)',
}


@pytest.mark.parametrize('first,second', [('demote', 'demote'), ('remove', 'remove'), ('demote', 'remove')])
def test_two_owners_acting_at_once_leave_one_owner(app_stack, first, second):
    s = app_stack
    o1, o2, ws = two_owners(s, f'Race {first} {second}')
    dsn = s.stack.dsn()
    result = {}
    with psycopg.connect(dsn) as c1:
        as_person(c1, o1)
        c1.execute(SQL[first], (ws, o2.user_id))          # o1 acts on o2: done, not committed yet

        def other():
            try:
                with psycopg.connect(dsn) as c2:
                    as_person(c2, o2)
                    c2.execute(SQL[second], (ws, o1.user_id))   # o2 acts on o1 at the same moment
                    c2.commit()
                    result['second'] = 'passed'
            except psycopg.Error as e:
                result['second'] = f'refused: {e.diag.message_primary}'
            result['second_done'] = time.monotonic()
        t = threading.Thread(target=other)
        t.start()
        time.sleep(1.0)
        waited = 'second_done' not in result                # the second change waits for the first
        c1.commit()
        committed = time.monotonic()
        t.join(15)
    print(f"\n[owners] {first} vs {second}: second waited={waited}, second {result.get('second')}, "
          f'owners left {owners(s, ws)}')
    assert waited, 'the second change did not wait for the first'
    assert result.get('second_done', 0) >= committed
    assert result['second'].startswith('refused'), result
    assert owners(s, ws) == 1


def test_no_path_can_leave_a_business_without_an_owner(app_stack):
    """The constraint trigger: even a trusted direct update cannot take the last owner away."""
    s = app_stack
    o1, ws = s.owner_with_workspace('Backstop')
    with psycopg.connect(s.stack.dsn()) as c:
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("update public.workspace_members set role = 'member' where workspace_id = %s", (ws,))
            c.commit()
    assert owners(s, ws) == 1
