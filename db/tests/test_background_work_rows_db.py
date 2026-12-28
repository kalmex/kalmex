"""An upgrade preserves unfinished rows for rollback without offering a second execution path."""
from db.tests.test_registry_work_db import jobs, proposed_item
from db.tests.test_request_record import db, team  # noqa: F401


def test_a_pending_plan_is_neither_counted_nor_changed_by_the_job_list(team):
    s, ws, owner = team['s'], team['ws'], team['owner']
    with db(s) as c:
        wid, _, pid, _ = proposed_item(c, team)
        query = ('select w.state, p.state from kalmex_work_items w join kalmex_work_plans p '
                 'on p.work_item_id = w.id where w.id = %s and p.id = %s')
        before = c.execute(query, (wid, pid)).fetchone()
    assert before and before[1] == 'proposed'
    for person in (owner, team['member']):
        got = jobs(s, person, ws)
        assert got['items'] == [] and got['running'] == 0
    with db(s) as c:
        assert c.execute(query, (wid, pid)).fetchone() == before
