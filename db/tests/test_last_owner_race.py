"""A business always keeps at least one owner: a deferred constraint trigger holds it for every path."""
import psycopg
import pytest


def owners(s, ws):
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        return c.execute("select count(*) from public.workspace_members where workspace_id = %s and role = 'owner'",
                         (ws,)).fetchone()[0]


def test_no_path_can_leave_a_business_without_an_owner(app_stack):
    """The constraint trigger: even a trusted direct update cannot take the last owner away."""
    s = app_stack
    o1, ws = s.owner_with_workspace('Backstop')
    with psycopg.connect(s.stack.dsn()) as c:
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("update public.workspace_members set role = 'member' where workspace_id = %s", (ws,))
            c.commit()
    assert owners(s, ws) == 1
