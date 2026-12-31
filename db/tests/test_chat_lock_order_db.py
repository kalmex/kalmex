"""The race matrix of a chat's lock order.

A database built with every migration in the real order and the test site's grants. Fakes only: the real database
functions called as the person or as the server; no provider, no model, no network. Lease tokens are never printed.

  DRIVERS      one driver per chat-writing entry point the static check lists (db/tools/lock_order.py PATHS): a
               new chat gets the rows the driver needs (a scene), then the call.
  completeness the drivers' set equals the static check's list (test_every_entry_point_has_a_driver), so a new
               function without a driver fails.
  crossings    seven measured crossings: KALMEX_LOCK_CROSS_ROUNDS natural rounds (both
               at a barrier) and 5 forced rounds (a helper session holds the shared row, so the two real paths line
               up in the crossing order, then commits), and further paths likewise.
  matrix       every pair of paths: the forced interleaving with the chat's lock held by a helper (both orders, both
               scenes) and KALMEX_LOCK_MATRIX_ROUNDS natural rounds at a barrier (default 2). It takes about 40
               minutes, so in full it runs when asked: KALMEX_LOCK_MATRIX=full (the nightly full check, with
               KALMEX_TEST_TIMEOUT=0); every check run takes the pairs among the paths of the measured crossings
               (a few minutes); a delta round takes the pairs of the touched functions only,
               KALMEX_LOCK_MATRIX_ONLY=name,name (mutation_areas.json tag chat-locks). KALMEX_LOCK_MATRIX_FROM=n
               starts at the n-th pair (a run in parts).

Asserted every round: no deadlock (40P01), no lock timeout (both paths end within 10 s, lock_timeout), and the chat's
own invariants (every item numbered, no number twice in a chat, at most one answer per request). A refusal by a path's
own rule (55000, 23505, 42501, 22023, a nowait 55P03 the role retries) is an answer, not a failure. Results go to
KALMEX_LOCK_OUT (JSON lines) when set.

KALMEX_LOCK_MATRIX_PAIRS='a x b;c x d' takes exactly those pairs, and KALMEX_LOCK_MATRIX_FORCED=n repeats the forced
rounds n times (a measured pair run long). The stop of a work is raced like the entry points: every way the program
stops one goes through one inner function (STOP below).
"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from itertools import combinations
from pathlib import Path

import psycopg
import pytest

from db.tests.test_begin_trip_db import _as, as_server, trip  # noqa: F401
from db.tests.test_form_answers_db import ask_with_form
from db.tests.test_two_releases_together_db import role_request, t5  # noqa: F401
from db.tests.test_work_rules_db import CALL, reserve, starts_on_its_own
from db.tests.test_planner_db import inputs, take
from db.tests.test_request_record import as_person, begin, call, db, delegate, new_chat, team  # noqa: F401
from db.tools import lock_order

CROSS_ROUNDS = int(os.environ.get('KALMEX_LOCK_CROSS_ROUNDS', '20'))
MATRIX_ROUNDS = int(os.environ.get('KALMEX_LOCK_MATRIX_ROUNDS', '2'))
ONLY = [x for x in os.environ.get('KALMEX_LOCK_MATRIX_ONLY', '').split(',') if x]
FULL = os.environ.get('KALMEX_LOCK_MATRIX') == 'full'
FROM = int(os.environ.get('KALMEX_LOCK_MATRIX_FROM', '0'))
OUT = Path(os.environ['KALMEX_LOCK_OUT']) if os.environ.get('KALMEX_LOCK_OUT') else None
PAIRS = [tuple(x.split(' x ')) for x in os.environ.get('KALMEX_LOCK_MATRIX_PAIRS', '').split(';') if x.strip()]
FORCED = int(os.environ.get('KALMEX_LOCK_MATRIX_FORCED', '1'))
STOP = 'the stop of a work'
ALLOWED = {'ok', '55000', '23505', '42501', '22023', '55P03', 'P0001', '23514', '53400', '23503', '22P02', '40001'}


def emit(**row):
    if OUT:
        with OUT.open('a', encoding='utf-8') as f:
            f.write(json.dumps(row, default=str) + '\n')


def _age_legacy_turn(c, turn):
    # Commit the age change with the triggers enabled, or roll back both on error.
    with c.transaction():
        c.execute('alter table public.kalmex_chat_turns disable trigger user')
        c.execute("update public.kalmex_chat_turns set created_at = now() - interval '5 minutes' where id = %s", (turn,))
        c.execute('alter table public.kalmex_chat_turns enable trigger user')


# ------------------------------------------------------------------ the scene: the rows of one chat, made when asked

class Scene:
    """One new chat. Its rows are made the first time a driver asks for them:
       rl    a request the legacy route began (received), its turn aged past the stale limit
       rr    a request the role holds (received), with its front lease
       iw    a work item the role delegated (running inline), its request rw (working) with its front lease and the
             engine's work lease
       ask   an ask (a form) of the role naming iw
       mode  'received': request paths act on rl (legacy) and rr (leased); 'item': every path acts on rw and iw"""

    def __init__(self, c, t, mode):
        self.c, self.t, self.mode = c, t, mode
        self.cid = new_chat(t['s'], t['owner'], t['ws'])
        self._rl = self._rr = self._iw = None

    @property
    def rl(self):
        if self._rl is None:
            msg = f'Legacy {uuid.uuid4().hex[:6]}'
            rid = begin(self.c, self.t['owner'], self.t['ws'], self.cid, message=msg)[0]
            _age_legacy_turn(self.c, rid)
            self._rl = (rid, msg)
        return self._rl

    @property
    def rr(self):
        if self._rr is None:
            rid, lease, _, msg = role_request(self.c, self.t, cid=self.cid)
            self._rr = (rid, lease, msg)
        return self._rr

    @property
    def iw(self):
        if self._iw is None:
            rid, lease, _, msg = role_request(self.c, self.t, cid=self.cid)
            out = _as(self.c, self.t, 'kalmex_request_outcome', self.t['ws'], rid, {
                'outcome': 'delegate', 'ack': 'On it.',
                'work': {'title': f'Scene work {rid[:6]}', 'brief': 'b', 'kind': 'quick', 'executor': 'inline'}}, lease)
            wid = str(out['work_item_id'])
            wlease = take(self.c, self.t['ws'], 'work', wid, 'inline')['token']
            with starts_on_its_own(self.c, self.t['ws']), self.c.transaction():
                call(self.c, 'kalmex_work_update', self.t['ws'], wid, wlease, {'state': 'running', 'heartbeat': True})
            self._iw = (wid, rid, str(lease), str(wlease), msg)
        return self._iw

    @property
    def ask(self):
        if getattr(self, '_ask', None) is None:
            self._ask = ask_with_form(self.c, self.t, self.cid, self.iw[0])
        return self._ask

    @property
    def fact(self):
        """A business fact stated in the turn of the request the request paths act on; its value is the last word of
        that message, so forgetting it redacts that turn (and every turn of the business holding the word)."""
        if getattr(self, '_fact', None) is None:
            self._fact = remember_from(self.c, self.t, self.legacy_request())
        return self._fact

    # the request a request path acts on, and its front lease (leased paths) in this mode
    @property
    def long(self):
        """A long work item of this chat in planning, with the planner's lease: (wid, rid, lease)."""
        if getattr(self, '_long', None) is None:
            rid = str(uuid.uuid4())
            with as_person(self.c, self.t['owner'], self.t['ws']):
                call(self.c, 'kalmex_request_begin', self.t['ws'], self.cid, rid, f'Long work {rid[:8]}', None, None)
            wid = str(delegate(self.c, self.t['owner'], self.t['ws'], rid, kind='long', executor='inline')['work_item_id'])
            lease = take(self.c, self.t['ws'], 'work', wid, 'planner')['token']
            with self.c.transaction():
                call(self.c, 'kalmex_work_update', self.t['ws'], wid, lease, {'state': 'planning'})
            self._long = (wid, rid, str(lease))
        return self._long

    def legacy_request(self):
        return self.iw[1] if self.mode == 'item' else self.rl[0]

    def leased_request(self):
        return (self.iw[1], self.iw[2]) if self.mode == 'item' else (self.rr[0], str(self.rr[1]))


def person(fn, *args):
    def run(c, s):
        with as_person(c, s.t['owner'], s.t['ws']):
            return call(c, fn, *args)
    return run


def server(fn, *args):
    def run(c, s):
        with as_server(c, s.t['ws']):
            return call(c, fn, *args)
    return run


def _delegate_work(title):
    return {'outcome': 'delegate', 'ack': 'On it.', 'work': {'title': title, 'brief': 'b', 'kind': 'quick',
                                                            'executor': 'inline'}}


# Each driver: prepare(scene) makes the rows it needs (in the setup connection) and returns run(conn, scene).
def _d_request_begin(s):
    if s.mode == 'received':
        rid, msg = s.rl                                     # the outbox sends the same message again: a replay
        return person('kalmex_request_begin', s.t['ws'], s.cid, rid, msg, None, None)
    return person('kalmex_request_begin', s.t['ws'], s.cid, str(uuid.uuid4()), 'A new one', None, None)


def _d_front_begin(s):
    if s.mode == 'received':
        rid, msg = s.rl                                     # the trip of a request the legacy route began
    else:
        rid, msg = s.iw[1], s.iw[4]                         # the trip's replay of a working request

    def run(c, s):
        return trip(c, s.t, s.cid, rid, usd=None, message=msg)
    return run


def _d_front_release(s):
    rid, _ = s.leased_request()
    return server('kalmex_front_release', s.t['ws'], s.cid, rid, 'h1')


def _d_front_beat(s):
    rid, lease = s.leased_request()
    return server('kalmex_front_beat', s.t['ws'], rid, lease, False)


def _d_outcome4(s):
    rid, lease = s.leased_request()
    return lambda c, s: _as(c, s.t, 'kalmex_request_outcome', s.t['ws'], rid, _delegate_work('Leased work'), lease)


def _d_outcome_models(s):
    """The leased delegate that stamps a work's models (the same locks as /4, then the
    item's own row)."""
    rid, lease = s.leased_request()
    body = _delegate_work('Leased work, models stamped')
    body['routing'] = {'work': {'model': 'claude-opus-5-5', 'effort': 'high', 'layer': 'kalmex',
                                'search': {'model': 'claude-sonnet-5-5'}, 'pictures': {'model': 'claude-sonnet-5-5'}}}
    return lambda c, s: _as(c, s.t, 'kalmex_request_outcome_v4', s.t['ws'], rid, body, lease)


