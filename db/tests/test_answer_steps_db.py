"""The steps of an answer (services/mind/flow.py) on the real database and the real routes: whose they are, what a
forgotten fact leaves behind, and that "did code change the AI's words" is measured. The world is test_mind_db's."""
from __future__ import annotations

import json
import time
import uuid

import httpx

from db.tests.test_mind_db import as_person, chat, decide, say, sql, state, world  # noqa: F401 - the fixture


def steps(w, cid, rid, headers=None):
    return w['api'].get(f'/brain/v2/chats/{cid}/requests/{rid}/flow', headers=headers or w['h'])


def kept(w, cid, rid):
    for _ in range(60):                         # written a moment after the answer
        if (r := steps(w, cid, rid)).status_code == 200:
            return r.json()
        time.sleep(0.1)
    raise AssertionError(r.text)


def frames(w, cid, headers, seconds=2.5):
    """The types of the frames one connection gets, and its steps."""
    got, end = [], time.time() + seconds
    try:
        with httpx.stream('GET', f"{w['api'].base_url}/brain/v2/chats/{cid}/stream", headers=headers, params={'after': 0},
                          timeout=httpx.Timeout(10, read=seconds)) as r:
            for line in r.iter_lines():
                if line.startswith('data:'):
                    got.append(json.loads(line[5:]))
                if time.time() > end:
                    break
    except httpx.ReadTimeout:
        pass
    return got


def member_of(w):
    member = w['s'].sign_up()
    sql(w, "insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'admin')", w['ws'], member.user_id)
    return member, {'Authorization': f'Bearer {member.token}', 'X-Kalmex-Workspace': w['ws']}


def test_each_step_is_kept_once_with_its_state_and_the_words_are_compared(world):  # noqa: F811
    w, cid = world, chat(world)
    rid = say(w, cid, 'What is 2 + 3, and add a task to call Dana',
              [('calculate', {'expression': '2 + 3'}), ('save_task', {'title': 'Call Dana'}), ('calculate', {'expression': '2 +'})],
              'It is 5. The task is on the card.')
    got = kept(w, cid, rid)
    assert [(s['kind'], s['state']) for s in got['steps']] == [
        ('asked', 'done'), ('given', 'done'), ('think', 'done'), ('tool', 'done'), ('card', 'done'), ('tool', 'failed'),
        ('think', 'done'), ('answer', 'done')]
    assert got['steps'][3]['out'] == ['5'] and len({s['round'] for s in got['steps'][2:6]}) == 1
    assert got['words'] == {'state': 'same', 'chars': 33, 'wrote': 33, 'parts': 1}
    assert abs(sum(s.get('cost_usd') or 0 for s in got['steps']) - got['cost_usd']) < 1e-6
    from services.mind import loop
    real, loop.plain = loop.plain, lambda v: real(v) + ' (checked)' if not isinstance(real(v), dict) and real(v) else real(v)
    try:
        rid = say(w, cid, 'Hello', 'Good morning.')
    finally:
        loop.plain = real
    assert kept(w, cid, rid)['words']['state'] == 'changed'            # code that touches the words is seen


def test_an_answer_that_failed_or_was_stopped_keeps_its_steps(world):  # noqa: F811
    from services import ai
    w, cid = world, chat(world)
    rid = say(w, cid, 'Hello', ai.QuotaExceededError('no credits', provider='anthropic'))
    last = kept(w, cid, rid)['steps'][-1]
    assert (last['kind'], last['state'], last['code']) == ('think', 'failed', 'quota_exceeded')
    rid, w['ai'].wait = str(uuid.uuid4()), 1.0
    say(w, cid, 'Tell me a story', 'Once upon a time.', rid=rid, wait=False)
    time.sleep(1.2)
    assert w['api'].post(f'/brain/v2/chats/{cid}/requests/{rid}/stop', headers=w['h']).status_code == 200
    w['ai'].wait = 0.0
    got = kept(w, cid, rid)
    assert (got['steps'][-1]['kind'], got['steps'][-1]['state'], got['words']['state']) == ('answer', 'stopped', 'same')


