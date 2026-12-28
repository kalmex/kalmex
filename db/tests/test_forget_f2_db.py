"""S15 - FORGET-F2 on a real database: the scan, the database's second check of every proposed row, and the whole
path through the Facts window route (begin, scan, finish). No model, no network.

  acceptance 3   other words for the same dates are hidden, an unrelated day is not
  acceptance 4   rights: a refused forget changes nothing and hides nothing
  acceptance 5   reach: R3 needs time and sight, R4 needs the stater or the forgetter's chats; nobody else's
  acceptance 6   a common word hides nothing
  acceptance 16  a forget makes no model call and no ledger row
  N2             a person passing rows, or calling the scan, is refused
"""
from __future__ import annotations

import json
import uuid

import httpx
import psycopg
import pytest

from db.tests.test_b5_p3a_db import as_server
from db.tests.test_chat_lock_order_db import _f1_answer, _f1_hidden, _f1_remember, roomy, stater_may_erase  # noqa: F401
from db.tests.test_b5_p5_merge_db import t5  # noqa: F401
from db.tests.test_request_record import as_person, begin, call, db, new_chat, team  # noqa: F401


def forget_via_route(t, person, fid):
    return t['s'].call('POST', f'/facts/{fid}/erase', person.token, t['ws'])


def hidden_of(c, t, rids):
    return {r for r in rids if _f1_hidden(c, t, r)}


def hidden_rows(c, ws):
    return c.execute('select count(*) from kalmex_private.model_hidden where user_id = %s', (ws,)).fetchone()[0]


def say(c, t, person, chat, message, answer):
    return _f1_answer(c, t, person, chat, message, answer)


def seed_fact(c, t, person, rid, quote, label, value):
    return _f1_remember(c, t, person, rid, quote, label=label, value=value)


@pytest.mark.usefixtures('stater_may_erase')
def test_f2_path_hides_what_states_the_fact_and_nothing_else(roomy):
    t = roomy
    s, ws, owner, member = t['s'], t['ws'], t['owner'], t['member']
    tag = uuid.uuid4().hex[:6].translate(str.maketrans('0123456789', 'ghijklmnop'))
    m_chat, o_chat, shared = new_chat(s, member, ws), new_chat(s, owner, ws), new_chat(s, owner, ws)
    with db(s) as c:
        early = say(c, t, owner, o_chat, 'Ordinary early question', f'Out of office December 1 to December 20 {tag}.')
        crowd = [say(c, t, owner, o_chat, f'the kitchen holiday closure in December {i}', 'The kitchen is open in December.')
                 for i in range(60)]
        source = say(c, t, member, m_chat, f'Remember the oven is closed December 1-20 {tag}', 'Noted.')
        fid = seed_fact(c, t, member, source, f'closed December 1-20', f'Oven closed {tag}', 'December 1-20')
        r1 = say(c, t, owner, o_chat, 'when is the plant resting', 'Out of office December 1 to December 20.')
        r2 = say(c, t, owner, shared, 'plan the week', 'Out of office December 1-20, back on the 21st.')
        r3 = say(c, t, owner, o_chat, 'when is the delivery', 'The delivery is on December 3.')
        r4 = say(c, t, owner, o_chat, 'out of office plans', 'Nothing about it.')
        p1 = say(c, t, member, m_chat, 'I will be out of office December 1 to December 20', 'Noted again.')
        private = say(c, t, owner, new_chat(s, owner, ws), 'out of office from December 1 to December 20 for me', 'Fine.')
    r = forget_via_route(t, member, fid)
    assert r.status_code == 200, r.text
    assert set(r.json()) == {'forgotten', 'refused', 'places'}, 'the answer carries no count of what was hidden'
    with db(s) as c:
        assert {r1, r2} <= hidden_of(c, t, [r1, r2]), 'other words for the same dates (acceptance 3)'
        assert not hidden_of(c, t, [r3]), 'an unrelated day is not hidden'
        assert not hidden_of(c, t, crowd), 'common words hide nothing (acceptance 6)'
        assert not hidden_of(c, t, [early]), 'a reply written before the fact was said is not hidden (time bound)'
        assert _f1_hidden(c, t, p1), 'the stater\'s own message that states it (R4)'
        assert not hidden_of(c, t, [private]), 'the owner\'s private message, in a chat the member cannot open, is not hidden'
        assert c.execute("select state from kalmex_private.forgets where user_id = %s order by begun_at desc limit 1",
                         (ws,)).fetchone() == ('done',)


