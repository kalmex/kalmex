"""The tables that the database itself holds, on a database
built with every migration.

  trip     the one begin trip (the server role, for the chat's author): begin, the role's lease and
           the first call's reservation in one transaction; the same holder gets the same lease, another holder
           `alive`, a released holder nothing; the month refusal keeps the begin and the lease; the amount is capped and
           the trip says what its row holds; a busy chat stores nothing
  lease    every cell of the lease table on the leased live, outcome and fail: the current token (a lapsed lease nobody
           took is re-taken), an old token (refused 55000 hint lease, nothing changed), a request with no front lease;
           no token is the older signature (an answer, live words, a fail without a lease)
  answer   the direct answer is refused beside the role; the role's commit is the one answer
  outcome  answer, ask, cannot and control are the four outcomes; any other word (delegate too) is refused, nothing stored
  stale    the stale rule fails a silent request; the role's beat keeps its writer alive
  form     a form is answered once (a second tap is 23505 hint one answer); the same id replays
  key      the live words carry the attempt the writer names and the generation of its lease, the database's
  routing  routing only gains keys
  rights   another business's or another member's chat: refused before anything is written
"""
from __future__ import annotations

import uuid

import psycopg
import pytest

from db.tests.test_request_record import as_person, as_server, call, db, new_chat


@pytest.fixture(scope='module')
def team(app_stack):
    s = app_stack
    owner, ws = s.owner_with_workspace('Conversation business')
    member = s.sign_up()
    other_owner, other_ws = s.owner_with_workspace('Other conversation business')
    with db(s) as c:
        c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                  (ws, member.user_id, 'member'))
    return {'s': s, 'ws': ws, 'owner': owner, 'member': member, 'other': other_owner, 'other_ws': other_ws}


def trip(c, t, cid, rid, *, holder='h1', usd=0.02, call_id=None, message='Hello', origin=None, origin_ref=None,
         person=None, default_cap=150):
    """The trip as the route sends it: the server role, naming the signed-in person."""
    body = {'call_id': call_id or str(uuid.uuid4()), 'usd': usd, 'model': 'claude-sonnet-5-5'} if usd is not None else None
    with as_server(c, t['ws']):
        return call(c, 'kalmex_front_begin', t['ws'], cid, rid, message, origin, origin_ref, body, holder,
                    str((person or t['owner']).user_id), None if default_cap is None else str(default_cap)), body


def lapse(c, rid):
    c.execute("update kalmex_private.front_leases set until = now() - interval '1 minute' where request_id = %s",
              (rid,))


def ledger_row(c, call_id):
    return c.execute('select estimate_usd, build, feature, settled_at from public.kalmex_usage_ledger where id = %s',
                     (call_id,)).fetchone()


def refused(fn):
    try:
        fn()
    except psycopg.Error as exc:
        return exc.sqlstate, getattr(exc.diag, 'message_hint', None)
    return None


@pytest.mark.parametrize('cell', ['new', 'same_holder_again', 'other_holder_while_alive', 'after_lapse',
                                  'released_holder', 'cap', 'busy', 'month_refusal'])
def test_trip_table(team, cell):
    t = team
    cid = new_chat(t['s'], t['owner'], t['ws'])
    rid = str(uuid.uuid4())
    with db(t['s']) as c:
        if cell == 'busy':
            for _ in range(4):
                trip(c, t, cid, str(uuid.uuid4()))
            got = refused(lambda: trip(c, t, cid, rid))
            assert got and got[0] == '53400'
            assert c.execute('select count(*) from public.kalmex_requests where id = %s', (rid,)).fetchone()[0] == 0
            return
        if cell == 'released_holder':
            with as_person(c, t['owner'], t['ws']):
                call(c, 'kalmex_front_release', t['ws'], cid, rid, 'late-holder')
            got, _ = trip(c, t, cid, rid, holder='late-holder')
            assert got['writer'] == 'released' and got['lease'] is None and got['reserved'] is None
            return
        if cell == 'month_refusal':
            c.execute('insert into public.kalmex_spend_caps (user_id, monthly_cap_usd) values (%s, 0.01) '
                      'on conflict (user_id) do update set monthly_cap_usd = 0.01', (t['ws'],))
            try:
                got, body = trip(c, t, cid, rid, usd=0.5)
            finally:
                c.execute('delete from public.kalmex_spend_caps where user_id = %s', (t['ws'],))
            assert (got['writer'], got['reserved'], got['refusal']) == ('yours', False, 'month_budget') and got['lease']
            assert ledger_row(c, body['call_id']) is None
            return
        got, body = trip(c, t, cid, rid, usd=1000.0 if cell == 'cap' else 0.02)
        lease = got['lease']
        if cell == 'new':
            assert (got['writer'], got['generation'], got['reserved']) == ('yours', 1, True) and lease
            row = ledger_row(c, body['call_id'])
            assert row and row[1] == f'turn:{rid}' and row[2] == 'conversation' and row[3] is None
        elif cell == 'cap':
            assert float(ledger_row(c, body['call_id'])[0]) == 5.0 and float(got['reserved_usd']) == 5.0
        elif cell == 'same_holder_again':
            again, _ = trip(c, t, cid, rid, call_id=body['call_id'])
            assert (again['writer'], again['lease'], again['generation']) == ('yours', lease, 1)
            assert c.execute('select count(*) from public.kalmex_usage_ledger where build = %s',
                             (f'turn:{rid}',)).fetchone()[0] == 1
        elif cell == 'other_holder_while_alive':
            other, _ = trip(c, t, cid, rid, holder='h2')
            assert (other['writer'], other['lease'], other['reserved']) == ('alive', None, None)
        elif cell == 'after_lapse':
            lapse(c, rid)
            other, _ = trip(c, t, cid, rid, holder='h2')
            assert (other['writer'], other['generation']) == ('yours', 2) and other['lease'] != lease