def test_only_the_person_who_asked_sees_the_steps(world):  # noqa: F811
    w, cid = world, chat(world)
    rid = say(w, cid, 'What is 2 + 3?', [('calculate', {'expression': '2 + 3'})], 'It is 5.')
    kept(w, cid, rid)
    r = w['api'].post(f'/brain/v2/chats/{cid}/requests/{rid}/flow/wrong', headers=w['h'], json={'step': 4, 'text': 'It is 6'})
    assert r.status_code == 200 and r.json()['remarks'][0]['text'] == 'It is 6'
    member, h = member_of(w)
    stranger, _ = w['s'].owner_with_workspace('Another business')
    out = {'Authorization': f'Bearer {stranger.token}', 'X-Kalmex-Workspace': w['ws']}
    for shared in (False, True):
        if shared:
            sql(w, 'update public.kalmex_chat_directory set shared_at = now() where id = %s', cid)
            assert state(w, cid, h)['requests'][rid]['answer']['text'] == 'It is 5.'       # the chat itself is open to them
        for who in (h, out):
            assert steps(w, cid, rid, who).status_code in (403, 404)
            assert w['api'].post(f'/brain/v2/chats/{cid}/requests/{rid}/flow/wrong', headers=who,
                                 json={'step': 4, 'text': 'mine'}).status_code in (403, 404)
        with as_person(w, member, 'admin') as client:
            rows = client.table('kalmex_request_reads').select('part').eq('conversation_id', cid).execute().data
            assert not [r for r in rows if r['part'] != 'answer']
    # live: while an answer is written, the author's stream carries its steps and the reader's never does
    w['ai'].wait = 1.2
    say(w, cid, 'And 4 + 4?', 'That is 8.', wait=False)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(2) as ex:
        mine, theirs = ex.map(lambda x: [f['type'] for f in frames(w, cid, x)], (w['h'], h))
    w['ai'].wait = 0.0
    assert 'step' in mine and 'step' not in theirs and 'text' in theirs


def test_a_forgotten_fact_is_gone_from_old_steps(world):  # noqa: F811
    w, cid = world, chat(world)
    fact = {'about': 'Alarm company', 'value': 'Shomer', 'kind': 'business', 'quote': 'our alarm company is Shomer'}
    first = say(w, cid, 'Remember: our alarm company is Shomer', [('remember', fact)], 'Saved.')
    note = next(n for n in state(w, cid)['requests'][first]['answer']['notes'] if n['key'] == 'fact.saved')
    other = chat(w)
    plain = say(w, other, 'What is 2 + 3?', [('calculate', {'expression': '2 + 3'})], 'It is 5.')
    looked = say(w, other, 'Is there mail from them?', [('find_customers', {'query': 'Shomer'})], 'Nothing new.')
    before = {rid: json.dumps(kept(w, c, rid)) for c, rid in ((cid, first), (other, plain), (other, looked))}
    assert 'Alarm company' in before[plain] and 'Shomer' in before[looked] and note['facts'][0]['id'] not in ''.join(before.values())
    ref = note['facts'][0]['id'].replace('-', '')[:8]
    say(w, cid, 'Forget our alarm company', [('forget', {'ids': [ref]})], 'On the card.')
    card = next(iter(state(w, cid)['actions'].values()))
    assert decide(w, card['action_id'], 'approve').json()['state'] == 'done'
    after = [steps(w, c, rid) for c, rid in ((cid, first), (other, plain), (other, looked))]
    assert not [r.text for r in after if 'Shomer' in r.text or 'Alarm company' in r.text]
    assert after[1].status_code == 200 and after[1].json()['steps'][3]['out'] == ['5']     # the rest of the record stands


