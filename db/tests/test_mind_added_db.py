"""A part added to Kalmex, on the real database and routes: its reason for a refused call reaches the person and the job, and
its field of a task goes the whole way from the AI to the card, the task and back."""
import asyncio
import re
import threading
import time
from pathlib import Path

import pytest

from db.tests.test_mind_db import a_new_minute as a_new_minute  # noqa: PLC0414 - each test may send its messages
from db.tests.test_mind_db import as_person, ask, chat, decide, say, sql, state, stuck
from db.tests.test_mind_db import world as world  # noqa: PLC0414 - module-scoped fixture


@pytest.fixture
def closed(monkeypatch):
    """The added part refuses every call while `shut` is set, and says so in its own way (`how`)."""
    from services.mind import refused
    from services.usage import ledger
    real, part = ledger.reserve, {'shut': threading.Event(), 'after': 0, 'told': [], 'how': {}}

    def reserve(**given):
        if part['shut'].is_set():
            if part['after'] <= 0:
                raise ledger.SpendingCapReached({'detail': 'closed_today'})
            part['after'] -= 1
        return real(**given)

    def explain(workspace_id, error, job, paid):
        part['told'].append((type(error).__name__, getattr(error, 'summary', None) or getattr(error, 'cause', None), job, paid))
        return part['how'] and refused.Reason(**part['how'])
    monkeypatch.setattr(ledger, 'reserve', reserve)
    monkeypatch.setattr(refused, 'explain', explain)
    return part


def answer_of(w, cid, rid):
    return state(w, cid)['requests'][rid]


def test_the_person_reads_the_reason_of_who_refused(world, closed):
    w, cid = world, chat(world)
    closed['shut'].set()
    closed['how'] = {'line': 'We are closed today.'}
    rid = say(w, cid, 'Hello')
    got = answer_of(w, cid, rid)['answer']
    assert got['text'] == 'We are closed today.' and 'usage' not in str(got['notes'])
    assert closed['told'] == [('NoBudget', {'detail': 'closed_today'}, False, False)]
    # after a round that was paid for, its words stay and the reason follows them; this one can be acted on
    closed.update(after=1, how={'line': 'Closed from now on.', 'usage': True})
    w['ai'].lines.append([('get_tasks', {})])
    rid = say(w, cid, 'What do I have to do?')
    got = answer_of(w, cid, rid)['answer']
    assert got['text'].endswith('Closed from now on.') and 'usage' in str(got['notes']) and closed['told'][-1][3] is True
    # no reason of its own: Core's sentence, as without the part
    closed['how'] = {}
    rid = say(w, cid, 'Hello')
    assert 'budget' in answer_of(w, cid, rid)['answer']['text']
    closed['shut'].clear()
    w['ai'].lines.clear()


def test_no_model_comes_with_what_left_each_one_out(world, closed, monkeypatch):
    from services.ai import selection
    from services.mind import jobs, refused, talk
    w, cid = world, chat(world)
    choice = selection.Choice('conversation', None, dropped=(('person', 'claude-opus-5-6', 'no_key'),))
    monkeypatch.setattr(talk.Writer, '_choose', lambda self: choice)
    rid = say(w, cid, 'Hello')
    assert answer_of(w, cid, rid)['failure']['plain_key'] == 'no_model'
    (kind, cause, job, paid), = closed['told']
    assert kind == 'Broken' and cause.dropped == choice.dropped and not job and not paid
    closed['how'] = {'line': 'The plan ended on Monday.'}
    rid = say(w, cid, 'Hello')
    assert answer_of(w, cid, rid)['answer']['text'] == 'The plan ended on Monday.'
    # the same for a job
    monkeypatch.undo()
    monkeypatch.setattr(refused, 'explain', lambda ws, error, job, paid: refused.Reason(f'{error.cause.dropped[0][2]}, {job}'))
    rid, aid = job_of(w, cid, 'No model')
    monkeypatch.setattr(jobs, '_choice', lambda record, person: choice)
    decide(w, aid, 'approve')
    assert until(w, rid, lambda s, _: s != 'running') == ('failed', 'no_key, True')


def job_of(w, cid, title):
    rid = say(w, cid, 'Compare the offers in the background')
    aid = ask(w, cid, rid, 'start_job', {'title': title, 'goal': 'Compare', 'steps': ['Read'], 'limit_usd': 3})['action_id']
    return rid, aid