@pytest.mark.usefixtures('stater_may_erase')
def test_f2_a_person_cannot_pass_rows_or_scan(roomy):
    """N2: the scan's functions are the server's. A person's token is refused, and nothing is hidden."""
    t = roomy
    s, ws, member = t['s'], t['ws'], t['member']
    m_chat = new_chat(s, member, ws)
    with db(s) as c:
        src = say(c, t, member, m_chat, 'Remember the code is KQ77 here', 'Noted.')
        fid = seed_fact(c, t, member, src, 'KQ77', 'Code', 'KQ77')
        other = say(c, t, member, m_chat, 'something else entirely', 'ok')
        with as_person(c, member, ws):
            fid_forget = c.execute('select public.kalmex_fact_forget_begin(%s, %s)', (ws, fid)).fetchone()[0]
        before = hidden_rows(c, ws)
    for fn, args in (('kalmex_forget_hide', {'p_user': ws, 'p_forget': str(fid_forget),
                                            'p_rows': [{'reader': 'request', 'id': other, 'rule': 'R4'}]}),
                     ('kalmex_forget_scan_page', {'p_user': ws, 'p_forget': str(fid_forget), 'p_after': None, 'p_limit': 10}),
                     ('kalmex_forget_scan_page_v2', {'p_user': ws, 'p_forget': str(fid_forget), 'p_after': None, 'p_limit': 10}),
                     ('kalmex_forget_scan_close', {'p_user': ws, 'p_forget': str(fid_forget)})):
        got = httpx.post(f'{s.stack.url}/rest/v1/rpc/{fn}', json=args, headers={
            'apikey': s.stack.anon_key, 'Authorization': f'Bearer {member.token}', 'X-Kalmex-Workspace': ws}, timeout=30)
        assert got.status_code in (401, 403, 404), (fn, got.status_code, got.text[:100])
    with db(s) as c:
        assert hidden_rows(c, ws) == before
        for fn, args in (('kalmex_forget_hide', (ws, str(fid_forget), json.dumps([{'reader': 'request', 'id': other, 'rule': 'R4'}]))),):
            with pytest.raises(psycopg.Error):
                with as_person(c, member, ws):
                    c.execute(f'select kalmex_private.{fn}(%s, %s, %s)', args)
        with pytest.raises(psycopg.Error):
            with as_person(c, member, ws):
                c.execute('select public.kalmex_forget_hide(%s, %s, %s)', (ws, str(fid_forget), json.dumps([])))


def server_hide(c, ws, forget, rows):
    with as_server(c, ws):
        return call(c, 'kalmex_forget_hide', ws, forget, rows)


def begun(c, t, person, fid):
    with as_person(c, person, t['ws']):
        return c.execute('select public.kalmex_fact_forget_begin(%s, %s)', (t['ws'], fid)).fetchone()[0]