def _d_fail4(s):
    rid, lease = s.leased_request()
    return lambda c, s: _as(c, s.t, 'kalmex_request_fail', s.t['ws'], rid,
                            {'code': 'front_failed', 'plain_key': 'failed'}, lease)


def _d_live7(s):
    rid, lease = s.leased_request()
    return lambda c, s: _as(c, s.t, 'kalmex_request_live', s.t['ws'], rid, 'answer', 'Live words', 'conversation',
                            lease, 1)


def _d_outcome3(s):
    return person('kalmex_request_outcome', s.t['ws'], s.legacy_request(), _delegate_work('Legacy work'))


def _d_answer3(s):
    if s.mode == 'item':                                    # the item's request (path 11 on a working request)
        # the older answer function takes no work answer from a caller, so on the item's request it
        # is the conversation's answer, refused by its state (55000) after the request's lock
        wid, rid = s.iw[0], s.iw[1]
        return person('kalmex_request_answer', s.t['ws'], rid, {'kind': 'answer', 'text': 'Done.'})
    return person('kalmex_request_answer', s.t['ws'], s.rl[0], {'kind': 'answer', 'text': 'Four.'})


def _d_fail3(s):
    return person('kalmex_request_fail', s.t['ws'], s.legacy_request(), {'code': 'failed', 'plain_key': 'failed'})


def _d_live5(s):
    return person('kalmex_request_live', s.t['ws'], s.legacy_request(), 'answer', 'Words', 'conversation')


def _d_routing(s):
    return person('kalmex_request_routing_add', s.t['ws'], s.legacy_request(), {'retries': 1})


def _d_event_v2(s):
    # an event with the caller's own id
    return person('kalmex_request_event_v2', s.t['ws'], s.cid, s.legacy_request(), 'approval.opened',
                  {'approval_id': str(uuid.uuid4())}, str(uuid.uuid4()))


def _d_note_v2(s):
    # the writer's note on its own request (the slip record of a lookup), under its lease
    rid, lease = s.leased_request()
    return lambda c, s: _as(c, s.t, 'kalmex_request_note_v2', s.t['ws'], rid, lease, 'lookup.done',
                            {'item': 'costs.charges', 'op': 'one', 'asked': {'of': 'last'}, 'recorded': False,
                             'figures': {}}, str(uuid.uuid4()))


def _d_receipt(s):
    wid = s.iw[0] if s.mode == 'item' else None
    # the server's (granted to it only)
    return server('kalmex_request_receipt_record', s.t['ws'], s.cid, s.legacy_request(), wid, None, None, None,
                  f'lock-{uuid.uuid4().hex}', {'status': 'done', 'kind': 'record', 'action': 'Read a page',
                                               'summary': 'Read a page'})


def _d_output_put(s):
    # the output writer, with its stop rule
    return person('kalmex_request_output_put', s.t['ws'], s.legacy_request(),
                  {'kind': 'document', 'title': 'A note', 'result_id': None})


def _d_stop(s):
    """The author's stop of the item, by the inner function."""
    wid, ws, claims = s.iw[0], s.t['ws'], json.dumps(s.t['owner'].claims)

    def run(c, s2):
        with c.transaction():
            c.execute("select set_config('request.jwt.claims', %s, true)", (claims,))
            return c.execute('select kalmex_private.work_stop_now_v2(%s, %s)', (ws, wid)).fetchone()[0]
    return run


def _d_research_keep(s):
    """The server keeps the research of a request, which touches no work row and no chat lock."""
    return server('kalmex_research_keep', s.t['ws'], s.cid, s.iw[1], 'harbour tenders', {'searched': True}, 'Two are open.')


def _engine(fn, *extra):
    def prep(s):
        wid, _, _, wlease, _ = s.iw
        return server(fn, s.t['ws'], wid, wlease, *extra)
    return prep


PLAN = {'kind': 'plan', 'plan': {'title': 'Tenders', 'tools': ['web_search'], 'steps': [
    {'n': 1, 'title': 'Search the tender sites', 'tools': ['web_search'], 'counts': {'rounds': 2, 'searches': 1}}]}}


def _d_plan_propose4(s):
    wid, _, lease = s.long
    return server('kalmex_work_plan_propose', s.t['ws'], wid, lease, {**PLAN, 'estimate_inputs': inputs()})


def _d_plan_propose5(s, fn='kalmex_work_plan_propose'):
    wid, rid, lease = s.long
    return server(fn, s.t['ws'], wid, lease, {**PLAN, 'estimate_inputs': inputs()}, rid)


def _paid_call():
    return {**CALL, 'inputs': inputs()}


def _d_reserve5(s):
    wid, _, _, wlease, _ = s.iw
    return server('kalmex_work_reserve_v2', s.t['ws'], wid, wlease, str(uuid.uuid4()), _paid_call())


def _d_settle5(s):
    """A reservation of a paid call, settled (the live release's five arguments)."""
    wid, _, _, wlease, _ = s.iw
    held = reserve(s.c, s.t, wid, wlease, _paid_call())
    return server('kalmex_work_settle', s.t['ws'], wid, wlease, held['reservation_id'], None)


def _d_settle6(s):
    wid, _, _, wlease, _ = s.iw
    cid = str(uuid.uuid4())
    with s.c.transaction():
        call(s.c, 'kalmex_work_reserve_v2', s.t['ws'], wid, wlease, cid, _paid_call())
    return server('kalmex_work_settle', s.t['ws'], wid, wlease, cid, True, '')


def _d_correct_usage(s):
    """A settled estimate of a work's call is replaced by the measured number."""
    wid, _, _, wlease, _ = s.iw
    cid, ws = str(uuid.uuid4()), s.t['ws']
    with s.c.transaction():
        call(s.c, 'kalmex_work_reserve_v2', ws, wid, wlease, cid, _paid_call())
        call(s.c, 'kalmex_work_settle', ws, wid, wlease, cid, True, '')
    return server('settle_kalmex_usage', ws, cid, '0.003', 'measured', {}, {}, '', '', s.t['owner'].user_id)


def _sweep_with(*args, name='kalmex_work_sweep'):
    def prep(s):
        def run(c, s):
            with c.transaction():
                c.execute('set local role service_role')
                c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps({'role': 'service_role'}),))
                ph = ', '.join(['%s'] * len(args))
                return c.execute(f'select public.{name}({ph})', args).fetchone()[0]
        return run
    return prep


def _d_release(s):
    s.rl                                                    # an aged working turn in the chat
    return person('kalmex_chat_release_turns', s.t['ws'], s.cid)


def _d_agent_receipt(s):
    """An automatic action opening in a working turn of the chat (the legacy request's, received: a delegated request's
    turn is no longer working), as the agent's runtime records it with the server's key."""
    turn, ws, cid = s.rl[0], s.t['ws'], s.cid
    key = f'scene-{uuid.uuid4().hex[:8]}'

    def run(c, s2):
        with as_server(c, ws):
            return call(c, 'kalmex_agent_receipt_record', ws, cid, turn, None, None, key,
                        {'status': 'running', 'kind': 'send', 'action': 'Send it',
                         'detail': {'content_hash': key, 'claim': True}})
    return run


def remember_from(c, t, turn) -> tuple[str, str]:
    """The person states a business fact in their own message `turn`: its value is the message's last word."""
    msg = c.execute('select message from public.kalmex_chat_turns where id = %s', (turn,)).fetchone()[0]
    word = msg.split()[-1]
    with as_person(c, t['owner'], t['ws']):
        got = call(c, 'kalmex_fact_remember', t['ws'], turn, [{'scope': 'business', 'subject': f'scene.{word}',
                                                                'label': 'Scene word', 'value': word, 'quote': word}])
    return str(got[0]['id']), word


def _d_fact_remember(fn):
    def prepare(s):
        turn = s.legacy_request()
        word = s.c.execute('select message from public.kalmex_chat_turns where id = %s', (turn,)).fetchone()[0].split()[-1]
        return person(fn, s.t['ws'], turn, [{'scope': 'business', 'subject': f'again.{uuid.uuid4().hex[:8]}',
                                             'label': 'Scene word again', 'value': word, 'quote': word}])
    return prepare


def _d_fact_confirm(s):
    fid, _ = s.fact
    s.c.execute("update public.kalmex_stated_facts set status = 'unconfirmed', unconfirmed_reason = 'lower_source' "
                'where id = %s', (fid,))
    return person('kalmex_fact_confirm', s.t['ws'], fid)


def _soft_forget(c, s, fid):
    with as_person(c, s.t['owner'], s.t['ws']):
        return c.execute('select public.kalmex_fact_forget_soft(%s, %s, %s::uuid[], null)',
                         (s.t['ws'], s.t['owner'].user_id, [fid])).fetchone()[0]


def _d_fact_forget_soft(s):
    fid, _ = s.fact
    return lambda c, s2: _soft_forget(c, s2, fid)


def _d_fact_restore(s):
    fid, _ = s.fact
    _soft_forget(s.c, s, fid)
    return person('kalmex_fact_restore', s.t['ws'], s.t['owner'].user_id, fid, None)


def _d_mind_facts_back(s):
    fid, _ = s.fact
    _soft_forget(s.c, s, fid)

    def run(c, s2):
        with as_person(c, s2.t['owner'], s2.t['ws']):
            return c.execute('select public.kalmex_mind_facts_back(%s, %s, %s::uuid[])', (s2.t['ws'], s2.t['owner'].user_id, [fid])).fetchone()[0]
    return run


# ------------------------------------------------------------------ the chat trash's paths
# They act only with the review files applied (KALMEX_APPLY_REVIEW=1: the marker and the late-write
# trigger of those files); test_the_chat_trash_drivers_reach_their_work proves that they do.

def _trash_flag(s):
    s.c.execute("insert into public.kalmex_feature_flags (key, everyone, description) values ('chat_trash', true, "
                "'Lock order matrix') on conflict (key) do update set enabled = true, everyone = true")


def _trashed(s):
    """The scene's chat in the trash, its author the owner (written as the table owner, as the trash writes it)."""
    _trash_flag(s)
    s.c.execute('insert into public.kalmex_chat_trash (user_id, chat_id, author_id, trashed_by) values (%s, %s, %s, %s) '
                'on conflict do nothing', (s.t['ws'], s.cid, str(s.t['owner'].user_id), str(s.t['owner'].user_id)))


def _late(prepare):
    """A driver whose scene is a trashed chat: prepared after the other driver of its pair (whose rows a person makes,
    which a trashed chat refuses)."""
    prepare.late = True
    return prepare


def _d_chat_trash(s):
    _trash_flag(s)
    return person('kalmex_chat_trash', s.t['ws'], s.cid)


