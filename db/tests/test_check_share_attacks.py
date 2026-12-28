"""Independent check of S28 - CHAT-EXCHANGE-WINDOW: attacks on the share link's access (level A), every route a
result's title, first lines or text can leave by. Fakes only: no model, no outside service.

    A1  History > Results (the list, every scope) and the chat's own results list: an unshared result of another
        person in the same business is not listed, its title and text not sent; another business never sees it
    A2  the person's token straight at PostgREST: the table and the view give nothing of an unshared result, and
        nothing of any result to another business
    A3  no sign-in straight at PostgREST (the anon key): nothing, shared or not
    A4  a guessed id and a real id the person may not read answer the same (no sign that it exists)
    A5  the business owner and an admin may not share a member's result (only its author)
    A6  a member removed from the business, and every member of a deleted business, read nothing any more
"""
from __future__ import annotations

import uuid

import httpx
import pytest

from db.tests.test_request_record import call, db, new_chat, team  # noqa: F401
from db.tests.test_work_answer_results_db import REPORT, engine_payload, running

MARK = 'MARK-chk'


@pytest.fixture(scope='module')
def ctx(team):
    t = dict(team)
    s = t['s']
    late = s.sign_up()
    with db(s) as c:
        c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                  (t['ws'], late.user_id, 'member'))
        wid, _, lease = running(c, t, 'member')
        m = engine_payload(wid, 'chk')
        with c.transaction():
            call(c, 'kalmex_work_made_save', t['ws'], wid, lease, m)
        (rid,), = c.execute('select id from public.kalmex_chat_results where user_id = %s and job_id = %s',
                            (t['ws'], m['job_id'])).fetchall()
    assert MARK in REPORT.format(who='chk')
    t['late'] = late
    return t, str(rid)


def get(t, path, who, ws=None):
    token = t[who].token if who else None
    return t['s'].call('GET', path, token, ws or t['ws'])


def rest(t, path, who, ws):
    s = t['s']
    headers = {'apikey': s.stack.anon_key, 'X-Kalmex-Workspace': ws}
    if who:
        headers['Authorization'] = f'Bearer {t[who].token}'
    return httpx.get(f'{s.stack.url}/rest/v1/{path}', headers=headers, timeout=30)


def share(t, rid, who, on):
    return t['s'].call('POST', f'/history/results/{rid}/share', t[who].token, t['ws'], json={'shared': on})


def lists(t, who, ws=None):
    """Everything the History lists send `who`: the Results list in every scope."""
    out = []
    for scope in ('all', 'mine', 'shared'):
        r = get(t, f'/history/results?scope={scope}&limit=50', who, ws)
        out.append((scope, r.status_code, r.text))
    return out


def test_a1_lists_do_not_carry_an_unshared_result_of_another_person(ctx):
    t, rid = ctx
    for who in ('owner', 'admin', 'late'):
        for scope, code, text in lists(t, who):
            assert rid not in text and MARK not in text, (who, scope, code)
    for scope, code, text in lists(t, 'other', t['other_ws']):
        assert rid not in text and MARK not in text, ('other', scope, code)
    # the chat's own results list (the member's private chat)
    for who in ('owner', 'admin', 'late'):
        r = get(t, f"/history/threads/{t['member_chat']}/results", who)
        assert rid not in r.text and MARK not in r.text, (who, r.status_code)
    # the author sees it in the list
    assert any(rid in text for _, code, text in lists(t, 'member')), 'the author lists it'


