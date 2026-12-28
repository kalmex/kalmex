"""S18 - B5, piece P3a, fix round 1 on the database, with the test
site's grants (the `team` of test_b5_p3a_db.py).

  K1  every call shape of the live release (core-dev 7abaddcf: the legacy writer under B4's request lease, B3's begin
      and answer, the 3-argument writer functions) answers exactly as on core-dev (the checker's R3 table); a trip
      while B4's request lease of a legacy writer serves is `alive` and takes nothing
  K2  a person's token (the owner's or a member's) cannot call the trip at all; the server role's trip refuses a cap or
      a model outside the routing data, a person who is not the chat's author or not a member, and a call id that
      names another business's ledger row; the month cap is the business's or the database's own
  S3  a released trip's request is not failed by B4's sweep before the outbox replay, which takes it over
  S4  B4's sweep's order (the request row, then the chat) against a leased commit (the chat, then the row): the
      deadlock is answered, the role's commit is sent again and stands once; no write is lost
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid

import psycopg
import pytest

from db.tests.test_b5_p3a_db import _as, as_server, lapse, refused, team, trip  # noqa: F401
from db.tests.test_request_record import as_person, call, db, new_chat


def _begin(c, t, cid, message, origin=None, ref=None, rid=None):
    rid = rid or str(uuid.uuid4())
    with as_person(c, t['owner'], t['ws']):
        return rid, call(c, 'kalmex_request_begin', t['ws'], cid, rid, message, origin, ref)


def _b4_lease(c, ws, rid):
    with c.transaction():
        return call(c, 'kalmex_lease_take', ws, 'request', rid, 'writer', 'legacy-process')


# ------------------------------------------------------------------ K1: the live release's calls (the checker's R3)

def test_k1_the_live_releases_call_shapes_answer_as_on_core_dev(team):
    """Every row of VERIFY.md R3 point 2, with the answer core-dev gives: the old bodies are B3's, untouched."""
    t = team
    ws, owner = t['ws'], t['owner']
    with db(t['s']) as c:
        cid = new_chat(t['s'], owner, ws)
        rid, got = _begin(c, t, cid, 'Hello under a lease')
        assert (got['state'], got['writer']) == ('received', 'yours')
        _b4_lease(c, ws, rid)
        assert _as(c, t, 'kalmex_request_live', ws, rid, 'answer', 'Hel', 'conversation')['saved'] is True
        assert _as(c, t, 'kalmex_request_outcome', ws, rid, {
            'outcome': 'answer', 'routing': {'conversation': None, 'served_by': 'm', 'reason': 'old_runtime'},
            'turn_metrics': {}, 'answer': {'text': 'Hello there', 'option': 'm', 'links': []}})['state'] == 'answered'
        rid2, _ = _begin(c, t, cid, 'Fail under a lease')
        _b4_lease(c, ws, rid2)
        assert _as(c, t, 'kalmex_request_fail', ws, rid2, {'code': 'failed', 'plain_key': 'failed', 'text': 'x',
                                                           'turn_metrics': {}})['state'] == 'failed'
        rid3, _ = _begin(c, t, cid, 'Answer under a lease')
        _b4_lease(c, ws, rid3)
        assert _as(c, t, 'kalmex_request_answer', ws, rid3, {'kind': 'answer', 'text': 'Direct answer'})['state'] \
            == 'answered'
        rid4, _ = _begin(c, t, cid, 'Hello without a lease')
        assert _as(c, t, 'kalmex_request_outcome', ws, rid4, {'outcome': 'answer', 'answer': {'text': 'Hi'}})['state'] \
            == 'answered'
        cid2 = new_chat(t['s'], owner, ws)
        states = []
        for i in range(4):                        # the legacy writer's fourth delegate in one chat: B3 has no limit
            r, _ = _begin(c, t, cid2, f'Research {i}')
            states.append(_as(c, t, 'kalmex_request_outcome', ws, r, {
                'outcome': 'delegate', 'ack': 'On it.', 'routing': {'reason': 'old_runtime'}, 'turn_metrics': {},
                'work': {'id': str(uuid.uuid4()), 'kind': 'long', 'executor': 'inline', 'title': f'Research {i}',
                         'brief': 'b', 'plan': {'legacy_context': {}}}})['state'])
        assert states == ['working'] * 4
        rid5, _ = _begin(c, t, cid, 'Plain question')
        _as(c, t, 'kalmex_request_outcome', ws, rid5, {'outcome': 'answer', 'answer': {'text': 'Plain answer'}})
        assert _begin(c, t, cid, 'tap', 'form', rid5)[1]['state'] == 'received'       # B3: any request of the chat
        rid6, _ = _begin(c, t, cid, 'Ask me')
        _as(c, t, 'kalmex_request_outcome', ws, rid6, {'outcome': 'ask', 'answer': {
            'text': 'Who?', 'form': {'form_id': rid6, 'title': 'Who', 'fields': []}}})
        assert _begin(c, t, cid, 'tap one', 'form', rid6)[1]['state'] == 'received'
        assert _begin(c, t, cid, 'tap two', 'form', rid6)[1]['state'] == 'received'     # B3: a second tap too