@_late
def _d_chat_restore(s):
    _trashed(s)
    return person('kalmex_chat_restore', s.t['ws'], s.cid)


@_late
def _d_chat_erase(s):
    _trashed(s)
    return person('kalmex_chat_erase', s.t['ws'], s.cid)


def _d_outbox_claim(s):
    """A held notice of a finished job of the chat, due now, claimed by the sending worker."""
    ws = s.t['ws']
    job = s.c.execute("insert into public.kalmex_jobs (id, user_id, kind, request, context, status) values "
                      "(gen_random_uuid(), %s, 'test:chat', 'Lock order notice', jsonb_build_object('conversation_id', "
                      "%s::text), 'completed') returning id", (ws, s.cid)).fetchone()[0]
    box = str(s.c.execute("insert into public.kalmex_outbox (user_id, job_id, channel, payload, release_at) values "
                          "(%s, %s, 'test', '{}', now() - interval '1 minute') returning id", (ws, job)).fetchone()[0])

    def run(c, s2):
        with as_server(c, ws):
            return c.execute('select public.kalmex_outbox_claim(%s, %s, now())', (ws, box)).fetchone()[0]
    return run


def _d_research_save(s):
    return server('kalmex_research_save', s.t['ws'], s.cid, 'A lock order question', {'sources': []}, 'An answer.')


def _d_fact_finish(s):
    fid, _ = s.fact
    with as_person(s.c, s.t['owner'], s.t['ws']):
        forget_id = call(s.c, 'kalmex_fact_forget_begin', s.t['ws'], fid)
    return person('kalmex_fact_forget_finish', s.t['ws'], forget_id)


def _d_work_card(s, fn):
    wid, rid = s.iw[:2]
    return server(fn, s.t['ws'], s.cid, None, 'work.act', 'Send', '',
                  {'work_item_id': wid, 'request_id': rid}, 3600)


def _mind_action_event(s):
    aid = str(s.c.execute(
        "insert into public.kalmex_chat_approvals (user_id, conversation_id, turn_id, author_id, kind, title, "
        "status, expires_at, payload) values (%s,%s,%s,%s,'mind.act','Save task','pending',"
        "now()+interval '1 hour','{}') returning id",
        (s.t['ws'], s.cid, s.legacy_request(), str(s.t['owner'].user_id))).fetchone()[0])
    return person('kalmex_mind_action_event', s.t['ws'], aid, 'action.opened', {'action_id': aid}, str(uuid.uuid4()))


def _mind_answered(s):
    question = s.ask
    reply, *_ = role_request(s.c, s.t, cid=s.cid)
    return person('kalmex_mind_answered', s.t['ws'], question, reply)


def _mind_document(s):
    return person('kalmex_mind_document', s.t['ws'], s.legacy_request(), str(uuid.uuid4()), 'Sales', 'Sales report')


def _mind_keep(s):
    return person('kalmex_mind_keep', s.t['ws'], s.legacy_request(), 'mind', {'steps': []})


def _mind_job_end(s):
    request = s.legacy_request()
    jid = str(s.c.execute(
        "insert into public.kalmex_mind_jobs (user_id, conversation_id, author_id, request_id, title, goal) "
        "values (%s,%s,%s,%s,'Compare prices','Compare prices') returning id",
        (s.t['ws'], s.cid, str(s.t['owner'].user_id), request)).fetchone()[0])
    return person('kalmex_mind_job_end', s.t['ws'], jid, str(uuid.uuid4()), 'Compare prices is done',
                  {'text': 'The first is cheaper.', 'basis': 'chat', 'routing': {}, 'notes': []})


DRIVERS = {
    'public.kalmex_mind_job_end/5': _mind_job_end,
    'public.kalmex_mind_action_event/5': _mind_action_event,
    'public.kalmex_mind_answered/3': _mind_answered,
    'public.kalmex_mind_document/5': _mind_document,
    'public.kalmex_mind_keep/4': _mind_keep,
    'public.kalmex_chat_approval_propose_v2/8': lambda s: _d_work_card(s, 'kalmex_chat_approval_propose_v2'),
    'public.kalmex_request_begin/6': _d_request_begin,
    'public.kalmex_front_begin/10': _d_front_begin,
    'public.kalmex_front_release/4': _d_front_release,
    'public.kalmex_front_beat/4': _d_front_beat,
    'public.kalmex_request_outcome/4': _d_outcome4,
    'public.kalmex_request_outcome_v4/5': _d_outcome_models,
    'public.kalmex_request_fail/4': _d_fail4,
    'public.kalmex_request_live/7': _d_live7,
    'public.kalmex_request_outcome/3': _d_outcome3,
    'public.kalmex_request_answer/3': _d_answer3,
    'public.kalmex_request_fail/3': _d_fail3,
    'public.kalmex_request_live/5': _d_live5,
    'public.kalmex_request_routing_add/3': _d_routing,
    'public.kalmex_request_event_v2/6': _d_event_v2,
    'public.kalmex_request_note_v2/6': _d_note_v2,
    'public.kalmex_request_receipt_record/9': _d_receipt,
    'public.kalmex_request_output_put/3': _d_output_put,
    'public.kalmex_research_keep/6': _d_research_keep,
    'public.kalmex_work_update/4': _engine('kalmex_work_update', {'heartbeat': True, 'waiting_on': 'model'}),
    'public.kalmex_work_plan_propose/4': _d_plan_propose4,
    'public.kalmex_work_plan_propose/5': _d_plan_propose5,
    'public.kalmex_work_plan_propose_v2/5': lambda s: _d_plan_propose5(s, 'kalmex_work_plan_propose_v2'),
    'public.kalmex_work_reserve_v2/5': _d_reserve5,
    'public.kalmex_work_settle/5': _d_settle5,
    'public.kalmex_work_settle/6': _d_settle6,
    'public.settle_kalmex_usage/9': _d_correct_usage,
    'public.kalmex_work_sweep/0': _sweep_with(),
    'public.kalmex_work_sweep/1': _sweep_with(True),
    'public.kalmex_work_sweep/2': _sweep_with(True, True),
    'public.kalmex_work_sweep_v2/2': _sweep_with(True, True, name='kalmex_work_sweep_v2'),
    'public.kalmex_chat_release_turns/2': _d_release,
    'public.kalmex_agent_receipt_record/7': _d_agent_receipt,
    'public.kalmex_fact_forget_finish/2': _d_fact_finish,
    'public.kalmex_fact_forget_soft/4': _d_fact_forget_soft,
    'public.kalmex_fact_restore/4': _d_fact_restore, 'public.kalmex_mind_facts_back/3': _d_mind_facts_back,
    'public.kalmex_fact_remember/3': _d_fact_remember('kalmex_fact_remember'),
    'public.kalmex_fact_remember_v2/3': _d_fact_remember('kalmex_fact_remember_v2'),
    'public.kalmex_fact_correct/5': lambda s: person('kalmex_fact_correct', s.t['ws'], s.fact[0], 'Friday', None, None),
    'public.kalmex_fact_undo/2': lambda s: person('kalmex_fact_undo', s.t['ws'], s.fact[0]),
    'public.kalmex_fact_confirm/2': _d_fact_confirm,
    'public.kalmex_chat_trash/2': _d_chat_trash,
    'public.kalmex_chat_restore/2': _d_chat_restore,
    'public.kalmex_chat_erase/2': _d_chat_erase,
    'public.kalmex_outbox_claim/3': _d_outbox_claim,
    'public.kalmex_research_save/5': _d_research_save,
}


# the two sides of a crossing known from the map alone: a writer holding the ask (the tap's origin request), and the
# trip that begins a tap on it (the origin's key share)
def _x8_routing(s):
    return person('kalmex_request_routing_add', s.t['ws'], s.ask, {'retries': 1})


def _x8_begin(s):
    ask = s.ask
    return lambda c, s: trip(c, s.t, s.cid, str(uuid.uuid4()), usd=None, message='Stop it', origin='form',
                             origin_ref=ask)


EXTRA = {'routing-on-the-ask': _x8_routing, 'begin-a-tap': _x8_begin}
RACED = {**DRIVERS, STOP: _d_stop}      # what the matrix pairs


# ------------------------------------------------------------------ the race machinery

CYCLES: list = []  # each deadlock's report (the cycle's detail and the statement context), emitted by judge


def _state(exc: BaseException) -> str:
    if isinstance(exc, psycopg.Error):
        if exc.sqlstate == '55P03' and 'lock timeout' in str(exc):
            return 'lock-timeout'
        if exc.sqlstate == '40P01':
            CYCLES.append({'detail': exc.diag.message_detail, 'context': exc.diag.context})
        return exc.sqlstate or type(exc).__name__
    return type(exc).__name__


def waiting(c, pid, retrying=False) -> bool:
    row = c.execute('select wait_event_type, wait_event from pg_stat_activity where pid = %s', (pid,)).fetchone()
    return bool(row) and (row[0] in ('Lock', 'LWLock') or (retrying and row == ('Timeout', 'PgSleep')))


def run_pair(s, a, b, holds=(), forced=False):
    """a, b: (name, run). holds: [(sql, args)] each held by its own helper session until released. forced: start a,
    wait until it waits on a lock, start b, wait until it waits, then release the helpers in order."""
    res, pids, took = {}, {}, {}
    helpers = []
    for sql, args in holds:
        h = psycopg.connect(s.t['s'].stack.dsn())
        h.execute(sql, args)
        helpers.append(h)
    gate = threading.Barrier(2)

    def go(name, fn):
        start = time.monotonic()
        try:
            with db(s.t['s']) as c:
                pids[name] = c.info.backend_pid
                c.execute("set lock_timeout = '10s'")
                if not forced:
                    gate.wait(10)
                fn(c, s)
            res[name] = 'ok'
        except BaseException as exc:  # noqa: BLE001 - every answer is recorded
            res[name] = _state(exc)
        took[name] = time.monotonic() - start

    threads = []
    with db(s.t['s']) as mon:
        for name, fn in (a, b):
            th = threading.Thread(target=go, args=(name, fn))
            th.start()
            threads.append(th)
            if forced:
                end = time.time() + 5
                while time.time() < end and name not in res and not (name in pids and waiting(mon, pids[name])):
                    time.sleep(0.01)
        for h in helpers:
            h.commit()
            h.close()
            time.sleep(0.02)
    for th in threads:
        th.join(60)
    return res, took


