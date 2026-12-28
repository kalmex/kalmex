"""2.20 part 2 (level A, private data): results.results and chats.chats on a database built with every migration, through
the real backend and PostgREST. Each person's chats and what was made from them are private; a result or a chat
shared by its author is readable by the business. Fakes only: no provider, no model, no network.

    R1  a member's `look` lists only their own chats and the ones shared with them: the owner's private chat is not
        there, and searching for its words answers exactly as searching for words nobody wrote (nothing recorded)
    R2  a member's results list holds their own result and the owner's shared one, never the owner's private one; the
        places count only what the member may read (1..n, no gap)
    R3  every place a member can name (1 to n + 2, and last) reopens only a readable result: the owner's private
        answer is in no content; a shared result made in a private chat does not name that chat
    R4  sharing and unsharing a chat changes what the member's `look` finds, at once
    R5  the owner reads everything of their own (the refusals are not a blanket refusal), and each `look` list is the
        History screen's list for the same person (GET /history/results, GET /history/threads)
    R6  background work never reads a person's chats or results (refused before any read)
"""
from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from db.tests.test_request_record import db, team  # noqa: F401

OWNER_PRIVATE = 'Secret supplier margins for the owner only'
OWNER_SHARED = 'Opening hours for the holidays'
MEMBER_OWN = 'Shift plan for next week'
PRIVATE_ANSWER = 'PRIVATE-ANSWER-7f3a: the margin on flour is 41 percent'


def new_chat(s, person, ws) -> str:
    r = s.call('POST', '/brain/v2/chats', person.token, ws)
    assert r.status_code == 201, r.text
    return r.json()['conversation_id']


def titled(c, ws, cid, title):
    c.execute('update public.kalmex_chat_directory set title = %s, title_custom = true, last_message_at = now() '
              'where user_id = %s and id = %s', (title, ws, cid))


def saved(c, ws, cid, author, title, answer, minutes_ago) -> str:
    """A saved result as the work's completion writes it (its job is not this test's: the row only)."""
    rid = str(uuid.uuid4())
    at = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    with c.transaction():
        c.execute('set local session_replication_role = replica')
        c.execute('insert into public.kalmex_chat_results (id, user_id, conversation_id, job_id, author_id, kind, title, '
                  "answer, model, completed_at, created_at) values (%s, %s, %s, %s, %s, 'report', %s, %s, "
                  "'claude-opus-5-5', %s, %s)", (rid, ws, cid, str(uuid.uuid4()), author, title, answer, at, at))
    return rid


def client_of(t, person):
    from services.supabase_client import RequestAccess
    return RequestAccess(person.token, t['ws'], '/test').client()


def look(t, person, slip, reader='conversation', seconds=None) -> dict:
    from services.registry import look as lk
    got = lk.run(slip, lk.Context(client=client_of(t, person), workspace_id=t['ws'], reader=reader,
                                  deadline=seconds and time.monotonic() + seconds))
    raw = got.content.replace('\\u003c', '<').replace('\\u003e', '>').replace('\\u0026', '&')
    return {**json.loads(raw), '_raw': raw}


def bare(out: dict) -> dict:
    return {k: v for k, v in out.items() if k not in ('as_of', 'asked', '_raw')}


