"""S18 - B5-P3B-2 on the database (checks/b5-p3b-design/ACCEPTANCE.md section 2, [2] rows; CONTRACT 18.82 L2).

A database built with every migration in the real order and the test site's grants. Fakes only: the real database
functions called as the server or as a person; no provider, no model, no network. Lease tokens are never printed.

  33  the tap is born whole: a fault at the answer write inside kalmex_front_tap leaves no stop flag and no answer; a
      tap that lands writes its stop and its control answer in one transaction (one xmin)
  34  a failed tap opens its form again (the role's leased fail, B3's stale rule): a new tap begins and acts once; a
      third tap while one stands, and a tap after an answered tap, are one answer (23505)
  35  refusals: another chat's form, a choice out of range (the plain line, nothing done), a seventh word key, another
      person's tap; 200 races of a tap against the person's Stop and against the B5 sweep: no 40P01, one stop
  L2  the private helpers (request_auto_ok, front_form_open, the private tap) are callable by no API role; the tap's
      public guard by the person and the server only
"""
from __future__ import annotations

import threading
import uuid

import psycopg
import pytest

from db.tests.test_b5_p3a_db import _as, lapse, refused, trip
from db.tests.test_b5_p5_merge_db import age, role_item, role_request, t5  # noqa: F401
from db.tests.test_request_record import call, db, new_chat, team  # noqa: F401

WORDS = {'stopping': 'Stopping it now.', 'stopped': 'Stopped.', 'already_finished': 'It had already finished.',
         'steered': 'Noted for the work.', 'out_of_range': 'That choice is no longer there.', 'later': 'Fine, later.'}


def ask_with_form(c, t, cid, wid, *, purpose='confirm', options=('Stop it',), action='stop', extra=None):
    """A code-built ask of the role in chat `cid` naming work item `wid` (its id is the form's id)."""
    rid, lease, _, _ = role_request(c, t, cid=cid)
    form = {'form_id': rid, 'title': 'Confirm', 'for_tool': None, 'purpose': purpose, 'action': action,
            'work_item_id': wid if purpose == 'confirm' else None,
            'fields': [{'key': 'choice', 'kind': 'choice', 'required': True, 'options': list(options)}]}
    if purpose != 'confirm':
        form['work_item_ids'] = [wid]
    form.update(extra or {})
    _as(c, t, 'kalmex_request_outcome', t['ws'], rid, {'outcome': 'ask', 'answer': {'text': 'Tap to stop it.',
                                                                                    'form': form}}, lease)
    return rid


def begin_tap(c, t, cid, form_rid, rid=None):
    rid = rid or str(uuid.uuid4())
    got = trip(c, t, cid, rid, usd=None, message='Stop it', origin='form', origin_ref=form_rid)[0]
    assert got['writer'] == 'yours'
    return rid, got['lease']


def tap(c, t, rid, lease, choice=0, words=None, person=None):
    return _as(c, t, 'kalmex_front_tap_v2', t['ws'], rid, lease, choice, words or WORDS, person=person)


def stop_flag(c, wid):
    return c.execute('select stop_requested_at is not null from public.kalmex_work_items where id = %s',
                     (wid,)).fetchone()[0]


def req_state(c, rid):
    return c.execute('select state, outcome from public.kalmex_requests where id = %s', (rid,)).fetchone()


def answer_of(c, rid):
    return c.execute('select kind, text, control from public.kalmex_request_answers where request_id = %s',
                     (rid,)).fetchone()


def form_open(c, ws, form):
    return c.execute('select kalmex_private.front_form_open(%s::uuid, %s::uuid)', (ws, form)).fetchone()[0]


def setup(c, t, **kw):
    wid, _, _, cid, _ = role_item(c, t, 'quick')
    return wid, cid, ask_with_form(c, t, cid, wid, **kw)


# ------------------------------------------------------------------ 33 born whole

