"""The live notes that belong to the whole business, one per member and no chat: a change of the monthly cap writes one
costs.cap note, the ledger's own "notified this month" mark none; a saved or a removed key writes one connections.keys note,
an account's token none. And another business is given nothing of the list of background jobs."""
from __future__ import annotations

import uuid

from db.tests.test_request_record import begin, db, team  # noqa: F401


def test_another_business_sees_no_job_of_this_one(team):
    t, title = team, f'Solar tenders {uuid.uuid4().hex[:6]}'
    with db(t['s']) as c:
        rid, _ = begin(c, t['owner'], t['ws'], t['owner_chat'], f'Please do {title}')
        c.execute("insert into public.kalmex_mind_jobs (user_id, conversation_id, author_id, request_id, title, goal) "
                  "values (%s, %s, %s, %s, %s, 'Do it')", (t['ws'], t['owner_chat'], t['owner'].user_id, rid, title))
    mine = t['s'].call('GET', '/background/jobs', t['owner'].token, t['ws'])
    assert mine.status_code == 200 and title in mine.text, mine.text            # its author sees it
    assert t['s'].call('GET', '/background/jobs', t['other'].token, t['ws']).status_code in (403, 404)
    got = t['s'].call('GET', '/background/jobs', t['other'].token, t['other_ws'])
    assert got.status_code == 200 and title not in got.text and not got.json()['items'], got.text


# ------------------------------------------------------------------ the cap's note

def test_the_cap_change_writes_one_business_note_per_member_and_the_notified_mark_none(team):
    t = team
    s, ws = t['s'], t['ws']

    from collections import Counter

    def cap_notes(c):
        return c.execute("select person_id::text, ref::text, chat from public.kalmex_live_notes where user_id = %s and "
                         "kind = 'costs.cap'", (ws,)).fetchall()
    with db(s) as c:
        before = Counter(g[0] for g in cap_notes(c))
    r = s.call('PUT', '/usage/cap', t['owner'].token, ws, json={'monthly_cap_usd': 321})
    assert r.status_code == 200, r.text
    people = {p.user_id for p in (t['owner'], t['admin'], t['member'])}
    with db(s) as c:
        got = cap_notes(c)
        after = Counter(g[0] for g in got)
        assert {p: after[p] - before[p] for p in people} == {p: 1 for p in people} and set(after) == people
        assert all(ref is None and chat is None for _, ref, chat in got)
        saved = c.execute("select updated_at from public.kalmex_spend_caps where user_id = %s", (ws,)).fetchone()
        same = s.call('PUT', '/usage/cap', t['owner'].token, ws, json={'monthly_cap_usd': 321.001})
        assert same.status_code == 200, same.text
        assert c.execute("select updated_at from public.kalmex_spend_caps where user_id = %s", (ws,)).fetchone() == saved
        assert Counter(g[0] for g in cap_notes(c)) == after
    # a member's own data API read of their notes sees theirs only
    import httpx
    mine = httpx.get(f"{s.stack.url}/rest/v1/kalmex_live_notes", params={'select': 'person_id,kind', 'kind': 'eq.costs.cap'},
                     headers={'apikey': s.stack.anon_key, 'Authorization': f"Bearer {t['member'].token}",
                              'X-Kalmex-Workspace': ws}, timeout=30)
    assert mine.status_code == 200 and {x['person_id'] for x in mine.json()} == {t['member'].user_id}


def test_a_saved_and_a_removed_key_write_one_note_per_member_and_an_account_token_none(team):
    """Every open window reads its AI again within seconds when a key changes on any device (connections.keys)."""
    t = team
    s, ws = t['s'], t['ws']
    people = sorted(p.user_id for p in (t['owner'], t['admin'], t['member']))

    def new_notes(c, change):
        seen = {str(p): n for p, n in c.execute('select person_id, seq from kalmex_private.live_marks where user_id = %s', (ws,)).fetchall()}
        change()
        rows = c.execute("select person_id::text, seq, ref, chat from public.kalmex_live_notes where user_id = %s and "
                         "kind = 'connections.keys'", (ws,)).fetchall()
        assert all(ref is None and chat is None for _, _, ref, chat in rows)
        return sorted(p for p, n, _, _ in rows if n > seen.get(p, 0))
    with db(s) as c:
        assert new_notes(c, lambda: s.call('PUT', '/workspace/connections', t['owner'].token, ws, json={
            'values': {'OPENAI_API_KEY': 'fake-openai-key-for-tests'}}).raise_for_status()) == people
        assert new_notes(c, lambda: c.execute(
            "insert into public.workspace_secrets (user_id, name, ciphertext, nonce, key_id) values (%s, 'conn:x:access', 'c', 'n', 'k')",
            (ws,))) == []
        assert new_notes(c, lambda: c.execute("delete from public.workspace_secrets where user_id = %s and name like 'conn:%%'", (ws,))) == []
        assert new_notes(c, lambda: s.call('DELETE', '/workspace/connections/OPENAI_API_KEY', t['owner'].token, ws).raise_for_status()) == people