def until(w, rid, ready):
    for _ in range(100):
        row, = sql(w, 'select state, result from kalmex_mind_jobs where request_id = %s', rid)
        if ready(*row):
            return row
        time.sleep(0.1)
    pytest.fail(f'the job is {row}')


def test_a_job_waits_for_a_refusal_that_passes_and_ends_with_one_that_does_not(world, closed):
    w, cid = world, chat(world)
    rid, aid = job_of(w, cid, 'Waits')
    closed['shut'].set()

    async def over():
        while closed['shut'].is_set():
            await asyncio.sleep(0.05)
    closed['how'] = {'line': 'x', 'over': over, 'waiting': 'It waits until we open.'}
    decide(w, aid, 'approve')
    assert until(w, rid, lambda _, result: result)[:] == ('running', 'It waits until we open.')
    asked = len(w['ai'].asked)
    w['ai'].lines.append('The second offer is cheaper.')
    closed['shut'].clear()
    assert until(w, rid, lambda s, _: s != 'running') == ('done', 'The second offer is cheaper.') and len(w['ai'].asked) == asked + 1
    assert closed['told'][0][2] is True

    rid, aid = job_of(w, cid, 'Ends')
    closed['shut'].set()
    closed['how'] = {'line': 'We stopped this work.'}
    tries = len(closed['told'])
    decide(w, aid, 'approve')
    assert until(w, rid, lambda s, _: s != 'running') == ('failed', 'We stopped this work.') and len(closed['told']) == tries + 1
    assert any('We stopped this work.' == (r.get('answer') or {}).get('text') for r in state(w, cid)['requests'].values())
    closed['shut'].clear()
    w['ai'].lines.append('Compared.')
    assert w['api'].post(f'/brain/v2/actions/{aid}/job', headers=w['h'], json={'do': 'go_on'}).status_code == 200
    assert until(w, rid, lambda s, _: s == 'done')[1] == 'Compared.'


@pytest.fixture
def ring(monkeypatch):
    """A field a part hangs on a task: minutes before it is due, kept in a store of its own."""
    from services.agent.connectors import ToolFailed
    from services.mind import task_fields, tools
    kept, wrote, part = {}, [], {'past': False}

    async def check(ctx, value, task):
        if part['past']:
            raise ToolFailed('That time has passed.')
        if len(str(task.get('due') or '')) < 16:
            raise ToolFailed('It needs an hour.')
        return value

    async def write(ctx, task_id, value, new):
        wrote.append((str(task_id), value, new))
        kept[str(task_id)] = value

    async def read(ctx, got):
        return {'tasks': [{**t, 'ring': kept.get(t['id'])} for t in got['tasks']]}
    task_fields.add('ring', task_fields.Field({'type': 'integer'}, check, lambda v: f'{v} minutes before', write, read))
    part.update(kept=kept, wrote=wrote)
    yield part
    task_fields.FIELDS.clear()
    tools.TOOLS['save_task'][0].parameters['properties'].pop('ring')


def test_a_field_hung_on_a_task_goes_the_whole_way(world, ring):
    from services.mind import context, tools
    w, cid = world, chat(world)

    def card(title):
        return next(c for c in state(w, cid)['actions'].values() if any(f['value'] == title for f in c['fields']) and c['state'] == 'waiting')

    def tasks():
        with as_person(w) as client:
            return {t['title']: t for t in asyncio.run(tools.run('get_tasks', {}, context.Ctx(
                w['ws'], w['owner'].user_id, cid, client=client, question='x')))['tasks']}
    say(w, cid, 'Add it', [('save_task', {'title': 'Ring Dana', 'due': '2027-03-01 10:00', 'ring': 30})], 'On the card.')
    assert 'ring' in {k for t in w['ai'].asked[-1].tools if t.name == 'save_task' for k in t.parameters['properties']}
    made = card('Ring Dana')
    assert {f['label']: f['value'] for f in made['fields']}['Ring'] == '30 minutes before' and not ring['wrote']
    done = decide(w, made['action_id'], 'approve').json()
    task = tasks()['Ring Dana']
    assert done['state'] == 'done' and done['undo'] is True and task['ring'] == 30 and ring['wrote'] == [(task['id'], 30, True)]
    # the field alone is changed: the task stays as it is, and no Undo is offered that would not take the field back
    say(w, cid, 'Earlier', [('save_task', {'id': task['id'], 'ring': 60})], 'On the card.')
    done = decide(w, card('60 minutes before')['action_id'], 'approve').json()
    assert done['state'] == 'done' and done['undo'] is False and tasks()['Ring Dana'] == {**task, 'ring': 60}
    # with another part of the task
    say(w, cid, 'Later', [('save_task', {'id': task['id'], 'due': '2027-03-01 12:00', 'ring': 15})], 'On the card.')
    assert decide(w, card('15 minutes before')['action_id'], 'approve').json()['state'] == 'done'
    later = tasks()['Ring Dana']
    assert later['due'].startswith('2027-03-01 12:00') and later['ring'] == 15
    # refused before the card: the AI is told why and there is no card; refused after the yes: nothing is written
    before = len(state(w, cid)['actions'])
    say(w, cid, 'Add', [('save_task', {'title': 'No hour', 'due': '2027-03-01', 'ring': 5})], 'It needs an hour.')
    assert len(state(w, cid)['actions']) == before
    say(w, cid, 'Add', [('save_task', {'title': 'Too late', 'due': '2027-03-01 10:00', 'ring': 5})], 'On the card.')
    ring['past'] = True
    late = decide(w, card('Too late')['action_id'], 'approve').json()
    assert late['state'] == 'failed' and late['result']['text'] == 'That time has passed.' and 'Too late' not in tasks()