def test_db_tap_born_whole(t5):
    """33 (plant M22): a raise at the answer write inside the tap: no stop flag, no answer, the request still
    received. Then the tap lands: one stop flag and one control answer, written by one transaction (equal xmin)."""
    t = t5
    with db(t['s']) as c:
        wid, cid, form = setup(c, t)
        rid, lease = begin_tap(c, t, cid, form)
        c.execute(f"""create function pg_temp.fail_{rid.replace('-', '')}() returns trigger language plpgsql as $$
                      begin raise exception 'planted fault at the answer' using errcode = 'P0001'; end $$""")
        c.execute(f"""create trigger p3b2_fault before insert on public.kalmex_request_answers for each row
                      when (new.request_id = '{rid}'::uuid) execute function pg_temp.fail_{rid.replace('-', '')}()""")
        try:
            assert refused(lambda: tap(c, t, rid, lease))[0] == 'P0001'
        finally:
            c.execute('drop trigger p3b2_fault on public.kalmex_request_answers')
        assert stop_flag(c, wid) is False and answer_of(c, rid) is None
        assert req_state(c, rid)[0] == 'received'
        got = tap(c, t, rid, lease)
        assert got['action'] == 'stop' and stop_flag(c, wid) is True
        kind, text, control = answer_of(c, rid)
        assert kind == 'control' and text in (WORDS['stopping'], WORDS['stopped']) and control['work_item_id'] == wid
        xmins = c.execute('select (select xmin::text from public.kalmex_work_items where id = %s), '
                          '(select xmin::text from public.kalmex_request_answers where request_id = %s)',
                          (wid, rid)).fetchone()
        assert xmins[0] == xmins[1], 'the stop and the answer in one transaction'
        routing = c.execute('select routing from public.kalmex_requests where id = %s', (rid,)).fetchone()[0]
        assert routing['reason'] == 'form' and routing['tainted'] is False
        assert tap(c, t, rid, lease)['replay'] is True                     # the same tap again: its replay


# ------------------------------------------------------------------ 34 a failed tap opens its form again

@pytest.mark.parametrize('how', ['leased_fail', 'stale_rule'])
def test_db_failed_tap_reopens_the_form(t5, how):
    """34 (plant M23): tap A's request fails before any outcome: front_form_open is true; tap B (a new id) begins and
    stops the item once; a third tap while B stands is one answer; so is a tap after an answered tap."""
    t = t5
    with db(t['s']) as c:
        wid, cid, form = setup(c, t)
        a, lease_a = begin_tap(c, t, cid, form)
        assert form_open(c, t['ws'], form) is False
        assert refused(lambda: begin_tap(c, t, cid, form)) == ('23505', 'one answer'), 'one tap stands'
        if how == 'leased_fail':
            _as(c, t, 'kalmex_request_fail', t['ws'], a, {'code': 'writer_cancelled', 'plain_key': 'failed'}, lease_a)
        else:
            age(c, a, 120)
            lapse(c, a)
            trip(c, t, cid, str(uuid.uuid4()), usd=None, message='Anything new?')     # B3's stale rule runs here
        assert req_state(c, a) == ('failed', None) and stop_flag(c, wid) is False
        assert form_open(c, t['ws'], form) is True
        b, lease_b = begin_tap(c, t, cid, form)
        assert tap(c, t, b, lease_b)['action'] == 'stop' and stop_flag(c, wid) is True
        assert form_open(c, t['ws'], form) is False
        assert refused(lambda: begin_tap(c, t, cid, form)) == ('23505', 'one answer')
        stops = c.execute("select count(*) from public.kalmex_request_events where type = 'work.state' "
                          "and (data ->> 'work_item_id') = %s and (data ->> 'stopping')::boolean", (wid,)).fetchone()[0]
        assert stops <= 1


