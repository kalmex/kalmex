"""FORGET-F3 repair, round 2, in the database: text with no origin is judged by the time it entered; rule R5 plays no part
for a work's own request (open or finished); a person's own confirm tap writes an untraced note (round 3: the note is the model's words).
The end-to-end walks of the checker's N1, N2 and N3 (real routes, worker, engine, HTTP stand-in model) are in
test_forget_f3_round2_walks.py."""
import uuid

import pytest

from db.tests.test_chat_lock_order_db import as_server
from db.tests.test_chk_f3_db import facts_row, finished
from db.tests.test_b5_p5_merge_db import t5  # noqa: F401
from db.tests.test_request_record import as_person, begin, call, db, delegate, engine, lease_of, new_chat, team  # noqa: F401


def _hidden(c, wid):
    return c.execute('select kalmex_private.work_model_hidden(w) from public.kalmex_work_items w where id=%s',
                     (wid,)).fetchone()[0]


def test_text_with_no_origin_is_judged_by_the_time_it_entered(team):
    s, ws, owner, member = (team[k] for k in ('s', 'ws', 'owner', 'member'))
    with db(s) as c:
        chat = new_chat(s, owner, ws)
        rid, _ = begin(c, owner, ws, chat, 'Open one')
        wid = delegate(c, owner, ws, rid, 'Open', kind='quick', executor='inline')['work_item_id']
        lease = lease_of(c, ws, wid)
        c.execute("insert into kalmex_private.forgets (user_id,person_id,roots,facts,first_stated_at,state,begun_at) "
                  "values (%s,%s,'{}','{}',now(),'done', now() - interval '10 minutes')", (ws, member.user_id))
        # text with no origin entered after that forget: it cannot hold the forgotten fact
        late = (c.execute("select to_char(now() - interval '5 minutes', 'YYYY-MM-DD\"T\"HH24:MI:SSOF')").fetchone()[0])
        early = (c.execute("select to_char(now() - interval '20 minutes', 'YYYY-MM-DD\"T\"HH24:MI:SSOF')").fetchone()[0])
        call(c, 'kalmex_work_checkpoint_save', ws, wid, lease,
             {'resume_version': 1, 'ciphertext': 'x', 'model_sources': {'request': [], 'untraced_since': late}})
        assert _hidden(c, wid) is False
        # text with no origin entered before it: it may hold anything said, so the forget stops the work
        call(c, 'kalmex_work_checkpoint_save', ws, wid, lease,
             {'resume_version': 1, 'ciphertext': 'x', 'model_sources': {'request': [], 'untraced_since': early}})
        assert _hidden(c, wid) is True
        # no untraced text at all: the same forget leaves it alone (a stranger's private forget stops nothing)
        call(c, 'kalmex_work_checkpoint_save', ws, wid, lease,
             {'resume_version': 1, 'ciphertext': 'x', 'model_sources': {'request': []}})
        assert _hidden(c, wid) is False
        # the engine's check carries the time of text not yet in the checkpoint
        access = ("select public.kalmex_work_model_access(%s,%s,'{}'::uuid[],'{}'::uuid[],'{}'::uuid[],%s,false" +
                  ",%s::timestamptz)")
        with as_server(c, ws):
            ok = c.execute(access, (ws, wid, lease, None)).fetchone()[0]
            stopped = c.execute(access, (ws, wid, lease, early)).fetchone()[0]
        assert (ok, stopped) == ('allowed', 'forgotten')
        assert c.execute('select reason_code from public.kalmex_work_items where id=%s', (wid,)).fetchone()[0] == 'forgotten'


def test_a_dead_forget_does_not_stop_untraced_work_for_ever(team):
    s, ws, owner, member = (team[k] for k in ('s', 'ws', 'owner', 'member'))
    with db(s) as c:
        chat = new_chat(s, owner, ws)
        rid, _ = begin(c, owner, ws, chat, 'Open one')
        wid = delegate(c, owner, ws, rid, 'Open', kind='quick', executor='inline')['work_item_id']
        lease = lease_of(c, ws, wid)
        early = c.execute("select to_char(now() - interval '1 minute', 'YYYY-MM-DD\"T\"HH24:MI:SSOF')").fetchone()[0]
        call(c, 'kalmex_work_checkpoint_save', ws, wid, lease,
             {'resume_version': 1, 'ciphertext': 'x', 'model_sources': {'request': [], 'untraced_since': early}})
        fact = uuid.uuid4()
        g = facts_row(c, ws, member.user_id, [fact], 'begun')
        assert _hidden(c, wid) is True                                         # a live forget
        c.execute("update kalmex_private.forgets set begun_at = now() - interval '3 hours' where id=%s", (g,))
        assert _hidden(c, wid) is False                                        # a forget that died, 10 minutes later