@pytest.mark.needs_source('supabase/migrations/20261114120000_request_record.sql')
def test_k1_b3s_functions_are_core_devs_bodies(team):
    """The five old signatures have exactly one body each, the one of 20261114120000_request_record.sql (no later
    migration replaced it), and no old body reads the role's lease table."""
    with db(team['s']) as c:
        rows = c.execute("""select p.proname, pg_get_function_identity_arguments(p.oid), p.prosrc
                            from pg_proc p join pg_namespace n on n.oid = p.pronamespace
                            where n.nspname = 'kalmex_private' and p.proname in ('kalmex_request_begin',
                              'kalmex_request_answer', 'kalmex_request_outcome', 'kalmex_request_fail',
                              'kalmex_request_live')""").fetchall()
    from pathlib import Path
    b3 = (Path(__file__).resolve().parents[2] / 'supabase' / 'migrations' / '20261114120000_request_record.sql') \
        .read_text(encoding='utf-8')
    # round 4: kalmex_request_begin's body is now the one of 20261118121200 (its request and the
    # origin request locked before the chat's lock, the ruled change); the other four are still B3's
    r4 = (Path(__file__).resolve().parents[2] / 'supabase' / 'migrations' / '20261118121200_chat_lock_order_live.sql')         .read_text(encoding='utf-8')
    stamp = (Path(__file__).resolve().parents[2] / 'supabase' / 'migrations' / '20261123130000_answer_stamp.sql')         .read_text(encoding='utf-8')
    old = {(n, a): src for n, a, src in rows if 'p_lease' not in a}
    assert len(old) == 5, sorted(old)
    for (name, _), src in old.items():
        assert 'front_leases' not in src and 'chat_limits' not in src, name
        # S18 - TRUTH-SCOPE fix round 1 (20261123130000): kalmex_request_answer's body is now that file's (it refuses
        # a work answer from its caller, ruling S1); the others as before
        home = r4 if name == 'kalmex_request_begin' else stamp if name == 'kalmex_request_answer' else b3
        assert ' '.join(src.split())[:400] in ' '.join(home.split()), name


def test_k1_a_trip_while_a_legacy_writer_holds_b4s_lease_is_alive(team):
    t = team
    with db(t['s']) as c:
        cid = new_chat(t['s'], t['owner'], t['ws'])
        rid, _ = _begin(c, t, cid, 'Hello')
        _b4_lease(c, t['ws'], rid)
        got, body = trip(c, t, cid, rid, message='Hello')
        assert (got['writer'], got['lease'], got['reserved']) == ('alive', None, None)
        assert c.execute('select count(*) from public.kalmex_usage_ledger where id = %s',
                         (body['call_id'],)).fetchone()[0] == 0