def test_a_field_is_written_again_after_a_server_stop_and_never_called_done_when_it_is_not_known(world, ring):
    from services.mind import actions
    w, cid = world, chat(world)
    rid = say(w, cid, 'Add them')

    def again(aid, age):
        sql(w, "update public.kalmex_chat_approvals set status = 'approved', claim = gen_random_uuid(), executions = 0, finished_at = null, "
            "result = null, payload = payload - 'taken_at', decided_at = now() - make_interval(secs => %s) where id = %s", age, aid)
        with as_person(w) as client:
            assert asyncio.run(actions.resume(client, w['ws'], cid, w['owner'].user_id)) == 1
        return state(w, cid)['actions'][aid]
    aid = stuck(w, cid, rid, 'create_task', {'title': 'Ring Ben', 'due': '2027-03-02 10:00', 'ring': 10}, 200)
    assert again(aid, 200)['state'] == 'done'
    ring['wrote'].clear()
    assert again(aid, 200)['state'] == 'done' and len(ring['wrote']) == 1       # the task stood there, its field is written
    assert again(aid, 7200)['state'] == 'unsure'
    row, = sql(w, "select id::text from tasks where title = 'Ring Ben'")
    aid = stuck(w, cid, rid, 'update_task', {'id': row[0], 'ring': 20}, 7200)
    assert again(aid, 7200)['state'] == 'unsure'


def test_the_example_of_the_guide_works(world, monkeypatch):
    """docs/EXTENDING.md: its text as it stands there, on the real chat, card and task."""
    from services.mind import context, refused, task_fields, tools
    from services.usage import ledger
    guide = (Path(__file__).resolve().parents[2] / 'docs/EXTENDING.md').read_text(encoding='utf-8')
    code = next(c for c in re.findall(r'```python\n(.*?)```', guide, re.S) if 'task_fields.add(' in c)
    monkeypatch.setattr(refused, 'explain', None)
    monkeypatch.setattr(task_fields, 'FIELDS', {})
    monkeypatch.setitem(tools.TOOLS['save_task'][0].parameters, 'properties', dict(tools.TOOLS['save_task'][0].parameters['properties']))
    exec(compile(code, 'office.py', 'exec'), {})
    w, cid = world, chat(world)
    say(w, cid, 'Add a task: paint the walls of the kitchen', [('save_task', {'title': 'Paint the walls', 'room': 'Kitchen'})], 'On the card.')
    card, = (c for c in state(w, cid)['actions'].values() if c['state'] == 'waiting')
    assert {f['label']: f['value'] for f in card['fields']} == {'What': 'Paint the walls', 'Room': 'Kitchen'}
    assert decide(w, card['action_id'], 'approve').json()['state'] == 'done'
    with as_person(w) as client:
        got = asyncio.run(tools.run('get_tasks', {}, context.Ctx(w['ws'], w['owner'].user_id, cid, client=client, question='x')))
    assert next(t for t in got['tasks'] if t['title'] == 'Paint the walls')['room'] == 'Kitchen'

    def reserve(**_):
        raise ledger.SpendingCapReached({})
    monkeypatch.setattr(ledger, 'reserve', reserve)
    rid = say(w, cid, 'Hello')
    assert answer_of(w, cid, rid)['answer']['text'] == 'The AI budget of this month is used up. The office can raise it.'