@pytest.mark.usefixtures('stater_may_erase')
def test_f2_the_database_checks_each_proposed_row_again(roomy):
    """Acceptance 5: R3 needs the time and the sight, R4 the stater or the forgetter's reach; a row that fails is
    dropped. The scan is bypassed on purpose: the server proposes everything, the database decides."""
    t = roomy
    s, ws, owner, member, admin = t['s'], t['ws'], t['owner'], t['member'], t['admin']
    m_chat, o_chat, shared = new_chat(s, member, ws), new_chat(s, owner, ws), new_chat(s, owner, ws)
    with db(s) as c:
        older = say(c, t, owner, o_chat, 'an older question', 'an older answer')
        src = say(c, t, member, m_chat, 'Remember the vault word is lumen', 'Noted.')
        fid = seed_fact(c, t, member, src, 'lumen', 'Vault word', 'lumen')
        later_k = say(c, t, owner, o_chat, 'a later question', 'a later answer')
        owner_private_msg = say(c, t, owner, o_chat, 'the vault word is lumen', 'ok')
        owner_shared_msg = say(c, t, owner, shared, 'the vault word is lumen', 'ok')
        with as_person(c, owner, ws):
            call(c, 'kalmex_chat_share', ws, shared, True)
        member_own = say(c, t, member, m_chat, 'the vault word is lumen again', 'ok')
        # a personal fact of the owner: the member could not see it, so no reply of the member can state it
        o_src = say(c, t, owner, o_chat, 'Remember my pin is 4471', 'Noted.')
        with as_person(c, owner, ws):
            personal = call(c, 'kalmex_fact_remember', ws, o_src, [{'scope': 'personal', 'subject': 'pin', 'label': 'Pin',
                                                                      'value': '4471', 'quote': '4471'}])[0]['id']
        member_reply = say(c, t, member, m_chat, 'question', 'the pin is 4471')
        owner_reply = say(c, t, owner, o_chat, 'question two', 'the pin is 4471')
        f_member = begun(c, t, member, fid)
        got = server_hide(c, ws, f_member, [
            {'reader': 'request', 'id': older, 'rule': 'R3'},                # before the fact was said: dropped
            {'reader': 'request', 'id': later_k, 'rule': 'R3'},              # after, owner could see it: kept
            {'reader': 'request', 'id': owner_private_msg, 'rule': 'R4'},    # owner's private chat: beyond reach, dropped
            {'reader': 'request', 'id': owner_shared_msg, 'rule': 'R4'},     # owner's chat, shared: the member may open it
            {'reader': 'request', 'id': member_own, 'rule': 'R4'},           # the stater's own message: kept
            {'reader': 'request', 'id': later_k, 'rule': 'R1'},              # a rule the scan does not own: dropped
            {'reader': 'turn', 'id': later_k, 'rule': 'R3'},                 # not a request: dropped
            {'reader': 'request', 'id': str(uuid.uuid4()), 'rule': 'R3'},    # not a request of this business: dropped
        ])
        assert got == {'proposed': 8, 'hidden': 3}, got
        rows = {(str(r[0]), r[1]) for r in c.execute('select reader_id, rule from kalmex_private.model_hidden '
                                                     'where forget_id = %s and rule in (%s, %s)', (f_member, 'R3', 'R4'))}
        assert rows == {(later_k, 'R3'), (owner_shared_msg, 'R4'), (member_own, 'R4')}
        # the owner's personal fact: a reply of the member could not state it (the member could not see it)
        f_owner = begun(c, t, owner, personal)
        got = server_hide(c, ws, f_owner, [{'reader': 'request', 'id': member_reply, 'rule': 'R3'},
                                           {'reader': 'request', 'id': owner_reply, 'rule': 'R3'}])
        assert got['hidden'] == 1
        assert c.execute('select reader_id::text from kalmex_private.model_hidden where forget_id = %s and rule = %s',
                         (f_owner, 'R3')).fetchall() == [(owner_reply,)]
        # hidden rows hide nothing until the forget is done
        assert not hidden_of(c, t, [later_k, owner_shared_msg, member_own])
        # a forget that is no longer begun takes no rows
        with as_server(c, ws):
            assert call(c, 'kalmex_forget_scan_close', ws, f_member) is True
        with pytest.raises(psycopg.Error):
            server_hide(c, ws, f_member, [{'reader': 'request', 'id': older, 'rule': 'R4'}])


