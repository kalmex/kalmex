"""Private data: a person's chats and results on a database built with every migration, through the real backend and
PostgREST. Each person's chats and what was made from them are private; a result or a chat shared by its author is
readable by the business. Fakes only: no provider, no model, no network.

    R1  a member's chat list holds only their own chats and the ones shared with them: the owner's private chat is not
        there, and named by its id it answers as a chat that does not exist
    R2  a member's results list holds their own result and the owner's shared one, never the owner's private one
    R3  every result a member opens by its id is a readable one; a shared result made in a private chat does not name
        that chat, not in the list and not when it is opened
    R4  sharing and unsharing a chat or a result changes what the member finds, at once
    R5  the owner reads everything of their own (the refusals are not a blanket refusal)
    R10 a chat behind more than fifty newer ones is still found, page by page
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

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


def listed(w, person, what) -> tuple[list, str]:
    """The person's whole list of `threads` or `results`, as the History window reads it, and its text."""
    rows, text, offset = [], '', 0
    while offset is not None:
        r = w['s'].call('GET', f'/history/{what}?limit=50&offset={offset}', person.token, w['ws'])
        assert r.status_code == 200, r.text
        rows, text, offset = rows + r.json()[what], text + r.text, r.json()['next_offset']
    return rows, text


def share(w, what, ident, shared):
    r = w['s'].call('POST', f'/history/{what}/{ident}/share', w['owner'].token, w['ws'], json={'shared': shared})
    assert r.status_code == 200, r.text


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
    chats, text = listed(w, w['member'], 'threads')
    titles = [r['title'] for r in chats]
    assert MEMBER_OWN in titles and OWNER_SHARED in titles and OWNER_PRIVATE not in text, titles
    answers = [w['s'].call('GET', f'/history/threads/{cid}{part}', w['member'].token, w['ws'])
               for part in ('', '/messages', '/results') for cid in (w['owner_private'], str(uuid.uuid4()))]
    for theirs, nobody in zip(answers[::2], answers[1::2]):
        assert (theirs.status_code, theirs.text) == (nobody.status_code, nobody.text), (theirs.text, nobody.text)
        assert OWNER_PRIVATE not in theirs.text and PRIVATE_ANSWER not in theirs.text


def test_r2_a_members_results_are_their_own_and_the_shared_ones(world):
    w = world
    rows, text = listed(w, w['member'], 'results')
    assert [r['title'] for r in rows] == ['Holiday hours', 'Shift plan']
    assert 'Supplier margins' not in text and PRIVATE_ANSWER not in text and OWNER_PRIVATE not in text


def test_r3_no_result_a_member_names_opens_the_owners_private_one(world):
    w = world

    def opened(rid):
        return w['s'].call('GET', f'/history/results/{rid}', w['member'].token, w['ws'])
    private, missing = opened(w['private_result']), opened(str(uuid.uuid4()))
    assert (private.status_code, private.text) == (missing.status_code, missing.text) and private.status_code == 404
    assert opened(w['member_result']).json()['answer'].endswith('Noa opens.')
    shared = opened(w['shared_result'])
    # shared on its own: the private chat it was made in is not named to the member
    assert shared.status_code == 200 and shared.json()['title'] == 'Holiday hours'
    assert shared.json()['chat_title'] is None and OWNER_PRIVATE not in shared.text and PRIVATE_ANSWER not in shared.text


def test_r4_sharing_and_unsharing_changes_what_the_member_finds(world):
    w = world

    def finds(what, title):
        return title in [r['title'] for r in listed(w, w['member'], what)[0]]
    assert finds('threads', OWNER_SHARED)
    share(w, 'threads', w['owner_shared_chat'], False)
    try:
        assert not finds('threads', OWNER_SHARED)
    finally:
        share(w, 'threads', w['owner_shared_chat'], True)
    assert finds('threads', OWNER_SHARED)
    # a private result shared alone is there without the name of its chat, and gone at once when it is not shared any more
    share(w, 'results', w['private_result'], True)
    try:
        rows, text = listed(w, w['member'], 'results')
        row = next(r for r in rows if r['title'] == 'Supplier margins')
        assert row['conversation_title'] is None and OWNER_PRIVATE not in text
    finally:
        share(w, 'results', w['private_result'], False)
    assert not finds('results', 'Supplier margins')


def test_r5_the_owner_reads_their_own(world):
    w = world
    rows, text = listed(w, w['owner'], 'results')
    assert [r['title'] for r in rows] == ['Supplier margins', 'Holiday hours'] and 'Shift plan' not in text
    assert rows[0]['conversation_title'] == OWNER_PRIVATE
    opened = w['s'].call('GET', f"/history/results/{w['private_result']}", w['owner'].token, w['ws']).json()
    assert PRIVATE_ANSWER in opened['answer']
    titles = [r['title'] for r in listed(w, w['owner'], 'threads')[0]]
    assert OWNER_PRIVATE in titles and OWNER_SHARED in titles and MEMBER_OWN not in titles


def test_r10_a_chat_behind_more_than_fifty_newer_ones_is_still_found(world):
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
    titles = [r['title'] for r in listed(w, w['owner'], 'threads')[0]]
    assert titles[-1] == 'Bread waste in March' and titles.count('Bread waste in March') == 1 and len(titles) >= 54
    # the member still finds none of it (the owner's chats are private), over every page
    assert 'Bread waste' not in listed(w, w['member'], 'threads')[1]