def _r5(c, ws, person, chat, rid):
    g = facts_row(c, ws, person, [uuid.uuid4()])
    c.execute("insert into kalmex_private.model_hidden (forget_id,user_id,conversation_id,reader_id,reader,rule) "
              "values (%s,%s,%s,%s,'request','R5')", (g, ws, chat, rid))


def test_rule_r5_plays_no_part_for_the_request_of_a_work_open_or_finished(team):
    from services.brain.model_feed import visible_ids
    from db.tests.test_registry_results_chats_rights import client_of
    s, ws, owner = (team[k] for k in ('s', 'ws', 'owner'))
    with db(s) as c:
        chat = new_chat(s, owner, ws)
        plain, _ = begin(c, owner, ws, chat, 'Just a question')
        open_rid, _ = begin(c, owner, ws, chat, 'Open one')
        owid = delegate(c, owner, ws, open_rid, 'Open', kind='quick', executor='inline')['work_item_id']
        done_rid, done_wid = finished(c, ws, owner, chat, 'Two harbours are open.')
        for r in (plain, open_rid, done_rid):
            _r5(c, ws, owner.user_id, chat, r)
        hid = lambda rid: c.execute('select kalmex_private.model_request_hidden(%s,%s)', (ws, rid)).fetchone()[0]
        assert hid(plain) is True                      # in flight at a forget: hidden as before
        assert hid(open_rid) is False and hid(done_rid) is False
        client = client_of(team, owner)
        for kind in ('request', 'work_request'):
            got = visible_ids(client, ws, kind, [plain, open_rid, done_rid])
            assert {open_rid, done_rid} <= got and plain not in got, kind
        assert _hidden(c, owid) is False and _hidden(c, done_wid) is False
        # a rule that read the words still hides it, open or finished
        for r in (open_rid, done_rid):
            g = facts_row(c, ws, owner.user_id, [uuid.uuid4()], 'done', [r], chat)
        assert hid(open_rid) is True and hid(done_rid) is True
        assert _hidden(c, owid) is True and _hidden(c, done_wid) is True


def test_a_confirm_tap_note_is_untraced_so_a_forget_after_it_stops_the_work(t5):
    from db.tests.test_b5_p3b2_db import answer_of, begin_tap, setup, tap
    t = t5
    with db(t['s']) as c:
        wid, cid, form = setup(c, t, purpose='confirm', action='steer', extra={'steer_text': 'only north'})
        rid, lease = begin_tap(c, t, cid, form)
        got = tap(c, t, rid, lease, choice=0)
        assert got['action'] == 'steer'
        note = c.execute('select steering from public.kalmex_work_items where id=%s', (wid,)).fetchone()[0][-1]
        assert not note.get('request_id') and note['text'] == 'only north'      # the model's words: untraced (round 3)
        # a work that lists its sources (the plan and checkpoint of this release), so only its note is in question
        c.execute("set session_replication_role = replica")        # the plan is changed only by an approval: the fixture sets it directly
        c.execute('''update public.kalmex_work_items set plan = plan || '{"model_sources": {"request": []}}'::jsonb where id=%s''', (wid,))
        c.execute("set session_replication_role = origin")
        call(c, 'kalmex_work_checkpoint_save', t['ws'], wid, lease_of(c, t['ws'], wid),
             {'resume_version': 1, 'ciphertext': 'x', 'model_sources': {'request': [], 'fact': []}})
        # a forget that began after the note: the note is untraced, so the work stops, whoever forgot
        other = t['member'] if 'member' in t else t['admin']
        facts_row(c, t['ws'], other.user_id, [uuid.uuid4()])
        assert _hidden(c, wid) is True

