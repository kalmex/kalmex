"""What a forget hides of a work, in the database: text with no origin is judged by the time it entered; rule
R5 (in flight) plays no part for a work's own request (open or finished); a note saved without its request is untraced."""
import uuid

from db.tests.test_forget_work_rights_db import facts_row, finished
from db.tests.test_request_record import begin, db, delegate, engine, new_chat, team  # noqa: F401


def _keep(c, ws, wid, sources):
    """The work's checkpoint, naming what its text came from."""
    engine(c, ws, wid, {'heartbeat': True, 'checkpoint': {'resume_version': 1, 'ciphertext': 'x', 'model_sources': sources}})


def _hidden(c, wid):
    return c.execute('select kalmex_private.work_model_hidden(w) from public.kalmex_work_items w where id=%s',
                     (wid,)).fetchone()[0]


def test_text_with_no_origin_is_judged_by_the_time_it_entered(team):
    s, ws, owner, member = (team[k] for k in ('s', 'ws', 'owner', 'member'))
    with db(s) as c:
        chat = new_chat(s, owner, ws)
        rid, _ = begin(c, owner, ws, chat, 'Open one')
        wid = delegate(c, owner, ws, rid, 'Open', kind='quick', executor='inline')['work_item_id']
        c.execute("insert into kalmex_private.forgets (user_id,person_id,roots,facts,first_stated_at,state,begun_at) "
                  "values (%s,%s,'{}','{}',now(),'done', now() - interval '10 minutes')", (ws, member.user_id))
        # text with no origin entered after that forget: it cannot hold the forgotten fact
        late = (c.execute("select to_char(now() - interval '5 minutes', 'YYYY-MM-DD\"T\"HH24:MI:SSOF')").fetchone()[0])
        early = (c.execute("select to_char(now() - interval '20 minutes', 'YYYY-MM-DD\"T\"HH24:MI:SSOF')").fetchone()[0])
        _keep(c, ws, wid, {'request': [], 'untraced_since': late})
        assert _hidden(c, wid) is False
        # text with no origin entered before it: it may hold anything said, so the forget stops the work
        _keep(c, ws, wid, {'request': [], 'untraced_since': early})
        assert _hidden(c, wid) is True
        # no untraced text at all: the same forget leaves it alone (a stranger's private forget stops nothing)
        _keep(c, ws, wid, {'request': []})
        assert _hidden(c, wid) is False
        # the time of text not yet in the checkpoint is judged the same way
        judged = ("select kalmex_private.work_model_hidden(w, p_untraced => %s::timestamptz) "
                  'from public.kalmex_work_items w where w.id = %s')
        assert [c.execute(judged, (at, wid)).fetchone()[0] for at in (None, late, early)] == [False, False, True]


def test_a_dead_forget_does_not_stop_untraced_work_for_ever(team):
    s, ws, owner, member = (team[k] for k in ('s', 'ws', 'owner', 'member'))
    with db(s) as c:
        chat = new_chat(s, owner, ws)
        rid, _ = begin(c, owner, ws, chat, 'Open one')
        wid = delegate(c, owner, ws, rid, 'Open', kind='quick', executor='inline')['work_item_id']
        early = c.execute("select to_char(now() - interval '1 minute', 'YYYY-MM-DD\"T\"HH24:MI:SSOF')").fetchone()[0]
        _keep(c, ws, wid, {'request': [], 'untraced_since': early})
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


def test_a_note_without_its_request_is_untraced_so_a_forget_after_it_hides_the_work(team):
    s, ws, owner, member = (team[k] for k in ('s', 'ws', 'owner', 'member'))
    with db(s) as c:
        rid, _ = begin(c, owner, ws, new_chat(s, owner, ws), 'Open one')
        wid = delegate(c, owner, ws, rid, 'Open', kind='quick', executor='inline')['work_item_id']
        # a work that lists its sources (its plan and its checkpoint), so only its note is in question
        with c.transaction():
            c.execute('set local session_replication_role = replica')         # the plan is changed only by an approval
            c.execute("""update public.kalmex_work_items set plan = plan || '{"model_sources": {"request": []}}', steering =
                         jsonb_build_array(jsonb_build_object('text', 'only north', 'at', now())) where id = %s""", (wid,))
        _keep(c, ws, wid, {'request': [], 'fact': []})
        assert _hidden(c, wid) is False
        # a forget that began after the note: the note is untraced, so the work is hidden, whoever forgot
        facts_row(c, ws, member.user_id, [uuid.uuid4()])
        assert _hidden(c, wid) is True