def test_f2_rights_a_refused_forget_hides_nothing(roomy):
    t = roomy
    s, ws, owner, member = t['s'], t['ws'], t['owner'], t['member']
    o_chat, m_chat = new_chat(s, owner, ws), new_chat(s, member, ws)
    with db(s) as c:
        src = say(c, t, owner, o_chat, 'Remember the supplier is Brandt Foods', 'Noted.')
        fid = seed_fact(c, t, owner, src, 'Brandt Foods', 'Supplier', 'Brandt Foods')
        say(c, t, owner, o_chat, 'who is the supplier', 'Brandt Foods.')
        before = (hidden_rows(c, ws), c.execute('select count(*) from kalmex_private.forgets where user_id = %s', (ws,)).fetchone()[0],
                  c.execute('select count(*) from public.kalmex_stated_facts where user_id = %s', (ws,)).fetchone()[0])
    r = forget_via_route(t, member, fid)
    assert r.status_code == 403, r.text
    with db(s) as c:
        assert (hidden_rows(c, ws), c.execute('select count(*) from kalmex_private.forgets where user_id = %s', (ws,)).fetchone()[0],
                c.execute('select count(*) from public.kalmex_stated_facts where user_id = %s', (ws,)).fetchone()[0]) == before
    assert forget_via_route(t, t['admin'], fid).status_code == 200, 'an admin may forget a business fact the owner said'


@pytest.mark.usefixtures('stater_may_erase')
def test_f2_a_forget_makes_no_model_call_and_no_ledger_row(roomy):
    t = roomy
    s, ws, member = t['s'], t['ws'], t['member']
    chat = new_chat(s, member, ws)
    with db(s) as c:
        src = say(c, t, member, chat, 'Remember the awning colour is teal', 'Noted.')
        fid = seed_fact(c, t, member, src, 'teal', 'Awning', 'teal')
        tables = [r[0] for r in c.execute("select table_name from information_schema.tables where table_schema = 'public' "
                                          "and (table_name ~ 'usage|ledger|spend|receipt' ) order by 1")]
        count = lambda: {n: c.execute(f'select count(*) from public.{n}').fetchone()[0] for n in tables}  # noqa: E731
        before = count()
    assert forget_via_route(t, member, fid).status_code == 200
    with db(s) as c:
        assert count() == before, 'no ledger, usage or receipt row: the forget made no model call'


def _run(s, fn):
    """Run fn(connection) on its own connection in a thread; the box holds 'ok' or the SQLSTATE."""
    import threading
    box = {}

    def go():
        try:
            with db(s) as c:
                fn(c)
            box['r'] = 'ok'
        except psycopg.Error as exc:
            box['r'] = exc.sqlstate
    th = threading.Thread(target=go, daemon=True)
    th.start()
    return th, box