# ------------------------------------------------------------------ K2: the server role only, and the server's data

def test_k2_a_persons_token_can_call_no_trip(team):
    """The checker's O14 probe: with the owner's or a member's own token the trip is not callable at all, through SQL
    and through the data API; nothing is reserved."""
    t = team
    s, ws = t['s'], t['ws']
    cid = new_chat(s, t['member'], ws)
    with db(s) as c:
        before = c.execute('select count(*) from public.kalmex_usage_ledger where user_id = %s', (ws,)).fetchone()[0]
        for who in (t['owner'], t['member']):
            def go(who=who):
                with as_person(c, who, ws):
                    call(c, 'kalmex_front_begin', ws, cid, str(uuid.uuid4()), 'hello', None, None,
                         {'call_id': str(uuid.uuid4()), 'usd': 5.0, 'model': 'claude-sonnet-5-5'}, 'h',
                         str(who.user_id), 100000)
            assert refused(go)[0] == '42501'
        import httpx
        r = httpx.post(f'{s.stack.url}/rest/v1/rpc/kalmex_front_begin', timeout=30, headers={
            'apikey': s.stack.anon_key, 'Content-Type': 'application/json', 'Authorization': f"Bearer {t['member'].token}",
            'X-Kalmex-Workspace': ws}, content=json.dumps({
                'p_user': ws, 'p_conversation': cid, 'p_request': str(uuid.uuid4()), 'p_message': 'hello',
                'p_origin': 'person', 'p_origin_ref': None, 'p_call': {'call_id': str(uuid.uuid4()), 'usd': 5.0,
                                                                       'model': 'claude-sonnet-5-5', 'cap': 100000},
                'p_holder': 'h', 'p_person': str(t['member'].user_id), 'p_default_cap': 100000}))
        assert r.status_code in (401, 403, 404) and 'permission denied' in r.text, (r.status_code, r.text[:200])
        after = c.execute('select count(*) from public.kalmex_usage_ledger where user_id = %s', (ws,)).fetchone()[0]
        assert after == before


@pytest.mark.parametrize('bad', ['cap', 'free_model', 'other_key', 'other_business_ledger_id', 'not_author',
                                 'not_member'])
def test_k2_the_server_trip_takes_nothing_from_its_caller(team, bad):
    t = team
    s, ws = t['s'], t['ws']
    rid = str(uuid.uuid4())
    with db(s) as c:
        cid = new_chat(s, t['owner'], ws)
        body = {'call_id': str(uuid.uuid4()), 'usd': 0.5, 'model': 'claude-sonnet-5-5'}
        person = str(t['owner'].user_id)
        if bad == 'cap':
            body['cap'] = 100000
        elif bad == 'free_model':
            body['model'] = 'attacker-chosen-model'
        elif bad == 'other_key':
            body['default_cap'] = 100000
        elif bad == 'other_business_ledger_id':
            c.execute("insert into public.kalmex_usage_ledger (id, user_id, provider, model, feature, build, estimate_usd, "
                      "input_estimate_usd) values (%s, %s, 'anthropic', 'm', 'conversation', 'x', 0.01, 0.01)",
                      (body['call_id'], t['other_ws']))
        elif bad == 'not_author':
            person = str(t['member'].user_id)
        else:                                       # the chat's author who left the business
            cid = new_chat(s, t['member'], ws)
            person = str(t['member'].user_id)
            c.execute('delete from public.workspace_members where workspace_id = %s and user_id = %s',
                      (ws, t['member'].user_id))

        def go():
            with as_server(c, ws):
                call(c, 'kalmex_front_begin', ws, cid, rid, 'Hello', None, None, body, 'h', person, 150)
        try:
            got = refused(go)
        finally:
            if bad == 'not_member':
                c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                          (ws, t['member'].user_id, 'member'))
        assert got and got[0] == ('22023' if bad in ('cap', 'free_model', 'other_key') else '42501'), (bad, got)
        assert c.execute('select count(*) from public.kalmex_requests where id = %s', (rid,)).fetchone()[0] == 0
        if bad == 'other_business_ledger_id':
            row = c.execute('select user_id, status from public.kalmex_usage_ledger where id = %s',
                            (body['call_id'],)).fetchone()
            assert (str(row[0]), row[1]) == (t['other_ws'], 'reserved')