@pytest.mark.parametrize('fn', ['kalmex_request_live', 'answer', 'kalmex_request_fail'])
@pytest.mark.parametrize('lease_state', ['alive', 'lapsed_free', 'taken_by_other', 'no_row'])
@pytest.mark.parametrize('token', ['current', 'old', 'none'])
def test_lease_table(team, fn, lease_state, token):
    t = team
    cid = new_chat(t['s'], t['owner'], t['ws'])
    rid = str(uuid.uuid4())
    with db(t['s']) as c:
        if lease_state == 'no_row':
            with as_person(c, t['owner'], t['ws']):
                call(c, 'kalmex_request_begin', t['ws'], cid, rid, 'Hello', None, None)
            current = old = str(uuid.uuid4())
        else:
            current = old = trip(c, t, cid, rid, usd=None)[0]['lease']
            if lease_state == 'lapsed_free':
                lapse(c, rid)
            if lease_state == 'taken_by_other':
                lapse(c, rid)
                current = trip(c, t, cid, rid, usd=None, holder='other')[0]['lease']
        given = {'current': current, 'old': old if lease_state == 'taken_by_other' else str(uuid.uuid4()),
                 'none': None}[token]
        # no token: the old signature, which asks no lease; on a request the role holds it is
        # refused at the write of words or an outcome, a fail stays open
        allowed = (token == 'none' and (lease_state == 'no_row' or fn == 'kalmex_request_fail')) or (lease_state != 'no_row' and token == 'current')
        before = c.execute('select state, live_text, outcome from public.kalmex_requests where id = %s', (rid,)).fetchone()
        lease = () if given is None else (given,)
        if fn == 'answer':              # the leased commit, or without a lease the older answer
            fn = 'kalmex_request_outcome_v4' if lease else 'kalmex_request_answer'
        args = {'kalmex_request_live': (t['ws'], rid, 'answer', 'Words.', 'conversation', *lease, *((1,) if lease else ())),
                'kalmex_request_outcome_v4': (t['ws'], rid, {'outcome': 'answer', 'answer': {'text': 'Words.'}}, *lease),
                'kalmex_request_answer': (t['ws'], rid, {'kind': 'answer', 'text': 'Words.'}),
                'kalmex_request_fail': (t['ws'], rid, {'code': 'front_timeout'}, *lease)}[fn]

        def go():
            with c.transaction(), as_person(c, t['owner'], t['ws']):
                call(c, fn, *args)
        got = refused(go)
        if allowed:
            assert got is None, got
        else:
            assert got == ('55000', 'lease'), got
            assert c.execute('select state, live_text, outcome from public.kalmex_requests where id = %s',
                             (rid,)).fetchone() == before


def test_direct_answer_is_refused_beside_the_role_and_the_key_is_the_databases(team):
    """The older answer function is refused on a request the role
    holds (55000 lease); the role's leased commit is the one answer. The live key is the attempt the writer names and
    its lease's generation."""
    t = team
    cid = new_chat(t['s'], t['owner'], t['ws'])
    rid, other = str(uuid.uuid4()), str(uuid.uuid4())
    with db(t['s']) as c:
        got = trip(c, t, cid, rid, usd=None)[0]
        _as(c, t, 'kalmex_request_live', t['ws'], rid, 'answer', 'Words so far.', 'conversation', got['lease'], 2)
        row = c.execute('select live_attempt, live_generation from public.kalmex_requests where id = %s',
                        (rid,)).fetchone()
        assert row == (2, got['generation'])
        # an older attempt of the same generation never comes back; an empty text is the drop of its key
        assert _as(c, t, 'kalmex_request_live', t['ws'], rid, 'answer', 'Old words.', 'conversation', got['lease'],
                   1)['saved'] is False
        assert _as(c, t, 'kalmex_request_live', t['ws'], rid, 'answer', '', 'conversation', got['lease'], 2)['saved']
        assert c.execute('select live_text, live_attempt from public.kalmex_requests where id = %s',
                         (rid,)).fetchone() == ('', 2)
        lease = trip(c, t, cid, other, usd=None)[0]['lease']
        assert refused(lambda: _as(c, t, 'kalmex_request_answer', t['ws'], other, {
            'kind': 'answer', 'text': 'Words.', 'written_by': 'conversation'})) == ('55000', 'lease')
        assert _as(c, t, 'kalmex_request_outcome_v4', t['ws'], other, {
            'outcome': 'answer', 'answer': {'text': 'Other words.'}}, lease)['state'] == 'answered'