def run_many(s, paths, holds=(), forced=False):
    """run_pair for any number of paths: forced, each starts after the one before waits on a lock."""
    res, pids, took = {}, {}, {}
    helpers = []
    for sql, args in holds:
        h = psycopg.connect(s.t['s'].stack.dsn())
        h.execute(sql, args)
        helpers.append(h)
    gate = threading.Barrier(len(paths))

    def go(name, fn):
        start = time.monotonic()
        try:
            with db(s.t['s']) as c:
                pids[name] = c.info.backend_pid
                c.execute("set lock_timeout = '10s'")
                if not forced:
                    gate.wait(10)
                fn(c, s)
            res[name] = 'ok'
        except BaseException as exc:  # noqa: BLE001 - every answer is recorded
            res[name] = _state(exc)
        took[name] = time.monotonic() - start

    threads = []
    with db(s.t['s']) as mon:
        for name, fn in paths:
            th = threading.Thread(target=go, args=(name, fn))
            th.start()
            threads.append(th)
            if forced:
                end = time.time() + 5
                while time.time() < end and name not in res:
                    if name in pids and waiting(mon, pids[name], retrying=name.startswith('forget')):
                        break
                    time.sleep(0.01)
        for h in helpers:
            h.commit()
            h.close()
            time.sleep(0.02)
    for th in threads:
        th.join(60)
    return res, took


def invariants(c, cid):
    bad = c.execute('select count(*) from public.kalmex_work_items where conversation_id = %s and item_number is null',
                    (cid,)).fetchone()[0]
    dup = c.execute('select count(*) - count(distinct item_number) from public.kalmex_work_items where conversation_id = %s',
                    (cid,)).fetchone()[0]
    two = c.execute('select count(*) from (select request_id from public.kalmex_request_answers where conversation_id = %s '
                    'group by request_id having count(*) > 1) x', (cid,)).fetchone()[0]
    return [] if (bad, dup, two) == (0, 0, 0) else [f'items without a number {bad}, numbers twice {dup}, '
                                                       f'requests with two answers {two}']


def one_round(t, first, second, mode, forced, holds_of=None):
    with db(t['s']) as c:
        s = Scene(c, t, mode)
        try:
            prep = {**RACED, **EXTRA}
            # a driver whose scene is a trashed chat is prepared last (the chat trash)
            order = sorted((first, second), key=lambda k: getattr(prep[k], 'late', False))
            made = {k: prep[k](s) for k in order}
            ra, rb = made[first], made[second]
        except psycopg.Error as exc:
            # the two seeds ask for states of one row that exclude each other (an item waiting for its form and an
            # action claimed while it runs): this round races nothing; counted apart, never taken for a race
            return {first: 'seed', second: 'seed', 'seed': f'{exc.sqlstate} ' + str(exc).splitlines()[0]}, {}, []
        holds = holds_of(c, s) if holds_of else ([('select pg_advisory_xact_lock(hashtextextended(%s::text, 0))',
                                                   (s.cid,))] if forced else [])
        res, took = run_pair(s, (first, ra), (second, rb), holds=holds, forced=forced)
        broken = invariants(c, s.cid)
    return res, took, broken


def judge(label, rounds):
    dead = sum(1 for r, _, _ in rounds if '40P01' in r.values())
    timeouts = sum(1 for r, _, _ in rounds if 'lock-timeout' in r.values())
    slow = sum(1 for _, tk, _ in rounds if max(tk.values(), default=0) > 10)
    other = sorted({v for r, _, _ in rounds for k, v in r.items()
                    if k != 'seed' and v not in ALLOWED and v not in ('40P01', 'lock-timeout', 'seed')})
    seeds = sum(1 for r, _, _ in rounds if 'seed' in r)
    broken = [b for _, _, bs in rounds for b in bs]
    both = sum(1 for r, _, _ in rounds if set(r.values()) == {'ok'})
    emit(kind='race', label=label, rounds=len(rounds), deadlocks=dead, timeouts=timeouts, slow=slow, both_ok=both,
         other=other, broken=broken[:3], cycles=CYCLES[:], seed_conflicts=seeds)
    for cy in CYCLES:
        print(f'DEADLOCK CYCLE ({label}):\n{cy["detail"]}\nCONTEXT:\n{cy["context"]}', flush=True)
    CYCLES.clear()
    return dead, timeouts, slow, other, broken


# ------------------------------------------------------------------ completeness

@pytest.mark.parametrize('path', [k for k in DRIVERS if k.startswith('public.kalmex_mind_')])
def test_loop_driver_writes_with_its_authors_token(t5, path):
    with db(t5['s']) as c:
        scene = Scene(c, t5, 'received')
        run = DRIVERS[path](scene)
        result = run(c, scene)
        assert result
        if path == 'public.kalmex_mind_document/5':
            assert result['result_id']


def test_every_entry_point_has_a_driver():
    _, entries = lock_order.check()
    assert set(DRIVERS) == set(entries), (sorted(set(entries) - set(DRIVERS)), sorted(set(DRIVERS) - set(entries)))


# ------------------------------------------------------------------ the seven measured crossings, and the map's

CROSSINGS = {
    # label: (path a, path b, mode, the row a helper holds in a forced round: fn(scene) -> [(sql, args)])
    'legacy delegate vs leased delegate': (
        'public.kalmex_request_outcome/3', 'public.kalmex_request_outcome/4', 'received',
        lambda c, s: [('select pg_advisory_xact_lock(hashtextextended(%s::text, 0))', (s.cid,))]),
    'leased fail of a working request vs Stop': (
        'public.kalmex_request_fail/4', STOP, 'item',
        lambda c, s: [('select 1 from public.kalmex_requests where id = %s for update', (s.iw[1],))]),
    'trip replay vs Stop of its item': (
        STOP, 'public.kalmex_front_begin/10', 'item',
        lambda c, s: [('select 1 from public.kalmex_requests where id = %s for update', (s.iw[1],))]),
    'legacy fail vs Stop': (
        STOP, 'public.kalmex_request_fail/3', 'item',
        lambda c, s: [('select 1 from public.kalmex_work_items where id = %s for update', (s.iw[0],)),
                      ('select 1 from public.kalmex_requests where id = %s for update', (s.iw[1],))]),
    'old release of turns vs legacy answer': (
        'public.kalmex_request_answer/3', 'public.kalmex_chat_release_turns/2', 'received',
        lambda c, s: [('select 1 from public.kalmex_chat_turns where id = %s for update', (s.rl[0],))]),
    'legacy delegate vs trip replay of it': (
        'public.kalmex_request_outcome/3', 'public.kalmex_front_begin/10', 'received',
        lambda c, s: [('select 1 from public.kalmex_requests where id = %s for update', (s.rl[0],))]),
    'approval event vs engine update': (
        'public.kalmex_work_update/4', 'public.kalmex_request_event_v2/6', 'item',
        lambda c, s: [('select 1 from public.kalmex_requests where id = %s for update', (s.iw[1],))]),
    'the begin of a tap vs a writer holding its origin request (the ask)': (
        'routing-on-the-ask', 'begin-a-tap', 'item',
        lambda c, s: [('select 1 from public.kalmex_requests where id = %s for update', (s.ask,))]),
    'front release vs a leased writer': (
        'public.kalmex_request_live/7', 'public.kalmex_front_release/4', 'received',
        lambda c, s: [('select 1 from kalmex_private.front_leases where request_id = %s for update', (s.rr[0],))]),
}


@pytest.fixture(scope='module', autouse=True)
def forget_rows_go_with_the_file(team):
    """The rounds leave about 1,100 requests open in this file's business, and every finished forget hides each open
    request: some 317,000 rows. The row rules read that table for every business, so the files that share this database
    (test_speed_row_rules.py) were timed with them. They go when the file is done, and the vacuum gives the pages back."""
    yield
    with db(team['s']) as c:
        c.execute('delete from kalmex_private.model_hidden where user_id = %s', (team['ws'],))
        c.execute('vacuum (analyze) kalmex_private.model_hidden')


@pytest.fixture(scope='module')
def roomy(t5):
    with db(t5['s']) as c:
        limit = c.execute('select unfinished_work from kalmex_private.chat_limits').fetchone()[0]
        c.execute('update kalmex_private.chat_limits set unfinished_work = 50')
    yield t5
    with db(t5['s']) as c:
        c.execute('update kalmex_private.chat_limits set unfinished_work = %s', (limit,))


@pytest.fixture
def stater_may_erase(roomy):
    """Who states and deletes the business fact here is an admin, with private chats of their own like any member: a member may
    not delete one for good (test_fact_erase_role_db.py)."""
    t = roomy
    change = 'update public.workspace_members set role = %s where workspace_id = %s and user_id = %s'
    with db(t['s']) as c:
        c.execute(change, ('admin', t['ws'], t['member'].user_id))
    yield
    with db(t['s']) as c:
        c.execute(change, ('member', t['ws'], t['member'].user_id))


@pytest.mark.parametrize('label', list(CROSSINGS))
def test_crossing(roomy, label):
    """A crossing: CROSS_ROUNDS natural rounds and 5 forced rounds, 0 deadlocks, 0 timeouts."""
    a, b, mode, holds = CROSSINGS[label]
    t = roomy
    natural = [one_round(t, a, b, mode, False) for _ in range(CROSS_ROUNDS)]
    forced = [one_round(t, a, b, mode, True, holds) for _ in range(5)]
    got = judge(label + ', natural', natural), judge(label + ', forced', forced)
    for dead, timeouts, slow, other, broken in got:
        assert (dead, timeouts, slow, broken) == (0, 0, 0, []), (label, got)
        assert other == [], (label, other)


# ------------------------------------------------------------------ the matrix: every pair

def _pairs():
    keys = sorted(RACED)
    if PAIRS:
        assert all(a in RACED and b in RACED for a, b in PAIRS), PAIRS
        return list(PAIRS)
    if ONLY:
        keep = {k for k in keys if any(o in k for o in ONLY)}
        return [p for p in combinations(keys, 2) if keep & set(p)]
    if not FULL:            # every check run: the paths of CROSSINGS, each pair among them
        core = sorted({k for a, b, _, _ in CROSSINGS.values() for k in (a, b) if k in RACED})
        return list(combinations(core, 2))
    return list(combinations(keys, 2))


def test_matrix_every_pair(roomy):
    """Every pair of paths (KALMEX_LOCK_MATRIX=full; by default the pairs among the paths of CROSSINGS, a
    few minutes), in a new chat each round, in both scenes: the forced interleaving with the chat's lock held (both
    orders) and MATRIX_ROUNDS natural rounds at a barrier."""
    t = roomy
    failures, n = [], 0
    for a, b in _pairs()[FROM:]:
        rounds = []
        for k in range(MATRIX_ROUNDS):
            rounds.append(one_round(t, a, b, ('received', 'item')[k % 2], False))
        for _ in range(FORCED):
            for mode in ('received', 'item'):
                rounds.append(one_round(t, a, b, mode, True))
                rounds.append(one_round(t, b, a, mode, True))
        n += len(rounds)
        dead, timeouts, slow, other, broken = judge(f'{a} x {b}', rounds)
        if dead or timeouts or slow or other or broken:
            failures.append((a, b, dead, timeouts, slow, other, broken[:1]))
    emit(kind='matrix', pairs=len(_pairs()), rounds=n, failures=failures)
    print(f'matrix: {len(_pairs())} pairs, {n} rounds, {len(failures)} failing pairs')
    assert failures == [], failures