@pytest.mark.parametrize('default_cap', [None, 0, -1, 'NaN', 'Infinity'])
def test_k2_a_missing_or_unusable_default_cap_is_refused(team, default_cap):
    """The orchestrator's decision of 18 Nov: the server names its default month cap; nothing is begun or reserved
    without a positive, finite one."""
    t = team
    rid = str(uuid.uuid4())
    with db(t['s']) as c:
        cid = new_chat(t['s'], t['owner'], t['ws'])
        got = refused(lambda: trip(c, t, cid, rid, default_cap=default_cap))
        assert got and got[0] == '22023', got
        assert c.execute('select count(*) from public.kalmex_requests where id = %s', (rid,)).fetchone()[0] == 0


def test_k2_the_month_cap_is_the_business_row_else_the_servers_default(team):
    """With no cap row of the business, the trip's cap is the server's default argument; a business's own cap row
    wins over it. No field of the call takes part."""
    t = team
    with db(t['s']) as c:
        cid = new_chat(t['s'], t['owner'], t['ws'])
        got, _ = trip(c, t, cid, str(uuid.uuid4()), usd=0.5, default_cap=0.01)
        assert (got['writer'], got['reserved'], got['refusal']) == ('yours', False, 'month_budget')
        c.execute('insert into public.kalmex_spend_caps (user_id, monthly_cap_usd) values (%s, 1000) '
                  'on conflict (user_id) do update set monthly_cap_usd = 1000', (t['ws'],))
        try:
            got, _ = trip(c, t, cid, str(uuid.uuid4()), usd=0.5, default_cap=0.01)
        finally:
            c.execute('delete from public.kalmex_spend_caps where user_id = %s', (t['ws'],))
        assert (got['writer'], got['reserved']) == ('yours', True)
        settings = c.execute('select trip_ceiling_usd, models from kalmex_private.front_settings').fetchone()
        assert 'default_cap_usd' not in [r[0] for r in c.execute(
            "select column_name from information_schema.columns where table_schema = 'kalmex_private' "
            "and table_name = 'front_settings'").fetchall()]
    from pathlib import Path
    models = json.loads((Path(__file__).resolve().parents[2] / 'backend' / 'services' / 'brain' / 'data' / 'models.json')
                        .read_text(encoding='utf-8'))['conversation']
    assert float(settings[0]) == 5.0
    # S10 - MODEL-SELECTOR-M2: the file holds no conversation model any more; Kalmex's recommendation (what a business
    # that chose nothing answers on) must be a model the trip accepts (no backup model since S10 - MODEL-SELECTOR-M5)
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
    from services.ai import catalog
    assert catalog.recommended('conversation')[0] in settings[1] and 'backup' not in models


# ------------------------------------------------------------------ S3: release, sweep, replay

def test_s3_a_released_trip_is_not_failed_by_the_sweep_before_the_replay(team):
    """The checker's N11 (attack 104): the route gave up on its trip (the holder released); B4's sweep runs; the
    request is still received; the outbox's replay with a new holder takes it over and its writer starts."""
    t = team
    with db(t['s']) as c:
        cid = new_chat(t['s'], t['owner'], t['ws'])
        rid = str(uuid.uuid4())
        got, _ = trip(c, t, cid, rid, holder='gave-up')
        assert got['writer'] == 'yours'
        _as(c, t, 'kalmex_front_release', t['ws'], cid, rid, 'gave-up')
        c.execute('select public.kalmex_work_sweep()')
        assert c.execute('select state from public.kalmex_requests where id = %s', (rid,)).fetchone()[0] == 'received'
        again, _ = trip(c, t, cid, rid, holder='the-replay')
        assert (again['writer'], again['generation']) == ('yours', 2)
        late, _ = trip(c, t, cid, rid, holder='gave-up')
        assert late['writer'] == 'released'


