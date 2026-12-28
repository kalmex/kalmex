"""The sign-in a background job goes on with after a restart: where it lies, who can read it, when it stops working and when it
is gone. Attacks on the real routes, the real row rules and the real recovery."""
from __future__ import annotations

import asyncio
import json
import time
import uuid

import httpx
import pytest

from db.tests.test_mind_db import ask, chat, decide, say, sql, world  # noqa: F401
from db.tests.test_words_gone_db import tables

pytestmark = pytest.mark.isolation


def someone(w, role='member'):
    """The same business seen by a person of their own, with a sign-in of their own."""
    person = w['s'].sign_up()
    sql(w, 'insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)', w['ws'], person.user_id, role)
    return {**w, 'owner': person, 'h': {'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': w['ws']}}


def approve(w, *lines, wait=0.0):
    """A job this person approved. -> (its chat, its id)"""
    cid = chat(w)
    rid = say(w, cid, 'Compare the offers in the background')
    aid = ask(w, cid, rid, 'start_job', {'title': f'Offers {uuid.uuid4().hex[:6]}', 'goal': 'Compare', 'steps': ['Read'], 'limit_usd': 50})
    w['ai'].wait = wait
    w['ai'].lines.extend(lines)
    assert decide(w, aid['action_id'], 'approve').json()['state'] == 'done'
    return cid, str(sql(w, 'select id from public.kalmex_mind_jobs where request_id = %s', rid)[0][0])


def parked(w):
    """A job that waits for a card, and whose server is then gone: running, its lease over, its sign-in kept."""
    from services.mind import jobs
    cid, jid = approve(w, [('save_task', {'title': 'Review prices'})])
    until(lambda: sql(w, "select 1 from public.kalmex_mind_jobs where id = %s and waiting <> '[]'", jid))
    halt(jobs, jid)
    sql(w, "update public.kalmex_mind_jobs set lease_until = now() - interval '1 minute', worker = null where id = %s", jid)
    return cid, jid


def halt(jobs, jid):
    task = jobs._RUNNING.get(jid)
    if task is not None:
        task.get_loop().call_soon_threadsafe(task.cancel)
        until(lambda: jid not in jobs._RUNNING)


def until(ready, seconds=15):
    for _ in range(int(seconds * 10)):
        if got := ready():
            return got
        time.sleep(0.1)
    pytest.fail('it did not come')


def key(w, jid):
    return sql(w, 'select sealed from kalmex_private.mind_job_keys where job_id = %s', jid)


@pytest.fixture
def recovered(monkeypatch):
    """What the server's own recovery starts again, by the job's id."""
    from services.mind import jobs

    def run():
        started = []

        async def once():
            for row in await asyncio.to_thread(jobs._left):
                try:
                    await jobs._resume(row)
                except Exception:  # noqa: BLE001 - as the recovery itself: one refused key stops no other job
                    pass
        with monkeypatch.context() as patched:
            patched.setattr(jobs, '_launch', lambda client, jid: started.append(jid))
            asyncio.run(once())
        return started
    return run


def test_nobody_reads_it_and_only_the_author_hands_one_in(world):
    w, colleague = someone(world), someone(world, 'admin')
    _, jid = parked(w)
    sealed = key(w, jid)[0][0]
    rest = lambda who, path, **kw: httpx.request(kw.pop('method', 'GET'), f"{w['s'].stack.url}/rest/v1/{path}", headers={
        **who['h'], 'apikey': w['s'].stack.anon_key, 'Prefer': 'return=representation'}, timeout=30, **kw)
    own = rest(w, f'kalmex_mind_jobs?id=eq.{jid}')
    assert own.status_code == 200 and len(own.json()) == 1 and sealed['ciphertext'] not in own.text and 'resume_key' not in own.text
    assert rest(colleague, f'kalmex_mind_jobs?id=eq.{jid}').json() == []
    for who in (w, colleague):
        assert rest(who, 'mind_job_keys').status_code == 404
        assert httpx.get(f"{w['s'].stack.url}/rest/v1/mind_job_keys", headers={
            **who['h'], 'apikey': w['s'].stack.anon_key, 'Accept-Profile': 'kalmex_private'}).status_code >= 400
        assert rest(who, 'rpc/kalmex_mind_jobs_left', method='POST', json={}).status_code in (401, 403, 404)
    other = rest(colleague, 'rpc/kalmex_mind_job_key', method='POST', json={'p_user': w['ws'], 'p_job': jid, 'p_sealed': {'ciphertext': 'x'}})
    assert other.status_code == 403 and key(w, jid) == [(sealed,)]
    # the token itself stands in no table, sealed for another job it opens nothing
    assert tables(w, w['owner'].token) == {}
    from services import vault
    assert vault.decrypt(w['ws'], 'mind:' + jid, sealed) == w['owner'].token
    for ws, name in ((w['ws'], 'mind:' + str(uuid.uuid4())), (str(uuid.uuid4()), 'mind:' + jid)):
        with pytest.raises(vault.VaultError):
            vault.decrypt(ws, name, sealed)