# ------------------------------------------------------------------ a fact forget raced

def _forget_whole(ws, fid):
    """A forget as the program makes it: its begin, then its finish, each its own call."""
    def run(c, s):
        forget_id = person('kalmex_fact_forget_begin', ws, fid)(c, s)
        return person('kalmex_fact_forget_finish', ws, forget_id)(c, s)
    return run


def _forget(c, t, s, how, turn):
    """how: `whole` races the begin and the finish, `finish` the finish of a forget that began before."""
    fid, word = remember_from(c, t, turn)
    if how == 'finish':
        with as_person(c, t['owner'], t['ws']):
            forget_id = call(c, 'kalmex_fact_forget_begin', t['ws'], fid)
        return word, person('kalmex_fact_forget_finish', t['ws'], forget_id)
    return word, _forget_whole(t['ws'], fid)


def _forget_scene(c, t, scene, how):
    """One chat and the paths that race a forget there. Returns the scene, the paths (a path
    whose name starts with 'forget' is a forget) and the (turn, word) pairs every forget must have redacted.
      legacy   two legacy writers: A fails a working request (its turn mirrored after its event), B answers a received
               one (mirrored before); the word in both messages (a measured lock cycle)
      leased   the same with the role's leased writers
      forgets  two forgets of one business at once, each its own word
      oldchat  the old chat: a working turn past the stale limit, its commit and the chat's release of turns"""
    s = Scene(c, t, 'item')
    word = f'w{uuid.uuid4().hex[:8]}'
    if scene == 'legacy':
        a = begin(c, t['owner'], t['ws'], s.cid, message=f'Look at {word}')[0]
        with as_person(c, t['owner'], t['ws']):
            call(c, 'kalmex_request_outcome', t['ws'], a, _delegate_work('Writer A work'))
        b = begin(c, t['owner'], t['ws'], s.cid, message=f'And {word}')[0]
        writers = [('B answers', person('kalmex_request_answer', t['ws'], b, {'kind': 'answer', 'text': 'Four.'})),
                   ('A fails', person('kalmex_request_fail', t['ws'], a, {'code': 'failed', 'plain_key': 'failed'}))]
        _, forget = _forget(c, t, s, how, a)
        return s, [writers[0], ('forget', forget), writers[1]], [(a, word)]
    if scene == 'leased':
        a, la, _, _ = role_request(c, t, cid=s.cid, message=f'Look at {word}')
        _as(c, t, 'kalmex_request_outcome', t['ws'], a, _delegate_work('Writer A work'), la)
        b, lb, _, _ = role_request(c, t, cid=s.cid, message=f'And {word}')
        writers = [('B answers', lambda c2, s2: _as(c2, t, 'kalmex_request_outcome', t['ws'], b, {
                       'outcome': 'answer', 'answer': {'text': 'Four.'}}, lb)),
                   ('A fails', lambda c2, s2: _as(c2, t, 'kalmex_request_fail', t['ws'], a,
                                                  {'code': 'front_failed', 'plain_key': 'failed'}, la))]
        _, forget = _forget(c, t, s, how, a)
        return s, [writers[0], ('forget', forget), writers[1]], [(a, word)]
    if scene == 'forgets':
        other = f'w{uuid.uuid4().hex[:8]}'
        a = begin(c, t['owner'], t['ws'], s.cid, message=f'Look at {word}')[0]
        b = begin(c, t['owner'], t['ws'], s.cid, message=f'And {other}')[0]
        w1, f1 = _forget(c, t, s, 'whole', a)
        w2, f2 = _forget(c, t, s, 'whole', b)
        return s, [('forget one', f1), ('forget two', f2)], [(a, w1), (b, w2)]
    assert scene == 'oldchat', scene
    turn = str(uuid.uuid4())
    c.execute('insert into public.kalmex_chat_turns (id, user_id, conversation_id, author_id, message) '
              'values (%s, %s, %s, %s, %s)',
              (turn, t['ws'], s.cid, t['owner'].user_id, f'An old chat message {word}'))   # as the first-generation begin made it
    _age_legacy_turn(c, turn)
    _, forget = _forget(c, t, s, how, turn)
    paths = [('forget', forget),
             ('release', person('kalmex_chat_release_turns', t['ws'], s.cid))]
    return s, paths, [(turn, word)]


@pytest.mark.parametrize('path', ['public.kalmex_agent_receipt_record/7', 'public.kalmex_chat_approval_propose_v2/8'])
def test_the_receipt_and_recall_drivers_answer_alone(roomy, path):
    """The two entry points that write through a trigger or an unqualified call have drivers that answer when run
    alone, in both scenes, so their matrix rounds race a real write."""
    t = roomy
    for mode in ('received', 'item'):
        with db(t['s']) as c:
            s = Scene(c, t, mode)
            run = DRIVERS[path](s)
        res, _ = run_many(s, [(path, run)])
        assert res == {path: 'ok'}, (mode, res)


def _calm(t, path):
    """Each scene's run of one driver alone: [(mode, 'ok' or the error's first line)]."""
    out = []
    for mode in ('received', 'item'):
        with db(t['s']) as c:
            s = Scene(c, t, mode)
            try:
                run = RACED[path](s)
            except psycopg.Error as exc:
                out.append((mode, 'prepare: ' + str(exc).splitlines()[0]))
                continue
            try:
                with c.transaction(force_rollback=True):
                    run(c, s)
                out.append((mode, 'ok'))
            except psycopg.Error as exc:
                out.append((mode, f'{exc.sqlstate} ' + str(exc).splitlines()[0]))
    return out


def test_every_driver_completes_a_call_in_a_calm_run(roomy):
    """A driver that is only ever refused (for its role, its data or its state) races nothing
    past its first check. Run alone, in a calm database, every driver completes at least one real call (counted per
    driver over both scenes), whatever the error code of a refusal."""
    t = roomy
    never, done = {}, {}
    for path in sorted(RACED):
        got = _calm(t, path)
        done[path] = sum(1 for _, r in got if r == 'ok')
        if not done[path]:
            never[path] = got
    emit(kind='calm', completed=done)
    print('calm runs completed (of 2 scenes):', json.dumps(done))
    assert never == {}, json.dumps(never, indent=1)


TRASH_PATHS = {
    # path: (what it answers with the review files applied, what it answers without them: refused)
    'public.kalmex_chat_trash/2': ({'outcome': 'trashed'}, {'outcome': 'unavailable'}),
    'public.kalmex_chat_restore/2': ({'outcome': 'restored'}, {'outcome': 'restored'}),
    'public.kalmex_chat_erase/2': ({'outcome': 'erased'}, {'outcome': 'unavailable'}),
    'public.kalmex_outbox_claim/3': ('token', 'token'),
    'public.kalmex_research_save/5': ('id', 'id'),
}


def test_the_chat_trash_drivers_reach_their_work(roomy):
    """The chat trash's drivers do their real work when run alone on a calm chat: trash,
    restore and erase change the chat (not only a refusal), the claim takes its notice, the late-write inserts land.
    Without the review files trash and erase refuse before any lock."""
    t = roomy
    with db(t['s']) as c:
        ready = c.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()') is not null").fetchone()[0]
    got = {}
    for path, (want_ready, want_n) in TRASH_PATHS.items():
        with db(t['s']) as c:
            s = Scene(c, t, 'received')
            run = DRIVERS[path](s)
        res = {}

        def keep(c2, s2, run=run, res=res):
            res['answer'] = run(c2, s2)
        outcome, _ = run_many(s, [(path, keep)])
        want = want_ready if ready else want_n
        answer = res.get('answer')
        if isinstance(want, str):
            got[path] = (outcome[path], isinstance(answer, dict) and answer.get(want) is not None)
            assert got[path] == ('ok', True), (path, outcome, answer)
        else:
            got[path] = (outcome[path], {k: answer.get(k) for k in want} if isinstance(answer, dict) else answer)
            assert got[path] == ('ok', want), (path, outcome, answer)
    emit(kind='trash-drivers', ready=ready, got=got)


def _idle_trashed(c, t):
    """A chat whose one request was answered (nothing received or working: the erase passes its blocker), a business
    fact stated in that request's turn, and the chat in the trash. Returns (scene, request id, fact id, word)."""
    s = Scene(c, t, 'received')
    word = f'w{uuid.uuid4().hex[:8]}'
    rid = begin(c, t['owner'], t['ws'], s.cid, message=f'Look at {word}')[0]
    with as_person(c, t['owner'], t['ws']):
        call(c, 'kalmex_request_answer', t['ws'], rid, {'kind': 'answer', 'text': 'Four.'})
    fid, _ = remember_from(c, t, rid)
    _trashed(s)
    return s, rid, fid, word


def _idle_other(c, t, s, rid, fid, word, other):
    """The path that races the erase on the idle trashed chat (its seed made here, in the setup connection)."""
    ws = t['ws']
    if other == 'forget':
        return _forget_whole(ws, fid)
    if other == 'receipt':
        return server('kalmex_request_receipt_record', ws, s.cid, rid, None, None, None, None, f'lock-{uuid.uuid4().hex}',
                      {'status': 'done', 'kind': 'record', 'action': 'Read a page', 'summary': 'Read a page'})
    if other == 'agent receipt':
        return server('kalmex_agent_receipt_record', ws, s.cid, rid, None, None, f'idle-{uuid.uuid4().hex[:8]}',
                      {'status': 'done', 'kind': 'send', 'action': 'Send it'})
    if other == 'event':
        return person('kalmex_request_event_v2', ws, s.cid, rid, 'approval.opened', {'approval_id': str(uuid.uuid4())},
                      str(uuid.uuid4()))
    return DRIVERS[other](s)


IDLE_OTHERS = ['forget', 'receipt', 'agent receipt', 'event', 'public.kalmex_research_save/5',
               'public.kalmex_outbox_claim/3', 'public.kalmex_chat_restore/2', 'public.kalmex_chat_trash/2']