def test_db_a_tap_that_did_something_keeps_the_form_answered(t5):
    """The edge of front_form_open: a tap request that failed after an outcome (a delegate) did something: closed."""
    t = t5
    with db(t['s']) as c:
        wid, cid, form = setup(c, t)
        a, lease_a = begin_tap(c, t, cid, form)
        _as(c, t, 'kalmex_request_outcome', t['ws'], a, {'outcome': 'delegate', 'ack': 'On it.', 'work': {
            'title': 'Book Monday', 'brief': 'b', 'kind': 'quick', 'executor': 'inline'}}, lease_a)
        _as(c, t, 'kalmex_request_fail', t['ws'], a, {'code': 'work_failed'})
        assert req_state(c, a)[0] == 'failed' and form_open(c, t['ws'], form) is False


# ------------------------------------------------------------------ 35 refusals and races

def test_db_front_tap_refusals(t5):
    """35: another chat's form is not a form here (42501 at the trip); a choice out of range answers the plain line
    and does nothing; a seventh word key, a missing one, or an empty line is 22023; another member's token on this
    tap is refused; a tap of a work_limit form's last choice is the later line."""
    t = t5
    with db(t['s']) as c:
        wid, cid, form = setup(c, t)
        other_cid = new_chat(t['s'], t['owner'], t['ws'])
        assert refused(lambda: begin_tap(c, t, other_cid, form))[0] == '42501'
        rid, lease = begin_tap(c, t, cid, form)
        for bad in ({**WORDS, 'extra': 'x'}, {k: v for k, v in WORDS.items() if k != 'later'}, {**WORDS, 'later': ''},
                    {**WORDS, 'later': 'x' * 401}, {**WORDS, 'later': 5}):
            assert refused(lambda: tap(c, t, rid, lease, words=bad))[0] == '22023', bad
        assert refused(lambda: tap(c, t, rid, lease, person=t['member']))[0] == '42501'
        got = tap(c, t, rid, lease, choice=9)
        assert answer_of(c, rid)[:2] == ('answer', WORDS['out_of_range']) and stop_flag(c, wid) is False
        assert got['action'] is None
        wid2, cid2, form2 = setup(c, t, purpose='work_limit', options=('Item 1', 'Not now'))
        rid2, lease2 = begin_tap(c, t, cid2, form2)
        tap(c, t, rid2, lease2, choice=1)
        assert answer_of(c, rid2)[:2] == ('answer', WORDS['later']) and stop_flag(c, wid2) is False


def test_db_front_tap_is_not_a_form_of_b6(t5):
    """A form that is not one of the role's three answers {delegate: true} and writes nothing."""
    t = t5
    with db(t['s']) as c:
        cid = new_chat(t['s'], t['owner'], t['ws'])
        ask, lease = role_request(c, t, cid=cid)[:2]
        _as(c, t, 'kalmex_request_outcome', t['ws'], ask, {'outcome': 'ask', 'answer': {'text': 'Which day?', 'form': {
            'form_id': ask, 'fields': [{'key': 'day', 'kind': 'choice', 'options': ['Monday']}]}}}, lease)
        rid, lease_t = begin_tap(c, t, cid, ask)
        assert tap(c, t, rid, lease_t)['delegate'] is True and answer_of(c, rid) is None
        assert req_state(c, rid)[0] == 'received'