def _as(c, t, fn, *args, person=None):
    with c.transaction(), as_person(c, person or t['owner'], t['ws']):
        return call(c, fn, *args)


def test_stale_rule_is_b3s_and_the_beat_keeps_a_writer_alive(team):
    t = team
    cid = new_chat(t['s'], t['owner'], t['ws'])
    alive, gone = str(uuid.uuid4()), str(uuid.uuid4())
    with db(t['s']) as c:
        lease = trip(c, t, cid, alive, usd=None)[0]['lease']
        trip(c, t, cid, gone, usd=None)
        c.execute("update public.kalmex_requests set writer_at = now() - interval '1 minute', live_at = null "
                  "where id in (%s, %s)", (alive, gone))
        lapse(c, gone)
        assert _as(c, t, 'kalmex_front_beat', t['ws'], alive, lease, False)['state'] == 'received'
        trip(c, t, cid, str(uuid.uuid4()))
        states = dict(c.execute('select id::text, state from public.kalmex_requests where id in (%s, %s)',
                                (alive, gone)).fetchall())
        assert states == {alive: 'received', gone: 'failed'}


def test_the_outcomes_are_three_and_no_other(team):
    t = team
    cid = new_chat(t['s'], t['owner'], t['ws'])
    with db(t['s']) as c:
        rid = str(uuid.uuid4())
        lease = trip(c, t, cid, rid, usd=None)[0]['lease']
        for outcome in ('delegate', 'control', 'work', '', None):
            got = refused(lambda: _as(c, t, 'kalmex_request_outcome_v4', t['ws'], rid, {
                'outcome': outcome, 'answer': {'text': 'On it.'}}, lease))
            assert got and got[0] == '22023', (outcome, got)
        assert c.execute('select state, outcome from public.kalmex_requests where id = %s', (rid,)).fetchone() == (
            'received', None)
        for outcome in ('answer', 'ask', 'cannot'):
            rid = str(uuid.uuid4())
            lease = trip(c, t, cid, rid, usd=None)[0]['lease']
            assert _as(c, t, 'kalmex_request_outcome_v4', t['ws'], rid, {'outcome': outcome, 'answer': {'text': 'Words.'}},
                       lease)['state'] == 'answered'
            assert c.execute('select q.outcome, a.kind, a.text from public.kalmex_requests q join public.kalmex_request_answers a '
                             'on a.request_id = q.id where q.id = %s', (rid,)).fetchone() == (outcome, outcome, 'Words.')


def test_routing_only_gains(team):
    t = team
    cid, rid = new_chat(t['s'], t['owner'], t['ws']), str(uuid.uuid4())
    with db(t['s']) as c:
        lease = trip(c, t, cid, rid, usd=None)[0]['lease']
        _as(c, t, 'kalmex_request_outcome_v4', t['ws'], rid, {'outcome': 'answer', 'answer': {'text': 'Not now.'},
                                                              'routing': {'reason': 'conversation_fixed'}}, lease)
        assert refused(lambda: _as(c, t, 'kalmex_request_routing_add', t['ws'], rid, {'reason': 'fallback'})) == (
            '55000', 'routing')
        _as(c, t, 'kalmex_request_routing_add', t['ws'], rid, {'measured': True})
        routing = c.execute('select routing from public.kalmex_requests where id = %s', (rid,)).fetchone()[0]
        assert routing == {'reason': 'conversation_fixed', 'measured': True}


def test_rights_another_member_or_business_is_refused(team):
    t = team
    cid = new_chat(t['s'], t['owner'], t['ws'])
    rid = str(uuid.uuid4())
    with db(t['s']) as c:
        got = refused(lambda: trip(c, t, cid, rid, person=t['member']))       # a member who is not the chat's author
        assert got and got[0] == '42501', got
        other = {**t, 'ws': t['other_ws']}
        got = refused(lambda: trip(c, other, cid, rid, person=t['other']))
        assert got and got[0] == '42501', got
        got = refused(lambda: trip(c, t, cid, rid, person=t['other']))        # the author of nothing here, no member
        assert got and got[0] == '42501', got
        assert c.execute('select count(*) from public.kalmex_requests where id = %s', (rid,)).fetchone()[0] == 0