@pytest.mark.parametrize('other', IDLE_OTHERS)
def test_erase_races_on_an_idle_trashed_chat(roomy, other):
    """The final erase does its whole work only on an idle trashed chat, so the matrix's busy scenes race only its lock
    part. Here the chat is idle and trashed, and a path that may still act on it (the forget, which scans every turn of
    the business; the server's receipts and late writes; the event; the outbox claim; restore and trash) races the
    erase: CROSS_ROUNDS natural rounds and 5 forced rounds in each order (a helper holds the chat's lock, each path
    starts after the one before waits). No deadlock, no timeout, every answer allowed, and an erase that answers erased
    leaves no turn and no request of the chat."""
    if other.startswith('public.') and other not in DRIVERS:
        pytest.skip(other)
    t = roomy
    with db(t['s']) as c:
        ready = c.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()') is not null").fetchone()[0]
    if not ready:
        pytest.skip('the final erase acts only with the review files applied (release N refuses it before any lock)')
    rounds, erased = [], 0
    for forced, erase_first in [(False, True)] * CROSS_ROUNDS + [(True, True)] * 5 + [(True, False)] * 5:
        with db(t['s']) as c:
            s, rid, fid, word = _idle_trashed(c, t)
            try:
                ra = _idle_other(c, t, s, rid, fid, word, other)
            except psycopg.Error as exc:
                rounds.append(({'seed': f'{exc.sqlstate} ' + str(exc).splitlines()[0]}, {}, []))
                continue
            res_e = {}

            def erase(c2, s2, res_e=res_e, ws=t['ws'], cid=s.cid):
                with as_person(c2, t['owner'], ws):
                    res_e['answer'] = call(c2, 'kalmex_chat_erase', ws, cid)
            paths = [('erase', erase), (other, ra)] if erase_first else [(other, ra), ('erase', erase)]
            holds = [('select pg_advisory_xact_lock(hashtextextended(%s::text, 0))', (s.cid,))] if forced else []
            res, took = run_many(s, paths, holds=holds, forced=forced)
            broken = invariants(c, s.cid)
            if (res_e.get('answer') or {}).get('outcome') == 'erased':
                erased += 1
                left = c.execute('select (select count(*) from public.kalmex_chat_turns where conversation_id = %s) + '
                                 '(select count(*) from public.kalmex_requests where conversation_id = %s)',
                                 (s.cid, s.cid)).fetchone()[0]
                if left:
                    broken.append(f'{left} turns or requests left after the erase')
            elif res.get('erase') == 'ok' and (res_e.get('answer') or {}).get('outcome') not in ('busy', 'not_found',
                                                                                               'erased'):
                broken.append(f'erase answered {res_e.get("answer")}')
        rounds.append((res, took, broken))
    dead, timeouts, slow, other_codes, broken = judge(f'erase vs {other} (idle trashed chat)', rounds)
    emit(kind='idle-erase', other=other, erased=erased, rounds=len(rounds))
    print(f'erase vs {other}: {len(rounds)} rounds, erased {erased}, deadlocks {dead}', flush=True)
    assert (dead, timeouts, slow, broken[:3], other_codes) == (0, 0, 0, [], []), \
        (dead, timeouts, slow, broken[:3], other_codes)
    assert erased, 'the erase never did its work in these rounds'


def test_every_driver_is_allowed_to_call_its_path(roomy):
    """A driver that calls its path with a role the path is not granted to is refused every round (permission
    denied) and races nothing : run alone, no driver is refused
    for its role, in either scene."""
    t = roomy
    denied = []
    for path in sorted(DRIVERS):
        for mode in ('received', 'item'):
            with db(t['s']) as c:
                s = Scene(c, t, mode)
                run = DRIVERS[path](s)
                try:
                    with c.transaction(force_rollback=True):
                        run(c, s)
                except psycopg.Error as exc:
                    if 'permission denied' in str(exc):
                        denied.append((path, mode, str(exc).splitlines()[0]))
    assert denied == [], denied


@pytest.mark.parametrize('path', ['public.kalmex_fact_forget_finish/2'])
def test_a_fact_forget_driver_forgets_alone(roomy, path):
    """The fact forget driver, run alone in its own transaction, forgets: it answers, and the word is gone from the
    turn that stated it (so its rounds in the matrix race a real forget, not a refusal)."""
    t = roomy
    with db(t['s']) as c:
        s = Scene(c, t, 'received')
        run = DRIVERS[path](s)
        fid, word = s.fact
        turn = s.legacy_request()
    res, _ = run_many(s, [(path, run)])
    with db(t['s']) as c:
        left = c.execute('select count(*) from public.kalmex_chat_turns where id = %s and message like %s',
                         (turn, f'%{word}%')).fetchone()[0]
    assert (res, left) == ({path: 'ok'}, 0)


FORGET_RACES = [('legacy', 'whole'), ('leased', 'whole'), ('forgets', 'both'), ('oldchat', 'whole'),
                ('legacy', 'finish'), ('leased', 'finish'), ('oldchat', 'finish')]


@pytest.mark.parametrize('scene,how', FORGET_RACES, ids=[f'{a}-{b}' for a, b in FORGET_RACES])
def test_fact_forget_races(roomy, scene, how):
    """A forget locks the requests of the turns it redacts (in id order, waited for), then the
    turns, never the chat's lock. Raced against two legacy writers of one chat (a measured lock cycle), the leased
    writers, another forget of the business, and the old chat's commit and release of turns: CROSS_ROUNDS natural
    rounds (all at a barrier) and 5 forced (a helper holds the chat's lock; each path starts after the one before
    waits). No deadlock, no timeout, every forget answers, and after every round every targeted turn is redacted."""
    t = roomy
    rounds = []
    for forced in [False] * CROSS_ROUNDS + [True] * 5:
        with db(t['s']) as c:
            s, paths, targets = _forget_scene(c, t, scene, how)
            holds = [('select pg_advisory_xact_lock(hashtextextended(%s::text, 0))', (s.cid,))] if forced else []
            res, took = run_many(s, paths, holds=holds, forced=forced)
            broken = invariants(c, s.cid)
            for turn, word in targets:
                left = c.execute('select count(*) from public.kalmex_chat_turns where id = %s and message like %s',
                                 (turn, f'%{word}%')).fetchone()[0]
                if left:
                    broken.append(f'the word {word} stayed in turn {turn}')
            if any(v != 'ok' for k, v in res.items() if k.startswith('forget')):
                broken.append(f'a forget did not answer: {res}')
        rounds.append((res, took, broken))
    dead, timeouts, slow, other, broken = judge(f'fact forget ({how}) vs {scene}', rounds)
    assert (dead, timeouts, slow, broken[:3], other) == (0, 0, 0, [], []), (dead, timeouts, slow, broken[:3], other)


# The forget, on the same migrated stack as the race matrix.

def _f1_answer(c, t, person_, chat, message, answer):
    rid = begin(c, person_, t['ws'], chat, message=message)[0]
    with as_person(c, person_, t['ws']):
        call(c, 'kalmex_request_answer', t['ws'], rid, {'kind': 'answer', 'text': answer})
    return rid


def _f1_remember(c, t, person_, rid, quote, **fields):
    data = {'scope': 'business', 'subject': uuid.uuid4().hex, 'label': 'Service day',
            'value': 'Thursday', 'quote': quote, **fields}
    with as_person(c, person_, t['ws']):
        return call(c, 'kalmex_fact_remember', t['ws'], rid, [data])[0]['id']


def _f1_forget(c, t, person_, fid) -> dict:
    with as_person(c, person_, t['ws']):
        return call(c, 'kalmex_fact_forget_finish', t['ws'], call(c, 'kalmex_fact_forget_begin', t['ws'], fid))


def _f1_hidden(c, t, rid, kind='request'):
    return c.execute('select kalmex_private.model_is_hidden(%s, %s, %s)',
                     (t['ws'], kind, rid)).fetchone()[0]


@pytest.mark.usefixtures('stater_may_erase')
def test_f1_A1_A2_A6_D1_only_the_staters_source_words_change(roomy):
    t = roomy
    owner, member = t['owner'], t['member']
    private = new_chat(t['s'], owner, t['ws'])
    shared = new_chat(t['s'], owner, t['ws'])
    own = new_chat(t['s'], member, t['ws'])
    with db(t['s']) as c:
        private_rid = _f1_answer(c, t, owner, private, 'Please use the code.', 'The code stays.')
        shared_rid = _f1_answer(c, t, owner, shared, 'Please send the invoice.', 'The invoice stays.')
        with as_person(c, owner, t['ws']):
            call(c, 'kalmex_chat_share', t['ws'], shared, True)
        source = _f1_answer(c, t, member, own, 'Remember the service day.', 'The service day is Thursday.')
        fid = _f1_remember(c, t, member, source, 'the')
        with as_person(c, member, t['ws']):
            # Replacing the word inside this near-limit event would grow it beyond the event's byte check.
            call(c, 'kalmex_request_event_v2', t['ws'], own, source, 'notice',
                 {'code': 'web_search', 'text': 'the ' * 8050}, str(uuid.uuid4()))
        sql = """select q.id::text, row_to_json(q)::text, row_to_json(a)::text
          from public.kalmex_requests q join public.kalmex_request_answers a on a.request_id = q.id
          where q.id = any(%s::uuid[]) order by q.id"""
        before = c.execute(sql, ([private_rid, shared_rid],)).fetchall()
        event_sql = """select row_to_json(e)::text from public.kalmex_request_events e
          where e.conversation_id = %s and e.type <> 'memory.hidden' order by e.seq"""
        events_before = c.execute(event_sql, (own,)).fetchall()
        answer_sql = "select row_to_json(a)::text from public.kalmex_request_answers a where a.request_id = %s"
        answer_before = c.execute(answer_sql, (source,)).fetchone()
        assert _f1_forget(c, t, member, fid) == {'forgotten': 1, 'refused': 0, 'places': {}}
        assert before == c.execute(sql, ([private_rid, shared_rid],)).fetchall()
        # Permanent erase reaches the copies in the events and the stored reply too.
        # No unrelated event, field or word changes, even at the byte limit.
        def erased(raw):
            return (raw.replace('the ' * 8050, ('[forgotten] ' * 8050)[:4 * 8050])
                    .replace('Remember the service day.', 'Remember [forgotten] service day.')
                    .replace('The service day is Thursday.', '[forgotten] service day is [forgotten].'))

        assert [(json.loads(erased(text)),) for text, in events_before] == [
            (json.loads(text),) for text, in c.execute(event_sql, (own,))]
        assert json.loads(erased(answer_before[0])) == json.loads(c.execute(answer_sql, (source,)).fetchone()[0])
        assert c.execute('select reply from public.kalmex_chat_turns where id = %s',
                         (source,)).fetchone() == ('[forgotten] service day is [forgotten].',)
        assert not _f1_hidden(c, t, private_rid) and not _f1_hidden(c, t, shared_rid)
        assert _f1_hidden(c, t, source)
        assert c.execute("""select q.message, q.removed_at is not null, m.message, d.title
            from public.kalmex_requests q join public.kalmex_chat_turns m on m.id = q.id
            join public.kalmex_chat_directory d on d.id = q.conversation_id where q.id = %s""",
                         (source,)).fetchone() == ('-', True, '-', 'New chat')
        assert c.execute("""select request_id, data from public.kalmex_request_events
            where conversation_id = %s and type = 'memory.hidden'""", (own,)).fetchall() == [
                (None, {'code': 'forgotten'})]