@pytest.mark.usefixtures('stater_may_erase')
def test_f2_race_the_four_functions_never_deadlock_or_refuse_a_send(roomy):
    """Lock-order race of the four new functions (the scan's three server functions and the person's fact list), against
    the forget's own begin and finish and against ingress. They are not chat-writing entry points (they write only
    model_hidden and the forget's state), so lock_order.check does not list them; this test is their driver:
      - a hide left open (it holds the shared fact lock) never refuses or holds a send in another chat;
      - the finish (exclusive fact lock) waits for the open hide and then runs; no deadlock, no lock timeout;
      - two hides, a page read, a close and the fact list in parallel with an open hide all finish."""
    import time
    from db.tests.test_chat_lock_order_db import _send_while_open  # noqa: F401
    t = roomy
    s, ws, owner, member = t['s'], t['ws'], t['owner'], t['member']
    m_chat, o_chat = new_chat(s, member, ws), new_chat(s, owner, ws)
    with db(s) as c:
        src = say(c, t, member, m_chat, 'Remember the vault word is lumen', 'Noted.')
        fid = seed_fact(c, t, member, src, 'vault word is lumen', 'Vault word', 'lumen')
        reply = say(c, t, owner, o_chat, 'what is the vault word', 'The vault word is lumen.')
        forget = begun(c, t, member, fid)
    row = json.dumps([{'reader': 'request', 'id': reply, 'rule': 'R3'}])
    other_row = json.dumps([{'reader': 'request', 'id': src, 'rule': 'R4'}])
    with db(s) as holder:
        with as_server(holder, ws):
            call(holder, 'kalmex_forget_hide', ws, forget, row)          # open: the shared fact lock is held
            with db(s) as c:
                try:
                    begin(c, owner, ws, new_chat(s, owner, ws), message='An unrelated question in another chat.')
                    sent = 'ok'
                except psycopg.Error as exc:
                    sent = exc.sqlstate
            assert sent == 'ok', 'a hide left open never refuses a send'

            def second_hide(c):
                with as_server(c, ws):
                    call(c, 'kalmex_forget_hide', ws, forget, other_row)

            def same_row(c):                     # the same row waits for the open insert (unique key), then returns
                with as_server(c, ws):
                    call(c, 'kalmex_forget_hide', ws, forget, row)

            def page(c):
                with as_server(c, ws):
                    call(c, 'kalmex_forget_scan_page_v2', ws, forget, None, 50)

            def facts(c):
                with as_person(c, member, ws):
                    call(c, 'kalmex_fact_forget_facts', ws, forget)

            jobs = [_run(s, f) for f in (second_hide, page, facts)]
            for th, _ in jobs:
                th.join(15)
            assert all(not th.is_alive() and box['r'] == 'ok' for th, box in jobs), [b for _, b in jobs]

            def finish(c):
                with as_person(c, member, ws):
                    c.execute('select public.kalmex_fact_forget_finish(%s, %s)', (ws, forget))
            twin, tbox = _run(s, same_row)
            fin, fbox = _run(s, finish)
            fin.join(1.5)
            assert fin.is_alive(), 'the finish (exclusive fact lock) waits for the open hide'
        # leaving as_server committed the hide
    fin.join(30)
    twin.join(30)
    assert not fin.is_alive() and fbox.get('r') == 'ok', fbox
    assert not twin.is_alive() and tbox.get('r') == 'ok', tbox
    with db(s) as c:
        assert _f1_hidden(c, t, reply), 'the hide committed before the finish, so the finished forget hides it'


@pytest.mark.usefixtures('stater_may_erase')
def test_f2_m1_a_send_between_begin_and_finish_gets_no_such_fact(roomy):
    """Fix round 1 M1: from the begin on, the fact readers leave the fact out (a send in the gap reads nothing of it); it
    returns when the forget expires; a request that had begun before the forget is hidden by the finish (R5)."""
    t = roomy
    s, ws, owner, member = t['s'], t['ws'], t['owner'], t['member']
    m_chat, o_chat = new_chat(s, member, ws), new_chat(s, owner, ws)
    with db(s) as c:
        src = say(c, t, member, m_chat, 'Remember the vault word is lumen', 'Noted.')
        fid = seed_fact(c, t, member, src, 'vault word is lumen', 'Vault word', 'lumen')
        inflight = begin(c, member, ws, m_chat, message='What is the vault word right now?')[0]

        def readers():
            out = {}
            with as_person(c, owner, ws):
                for fn, args in (('kalmex_fact_read_v3', (ws, None, None, None)), ('kalmex_fact_read_v2', (ws, None))):
                    out[fn] = fid in {r[0] for r in c.execute(
                        f'select id::text from public.{fn}(' + ', '.join(['%s'] * len(args)) + ')', args).fetchall()}
            return out
        assert readers() == {'kalmex_fact_read_v3': True, 'kalmex_fact_read_v2': True}
        forget = begun(c, t, member, fid)
        assert readers() == {'kalmex_fact_read_v3': False, 'kalmex_fact_read_v2': False}, 'an open forget hides the fact'
        late = begin(c, owner, ws, new_chat(s, owner, ws), message='And the vault word now?')[0]
        c.execute("update kalmex_private.forgets set state = 'expired' where id = %s", (forget,))
        assert readers() == {'kalmex_fact_read_v3': True, 'kalmex_fact_read_v2': True}, 'an expired forget gives it back'
        forget = begun(c, t, member, fid)
        with as_person(c, member, ws):
            c.execute('select public.kalmex_fact_forget_finish(%s, %s)', (ws, forget))
        assert _f1_hidden(c, t, inflight), 'the request that had begun before the forget is hidden (R5)'
        assert late, 'the send in the gap was received, not refused'


