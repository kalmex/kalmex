"""Reading and drafting switched off in What Kalmex may do, through the real routes on the real database: the next message and the next
step of a job know it, whoever wrote the message before did not."""
from __future__ import annotations

import time

import pytest

from db.tests.test_mind_db import a_new_minute as a_new_minute, chat, say, sql, state  # noqa: PLC0414
from db.tests.test_mind_db import world as world  # noqa: PLC0414 - module-scoped fixture


def switch(w, kind, mode):
    return w['api'].put(f'/agent/settings/modes/{kind}', headers=w['h'], json={'mode': mode})


@pytest.fixture(autouse=True)
def on_again(world):
    yield
    for kind in ('read', 'draft'):
        assert switch(world, kind, 'auto').status_code == 200


def told(w) -> str:
    """What the tools of the last round gave the AI."""
    from services import ai
    return ' '.join(p.content for p in w['ai'].asked[-1].messages[-1].parts if isinstance(p, ai.ToolResult))


def test_reading_and_drafting_are_off_or_automatic_and_an_older_ask_counts_as_automatic(world):
    w = world
    for kind in ('read', 'draft'):
        assert switch(w, kind, 'ask').status_code == 422
        assert switch(w, kind, 'off').json()['modes'][kind] == 'off'
    sql(w, "update public.kalmex_agent_settings set modes = modes || '{\"read\": \"ask\", \"draft\": \"ask\"}' where user_id = %s", w['ws'])
    got = w['api'].get('/agent/settings', headers=w['h']).json()
    assert (got['modes']['read'], got['modes']['draft']) == ('auto', 'auto')
    assert {k['kind']: k['modes'] for k in got['kinds'] if k['kind'] in ('read', 'draft')} == {'read': ['off', 'auto'], 'draft': ['off', 'auto']}


def test_a_switch_counts_from_the_next_message(world):
    from services.mind import words
    w, cid = world, chat(world)
    w['api'].post('/tasks', headers=w['h'], json={'title': 'Order the tiles'})
    look = [[('get_tasks', {})], 'Done.']
    say(w, cid, 'Which tasks are there?', *look)
    assert words('off') not in told(w)
    assert switch(w, 'read', 'off').status_code == 200
    say(w, cid, 'And now?', *look)
    assert words('off') in told(w) and 'What Kalmex may do' in told(w)
    assert switch(w, 'read', 'auto').status_code == 200
    say(w, cid, 'And again?', *look)
    assert words('off') not in told(w)


def test_no_document_is_written_while_drafting_is_off(world):
    from services.mind import words
    w, cid = world, chat(world)
    lines = [('create_document', {'title': 'Offer', 'text': 'The whole offer.'})], 'Done.'
    assert switch(w, 'draft', 'off').status_code == 200
    rid = say(w, cid, 'Write an offer', *lines)
    assert words('off') in told(w) and not sql(w, 'select 1 from public.kalmex_request_outputs where request_id = %s', rid)
    assert switch(w, 'draft', 'auto').status_code == 200
    rid = say(w, cid, 'Write it now', *lines)
    assert sql(w, 'select 1 from public.kalmex_request_outputs where request_id = %s', rid)


@pytest.mark.parametrize('kind', ['read', 'draft'])
def test_no_report_starts_while_one_of_its_two_halves_is_off(world, kind):
    from services.mind import words
    w, cid = world, chat(world)
    assert switch(w, kind, 'off').status_code == 200
    rid = say(w, cid, 'Write a report about tiles', [('job', {'action': 'start', 'title': 'Tiles', 'goal': 'Who sells tiles', 'research': True})], 'Not now.')
    assert words('off') in told(w) and not state(w, cid)['actions']
    assert not sql(w, 'select 1 from public.kalmex_mind_jobs where request_id = %s', rid)


def test_a_job_that_runs_hears_of_the_switch_before_its_next_step(world, monkeypatch):
    from services.ai import client
    from services.mind import words
    w, cid = world, chat(world)
    script = type(w['ai'])()
    assert switch(w, 'draft', 'auto').status_code == 200    # the row of the settings is there
    script.lines.extend([[('get_tasks', {})], [('create_document', {'title': 'List', 'text': 'All tasks.'})], 'The list could not be written.'])

    def route(request, **kw):
        if any(t.name == 'job' for t in request.tools):
            return w['ai'](request, **kw)
        if len(script.asked) == 1:                          # after its first look
            sql(w, "update public.kalmex_agent_settings set modes = '{\"draft\": \"off\"}' where user_id = %s", w['ws'])
        return script(request, **kw)
    monkeypatch.setattr(client, 'stream_events', route)
    start = {'action': 'start', 'title': 'Task list', 'goal': 'Write a list of my tasks', 'steps': ['Read', 'Write']}
    rid = say(w, cid, 'Write a list of my tasks in the background', [('job', start)], 'Working.')
    for _ in range(150):
        rows = sql(w, 'select state, found from public.kalmex_mind_jobs where request_id = %s', rid)
        if rows and rows[0][0] in ('done', 'failed'):
            break
        time.sleep(0.1)
    (ended, found), = rows
    calls = [c for step in found for c in step['calls']]
    assert ended == 'done' and [(c['name'], c['error']) for c in calls] == [('get_tasks', False), ('create_document', True)]
    assert words('off') in calls[1]['result']