def test_a_job_keeps_one_chart_through_stop_and_restart(world):  # noqa: F811
    import asyncio

    from db.tests.test_mind_db import ask
    from services.mind import jobs
    w, cid = world, chat(world)
    rid = say(w, cid, 'Research in the background')
    aid = ask(w, cid, rid, 'start_job', {'title': 'Research', 'goal': 'Compare the offers', 'steps': ['Read'], 'limit_usd': 5})['action_id']
    w['ai'].lines.extend([[('calculate', {'expression': '7*9'}), ('calculate', {'expression': '8*9'})], [('save_task', {'title': 'Review prices'})]])
    assert w['api'].get(f'/brain/v2/actions/{aid}/flow', headers=w['h']).status_code == 404      # nothing before the yes
    assert decide(w, aid, 'approve').json()['state'] == 'done'

    def until(ready, headers=None):
        for _ in range(150):
            r = w['api'].get(f'/brain/v2/actions/{aid}/flow', headers=headers or w['h'])
            if r.status_code == 200 and ready(r.json()):
                return r.json()
            time.sleep(0.1)
        raise AssertionError(r.text[:3000])
    kinds = lambda got: [(s['kind'], s['state']) for s in got['steps']]  # noqa: E731
    first = until(lambda g: kinds(g)[-1] == ('card', 'done'))
    assert kinds(first) == [('goal', 'done'), ('given', 'done'), ('think', 'done'), ('tool', 'done'), ('tool', 'done'),
                            ('think', 'done'), ('card', 'done')] and first['job']['state'] == 'running'
    assert first['steps'][3]['turn'] and first['steps'][3]['out'] == ['63']
    say(w, cid, 'Stop it', [('job', {'action': 'stop'})], 'Stopped')
    assert until(lambda g: g['job']['state'] == 'stopped')['steps'] == first['steps']
    say(w, cid, 'Continue', [('job', {'action': 'go_on'})], 'Resumed')
    second = until(lambda g: ('again', 'done') in kinds(g))
    assert second['steps'][:7] == first['steps'] and second['steps'][7]['code'] == 'go_on'
    # the server goes away in the middle: another worker takes the job from its row, on the same chart
    jid = jobs._id('approval:' + aid)
    assert jid in jobs._RUNNING
    task = jobs._RUNNING[jid]
    task.get_loop().call_soon_threadsafe(task.cancel)
    time.sleep(0.5)
    sql(w, 'update public.kalmex_mind_jobs set lease_until = now() where id = %s', jid)
    left = next(r for r in jobs._left() if r['id'] == jid)
    task.get_loop().call_soon_threadsafe(lambda: asyncio.ensure_future(jobs._resume(left)))
    third = until(lambda g: [s.get('code') for s in g['steps'] if s['kind'] == 'again'] == ['go_on', 'restart'])
    waiting = [s['action_id'] for s in third['steps'] if s['kind'] == 'card'][0]
    w['ai'].lines.append('Finished: 63 is less than 72.')
    assert decide(w, waiting, 'reject').json()['state'] == 'rejected'
    last = until(lambda g: g['job']['state'] == 'done')
    assert last['steps'][:7] == first['steps'] and kinds(last)[-1] == ('answer', 'done')
    assert [s['n'] for s in last['steps']] == list(range(1, len(last['steps']) + 1))
    assert last['words']['state'] == 'same' and last['cost_usd'] > 0 and last['job']['result'].startswith('Finished')
    r = w['api'].post(f'/brain/v2/actions/{aid}/flow/wrong', headers=w['h'], json={'step': 4, 'text': 'Wrong sum'})
    assert r.json()['remarks'][0]['text'] == 'Wrong sum' and kept(w, cid, rid)['remarks'] == []
    member, h = member_of(w)
    sql(w, 'update public.kalmex_chat_directory set shared_at = now() where id = %s', cid)
    assert w['api'].get(f'/brain/v2/actions/{aid}/flow', headers=h).status_code == 404
    assert w['api'].post(f'/brain/v2/actions/{aid}/flow/wrong', headers=h, json={'step': 4, 'text': 'x'}).status_code == 404


def test_the_end_of_a_job_comes_to_the_person(world):  # noqa: F811
    from db.tests.test_mind_db import ask
    w, cid = world, chat(world)
    rid = say(w, cid, 'Compare the offers in the background')
    aid = ask(w, cid, rid, 'start_job', {'title': 'Offers', 'goal': 'Compare', 'steps': ['Read'], 'estimate_usd': 0.29, 'limit_usd': 5})['action_id']
    since = '2026-01-01T00:00:00+00:00'
    before = w['api'].get('/background/actions', headers=w['h'], params={'since': since, 'limit': 0}).json()['finished_since']
    notes = sql(w, "select count(*) from public.kalmex_live_notes where kind = 'work.items'")[0][0]
    w['ai'].wait = 0.4
    w['ai'].lines.extend([[('calculate', {'expression': '7*9'})], 'The second offer is best.'])
    assert decide(w, aid, 'approve').json()['job']['state'] in ('running', 'done')
    end = next(r for _ in range(100) for r in [ended(w, cid)] if r or time.sleep(0.1))
    w['ai'].wait = 0.0
    assert end['answer']['text'] == 'The second offer is best.' and end['message'] == 'The job is finished: Offers'
    assert end['answer']['notes'] == [{'key': 'job.ended', 'action_id': aid, 'state': 'done'}] and end['origin'] == 'schedule'
    card = next(r for _ in range(50) for r in [state(w, cid)['actions'][aid]] if r['job']['state'] == 'done' or time.sleep(0.1))
    assert card['state'] == 'done'
    # the lists of work: one finished, with where its result stands
    work = w['api'].get('/background/jobs', headers=w['h']).json()
    row = next(r for r in work['items'] if r.get('job') == aid)
    assert (row['state'], row['title'], row['answer'], row['request'], row['can_stop']) == (
        'done', 'Offers', 'The second offer is best.', end['id'], False)
    after = w['api'].get('/background/actions', headers=w['h'], params={'since': since, 'limit': 0}).json()['finished_since']
    assert after == before + 1 and w['api'].post(f'/brain/v2/actions/{aid}/job', headers=w['h'], json={'do': 'seen'}).status_code == 200
    assert w['api'].get('/background/actions', headers=w['h'], params={'since': since, 'limit': 0}).json()['finished_since'] == before
    assert sql(w, "select count(*) from public.kalmex_live_notes where kind = 'work.items'")[0][0] > notes
    # the next answer knows the result; Kalmex's words are never the person's
    say(w, cid, 'Thanks', 'You are welcome.')
    from services.ai.sealed import open_text
    asked = str([open_text(getattr(p, 'text', '')) for m in w['ai'].asked[-1].messages for p in m.parts])
    assert 'The second offer is best.' in asked and 'not the person: a background job ended' in asked
    member, h = member_of(w)
    assert not [r for r in w['api'].get('/background/jobs', headers=h).json()['items'] if r.get('job') == aid]
    assert w['api'].post(f'/brain/v2/actions/{aid}/job', headers=h, json={'do': 'go_on'}).status_code == 404
    with as_person(w, member, 'admin') as client:
        import pytest
        from postgrest.exceptions import APIError
        with pytest.raises(APIError):
            client.rpc('kalmex_mind_job_end', {'p_user': w['ws'], 'p_job': row['work_item_id'], 'p_request': str(uuid.uuid4()),
                                               'p_message': 'x', 'p_answer': {'text': 'y'}}).execute()