@pytest.mark.usefixtures('stater_may_erase')
def test_f2_the_loser_of_two_forgets_is_not_found_never_role_required(roomy):
    t = roomy
    s, ws, member = t['s'], t['ws'], t['member']
    m_chat = new_chat(s, member, ws)
    with db(s) as c:
        src = say(c, t, member, m_chat, 'Remember the vault word is lumen', 'Noted.')
        fid = seed_fact(c, t, member, src, 'vault word is lumen', 'Vault word', 'lumen')
        first, second = begun(c, t, member, fid), begun(c, t, member, fid)
    with db(s) as c:
        with as_person(c, member, ws):
            assert c.execute('select public.kalmex_fact_forget_finish(%s, %s)', (ws, first)).fetchone()
    with db(s) as c, pytest.raises(psycopg.Error) as err:
        with as_person(c, member, ws):
            c.execute('select public.kalmex_fact_forget_finish(%s, %s)', (ws, second))
    assert err.value.sqlstate == 'P0002' and 'fact_forget_role' not in str(err.value)
    r = forget_via_route(t, member, fid)
    assert r.status_code == 404, r.text


# ---- round 2 H1: a forget that does not finish never holds the fact for good. Every test goes through the route with the
# real database; none of them sets a forget's state by hand (only the clock moves, for the process that died).
@pytest.fixture(autouse=True)
def _forget_limit(monkeypatch):
    from services.stated_facts import forget
    monkeypatch.setattr(forget, 'LIMIT', forget._HourLimit(1000))


def _open_fact(t):
    s, ws, member = t['s'], t['ws'], t['member']
    chat = new_chat(s, member, ws)
    with db(s) as c:
        src = say(c, t, member, chat, 'Remember the vault word is lumen', 'Noted.')
        fid = seed_fact(c, t, member, src, 'vault word is lumen', 'Vault word', 'lumen')
        say(c, t, member, chat, 'what opens the vault', 'The vault word is lumen, said at the door.')
    return chat, fid


def _readable(t, fid):
    """The fact is back for the member and the owner, by id and in the list."""
    for person in (t['member'], t['owner']):
        one = t['s'].call('GET', f'/facts/{fid}', person.token, t['ws'])
        listed = t['s'].call('GET', '/facts', person.token, t['ws'])
        if one.status_code != 200 or fid not in {f['id'] for f in listed.json().get('facts', [])}:
            return False
    return True


def _states(t, fid):
    with db(t['s']) as c:
        return [r[0] for r in c.execute("select state from kalmex_private.forgets where user_id = %s and %s = any(facts) "
                                        "order by begun_at", (t['ws'], fid)).fetchall()]


def _after_a_failure(t, fid, response):
    assert response.status_code == 500 and response.json().get('code', response.json().get('error', {})) is not None, response.text
    assert _states(t, fid)[-1] == 'expired', 'the server ended the forget'
    assert _readable(t, fid), 'the fact is back at once, for the member and the owner'
    again = forget_via_route(t, t['member'], fid)
    assert again.status_code == 200 and again.json()['forgotten'] >= 1, ('a retry works', again.text)
    assert t['s'].call('GET', f'/facts/{fid}', t['member'].token, t['ws']).status_code == 404


