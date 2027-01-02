"""A page that stayed open over an update reads the events of the new database.

The page of v0.1.0 and v0.1.1 drops an event when a field it wants is not there (null is fine). Its rule for the events of
an answer stands here in short: the field, and whether null may stand in it."""
import uuid

from db.tests.test_request_record import as_person, begin, call, commit, db, events, hold, new_chat, team  # noqa: F401

WANTED = {
    'request.received': {'message': True, 'origin': False, 'origin_ref': True, 'request_seq': False},
    'request.outcome': {'outcome': False, 'basis': True, 'routing': False},
    'answer.committed': {'kind': False, 'text': True, 'written_by': False, 'work_item_id': True, 'form': True, 'control': True,
                         'cannot': True, 'notes': True, 'links': True, 'outputs': True, 'reply_to_seq': False},
    'request.state': {'state': False, 'failure': True},
}


def dropped(rows) -> list[str]:
    """What that page would not take, of the events it has a rule for here."""
    return [f'{type_}: {field}' for _, type_, _, data in rows for field, empty in WANTED.get(type_, {}).items()
            if field not in data or data[field] is None and not empty]


def test_the_page_of_before_takes_the_answers_of_this_database(team):
    ws, owner = team['ws'], team['owner']
    with db(team['s']) as c:
        cid = new_chat(team['s'], owner, ws)
        rid, lease = hold(c, owner, ws, cid)
        commit(c, owner, ws, rid, lease, text='Four.')
        asked, lease = hold(c, owner, ws, cid, 'Write to Dana')
        commit(c, owner, ws, asked, lease, text='Which Dana?', outcome='ask')
        failed, _ = begin(c, owner, ws, cid, 'And now?')
        with as_person(c, owner, ws):
            call(c, 'kalmex_request_fail', ws, failed, {'code': 'provider_down', 'plain_key': 'failed'})
        job = str(c.execute("insert into public.kalmex_mind_jobs (user_id, conversation_id, author_id, request_id, title, goal) "
                            "values (%s, %s, %s, %s, 'Compare prices', 'Compare prices') returning id",
                            (ws, cid, str(owner.user_id), rid)).fetchone()[0])
        with as_person(c, owner, ws):
            call(c, 'kalmex_mind_job_end', ws, job, str(uuid.uuid4()), 'Compare prices is done',
                 {'text': 'The first is cheaper.', 'basis': 'chat', 'routing': {}, 'notes': []})
        seen = events(c, cid)
    answers = [data for _, type_, _, data in seen if type_ == 'answer.committed']
    assert [a['text'] for a in answers] == ['Four.', 'Which Dana?', 'The first is cheaper.']
    assert {type_ for _, type_, _, _ in seen} >= set(WANTED) and dropped(seen) == []
    # what it stands for: without the two empty fields that page shows no answer at all
    bare = [(0, 'answer.committed', None, {k: v for k, v in answers[0].items() if k not in ('work_item_id', 'control')})]
    assert dropped(bare) == ['answer.committed: work_item_id', 'answer.committed: control']