def test_f1_memory_hidden_has_one_writer(roomy):
    """No check on the event table (the migration guard refuses a new check there): the one
    writer of memory.hidden takes no type and no data from its caller, nobody but the owner's functions may call it,
    and every writer that takes a type from its caller refuses memory.hidden."""
    t = roomy
    with db(t['s']) as c:
        writers = {r[0] for r in c.execute(
            "select n.nspname || '.' || p.proname from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
            "where p.prosrc like '%memory.hidden%' and n.nspname not in ('pg_catalog', 'information_schema') "
            "and not exists (select 1 from pg_depend d where d.objid = p.oid and d.deptype = 'e')").fetchall()}
        assert writers == {'kalmex_private.memory_hidden_note'}, writers
        assert c.execute("select array(select r from unnest(array['public', 'anon', 'authenticated', 'service_role']) r "
                         "where r = 'public' and has_function_privilege('anon', "
                         "'kalmex_private.memory_hidden_note(uuid, uuid)', 'execute') "
                         "or r <> 'public' and has_function_privilege(r, "
                         "'kalmex_private.memory_hidden_note(uuid, uuid)', 'execute'))").fetchone()[0] == []
        rid, lease, cid, _ = role_request(c, t)
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            with c.transaction():
                _as(c, t, 'kalmex_request_note_v2', t['ws'], rid, lease, 'memory.hidden', {'code': 'forgotten'},
                    str(uuid.uuid4()))
        chat = new_chat(t['s'], t['owner'], t['ws'])
        source = begin(c, t['owner'], t['ws'], chat, message='A plain question.')[0]
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            with c.transaction():
                with as_person(c, t['owner'], t['ws']):
                    call(c, 'kalmex_request_event_v2', t['ws'], chat, source, 'memory.hidden', {'code': 'forgotten'},
                         str(uuid.uuid4()))
        assert c.execute("select count(*) from public.kalmex_request_events where conversation_id = any(%s::uuid[]) "
                         "and type = 'memory.hidden'", ([cid, chat],)).fetchone()[0] == 0


def _send_while_open(t, hold):
    """`hold` runs as a member in one open transaction; meanwhile the owner sends a message in another chat (the live
    release's ingress, kalmex_request_begin). The send's outcome: 'ok' or its SQLSTATE."""
    s, owner, member = t['s'], t['owner'], t['member']
    m_chat, o_chat = new_chat(s, member, t['ws']), new_chat(s, owner, t['ws'])
    with db(s) as c:
        rid = _f1_answer(c, t, member, m_chat, f'Our gate code is G{uuid.uuid4().hex[:5]}.', 'Ok.')
        fid = _f1_remember(c, t, member, rid, 'gate', label='Gate', value='G')
    with db(s) as holder, db(s) as c:
        with holder.transaction():
            holder.execute('set local role authenticated')
            holder.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(member.claims),))
            holder.execute("select set_config('request.headers', %s, true)",
                           (json.dumps({'x-kalmex-workspace': t['ws']}),))
            hold(holder, rid, fid)
            try:
                begin(c, owner, t['ws'], o_chat, message='An unrelated question in another chat.')
                return 'ok'
            except psycopg.Error as exc:
                return exc.sqlstate


@pytest.mark.usefixtures('stater_may_erase')
@pytest.mark.parametrize('change', ['remember', 'correct', 'forget', 'forget_begin'])
def test_f1_a_fact_change_never_refuses_a_send(roomy, change):
    """The replaced request trigger takes no fact lock, so a fact change left
    open (remember and correct, and a forget's begin, alone and with its finish, which hold the business's fact lock)
    never refuses or holds a message sent in another chat, as before."""
    t = roomy
    ws = t['ws']
    remember = json.dumps([{'scope': 'business', 'subject': uuid.uuid4().hex, 'label': 'Gate', 'value': 'G',
                            'quote': 'gate'}])
    holds = {
        'remember': lambda h, rid, fid: h.execute('select public.kalmex_fact_remember(%s, %s, %s)',
                                                  (ws, rid, remember)),
        'correct': lambda h, rid, fid: h.execute(
            'select public.kalmex_fact_correct(%s, %s, %s, null::date, null::date)', (ws, fid, 'H')),
        'forget': lambda h, rid, fid: h.execute(
            'select public.kalmex_fact_forget_finish(%s, public.kalmex_fact_forget_begin(%s, %s))', (ws, ws, fid)),
        'forget_begin': lambda h, rid, fid: h.execute('select public.kalmex_fact_forget_begin(%s, %s)', (ws, fid)),
    }
    assert _send_while_open(t, holds[change]) == 'ok'


@pytest.mark.usefixtures('stater_may_erase')
def test_f1_a_reply_never_reads_a_fact_an_open_forget_removes(roomy):
    """A forget is open; meanwhile a message is sent in another chat (ingress is never blocked) and the reply reads the
    facts. A plain select of the table still sees the fact; the one reader (public.kalmex_fact_read_v3) waits for the
    forget and then reads the business without it."""
    t = roomy
    s, owner, member, ws = t['s'], t['owner'], t['member'], t['ws']
    m_chat, o_chat = new_chat(s, member, ws), new_chat(s, owner, ws)
    with db(s) as c:
        rid = _f1_answer(c, t, member, m_chat, f'Our gate code is G{uuid.uuid4().hex[:5]}.', 'Ok.')
        fid = _f1_remember(c, t, member, rid, 'gate', label='Gate', value='G')
    box = {}

    def reply_reads():
        with db(s) as r, as_person(r, owner, ws):
            box['ids'] = [row[0] for row in r.execute('select id::text from public.kalmex_fact_read_v3(%s)', (ws,))]

    with db(s) as holder, db(s) as c:
        with holder.transaction():
            holder.execute('set local role authenticated')
            holder.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(member.claims),))
            holder.execute("select set_config('request.headers', %s, true)", (json.dumps({'x-kalmex-workspace': ws}),))
            holder.execute('select public.kalmex_fact_forget_finish(%s, public.kalmex_fact_forget_begin(%s, %s))',
                           (ws, ws, fid))
            sent = begin(c, owner, ws, o_chat, message='What is our gate code?')[0]
            assert sent, 'the message is received while the forget is open'
            with as_person(c, owner, ws):
                old = c.execute('select count(*) from public.kalmex_stated_facts where id = %s', (fid,)).fetchone()[0]
            assert old == 1, 'a plain select still sees the fact while the forget is open'
            reader = threading.Thread(target=reply_reads, daemon=True)
            reader.start()
            reader.join(1.0)
            assert reader.is_alive(), 'the one reader waits for the open forget'
        reader.join(10)
    assert not reader.is_alive() and 'ids' in box
    assert fid not in box['ids'], 'after the forget the reply reads the facts without the forgotten one'


@pytest.mark.parametrize('role', ['owner', 'admin'])
def test_f1_admin_or_owner_hides_private_member_message_without_removing_it(roomy, role):
    t = roomy
    member, forgetter = t['member'], t[role]
    chat = new_chat(t['s'], member, t['ws'])
    with db(t['s']) as c:
        source = _f1_answer(c, t, member, chat, 'The service day is Thursday.', 'Recorded.')
        fid = _f1_remember(c, t, member, source, 'Thursday')
        sql = """select row_to_json(q)::text, row_to_json(m)::text
          from public.kalmex_requests q join public.kalmex_chat_turns m on m.id = q.id where q.id = %s"""
        title = 'select title from public.kalmex_chat_directory where id = %s'
        before = c.execute(sql, (source,)).fetchone()
        assert 'Thursday' in c.execute(title, (chat,)).fetchone()[0]
        with as_person(c, forgetter, t['ws']):
            assert c.execute('select id from public.kalmex_requests where id = %s', (source,)).fetchone() is None
        assert _f1_forget(c, t, forgetter, fid) == {'forgotten': 1, 'refused': 0, 'places': {}}
        assert _f1_hidden(c, t, source)
        # The member's message remains private and intact except for the erased fact.
        assert tuple(text.replace('Thursday', '[forgotten]') for text in before) == c.execute(sql, (source,)).fetchone()
        assert 'Thursday' not in c.execute(title, (chat,)).fetchone()[0], 'a title made from the message goes with it'


def test_f1_A3_card_has_only_the_ids_of_the_facts_it_names(roomy):
    from services.agent.receipts import action_hash

    t = roomy
    owner = t['owner']
    chat = new_chat(t['s'], owner, t['ws'])
    with db(t['s']) as c:
        source = _f1_answer(c, t, owner, chat, 'The service day is Thursday.', 'Recorded.')
        fid = _f1_remember(c, t, owner, source, 'Thursday')
        _f1_remember(c, t, owner, source, 'Thursday', label='Unrelated label')
        card = call(c, 'kalmex_chat_approval_propose_v2', t['ws'], chat, source, 'agent.forget', 'Caller words',
                    'Thursday', {'tool': 'forget', 'content': {'ids': [fid[:8]], 'terms': ['Thursday']}}, 600)
        content = {'ids': [fid]}
        assert card['summary'] == 'Service day'
        assert card['payload'] == {'tool': 'forget', 'content': content, 'content_hash': action_hash('forget', content)}


def test_f1_A4_message_needs_a_transaction_removal_record(roomy):
    t = roomy
    with db(t['s']) as c:
        source = begin(c, t['owner'], t['ws'], new_chat(t['s'], t['owner'], t['ws']), message='Original')[0]
        with pytest.raises(psycopg.errors.InsufficientPrivilege), c.transaction():
            c.execute("select set_config('kalmex.forget_terms', 'fake', true)")
            c.execute("update public.kalmex_requests set message = '-', removed_at = now() where id = %s", (source,))
        assert c.execute('select message, removed_at from public.kalmex_requests where id = %s',
                         (source,)).fetchone() == ('Original', None)