@pytest.fixture(scope='module')
def world(team):
    t = team
    s = t['s']
    owner_private, owner_shared_chat, member_chat = (new_chat(s, t['owner'], t['ws']), new_chat(s, t['owner'], t['ws']),
                                                      new_chat(s, t['member'], t['ws']))
    with db(s) as c:
        titled(c, t['ws'], owner_private, OWNER_PRIVATE)
        titled(c, t['ws'], owner_shared_chat, OWNER_SHARED)
        titled(c, t['ws'], member_chat, MEMBER_OWN)
        private_result = saved(c, t['ws'], owner_private, t['owner'].user_id, 'Supplier margins',
                               f'# Supplier margins\n{PRIVATE_ANSWER}', 1)
        shared_result = saved(c, t['ws'], owner_private, t['owner'].user_id, 'Holiday hours',
                              '# Holiday hours\nOpen 8 to 14 on the eve.', 3)
        member_result = saved(c, t['ws'], member_chat, t['member'].user_id, 'Shift plan', '# Shift plan\nNoa opens.', 5)
    # the owner shares one result on its own (its chat stays private) and one chat, through their own routes
    r = s.call('POST', f'/history/results/{shared_result}/share', t['owner'].token, t['ws'], json={'shared': True})
    assert r.status_code == 200, r.text
    r = s.call('POST', f'/history/threads/{owner_shared_chat}/share', t['owner'].token, t['ws'], json={'shared': True})
    assert r.status_code == 200, r.text
    yield {**t, 'owner_private': owner_private, 'owner_shared_chat': owner_shared_chat, 'member_chat': member_chat,
           'private_result': private_result, 'shared_result': shared_result, 'member_result': member_result}
    with db(s) as c, c.transaction():      # the rows stood in for their jobs: removed, so no key is left broken
        c.execute('set local session_replication_role = replica')
        c.execute('delete from public.kalmex_chat_results where id = any(%s)',
                  ([private_result, shared_result, member_result],))


def test_r1_a_member_never_finds_the_owners_private_chat(world):
    w = world
    chats = look(w, w['member'], {'item': 'chats.chats', 'op': 'list'})
    titles = [r['title'] for r in chats['rows']]
    assert MEMBER_OWN in titles and OWNER_SHARED in titles and OWNER_PRIVATE not in titles, titles
    assert OWNER_PRIVATE not in chats['_raw']
    theirs = look(w, w['member'], {'item': 'chats.chats', 'op': 'list', 'filter': {'words': 'supplier margins'}})
    nobody = look(w, w['member'], {'item': 'chats.chats', 'op': 'list', 'filter': {'words': 'zebra quartz'}})
    assert theirs['recorded'] is False and bare(theirs) == bare(nobody), (theirs, nobody)


def test_r2_a_members_results_are_their_own_and_the_shared_ones_with_places_without_gaps(world):
    w = world
    got = look(w, w['member'], {'item': 'results.results', 'op': 'list'})
    titles = [r['title'] for r in got['rows']]
    assert titles == ['Holiday hours', 'Shift plan'], titles
    assert [r['place'] for r in got['rows']] == [1, 2] and got['count'] == 2
    assert 'Supplier margins' not in got['_raw'] and PRIVATE_ANSWER not in got['_raw']


def test_r3_no_place_a_member_names_opens_the_owners_private_result(world):
    w = world
    opened = []
    for of in ('last', '1', '2', '3', '4'):
        out = look(w, w['member'], {'item': 'results.results', 'op': 'one', 'of': of})
        assert PRIVATE_ANSWER not in out['_raw'] and 'Supplier margins' not in out['_raw'], of
        if out['recorded']:
            opened.append(out['row']['title'])
            if out['row']['title'] == 'Holiday hours':
                # shared on its own: the private chat it was made in is not named to the member
                assert out['row']['chat'] in (None, ''), out['row']
                assert OWNER_PRIVATE not in out['_raw']
        else:
            assert out['why'] == 'none'
    assert opened == ['Holiday hours', 'Holiday hours', 'Shift plan'], opened


def test_r4_sharing_and_unsharing_a_chat_changes_what_the_member_finds(world):
    w = world
    s = w['s']
    slip = {'item': 'chats.chats', 'op': 'list', 'filter': {'words': 'holidays'}}
    assert look(w, w['member'], slip)['count'] == 1
    r = s.call('POST', f"/history/threads/{w['owner_shared_chat']}/share", w['owner'].token, w['ws'], json={'shared': False})
    assert r.status_code == 200, r.text
    try:
        assert look(w, w['member'], slip)['recorded'] is False
    finally:
        r = s.call('POST', f"/history/threads/{w['owner_shared_chat']}/share", w['owner'].token, w['ws'],
                   json={'shared': True})
        assert r.status_code == 200, r.text
    assert look(w, w['member'], slip)['count'] == 1