def test_after_a_restart_the_job_goes_on_and_not_once_the_sign_in_is_over(world, recovered):
    w = someone(world)
    _, jid = parked(w)
    assert jid in recovered(), 'the recovery works with the strict key rules of production'

    def signed_out(p):
        assert w['s'].auth('logout', {}, p['owner'].token, params={'scope': 'local'}).status_code in (200, 204)

    def ended(p):
        sql(w, 'delete from auth.sessions where user_id = %s', p['owner'].user_id)

    def removed(p):
        sql(w, 'delete from public.workspace_members where workspace_id = %s and user_id = %s', w['ws'], p['owner'].user_id)

    def expired(p):
        sql(w, "update kalmex_private.mind_job_keys set expires_at = now() - interval '1 second' where job_id = %s", p['jid'])
    for over in (signed_out, ended, removed, expired):
        p = someone(world)
        _, p['jid'] = parked(p)
        kept = key(p, p['jid'])[0][0]
        over(p)
        assert p['jid'] not in recovered() and key(p, p['jid']) == [], over.__name__
        if over is not expired:                       # and a copy of it opens nothing either
            from services.mind import jobs
            with pytest.raises(Exception):  # noqa: B017 - whatever refuses it first
                asyncio.run(jobs._resume({'id': p['jid'], 'user_id': w['ws'], 'author_id': p['owner'].user_id, 'sealed': kept}))


def test_the_tokens_own_hour_ends_it_whatever_the_table_says(world):
    import jwt
    from services import vault
    from services.mind import jobs
    w = someone(world)
    _, jid = parked(w)
    claims = {**w['owner'].claims, 'exp': int(time.time()) - 120}
    old = jwt.encode(claims, w['s'].stack.secret, algorithm='HS256')
    with pytest.raises(Exception) as why:
        asyncio.run(jobs._resume({'id': jid, 'user_id': w['ws'], 'author_id': w['owner'].user_id,
                                  'sealed': vault.encrypt(w['ws'], 'mind:' + jid, old)}))
    assert 'expired' in str(getattr(why.value, 'code', '')) + str(why.value)


@pytest.mark.parametrize('how', ('sign-out', 'removed'))
def test_a_running_job_reads_and_writes_nothing_more(world, monkeypatch, how):
    from services.mind import jobs
    monkeypatch.setattr(jobs, 'LEASE', 3)
    w = someone(world)
    more = [[('calculate', {'expression': f'{n}+1'})] for n in range(60)]
    _, jid = approve(w, *more, wait=0.0)
    try:
        until(lambda: sql(w, 'select 1 from public.kalmex_mind_jobs where id = %s and jsonb_array_length(found) >= 2', jid))
        if how == 'sign-out':
            w['s'].auth('logout', {}, w['owner'].token, params={'scope': 'local'})
        else:
            sql(w, 'delete from public.workspace_members where workspace_id = %s and user_id = %s', w['ws'], w['owner'].user_id)
        until(lambda: jid not in jobs._RUNNING)
        found, asked = sql(w, 'select found, state from public.kalmex_mind_jobs where id = %s', jid), len(w['ai'].asked)
        assert len(found[0][0]) < 30, 'it was still at work'
        time.sleep(4)
        assert sql(w, 'select found, state from public.kalmex_mind_jobs where id = %s', jid) == found and len(w['ai'].asked) == asked
    finally:
        w['ai'].lines.clear()


def test_it_goes_when_the_job_stops_ends_or_its_chat_is_deleted_and_no_backup_holds_it(world):
    from tools.recovery import backup
    w = someone(world)
    _, done = approve(w, 'Compared.')
    until(lambda: sql(w, "select 1 from public.kalmex_mind_jobs where id = %s and state = 'done'", done))
    assert key(w, done) == []
    cid, stopped = parked(w)
    assert key(w, stopped)
    say(w, cid, 'Stop it', [('job', {'action': 'stop'})], 'Stopped.')
    assert key(w, stopped) == []
    cid, trashed = parked(w)
    sealed = key(w, trashed)[0][0]
    dump = backup.pg('pg_dump', w['s'].stack.dsn(), '--format=plain', *backup.NOT_KEPT).decode('utf-8', 'replace')
    assert trashed in dump and sealed['ciphertext'] not in dump and w['owner'].token not in dump
    assert w['api'].delete(f'/chats/{cid}', headers=w['h']).status_code == 200
    assert key(w, trashed) == [] and sql(w, 'select state from public.kalmex_mind_jobs where id = %s', trashed) == [('stopped',)]
    assert w['api'].delete(f'/chats/{cid}/erase', headers=w['h']).status_code == 200
    assert sql(w, 'select 1 from public.kalmex_mind_jobs where id = %s', trashed) == []