def _race(t, one, two):
    """Two callers at once, each on its own connection: the sqlstate of every refusal, and 'unfinished' for a caller that
    did not end (a lock held for good)."""
    errors, ended, gate = [], [], threading.Barrier(2)

    def run(fn):
        try:
            with db(t['s']) as c:
                gate.wait(5)
                fn(c)
            ended.append(fn.__name__)
        except psycopg.Error as exc:
            errors.append(exc.sqlstate)
            ended.append(fn.__name__)
        except BaseException as exc:  # noqa: BLE001 - any other end of a racer is a finding too
            errors.append(f'{type(exc).__name__}: {exc}')
            ended.append(fn.__name__)
    threads = [threading.Thread(target=run, args=(f,)) for f in (one, two)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(60)
    errors += ['unfinished'] * (2 - len(ended))
    return errors


@pytest.mark.parametrize('against', ['stop_route', 'sweep'])
def test_db_tap_races(t5, against):
    """35 (R3): 200 races of a tap against the person's Stop (the former stop function) and against the B5
    sweep: no deadlock surfaces. Against the Stop: one stop flag, the tap always answers. Against the sweep (fix round 1,
    L5: the sweep has real work: the tap's writer is gone, and every second round the item's work lease lapsed too):
    either the tap lands (its answer, and its stop flag unless the item already ended) or the sweep failed the tap
    first (no answer, no flag set by it, the form open again); never both, never a half."""
    t = t5
    deadlocks = 0
    for n in range(200):
        with db(t['s']) as c:
            wid, cid, form = setup(c, t)
            rid, lease = begin_tap(c, t, cid, form)
            if against == 'sweep':
                age(c, rid, 120)
                lapse(c, rid)
                if n % 2:
                    c.execute("update kalmex_private.leases set until = now() - interval '1 minute' "
                              "where subject = 'work' and subject_id = %s", (wid,))

        got = []

        def the_tap(c2):
            got.append(tap(c2, t, rid, lease))

        def the_other(c2):
            if against == 'stop_route':
                _as(c2, t, 'kalmex_work_stop', t['ws'], wid)
            else:
                with c2.transaction():
                    c2.execute('select public.kalmex_work_sweep(true, true)')
        errors = _race(t, the_tap, the_other)
        deadlocks += errors.count('40P01')
        with db(t['s']) as c:
            state = req_state(c, rid)[0]
            answer = answer_of(c, rid)
            if against == 'stop_route':
                assert all(e == '40P01' for e in errors), errors
                assert stop_flag(c, wid) is True
                assert answer is not None, (got, state, errors)
                continue
            if state == 'failed':                 # the sweep won: the tap did nothing (its own refusal: 55000)
                assert errors in ([], ['55000']), errors
                assert answer is None and form_open(c, t['ws'], form) is True
                item = c.execute('select stop_requested_by, reason_code from public.kalmex_work_items where id = %s',
                                 (wid,)).fetchone()
                assert item[1] != 'stopped_by_person', item
            else:                                 # the tap won: one whole answer
                assert errors == [], errors
                assert answer is not None and state == 'answered'
                if answer[0] == 'control' and answer[2]:
                    assert stop_flag(c, wid) is True
    assert deadlocks == 0


# ------------------------------------------------------------------ L2 no API role calls the private helpers

@pytest.mark.parametrize('fn', ['kalmex_private.request_auto_ok(uuid)', 'kalmex_private.front_form_open(uuid, uuid)',
                                'kalmex_private.kalmex_front_tap_v2(uuid, uuid, uuid, integer, jsonb)'])
def test_db_private_helpers_have_no_api_grant(t5, fn):
    """CONTRACT 18.82 L2 (the check's plant C02): no API role may execute a private helper, request_auto_ok included
    (a grant to authenticated, or to anon or the server role, fails here)."""
    t = t5
    with db(t['s']) as c:
        for role in ('anon', 'authenticated', 'service_role'):
            assert c.execute('select has_function_privilege(%s, %s, %s)', (role, fn, 'execute')).fetchone()[0] is False, \
                (role, fn)


def test_db_the_tap_guard_is_the_persons_and_the_servers(t5):
    t = t5
    with db(t['s']) as c:
        fn = 'public.kalmex_front_tap_v2(uuid, uuid, uuid, integer, jsonb)'
        got = {r: c.execute('select has_function_privilege(%s, %s, %s)', (r, fn, 'execute')).fetchone()[0]
               for r in ('anon', 'authenticated', 'service_role')}
        assert got == {'anon': False, 'authenticated': True, 'service_role': True}


# ------------------------------------------------------------------ fix round 1, M1 of the check: K02, K03, K04, roles

def _foreign_item(c, t, where):
    """A running item the stored ask may name: of another chat of the same business, or of another business."""
    if where == 'other_chat':
        return role_item(c, t, 'quick')[0]
    return role_item(c, t['o'], 'quick')[0]


@pytest.mark.parametrize('where', ['other_chat', 'other_business'])
@pytest.mark.parametrize('purpose,action', [('confirm', 'stop'), ('pick_target', 'stop'), ('confirm', 'steer'),
                                            ('work_limit', None)])
def test_db_tap_reaches_no_item_outside_its_chat(t5, where, purpose, action):
    """K02 (the check's M1, H2's bound): a stored ask that names an item of another chat of the business, or of another
    business, reaches nothing through the tap: the plain "already finished" words, no stop flag, no steering note on
    the foreign item."""
    t = t5
    with db(t['s']) as c:
        foreign = _foreign_item(c, t, where)
        _, _, _, cid, _ = role_item(c, t, 'quick')
        options = ('Item 1', 'Not now') if purpose == 'work_limit' else ('Item 1',)
        form = ask_with_form(c, t, cid, foreign, purpose=purpose, options=options, action=action or 'stop',
                             extra={'steer_text': 'only north'} if action == 'steer' else None)
        rid, lease = begin_tap(c, t, cid, form)
        got = tap(c, t, rid, lease, choice=0)
        assert answer_of(c, rid)[:2] == ('control', WORDS['already_finished']) and got['action'] is None
        row = c.execute("select stop_requested_at, jsonb_array_length(steering) from public.kalmex_work_items "
                        'where id = %s', (foreign,)).fetchone()
        assert row == (None, 0), row


@pytest.mark.parametrize('choice', [9, 1])
@pytest.mark.parametrize('who', ['admin', 'member', 'other_business', 'anon'])
def test_db_answer_only_choices_check_the_caller(t5, who, choice):
    """K03 (the check's M1): the tap checks the chat's author itself, also on the choices that only answer (out of
    range; work_limit's Not now) where no B4 function checks again. Every other role is refused directly on the
    database, and nothing is written."""
    t = t5
    with db(t['s']) as c:
        wid, cid, form = setup(c, t, purpose='work_limit', options=('Item 1', 'Not now'))
        rid, lease = begin_tap(c, t, cid, form)
        if who == 'anon':
            def call_it():
                with c.transaction():
                    c.execute('set local role anon')
                    call(c, 'kalmex_front_tap_v2', t['ws'], rid, lease, choice, WORDS)
        elif who == 'other_business':
            def call_it():
                tap(c, t, rid, lease, choice=choice, person=t['other'])
        else:
            def call_it():
                tap(c, t, rid, lease, choice=choice, person=t[who])
        got = refused(call_it)
        assert got is not None and got[0] == '42501', got
        assert answer_of(c, rid) is None and stop_flag(c, wid) is False and req_state(c, rid)[0] == 'received'
        tap(c, t, rid, lease, choice=choice)                               # the author's own tap still answers
        assert answer_of(c, rid)[0] == 'answer'


@pytest.mark.parametrize('purpose,options', [('confirm', ('Stop it',)), ('pick_target', ('Item 1',)),
                                             ('work_limit', ('Item 1', 'Not now'))])
def test_db_a_choice_equal_to_the_number_of_options_is_out_of_range(t5, purpose, options):
    """K04 (the check's M1): the choice equal to the number of options is out of range: the plain line, nothing done."""
    t = t5
    with db(t['s']) as c:
        wid, cid, form = setup(c, t, purpose=purpose, options=options)
        rid, lease = begin_tap(c, t, cid, form)
        tap(c, t, rid, lease, choice=len(options))
        assert answer_of(c, rid)[:2] == ('answer', WORDS['out_of_range']) and stop_flag(c, wid) is False
