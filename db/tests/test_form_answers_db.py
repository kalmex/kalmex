"""A form of the chat and the answer it gets, on the database.

A database built with every migration in the real order and the test site's grants. Fakes only: the real database
functions called as the server or as a person; no provider, no model, no network. Lease tokens are never printed.

  34  an answer to a form that failed opens the form again (the role's leased fail, the stale rule): a new one begins and
      is answered; a third while one stands, and one after an answered one, are one answer (23505)
  35  another chat's form is refused; 200 races of a form's answer against the role's sweep: no 40P01, the answer whole
      or nothing
  and the private helpers (request_auto_ok, front_form_open) are callable by no API role
"""
from __future__ import annotations

import threading
import uuid

import psycopg
import pytest

from db.tests.test_begin_trip_db import _as, lapse, refused, trip
from db.tests.test_two_releases_together_db import age, role_item, role_request, t5  # noqa: F401
from db.tests.test_request_record import db, new_chat, team  # noqa: F401

ANSWERED = 'Noted.'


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


def answer(c, t, rid, lease):
    """The request that answers a form gets its own answer, as the program writes every answer."""
    return _as(c, t, 'kalmex_request_outcome_v4', t['ws'], rid, {'outcome': 'answer', 'answer': {'text': ANSWERED}}, lease)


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


# ------------------------------------------------------------------ 34 a failed answer opens its form again

@pytest.mark.parametrize('how', ['leased_fail', 'stale_rule'])
def test_failed_tap_reopens_the_form(t5, how):
    """34: request A on the form fails before any outcome: front_form_open is true; request B (a new id)
    begins and is answered once; a third while B stands is one answer; so is one after an answered one."""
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
            trip(c, t, cid, str(uuid.uuid4()), usd=None, message='Anything new?')     # the stale rule runs here
        assert req_state(c, a) == ('failed', None) and stop_flag(c, wid) is False
        assert form_open(c, t['ws'], form) is True
        b, lease_b = begin_tap(c, t, cid, form)
        assert form_open(c, t['ws'], form) is False
        assert refused(lambda: begin_tap(c, t, cid, form)) == ('23505', 'one answer'), 'one answer stands'
        answer(c, t, b, lease_b)
        assert answer_of(c, b)[:2] == ('answer', ANSWERED) and form_open(c, t['ws'], form) is False
        assert refused(lambda: begin_tap(c, t, cid, form)) == ('23505', 'one answer')


def test_a_tap_that_did_something_keeps_the_form_answered(t5):
    """The edge of front_form_open: a request on the form that failed after an outcome (a delegate) did something: closed."""
    t = t5
    with db(t['s']) as c:
        wid, cid, form = setup(c, t)
        a, lease_a = begin_tap(c, t, cid, form)
        _as(c, t, 'kalmex_request_outcome', t['ws'], a, {'outcome': 'delegate', 'ack': 'On it.', 'work': {
            'title': 'Book Monday', 'brief': 'b', 'kind': 'quick', 'executor': 'inline'}}, lease_a)
        _as(c, t, 'kalmex_request_fail', t['ws'], a, {'code': 'work_failed'})
        assert req_state(c, a)[0] == 'failed' and form_open(c, t['ws'], form) is False


# ------------------------------------------------------------------ 35 refusals and races

def test_another_chats_form_is_no_form_here(t5):
    """35: another chat's form is refused at the trip (42501), and stays open where it is."""
    t = t5
    with db(t['s']) as c:
        _, _, form = setup(c, t)
        other_cid = new_chat(t['s'], t['owner'], t['ws'])
        assert refused(lambda: begin_tap(c, t, other_cid, form))[0] == '42501'
        assert form_open(c, t['ws'], form) is True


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


def test_answer_races_the_sweep(t5):
    """200 races of a form's answer against the role's sweep: no deadlock surfaces. The sweep has real work: the
    writer of the answer is gone, and every second round the item's work lease lapsed too. Either the answer lands or the
    sweep failed its request first (no answer, the form open again); never both, never a half."""
    t = t5
    deadlocks = 0
    for n in range(200):
        with db(t['s']) as c:
            wid, cid, form = setup(c, t)
            rid, lease = begin_tap(c, t, cid, form)
            age(c, rid, 120)
            lapse(c, rid)
            if n % 2:
                c.execute("update kalmex_private.leases set until = now() - interval '1 minute' "
                          "where subject = 'work' and subject_id = %s", (wid,))

        def the_answer(c2):
            answer(c2, t, rid, lease)

        def the_sweep(c2):
            with c2.transaction():
                c2.execute('select public.kalmex_work_sweep_v2(true, true)')
        errors = _race(t, the_answer, the_sweep)
        deadlocks += errors.count('40P01')
        with db(t['s']) as c:
            state = req_state(c, rid)[0]
            got = answer_of(c, rid)
            assert stop_flag(c, wid) is False                  # neither of the two stops the item
            if state == 'failed':                 # the sweep won: the answer did nothing (its own refusal: 55000)
                assert errors in ([], ['55000']), errors
                assert got is None and form_open(c, t['ws'], form) is True
            else:                                 # the answer won: one whole answer
                assert errors == [], errors
                assert got[:2] == ('answer', ANSWERED) and state == 'answered'
                assert form_open(c, t['ws'], form) is False
    assert deadlocks == 0


# ------------------------------------------------------------------ No API role calls the private helpers

@pytest.mark.parametrize('fn', ['kalmex_private.request_auto_ok(uuid)', 'kalmex_private.front_form_open(uuid, uuid)'])
def test_private_helpers_have_no_api_grant(t5, fn):
    """No API role may execute a private helper, request_auto_ok included
    (a grant to authenticated, or to anon or the server role, fails here)."""
    t = t5
    with db(t['s']) as c:
        for role in ('anon', 'authenticated', 'service_role'):
            assert c.execute('select has_function_privilege(%s, %s, %s)', (role, fn, 'execute')).fetchone()[0] is False, \
                (role, fn)