def test_a2_a3_postgrest_gives_nothing_of_an_unshared_result_and_nothing_to_strangers(ctx):
    t, rid = ctx
    for table in ('kalmex_chat_results', 'kalmex_result_list'):
        for who in ('owner', 'admin', 'late'):
            r = rest(t, f'{table}?id=eq.{rid}&select=*', who, t['ws'])
            assert MARK not in r.text and rid not in r.text, (table, who, r.status_code, r.text[:200])
        r = rest(t, f'{table}?id=eq.{rid}&select=*', 'other', t['other_ws'])
        assert MARK not in r.text and rid not in r.text, (table, 'other', r.status_code)
        r = rest(t, f'{table}?id=eq.{rid}&select=*', 'other', t['ws'])
        assert MARK not in r.text and rid not in r.text, (table, 'other-naming-A', r.status_code)
        r = rest(t, f'{table}?id=eq.{rid}&select=*', None, t['ws'])
        assert MARK not in r.text and rid not in r.text, (table, 'anon', r.status_code)
    r = share(t, rid, 'member', True)
    assert r.status_code == 200 and r.json().get('shared') is True, r.text
    try:
        # shared: members read it through PostgREST too (the same rows as the History read) ...
        r = rest(t, f'kalmex_result_list?id=eq.{rid}&select=id,answer', 'late', t['ws'])
        assert r.status_code == 200 and MARK in r.text, r.text[:200]
        # ... but nobody outside the business, and nobody without a sign-in
        for table in ('kalmex_chat_results', 'kalmex_result_list'):
            for who, ws in (('other', t['other_ws']), ('other', t['ws']), (None, t['ws']), (None, t['other_ws'])):
                r = rest(t, f'{table}?id=eq.{rid}&select=*', who, ws)
                assert MARK not in r.text and rid not in r.text, (table, who, ws == t['ws'], r.status_code)
            r = rest(t, f'{table}?select=id&limit=1000', None, t['ws'])
            assert rid not in r.text, (table, 'anon list', r.status_code)
        for scope, code, text in lists(t, 'other', t['other_ws']):
            assert rid not in text and MARK not in text, ('other shared', scope, code)
        r = get(t, f'/history/results/{rid}', None)
        assert r.status_code == 401 and MARK not in r.text
    finally:
        assert share(t, rid, 'member', False).status_code == 200


def test_a4_a_guessed_id_and_a_hidden_id_answer_the_same(ctx):
    t, rid = ctx
    hidden = get(t, f'/history/results/{rid}', 'late')
    guessed = get(t, f'/history/results/{uuid.uuid4()}', 'late')
    assert hidden.status_code == guessed.status_code == 404, (hidden.status_code, guessed.status_code)
    assert hidden.json() == guessed.json(), (hidden.text, guessed.text)
    hs = share(t, rid, 'late', True)
    gs = t['s'].call('POST', f'/history/results/{uuid.uuid4()}/share', t['late'].token, t['ws'], json={'shared': True})
    assert hs.status_code == gs.status_code and hs.status_code != 200, (hs.status_code, gs.status_code)


def test_a5_only_the_author_shares_not_the_owner_nor_an_admin(ctx):
    t, rid = ctx
    for who in ('owner', 'admin'):
        r = share(t, rid, who, True)
        assert r.status_code != 200, (who, r.text)
        assert get(t, f'/history/results/{rid}', 'late').status_code == 404, f'{who} could share it'
    # once shared (so they can read it), the owner and an admin still may not take it back or change it
    assert share(t, rid, 'member', True).status_code == 200
    try:
        for who in ('owner', 'admin'):
            r = share(t, rid, who, False)
            assert r.status_code != 200, (who, 'unshared it', r.text)
            assert get(t, f'/history/results/{rid}', 'late').status_code == 200, f'{who} took it back'
    finally:
        assert share(t, rid, 'member', False).status_code == 200


def test_a6_a_removed_member_and_a_deleted_business_read_nothing(ctx):
    t, rid = ctx
    s = t['s']
    assert share(t, rid, 'member', True).status_code == 200
    try:
        r = get(t, f'/history/results/{rid}', 'late')
        assert r.status_code == 200 and MARK in r.text, 'a member reads the shared result'
        with db(s) as c:
            c.execute('delete from public.workspace_members where workspace_id = %s and user_id = %s',
                      (t['ws'], t['late'].user_id))
        try:
            r = get(t, f'/history/results/{rid}', 'late')
            assert r.status_code in (401, 403, 404) and MARK not in r.text, ('removed', r.status_code)
            for scope, code, text in lists(t, 'late'):
                assert rid not in text and MARK not in text, ('removed', scope, code)
            r = rest(t, f'kalmex_result_list?id=eq.{rid}&select=*', 'late', t['ws'])
            assert MARK not in r.text, ('removed via PostgREST', r.status_code)
        finally:
            with db(s) as c:
                c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                          (t['ws'], t['late'].user_id, 'member'))
        # a deleted business: none of its members reads its results
        with db(s) as c:
            c.execute('update public.workspaces set deleted_at = now() where id = %s', (t['ws'],))
        try:
            for who in ('member', 'late', 'admin'):
                r = get(t, f'/history/results/{rid}', who)
                assert r.status_code != 200 and MARK not in r.text, ('deleted business', who, r.status_code)
                r = rest(t, f'kalmex_result_list?id=eq.{rid}&select=*', who, t['ws'])
                assert MARK not in r.text, ('deleted business via PostgREST', who, r.status_code)
        finally:
            with db(s) as c:
                c.execute('update public.workspaces set deleted_at = null where id = %s', (t['ws'],))
    finally:
        assert share(t, rid, 'member', False).status_code == 200
