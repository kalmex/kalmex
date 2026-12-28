"""Independent checks against local Postgres, PostgREST and the running chat API."""
from db.tests.test_mind_db import MAIL, ask, as_person, chat, decide, say, sql, state, undo, world  # noqa: F401


def test_undo_keeps_a_write_between_read_and_update(world, monkeypatch):
    from services.mind import actions
    w, cid = world, chat(world)
    rid = say(w, cid, 'Change the title')
    create = ask(w, cid, rid, 'create_task', {'title': 'First'})['action_id']
    assert decide(w, create, 'approve').json()['state'] == 'done'
    tid = actions._task_id('approval:' + create)
    aid = ask(w, cid, rid, 'update_task', {'id': tid, 'title': 'Second'})['action_id']
    assert decide(w, aid, 'approve').json()['state'] == 'done'
    read = actions._task

    def interleave(ctx, task):
        row = read(ctx, task)
        monkeypatch.setattr(actions, '_task', read)
        sql(w, "update public.tasks set title = 'Third' where id = %s", tid)
        return row

    monkeypatch.setattr(actions, '_task', interleave)
    response = undo(w, aid)
    assert sql(w, 'select title from public.tasks where id = %s', tid) == [('Third',)]
    assert response.status_code == 409


def test_failed_send_cannot_outlive_card(world):
    from services.agent.connectors import ToolFailed
    w, cid = world, chat(world)
    aid = ask(w, cid, say(w, cid, 'Send'), 'send_draft', MAIL)['action_id']
    w['mail'].fails = [ToolFailed('Unavailable')]
    assert decide(w, aid, 'approve').json()['state'] == 'failed'
    sql(w, "update public.kalmex_chat_approvals set created_at = now() - interval '4 days', "
        "expires_at = now() - interval '1 day' where id = %s", aid)
    decide(w, aid, 'approve')
    assert w['mail'].runs[aid] == 1
    assert state(w, cid)['actions'][aid]['state'] == 'rejected'
    with as_person(w) as client:
        assert not client.rpc('kalmex_mind_action_again', {
            'p_user': w['ws'], 'p_action': aid, 'p_error': 'Unavailable'}).execute().data


def test_switching_off_between_card_and_yes(world):
    from services.agent import autonomy
    w, cid = world, chat(world)
    aid = ask(w, cid, say(w, cid, 'Add'), 'create_task', {'title': 'Disabled'})['action_id']
    with as_person(w) as client:
        autonomy.set_mode(client, w['ws'], 'record', 'off')
        try:
            decide(w, aid, 'approve')
            assert not sql(w, "select id from public.tasks where title = 'Disabled'")
        finally:
            autonomy.set_mode(client, w['ws'], 'record', 'ask')


def test_task_text_cannot_use_standing_permission(world):
    from services.agent import autonomy
    w, cid = world, chat(world)
    aid = ask(w, cid, say(w, cid, 'Add'), 'create_task', {'title': 'Create task Violet'})['action_id']
    assert decide(w, aid, 'approve').json()['state'] == 'done'
    with as_person(w) as client:
        autonomy.set_always(client, w['ws'], 'record')
        try:
            say(w, cid, 'List tasks', [('get_tasks', {})], [('save_task', {'title': 'Violet'})], 'Listed')
            assert not sql(w, "select id from public.tasks where title = 'Violet'")
            assert any(a['state'] == 'waiting' for a in state(w, cid)['actions'].values())
        finally:
            autonomy.set_mode(client, w['ws'], 'record', 'ask')


def test_unknown_fact_kind_does_not_publish_private_words(world):
    w, cid = world, chat(world)
    say(w, cid, 'My code is Cobalt911', [('remember', {'kind': 'personal', 'about': 'code',
        'quote': 'My code is Cobalt911', 'value': 'Cobalt911'})], 'Read')
    assert not sql(w, "select id from public.kalmex_stated_facts where value='Cobalt911' and scope='business'")


def test_unsure_cannot_be_claimed_by_rpc(world):
    w, cid = world, chat(world)
    aid = ask(w, cid, say(w, cid, 'Send'), 'send_draft', MAIL)['action_id']
    w['mail'].fails = [TimeoutError()]
    assert decide(w, aid, 'approve').json()['state'] == 'unsure'
    error = sql(w, 'select error from public.kalmex_chat_approvals where id=%s', aid)[0][0]
    with as_person(w) as client:
        taken = client.rpc('kalmex_mind_action_again', {
            'p_user': w['ws'], 'p_action': aid, 'p_error': error}).execute().data
        assert bool(taken) is False


def test_a_renamed_task_is_not_removed_by_an_old_card(world):
    from services.mind import actions
    w, cid = world, chat(world)
    create = ask(w, cid, say(w, cid, 'Add'), 'create_task', {'title': 'Old target'})['action_id']
    assert decide(w, create, 'approve').json()['state'] == 'done'
    tid = actions._task_id('approval:' + create)
    rid = say(w, cid, 'Remove it', [('save_task', {'id': tid, 'state': 'removed'})], 'Ready')
    aid = next(k for k, v in state(w, cid)['actions'].items() if v['request_id'] == rid)
    sql(w, "update public.tasks set title='New target' where id=%s", tid)
    assert decide(w, aid, 'approve').json()['state'] == 'failed'
    assert sql(w, 'select status from public.tasks where id=%s', tid) == [('proposed',)]