def test_r5_the_owner_reads_their_own_and_every_list_is_the_history_screens(world):
    w = world
    s = w['s']
    mine = look(w, w['owner'], {'item': 'results.results', 'op': 'list'})
    assert [r['title'] for r in mine['rows']] == ['Supplier margins', 'Holiday hours']
    opened = look(w, w['owner'], {'item': 'results.results', 'op': 'one', 'of': 'last'})
    assert PRIVATE_ANSWER in opened['row']['answer_text'] and opened['row']['chat'] == OWNER_PRIVATE
    for person in (w['owner'], w['member']):
        screen = s.call('GET', '/history/results', person.token, w['ws'])
        assert screen.status_code == 200, screen.text
        shown = [r.get('report_title') or r['title'] for r in screen.json()['results']]
        assert shown == [r['title'] for r in look(w, person, {'item': 'results.results', 'op': 'list'})['rows']]
        threads = s.call('GET', '/history/threads?limit=50', person.token, w['ws'])
        assert threads.status_code == 200, threads.text
        chats = look(w, person, {'item': 'chats.chats', 'op': 'list'})
        assert [x['title'] for x in threads.json()['threads']] == [r['title'] for r in chats['rows']]


@pytest.mark.parametrize('slip', [{'item': 'results.results', 'op': 'list'},
                                  {'item': 'results.results', 'op': 'one', 'of': 'last'},
                                  {'item': 'chats.chats', 'op': 'list'}])
def test_r6_background_work_never_reads_them(world, slip):
    out = look(world, world['owner'], slip, reader='work')
    assert out['recorded'] is False and out['why'] == 'none'
    assert 'Supplier margins' not in out['_raw'] and OWNER_PRIVATE not in out['_raw']


# ------------------------------------------------------------------ CHECK-P2 (the checker's attacks, kept: L-1, M-1)

SECRETS = (OWNER_PRIVATE, PRIVATE_ANSWER, 'Supplier margins')


def test_r7_a_result_shared_alone_then_unshared_between_two_slips(world):
    """The count under a filter is the rows the filter kept (checker plant M3); a private result shared on its own
    still does not name its private chat; unshared, it is gone at once."""
    w = world
    s = w['s']
    r = s.call('POST', f"/history/results/{w['private_result']}/share", w['owner'].token, w['ws'], json={'shared': True})
    assert r.status_code == 200, r.text
    try:
        got = look(w, w['member'], {'item': 'results.results', 'op': 'list', 'filter': {'words': 'supplier'}})
        assert got['count'] == 1 and got['rows'][0]['chat'] in (None, ''), got
        assert OWNER_PRIVATE not in got['_raw']
    finally:
        r = s.call('POST', f"/history/results/{w['private_result']}/share", w['owner'].token, w['ws'],
                   json={'shared': False})
        assert r.status_code == 200, r.text
    got = look(w, w['member'], {'item': 'results.results', 'op': 'list', 'filter': {'words': 'supplier'}})
    assert got['recorded'] is False and got['why'] == 'none'


@pytest.mark.parametrize('reader', ['work', 'job', ''])
def test_r8_every_reader_but_the_conversation_is_refused(world, reader):
    """Not only the reader named work (checker plant M2)."""
    w = world
    for p in ('owner', 'member'):
        for slip in ({'item': 'chats.chats', 'op': 'list', 'filter': {'words': 'supplier'}},
                     {'item': 'results.results', 'op': 'list', 'period': 'today'},
                     {'item': 'results.results', 'op': 'one', 'of': '1'}):
            out = look(w, w[p], slip, reader=reader)
            assert out['recorded'] is False and out['why'] == 'none', (reader, out)