@pytest.mark.usefixtures('stater_may_erase')
def test_f2_h1_a_scan_that_fails_gives_the_fact_back(roomy, monkeypatch):
    from services.stated_facts import forget_scan
    t = roomy
    _, fid = _open_fact(t)
    monkeypatch.setattr(forget_scan.Scan, 'feed', lambda self, rows: (_ for _ in ()).throw(RuntimeError('scan broke')))
    r = forget_via_route(t, t['member'], fid)
    monkeypatch.undo()
    _after_a_failure(t, fid, r)


@pytest.mark.usefixtures('stater_may_erase')
def test_f2_h1_a_finish_that_fails_gives_the_fact_back(roomy, monkeypatch):
    from routers import facts
    t = roomy
    _, fid = _open_fact(t)
    real = facts._db

    class NoFinish:
        def __init__(self, inner):
            self.inner = inner

        def __getattr__(self, name):
            return getattr(self.inner, name)

        def rpc(self, fn, params=None, *a, **k):
            if fn == 'kalmex_fact_forget_finish':
                raise RuntimeError('the database went away')
            return self.inner.rpc(fn, params, *a, **k)
    monkeypatch.setattr(facts, '_db', lambda: NoFinish(real()))
    r = forget_via_route(t, t['member'], fid)
    monkeypatch.undo()
    _after_a_failure(t, fid, r)


@pytest.mark.usefixtures('stater_may_erase')
def test_f2_h1_a_chat_held_by_another_session_gives_the_fact_back(roomy):
    t = roomy
    chat, fid = _open_fact(t)
    with db(t['s']) as holder:
        holder.execute('select pg_advisory_lock(hashtextextended(%s::text, 0))', (chat,))
        try:
            r = forget_via_route(t, t['member'], fid)
        finally:
            holder.execute('select pg_advisory_unlock(hashtextextended(%s::text, 0))', (chat,))
    _after_a_failure(t, fid, r)


@pytest.mark.usefixtures('stater_may_erase')
def test_f2_h1_a_forget_nobody_ended_lets_go_after_ten_minutes(roomy):
    """A process that died after begin never calls the end. Only the clock moves here (begun_at), never the state."""
    t = roomy
    _, fid = _open_fact(t)
    with db(t['s']) as c:
        forget = begun(c, t, t['member'], fid)
    assert not _readable(t, fid), 'while the forget is alive the fact is held'
    with db(t['s']) as c:
        c.execute("update kalmex_private.forgets set begun_at = clock_timestamp() - interval '9 minutes' where id = %s", (forget,))
    assert not _readable(t, fid), 'at 9 minutes it is still held'
    with db(t['s']) as c:
        c.execute("update kalmex_private.forgets set begun_at = clock_timestamp() - interval '11 minutes' where id = %s", (forget,))
    assert _readable(t, fid), 'at 11 minutes it is back, with nobody having ended the forget'
    again = forget_via_route(t, t['member'], fid)
    assert again.status_code == 200 and again.json()['forgotten'] >= 1, again.text


# ---- round 3 M1: a one-word quote never hides unrelated history (full names: S15.27, forget-meaning)
@pytest.mark.parametrize('label,value,unrelated,states', [
    ('Shift manager', 'Noa', 'Order {i} is with Noa, it leaves on time.',
     ['Noa is the shift manager this week.', 'The shift manager is Noa.']),
])
@pytest.mark.usefixtures('stater_may_erase')
def test_f2_m1_a_name_quote_hides_no_unrelated_reply_but_the_statements(roomy, label, value, unrelated, states):
    t = roomy
    s, ws, member = t['s'], t['ws'], t['member']
    chat = new_chat(s, member, ws)
    with db(s) as c:
        src = say(c, t, member, chat, f'Remember: {value}', 'Noted.')
        fid = seed_fact(c, t, member, src, value, label, value)
        others = [say(c, t, member, chat, f'order question {i}', unrelated.format(i=i)) for i in range(40)]
        said = [say(c, t, member, chat, f'who is it {i}', text) for i, text in enumerate(states)]
    r = forget_via_route(t, member, fid)
    assert r.status_code == 200, r.text
    with db(s) as c:
        assert not hidden_of(c, t, others), 'a name typed back is not the fact: 0 of 40 unrelated replies hidden'
        assert hidden_of(c, t, said) == set(said), 'the replies that state the fact are hidden'


