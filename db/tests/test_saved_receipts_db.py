"""The replayed chat card, action log and real local task must agree."""
from db.tests.chat_record_helpers import events
from db.tests.test_mind_db import chat, decide, make_world, say, sql, state


def test_task_record_and_replayed_receipt_match_the_database(app_stack, request):
    w = make_world(app_stack, request)
    cid = chat(w)
    title = 'Order 20 sheets of 3 mm aluminium'
    day = '2026-12-28'
    rid = say(w, cid, 'Add a task: order 20 sheets of 3 mm aluminium on Monday.',
              [('save_task', {'title': title, 'due': day})], 'On the card.')
    aid, = state(w, cid)['actions']
    for _ in range(2):
        assert decide(w, aid, 'approve').json()['state'] == 'done'
    saved = state(w, cid)['actions'][aid]
    assert saved['request_id'] == rid and saved['state'] == 'done'
    rows = sql(w, 'select id::text, created_by::text, agent, due_date::text from tasks where user_id=%s and title=%s',
               w['ws'], title)
    assert len(rows) == 1
    task = rows[0][0]
    assert rows == [(task, str(w['owner'].user_id), 'kalmex', day)]
    receipt, = [e['data'] for e in events(w, rid, 'receipt.recorded')]
    assert receipt['told']['task_id'] == task and receipt['told']['due_day'] == day
    assert receipt['told']['outcome'] == 'done' and receipt['summary'] == title
    assert sql(w, "select summary from kalmex_agent_receipts where approval_id=%s and id=%s",
               aid, receipt['receipt_id']) == [(title,)]
    log = w['api'].get('/background/actions', headers=w['h']).json()['rows']
    assert [r['title'] for r in log if r.get('request') == rid] == [title]
