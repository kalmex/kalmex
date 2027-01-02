"""The AI is done and paid: a moment in which the database is away or busy does not lose the answer or the result of a job, and never stores it twice.
The real routes, the real data API and database; only the way to them is disturbed."""
from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid

import httpx
import psycopg
import pytest

from db.tests.test_mind_goes_on_db import company as company  # noqa: PLC0414
from db.tests.test_mind_db import a_new_minute as a_new_minute, chat, say, sql, state  # noqa: PLC0414
from db.tests.test_mind_db import world as world  # noqa: PLC0414 - module-scoped fixture

TEXT = 'Your alarm company is Shomer.'
FACTS, READS, ANSWER, BEAT = 'kalmex_fact_read_v3', 'kalmex_mind_keep', 'kalmex_request_outcome_v4', 'kalmex_front_beat'
BUSY = (500, {'code': '57014', 'message': 'canceling statement due to statement timeout', 'details': None, 'hint': None})
AWAY = (504, {'code': 'PGRST003', 'message': 'Timed out acquiring connection from connection pool.', 'details': None, 'hint': None})
USED, SHOWN, ROW, END = 'kalmex_mind_used', 'kalmex_words_shown', 'PATCH kalmex_mind_jobs', 'kalmex_mind_job_end'
DOCUMENT, DONE = 'kalmex_mind_document', 'PATCH kalmex_mind_jobs, done'
GONE = (403, {'code': '42501', 'message': 'not found in this business', 'details': None, 'hint': None})
HOW, NAMES = [BUSY, AWAY, 'its answer is lost'], ['busy', 'away', 'the reply is lost']
LOST, CHANGED = 'its answer is lost', 'somebody changes a fact at this moment'


@pytest.fixture
def way(world, monkeypatch):
    """`way.broken[function]`: what the next calls of it meet from the moment `way.begins` says; `way.calls`: every call from then on."""
    class Way:
        broken, calls, begins, ended, logged = {}, [], None, 0, 0
    real, lock = httpx.HTTPTransport.handle_request, threading.Lock()

    def handle(self, request):
        name = request.url.path.rpartition('/rpc/')[2] if '/rpc/' in request.url.path else f"{request.method} {request.url.path.rpartition('/')[2]}"
        if name == ROW and json.loads(request.read()).get('state') == 'done':
            name = DONE
        with lock:
            after = Way.begins is not None and Way.begins()
            if after:
                Way.calls.append(name)
            met = Way.broken[name].pop(0) if after and Way.broken.get(name) else None
        if met == CHANGED:                                      # its lock is held for a moment, and the database says: retry
            held = psycopg.connect(world['s'].stack.dsn())
            held.execute("select pg_advisory_xact_lock(hashtextextended('stated_facts:' || %s, 0))", (world['ws'],))
            threading.Timer(1.2, held.close).start()
        elif met and met != LOST:
            return httpx.Response(met[0], json=met[1])
        response = real(self, request)
        if met == LOST:
            response.read()
            raise httpx.ReadError('the connection was lost')
        return response
    monkeypatch.setattr(httpx.HTTPTransport, 'handle_request', handle)
    Way.broken, Way.calls, Way.begins = {}, [], None
    return Way


@pytest.fixture(scope='module')
def fact(world):
    cid = chat(world)
    say(world, cid, 'Remember: our alarm company is Shomer', [('remember', {
        'about': 'Alarm company', 'value': 'Shomer', 'kind': 'business', 'quote': 'our alarm company is Shomer'})], 'Saved.')
    (fid,), = sql(world, "select id from public.kalmex_stated_facts where value = 'Shomer' and status = 'active' and user_id = %s", world['ws'])
    return str(fid)


def asks(w, way, cid, broken, *lines, message='Who is our alarm company?', seconds=30):
    """One message whose answer meets this. -> (its request, how often the AI was asked for it)"""
    before = len(w['ai'].asked)
    way.broken, way.calls, way.begins = {k: list(v) for k, v in broken.items()}, [], lambda: len(w['ai'].asked) > before
    rid = say(w, cid, message, *(lines or (TEXT,)), wait=False)
    end = time.monotonic() + seconds
    while time.monotonic() < end and sql(w, 'select state from public.kalmex_requests where id = %s', rid) == [('received',)]:
        time.sleep(0.1)
    return rid, len(w['ai'].asked) - before


def stored(w, rid):
    """(the state, the answers stored, the events that say so)"""
    return sql(w, "select q.state, array(select a.text from public.kalmex_request_answers a where a.request_id = q.id), "
                  "(select count(*) from public.kalmex_request_events e where e.request_id = q.id and e.type = 'answer.committed') "
                  'from public.kalmex_requests q where q.id = %s', rid)[0]