def ended(w, cid, title=''):
    return next((r for r in state(w, cid)['requests'].values() if r.get('origin') == 'schedule' and r.get('answer')
                 and r['message'].endswith(title)), None)


def test_a_job_is_stopped_from_its_card_and_says_when_it_can_not_go_on(world):  # noqa: F811
    from db.tests.test_mind_db import ask
    w, cid = world, chat(world)
    rid = say(w, cid, 'Compare the offers in the background')
    aid = ask(w, cid, rid, 'start_job', {'title': 'Slow', 'goal': 'Compare', 'steps': ['Read'], 'limit_usd': 5})['action_id']
    w['ai'].wait = 2.0
    w['ai'].lines.append('A long answer.')
    decide(w, aid, 'approve')
    time.sleep(1.0)
    row = next(r for r in w['api'].get('/background/jobs', headers=w['h']).json()['items'] if r.get('job') == aid)
    assert row['state'] == 'running' and row['can_stop']
    assert w['api'].post(f'/brain/v2/actions/{aid}/job', headers=w['h'], json={'do': 'stop'}).status_code == 200
    w['ai'].wait = 0.0
    assert state(w, cid)['actions'][aid]['job']['state'] == 'stopped'
    assert ended(w, cid) is None                                                 # it had found nothing: the card says it all
    assert not w['api'].get('/background/jobs', headers=w['h']).json()['items'][0].get('answer')
    aid = ask(w, cid, rid, 'start_job', {'title': 'Dear', 'goal': 'Compare', 'steps': ['Read'], 'limit_usd': 0.0001})['action_id']
    decide(w, aid, 'approve')
    end = next(r for _ in range(100) for r in [ended(w, cid, 'Dear')] if r or time.sleep(0.1))
    assert end['message'] == 'The job stopped at its limit: Dear' and end['answer']['notes'][0]['state'] == 'stopped'


def test_a_source_stands_on_a_card_only_when_a_value_came_from_it(world):  # noqa: F811
    from db.tests.test_mind_db import ask
    w, cid = world, chat(world)
    rid = say(w, cid, 'Add a task to call Dana tomorrow at 11 and write to Tom')
    mail = ('Tom <tom@steel.example>', '{"sender": "Tom <tom@steel.example>", "subject": "Offer", "time": "2026-12-24 11:00", "body": "1,725.00 ILS"}')
    card = lambda aid: state(w, cid)['actions'][aid]  # noqa: E731
    asked = {'x': 'Add a task to call Dana tomorrow at 11 and write to Tom'}['x']
    from services.mind import actions, context
    import asyncio
    from datetime import datetime

    def put(tool, content):
        with as_person(w) as client:
            async def go():
                ctx = context.Ctx(w['ws'], w['owner'].user_id, cid, turn_id=rid, client=client, request_id=rid, question=asked,
                                  outside=[mail], now=datetime(2026, 12, 23, 12))
                ctx.said_here = [(rid, asked)]
                return await actions.ask(ctx, tool, content)
            return card(asyncio.run(go())['action_id'])
    plain = put('create_task', {'title': 'Call Dana', 'due': '2026-12-24 11:00'})
    assert plain['outside'] == [] and plain['always'] is True        # only the person's words: "always allow" may cover it
    paid = put('create_task', {'title': 'Pay 1,725 ILS', 'due': '2026-12-24'})
    assert paid['outside'] == ['Tom <tom@steel.example>'] and paid['always'] is False
    assert put('send_draft', {'from': 'a@x.example', 'to': 'tom@steel.example', 'subject': 'Hi', 'text': 'Hello Tom'})['outside'] == [mail[0]]
    assert ask
