"""A finished feature is on for an ordinary new business in a fresh install, with no operator step."""
import uuid

import psycopg

FINISHED = ('connections', 'chat_approvals', 'agent_web_search', 'agent_page_reading', 'soft_delete')


def test_every_finished_feature_is_on_and_an_operator_can_still_stop_it(app_stack):
    with psycopg.connect(app_stack.stack.dsn()) as c:
        on = lambda key: c.execute('select kalmex_private.flag_on(%s, %s)', (key, uuid.uuid4())).fetchone()[0]
        assert [k for k in FINISHED if not on(k)] == []
        c.execute("update public.kalmex_feature_flags set enabled = false where key = 'agent_web_search'")
        assert on('agent_web_search') is False
        c.rollback()