@pytest.mark.parametrize('times', [1, 2])
@pytest.mark.parametrize('how', HOW, ids=NAMES)
@pytest.mark.parametrize('step', [FACTS, READS, ANSWER])
def test_a_moment_without_the_database_does_not_lose_the_answer(world, way, fact, step, how, times):
    lines = ([('get_tasks', {})], TEXT) if step == READS else (TEXT,)
    rid, asked = asks(world, way, chat(world), {step: [how] * times}, *lines)
    for _ in range(80):                                         # an answer whose reply was lost stands before it is asked again
        if way.calls.count(step) > times:
            break
        time.sleep(0.1)
    assert stored(world, rid) == ('answered', [TEXT], 1) and asked == len(lines), 'stored once, and the AI was not paid again'
    assert way.calls.count(step) > times and not way.broken[step]
    if step == READS:
        assert sql(world, "select count(*) from public.kalmex_request_reads where request_id = %s and part = 'mind'", rid) == [(1,)]


def test_longer_than_the_limit_it_fails_and_try_again_asks_the_ai_once_more(world, way, fact, monkeypatch):
    """What was paid is lost then: the new try is a message of its own."""
    from services.mind import talk
    monkeypatch.setattr(talk, 'KEEP_SECONDS', 2.0)
    cid = chat(world)
    began = time.monotonic()
    rid, asked = asks(world, way, cid, {FACTS: [BUSY] * 50})
    assert stored(world, rid) == ('failed', [], 0) and asked == 1 and time.monotonic() - began < 12
    assert TEXT not in str(state(world, cid)['requests'][rid].get('answer')), 'not checked, not shown'
    way.begins = None
    before = len(world['ai'].asked)
    again = say(world, cid, 'Who is our alarm company?', TEXT, origin='retry', origin_ref=rid, rid=str(uuid.uuid4()))
    assert stored(world, again) == ('answered', [TEXT], 1) and len(world['ai'].asked) == before + 1


def test_what_the_database_refuses_is_asked_once(world, way, fact):
    rid, _ = asks(world, way, chat(world), {FACTS: [GONE]})
    assert stored(world, rid)[0] == 'failed' and way.calls.count(FACTS) == 1


def test_a_fact_that_went_meanwhile_is_not_in_the_answer_however_often_it_is_asked(world, way, monkeypatch):
    source = chat(world)
    say(world, source, 'Remember: our safe code is Papyrus', [('remember', {
        'about': 'Safe code', 'value': 'Papyrus', 'kind': 'business', 'quote': 'our safe code is Papyrus'})], 'Saved.')
    from services.mind import facts
    seen, real = [], facts.erased

    async def erased(*given):
        if not seen:                                            # while the answer was written, the chat it was told in went to the trash
            seen.append((await asyncio.to_thread(world['api'].delete, f'/chats/{source}', headers=world['h'])).status_code)
        return await real(*given)
    monkeypatch.setattr(facts, 'erased', erased)
    rid, asked = asks(world, way, chat(world), {FACTS: [BUSY]}, 'The code is Papyrus.', message='What is our safe code?')
    assert seen == [200] and stored(world, rid) == ('answered', ['The code is [forgotten].'], 1) and asked == 1


def test_while_it_is_stored_its_writer_stays_alive_and_has_its_own_time(world, way, fact, monkeypatch):
    """A quiet writer loses the message to another one, which pays the AI again; and the time of the whole answer is over by then."""
    from services.mind import talk
    monkeypatch.setattr(talk, 'BEAT_EVERY', 0.2)
    monkeypatch.setattr(talk, 'WHOLE', 1.5)
    rid, asked = asks(world, way, chat(world), {FACTS: [BUSY] * 3})
    assert stored(world, rid) == ('answered', [TEXT], 1) and asked == 1
    first = way.calls.index(FACTS)
    assert way.calls[first:way.calls.index(ANSWER)].count(BEAT) >= 5


def test_an_answer_stored_while_somebody_changes_a_fact_is_stored(world, way, fact):
    """Its facts are noted with it, and the database does not wait for them: it says retry."""
    rid, asked = asks(world, way, chat(world), {ANSWER: [CHANGED]})
    assert stored(world, rid) == ('answered', [TEXT], 1) and asked == 1 and way.calls.count(ANSWER) > 1


RESULT = 'Shomer is the cheapest of the three.'