def test_f1_A5_begin_finish_catches_in_flight_and_explicit_readers(roomy):
    t = roomy
    owner, member = t['owner'], t['member']
    chat = new_chat(t['s'], owner, t['ws'])
    member_chat = new_chat(t['s'], member, t['ws'])
    with db(t['s']) as c:
        source = _f1_answer(c, t, owner, chat, 'The service day is Thursday.', 'Recorded.')
        fid = _f1_remember(c, t, owner, source, 'Thursday')
        reader = _f1_answer(c, t, member, member_chat, 'When is it?', 'Thursday.')
        with as_person(c, member, t['ws']):
            got = c.execute('select public.kalmex_fact_trail(%s, %s, %s::uuid[])',
                            (t['ws'], reader, [fid])).fetchone()[0]
            assert list(map(str, got)) == [fid]
        inflight = begin(c, owner, t['ws'], chat, message='Before begin, answers after begin')[0]
        with as_person(c, owner, t['ws']):
            forget_id = call(c, 'kalmex_fact_forget_begin', t['ws'], fid)
            call(c, 'kalmex_request_answer', t['ws'], inflight, {'kind': 'answer', 'text': 'Thursday.'})
        assert not _f1_hidden(c, t, source) and not _f1_hidden(c, t, reader)
        assert c.execute('select 1 from public.kalmex_stated_facts where id = %s', (fid,)).fetchone()
        after = _f1_answer(c, t, owner, chat, 'After begin', 'Thursday.')
        still_open = begin(c, owner, t['ws'], chat, message='Also registered after begin')[0]
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(c, member, t['ws']):
            call(c, 'kalmex_fact_forget_finish', t['ws'], forget_id)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(c, t['other'], t['other_ws']):
            call(c, 'kalmex_fact_forget_finish', t['other_ws'], forget_id)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(c, t['other'], t['other_ws']):
            c.execute('select * from kalmex_private.model_hidden')
        with as_person(c, owner, t['ws']):
            assert call(c, 'kalmex_fact_forget_finish', t['ws'], forget_id)['forgotten'] == 1
        rules = c.execute('select reader_id::text, rule from kalmex_private.model_hidden where forget_id = %s',
                          (forget_id,)).fetchall()
        relevant = {source, reader, inflight, after, still_open}
        assert {(rid, rule) for rid, rule in rules if rid in relevant} == {
            (source, 'R1'), (reader, 'R2'), (inflight, 'R5'),
        }
        for rid in (source, reader, inflight):
            assert _f1_hidden(c, t, rid)
        assert not _f1_hidden(c, t, after) and not _f1_hidden(c, t, still_open)
        assert c.execute('select text from public.kalmex_request_answers where request_id = %s',
                         (inflight,)).fetchone() == ('Thursday.',)


@pytest.mark.usefixtures('stater_may_erase')
def test_f1_snapshot_requires_chat_access_at_begin_and_finish(roomy):
    t = roomy
    owner, member = t['owner'], t['member']
    own = new_chat(t['s'], member, t['ws'])
    private = new_chat(t['s'], owner, t['ws'])
    shared = new_chat(t['s'], owner, t['ws'])
    with db(t['s']) as c:
        source = _f1_answer(c, t, member, own, 'The service day is Thursday.', 'Recorded.')
        fid = _f1_remember(c, t, member, source, 'Thursday')
        private_open = begin(c, owner, t['ws'], private, message='Private draft')[0]
        shared_open = begin(c, owner, t['ws'], shared, message='Shared draft')[0]
        with as_person(c, owner, t['ws']):
            call(c, 'kalmex_chat_share', t['ws'], shared, True)
        with as_person(c, member, t['ws']):
            forget_id = call(c, 'kalmex_fact_forget_begin', t['ws'], fid)
        (snapshot,) = c.execute('select r5_request_ids from kalmex_private.forgets where id = %s',
                                (forget_id,)).fetchone()
        assert uuid.UUID(shared_open) in snapshot and uuid.UUID(private_open) not in snapshot
        for n in range(3):
            _f1_answer(c, t, owner, private, f'Private message {n}', 'Recorded.')
        with as_person(c, owner, t['ws']):
            call(c, 'kalmex_chat_share', t['ws'], shared, False)
            call(c, 'kalmex_request_answer', t['ws'], shared_open, {'kind': 'answer', 'text': 'Recorded.'})
        relevant_chats = [private, shared]
        note_query = """select person_id, chat, seq from public.kalmex_live_notes
            where user_id = %s and chat = any(%s::uuid[]) order by person_id, seq"""
        notes_before = c.execute(note_query, (t['ws'], relevant_chats)).fetchall()
        with as_person(c, member, t['ws']):
            assert call(c, 'kalmex_fact_forget_finish', t['ws'], forget_id)['forgotten'] == 1
        assert not _f1_hidden(c, t, private_open) and not _f1_hidden(c, t, shared_open)
        assert c.execute("""select count(*) from kalmex_private.model_hidden
            where forget_id = %s and conversation_id = any(%s::uuid[])""",
                         (forget_id, relevant_chats)).fetchone() == (0,)
        assert c.execute("""select count(*) from public.kalmex_request_events
            where conversation_id = any(%s::uuid[]) and type = 'memory.hidden'""",
                         (relevant_chats,)).fetchone() == (0,)
        assert c.execute(note_query, (t['ws'], relevant_chats)).fetchall() == notes_before


@pytest.mark.parametrize('legacy', [False, True], ids=['aged', 'pre-upgrade'])
def test_f1_expired_forget_is_closed_and_can_be_restarted(roomy, legacy):
    t = roomy
    owner = t['owner']
    chat = new_chat(t['s'], owner, t['ws'])
    with db(t['s']) as c:
        source = _f1_answer(c, t, owner, chat, 'The service day is Thursday.', 'Recorded.')
        fid = _f1_remember(c, t, owner, source, 'Thursday')
        with as_person(c, owner, t['ws']):
            forget_id = call(c, 'kalmex_fact_forget_begin', t['ws'], fid)
        if legacy:
            c.execute('update kalmex_private.forgets set r5_request_ids = null where id = %s', (forget_id,))
        else:
            c.execute("update kalmex_private.forgets set begun_at = clock_timestamp() - interval '10 minutes 1 second'"
                      " where id = %s", (forget_id,))
        for _ in range(2):
            with as_person(c, owner, t['ws']):
                assert call(c, 'kalmex_fact_forget_finish', t['ws'], forget_id) == {
                    'forgotten': 0, 'refused': 1, 'places': {}, 'code': 'forget_expired',
                    'detail': 'This forget expired. Start the forget again.',
                }
        assert c.execute('select state from kalmex_private.forgets where id = %s',
                         (forget_id,)).fetchone() == ('expired',)
        assert c.execute('select 1 from public.kalmex_stated_facts where id = %s', (fid,)).fetchone()
        assert not _f1_hidden(c, t, source)
        assert c.execute("select count(*) from public.kalmex_request_events"
                         " where conversation_id = %s and type = 'memory.hidden'", (chat,)).fetchone() == (0,)
        assert _f1_forget(c, t, owner, fid)['forgotten'] == 1


def test_forget_and_erase_work_together(roomy):
    """Forget's blanking and the trash's erase on the same chat. (1) A fact
    forgotten in a chat (begin, then finish: its source message blanked), the chat trashed and erased for good: the
    erase answers erased, nothing of the chat is left (turns, requests, forget's hidden-reader rows of the chat), and the
    fact keeps no source in the erased chat. (2) A fact stated in a chat that is in the trash is forgotten all the
    same (blanking its source message in the trashed chat), and the erase of that chat then leaves nothing of it."""
    t = roomy
    ws = t['ws']
    with db(t['s']) as c:
        if not c.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()') is not null").fetchone()[0]:
            pytest.skip('the trash acts only with the next release applied')
        # (1) forget, then trash and erase
        s = Scene(c, t, 'received')
        rid = begin(c, t['owner'], ws, s.cid, message=f'Note w{uuid.uuid4().hex[:8]}')[0]
        with as_person(c, t['owner'], ws):
            call(c, 'kalmex_request_answer', ws, rid, {'kind': 'answer', 'text': 'Noted.'})
        fid, _ = remember_from(c, t, rid)
        with as_person(c, t['owner'], ws):
            forget = call(c, 'kalmex_fact_forget_begin', ws, fid)
            call(c, 'kalmex_fact_forget_finish', ws, forget)
        blanked = c.execute('select message, removed_at is not null from public.kalmex_requests where id = %s',
                            (rid,)).fetchone()
        assert blanked == ('-', True), blanked
        _trashed(s)
        with as_person(c, t['owner'], ws):
            erased = call(c, 'kalmex_chat_erase', ws, s.cid)
        assert erased.get('outcome') == 'erased', erased
        left = c.execute("""
            select (select count(*) from public.kalmex_chat_turns where conversation_id = %(c)s),
                   (select count(*) from public.kalmex_requests where conversation_id = %(c)s),
                   (select count(*) from kalmex_private.model_hidden where conversation_id = %(c)s),
                   (select count(*) from public.kalmex_stated_facts where source_thread_id = %(c)s)
        """, {'c': s.cid}).fetchone()
        assert left == (0, 0, 0, 0), left

        # (2) a fact stated in a chat that is in the trash: the forget still runs (it removes, it never shows), its
        # blanking lands in the trashed chat, and the erase of that chat then leaves nothing of it
        s2 = Scene(c, t, 'received')
        rid2 = begin(c, t['owner'], ws, s2.cid, message=f'Note w{uuid.uuid4().hex[:8]}')[0]
        with as_person(c, t['owner'], ws):
            call(c, 'kalmex_request_answer', ws, rid2, {'kind': 'answer', 'text': 'Noted.'})
        fid2, _ = remember_from(c, t, rid2)
        _trashed(s2)
        with as_person(c, t['owner'], ws):
            forget2 = call(c, 'kalmex_fact_forget_begin', ws, fid2)
            call(c, 'kalmex_fact_forget_finish', ws, forget2)
        assert c.execute('select message from public.kalmex_requests where id = %s', (rid2,)).fetchone()[0] == '-'
        with as_person(c, t['owner'], ws):
            erased2 = call(c, 'kalmex_chat_erase', ws, s2.cid)
        assert erased2.get('outcome') == 'erased', erased2
        left2 = c.execute("""
            select (select count(*) from public.kalmex_chat_turns where conversation_id = %(c)s),
                   (select count(*) from public.kalmex_requests where conversation_id = %(c)s),
                   (select count(*) from kalmex_private.model_hidden where conversation_id = %(c)s),
                   (select count(*) from public.kalmex_stated_facts where source_thread_id = %(c)s)
        """, {'c': s2.cid}).fetchone()
        assert left2 == (0, 0, 0, 0), left2