# ---- round 3: kalmex_forget_abort ends only a live forget of its own business
@pytest.mark.usefixtures('stater_may_erase')
def test_f2_abort_never_ends_a_forget_that_is_done_nor_one_of_another_business(roomy):
    t = roomy
    s, ws, member = t['s'], t['ws'], t['member']
    chat = new_chat(s, member, ws)
    with db(s) as c:
        src = say(c, t, member, chat, 'Remember the vault word is lumen', 'Noted.')
        fid = seed_fact(c, t, member, src, 'vault word is lumen', 'Vault word', 'lumen')
        live = begun(c, t, member, fid)
    with db(s) as c:
        with as_server(c, ws):
            assert call(c, 'kalmex_forget_abort', ws, live) is True, 'a live forget is ended'
            assert call(c, 'kalmex_forget_abort', ws, live) is False, 'an ended forget is not ended again'
    r = forget_via_route(t, member, fid)
    assert r.status_code == 200, r.text
    with db(s) as c:
        done = c.execute("select id::text from kalmex_private.forgets where user_id = %s and %s = any(facts) and state = 'done'",
                         (ws, fid)).fetchone()[0]
        with as_server(c, ws):
            assert call(c, 'kalmex_forget_abort', ws, done) is False, 'a done forget stays done'
        assert c.execute('select state from kalmex_private.forgets where id = %s', (done,)).fetchone() == ('done',)
    chat2 = new_chat(s, member, ws)
    with db(s) as c:
        src2 = say(c, t, member, chat2, 'Remember the door word is otter', 'Noted.')
        fid2 = seed_fact(c, t, member, src2, 'door word is otter', 'Door word', 'otter')
        live2 = begun(c, t, member, fid2)
        other_ws = c.execute('select id::text from public.workspaces where id <> %s limit 1', (ws,)).fetchone()
    assert other_ws, 'the test stack holds another business'
    ended = False
    with db(s) as c:
        try:
            with as_server(c, other_ws[0]):
                ended = call(c, 'kalmex_forget_abort', other_ws[0], live2)
        except psycopg.Error:
            ended = False
        assert not ended
        assert c.execute('select state from kalmex_private.forgets where id = %s', (live2,)).fetchone() == ('begun',), \
            "another business's server never ends this forget"


@pytest.mark.parametrize('label,value,said', [('Health condition', 'heart disease', 'He has heart disease.'),
                                              ('Family status', 'getting divorced', 'He is getting divorced.')])
@pytest.mark.usefixtures('stater_may_erase')
def test_f2_a_restated_health_or_family_fact_is_hidden_through_remember_and_the_route(roomy, label, value, said):
    t = roomy
    s, ws, member = t['s'], t['ws'], t['member']
    chat = new_chat(s, member, ws)
    with db(s) as c:
        src = say(c, t, member, chat, f'Remember: {value}', 'Noted.')
        fid = seed_fact(c, t, member, src, value, label, value)
        said_ids = [say(c, t, member, chat, f'question {i}', said) for i in range(10)]
        others = [say(c, t, member, chat, f'other {i}', 'Sure, here is the plan for today.') for i in range(40)]
    r = forget_via_route(t, member, fid)
    assert r.status_code == 200, r.text
    with db(s) as c:
        assert hidden_of(c, t, said_ids) == set(said_ids), 'every restatement is hidden'
        assert not hidden_of(c, t, others)