def job(w, way, company, broken, *background, after=1, message='Compare the alarm companies in the background', **start):
    """A job that meets this from the call `after` of its AI on. -> (its row, its message's answers, how often its AI was asked)"""
    def paid():
        return sum(not any(t.name == 'job' for t in r.tools) for r in company.asked)
    cid, before = chat(w), paid()
    way.broken, way.calls, way.begins = {k: list(v) for k, v in broken.items()}, [], lambda: paid() >= before + after
    company.lines += [[('job', {'action': 'start', 'title': f'Alarms {uuid.uuid4()}', 'goal': message, **(start or {'steps': ['Write']})})], 'Working.']
    company.background[:] = [*background, *['asked once more'] * 3]
    rid = say(w, cid, message)
    for _ in range(400):
        rows = sql(w, 'select id, state, result from public.kalmex_mind_jobs where request_id = %s', rid)
        if rows and rows[0][1] != 'running':
            break
        time.sleep(0.1)
    time.sleep(1.0)                                             # a reply that was lost is asked for again after the row stands
    told = sql(w, 'select a.text from public.kalmex_request_answers a join public.kalmex_requests q on q.id = a.request_id '
                  "where q.origin_ref = %s and q.origin = 'schedule'", rid)
    (broke, said), = sql(w, "select (select count(*) from jsonb_array_elements(j.flow -> 'steps') s where s ->> 'state' = 'failed'), "
                            "(select count(*) from public.kalmex_agent_receipts r where r.request_id = j.request_id and r.outcome_key like 'job-end:%%') "
                            'from public.kalmex_mind_jobs j where j.request_id = %s', rid)
    way.ended, way.logged = broke, said
    return rows[0][1:], [t for t, in told], paid() - before


@pytest.mark.parametrize('how', HOW, ids=NAMES)
@pytest.mark.parametrize('step', [USED, SHOWN, END, ROW, DONE])
def test_a_moment_without_the_database_does_not_lose_the_result_of_a_job(world, way, company, fact, step, how):
    row, told, paid = job(world, way, company, {step: [how]}, RESULT)
    assert row == ('done', RESULT) and told == [RESULT] and paid == 1, 'told once, and its AI was not paid again'
    assert not way.broken[step] and (way.ended, way.logged) == (0, 1), 'no try of it ended, and the log has its line'


@pytest.mark.parametrize('how', HOW, ids=NAMES)
@pytest.mark.parametrize('step', [DOCUMENT, USED, ROW])
def test_what_a_report_found_is_not_looked_up_twice(world, way, company, fact, step, how):
    close = 'Buy the rake.'
    row, told, paid = job(world, way, company, {step: [how]}, '# Rakes for the shop\n\nThe rake costs 20. Shomer sells it.', close,
                          message='write a report about rakes for the shop', title='Rakes for the shop', research=True)
    assert row == ('done', close) and told == [close] and paid == 2 and not way.broken[step] and way.ended == 0
    assert sql(world, "select count(*) from public.kalmex_chat_results r where r.user_id = %s and r.title = 'Rakes for the shop'", world['ws'])[0][0] >= 1


def test_a_job_whose_facts_change_at_that_moment_keeps_its_result(world, way, company, fact):
    assert job(world, way, company, {USED: [CHANGED]}, RESULT) == (('done', RESULT), [RESULT], 1)


def test_a_result_that_can_not_be_stored_for_longer_waits_and_is_not_paid_again(world, way, company, fact, monkeypatch):
    from services import db_retry
    monkeypatch.setitem(db_retry.SECONDS, 'writer', 1.0)        # what one call waits, for a short test
    row, told, paid = job(world, way, company, {END: [BUSY] * 7}, RESULT)
    assert row == ('done', RESULT) and told == [RESULT] and paid == 1


def test_a_sign_of_life_that_did_not_land_does_not_end_the_work(world, way, company, fact, monkeypatch):
    from services.ai import client
    from services.mind import jobs
    monkeypatch.setattr(jobs, 'LEASE', 3)
    plain = client.stream_events

    async def slow(request, **more):
        if not any(t.name == 'job' for t in request.tools):
            await asyncio.sleep(2.5)
        async for event in plain(request, **more):
            yield event
    monkeypatch.setattr(client, 'stream_events', slow)
    real = way.begins
    assert real is None
    began = []

    def working():
        return bool(began) or (began.append(1) if sql(world, "select 1 from public.kalmex_mind_jobs where state = 'running' and worker is not null") else None)
    way.broken = {}
    cid = chat(world)
    company.lines += [[('job', {'action': 'start', 'title': 'Alive', 'goal': 'Compare', 'steps': ['Write']})], 'Working.']
    company.background[:] = [RESULT, 'asked once more', 'asked once more']
    rid = say(world, cid, 'Compare the alarm companies in the background')
    way.begins, way.broken = working, {ROW: [BUSY, AWAY]}
    for _ in range(300):
        rows = sql(world, 'select state, result from public.kalmex_mind_jobs where request_id = %s', rid)
        if rows and rows[0][0] != 'running':
            break
        time.sleep(0.1)
    assert rows == [('done', RESULT)] and not way.broken[ROW]