# ------------------------------------------------------------------ S4: the sweep's lock order never loses a write

class _Refused(Exception):
    def __init__(self, exc: psycopg.Error):
        self.code, self.hint = exc.sqlstate or '', getattr(exc.diag, 'message_hint', '') or ''
        self.message, self.details = str(exc).splitlines()[0], ''
        super().__init__(self.message)


class PgRecord:
    """The leased writer calls over one connection as the person (the record the role writes through)."""

    def __init__(self, t, cid):
        self.t, self.cid, self.workspace_id = t, cid, t['ws']
        self.conn = db(t['s'])

    def outcome(self, rid, body, lease=None):
        from services.brain.record import refusal
        try:
            with as_person(self.conn, self.t['owner'], self.t['ws']):
                return call(self.conn, 'kalmex_request_outcome', self.t['ws'], rid, body, lease)
        except psycopg.Error as exc:
            raise refusal(_Refused(exc)) from None


@pytest.mark.parametrize('victim', ['the_commit', 'the_sweep'])
def test_s4_the_sweeps_lock_order_against_a_leased_commit_loses_no_write(team, victim):
    """The checker's N12: a transaction in the sweep's order (the request row, then the chat's lock) and the role's
    leased commit. Before round 4 they deadlocked (the commit took the chat's lock first); under C-LAST (CONTRACT
    18.107) the commit locks the row first, so neither is ended, and the role's commit stands exactly once."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
    t = team
    cid = new_chat(t['s'], t['owner'], t['ws'])
    rid = str(uuid.uuid4())
    with db(t['s']) as c:
        lease = trip(c, t, cid, rid, usd=None)[0]['lease']
    rec = PgRecord(t, cid)
    sweep_side, row_locked = {}, threading.Event()
    in_commit = threading.Event()

    def sweep_order():
        with db(t['s']) as s2:
            try:
                with s2.transaction():
                    if victim == 'the_sweep':      # it looks for the deadlock first, so it is the one ended
                        s2.execute("set local deadlock_timeout = '200ms'")
                    s2.execute('select 1 from public.kalmex_requests where id = %s for update', (rid,))
                    row_locked.set()
                    in_commit.wait(10)
                    time.sleep(0.5)                    # the commit holds the chat's lock and waits for the row
                    s2.execute('select pg_advisory_xact_lock(hashtextextended(%s, 0))', (cid,))
                sweep_side['ended'] = 'committed'
            except psycopg.errors.DeadlockDetected:
                sweep_side['ended'] = 'deadlock'
    th = threading.Thread(target=sweep_order)
    th.start()
    assert row_locked.wait(10)
    real = rec.outcome

    def outcome(*a, **k):
        in_commit.set()
        return real(*a, **k)
    rec.outcome = outcome
    got = rec.outcome(rid, {'outcome': 'answer', 'basis': 'chat', 'answer': {'text': 'The one answer.'}}, lease)
    th.join(15)
    with db(t['s']) as c:
        answers = c.execute('select text from public.kalmex_request_answers where request_id = %s', (rid,)).fetchall()
        state = c.execute('select state from public.kalmex_requests where id = %s', (rid,)).fetchone()[0]
    rec.conn.close()
    # CONTRACT 18.107 (C-LAST): the leased commit locks the request before the chat's lock, so it waits for the row
    # holder outside the chat's lock; the two never deadlock any more, whichever would have been ended
    assert sweep_side.get('ended') == 'committed', sweep_side
    assert (got or {}).get('state') == 'answered' and state == 'answered', (got, state)
    assert answers == [('The one answer.',)]