def test_r9_the_slip_record_holds_no_title_or_preview(world):
    """The record kept with the reply (lookup.done) holds counts and places only (checker plant M1)."""
    from services.registry import look as lk
    w = world
    for slip in ({'item': 'results.results', 'op': 'list'}, {'item': 'results.results', 'op': 'one', 'of': 'last'},
                 {'item': 'chats.chats', 'op': 'list'}):
        got = lk.run(slip, lk.Context(client=client_of(w, w['owner']), workspace_id=w['ws']))
        rec = json.dumps(got.record)
        assert got.record['recorded'], slip
        for secret in SECRETS + (OWNER_SHARED, 'Holiday hours', MEMBER_OWN):
            assert secret not in rec, (secret, rec)


def test_r10_a_chat_behind_more_than_fifty_newer_ones_is_still_found(world):
    """CHECK-P2 M-1: the search reads every chat the asker may read, page by page, not the newest 50."""
    w = world
    s = w['s']
    old = new_chat(s, w['owner'], w['ws'])
    made = [new_chat(s, w['owner'], w['ws']) for _ in range(51)]
    with db(s) as c:
        titled(c, w['ws'], old, 'Bread waste in March')
        c.execute("update public.kalmex_chat_directory set last_message_at = now() - interval '20 days' "
                  "where user_id = %s and id = %s", (w['ws'], old))
        for i, cid in enumerate(made):
            titled(c, w['ws'], cid, f'Other topic {i}')
    assert s.call('GET', '/history/threads?limit=50', w['owner'].token, w['ws']).json()['next_offset'] == 50
    # every page is what this test is about; what happens when the time runs out has its own test below
    got = look(w, w['owner'], {'item': 'chats.chats', 'op': 'list', 'filter': {'words': 'bread waste'}}, seconds=30)
    assert got['recorded'] is True and got['count'] == 1 and got['rows'][0]['title'] == 'Bread waste in March', got
    assert got['limits']['cut'] is False
    # the member still finds none of it (the owner's chats are private), now over more than one page
    theirs = look(w, w['member'], {'item': 'chats.chats', 'op': 'list', 'filter': {'words': 'bread waste'}})
    assert theirs['recorded'] is False and theirs['why'] == 'none'


def test_r11_two_thousand_chats_answer_within_the_lookup_time(world):
    """CHECK-P2-FIX M-2: the worst case, 2000 chats named after a long first message (each at the title boundary, so
    each page reads the chats' first messages), and a search that matches none: the lookup answers within its 2 s,
    with what it read (`cut` and how many it searched, or nothing recorded once every row was read), never
    `unavailable`; and the read stops by itself at its deadline (it does not go on after the answer)."""
    import time

    from services.registry import look as lk
    w = world
    with db(w['s']) as c:
        ids = [str(uuid.uuid4()) for _ in range(2000)]
        with c.transaction():
            c.cursor().executemany('insert into public.kalmex_chat_sessions (id, user_id, author_id) values (%s, %s, %s)',
                                   [(cid, w['ws'], w['owner'].user_id) for cid in ids])
            c.execute("update public.kalmex_chat_directory set title = 'AUTO' || repeat('x', 86), title_custom = false, "
                      "last_message_at = now() - interval '3 hours' where user_id = %s and id = any(%s)",
                      (w['ws'], ids))
    for _ in range(2):
        t0 = time.monotonic()
        ctx = lk.Context(client=client_of(w, w['owner']), workspace_id=w['ws'], deadline=t0 + 2.0)
        got = lk.run({'item': 'chats.chats', 'op': 'list', 'filter': {'words': 'zebra quartz'}}, ctx)
        took = time.monotonic() - t0
        out = json.loads(got.content)
        print('r11', round(took, 2), 's', {k: out.get(k) for k in ('recorded', 'why', 'searched')})
        assert took < 2.0, took
        assert out['recorded'] is False and out['why'] in ('cut', 'none'), out
        if out['why'] == 'cut':
            assert 0 < out['searched'] < 2000 + 60 and out['limits']['cut'] is True and got.record['searched'] > 0
