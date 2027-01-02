"""What a person's model choice is made from, and who writes which model answered, on a database built with every migration;
no model is called.

  choice   the one read (kalmex_model_choice_inputs) with the one reader (services/ai/selection.py) for the kinds a job runs
           on: a default whose key is missing is dropped by name, a key that must be entered again is no key, and a
           chat's pick counts in its own chat only
  routing  a key the writer owns (work, conversation, chosen, dropped) written first by a member with
           kalmex_request_routing_add refuses the writer's own leased commit: the forged value is never what a reply says
           ran; another key is still added
  outcome  the leased commit refuses another business, by SQL and by REST, and takes an answer, never a piece of work
"""
from __future__ import annotations

import sys
import uuid
from pathlib import Path

import psycopg
import pytest

from db.tests.test_begin_trip_db import trip
from db.tests.test_request_record import as_person, call, db, new_chat, rest
BACKEND = Path(__file__).resolve().parents[2] / 'backend'
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

FABLE, OPUS, SONNET, HAIKU = 'claude-fable-5-1', 'claude-opus-5-5', 'claude-sonnet-5-5', 'claude-haiku-5-5'
CARBON = 'gemini-4-carbon'
ANSWER = {'outcome': 'answer', 'routing': {'conversation': f'{SONNET}@low'}, 'answer': {'text': 'Four.'}}


@pytest.fixture(scope='module')
def team(app_stack):
    s = app_stack
    owner, ws = s.owner_with_workspace('Model choice business')
    member = s.sign_up()
    with db(s) as c:
        c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                  (ws, member.user_id, 'member'))
    return {'s': s, 'ws': ws, 'owner': owner, 'member': member}


def refused(fn):
    try:
        fn()
    except psycopg.Error as exc:
        return exc.sqlstate, getattr(exc.diag, 'message_hint', None)
    return None


def setting(c, ws, level, kind, model, person=None, chat=None):
    c.execute("set session_replication_role = replica")
    try:
        c.execute('delete from public.kalmex_model_settings where user_id = %s and level = %s and kind = %s',
                  (ws, level, kind))
        if model is not None:
            c.execute('insert into public.kalmex_model_settings (user_id, level, person_id, chat_id, kind, model) '
                      'values (%s, %s, %s, %s, %s, %s)', (ws, level, person, chat, kind, model))
    finally:
        c.execute("set session_replication_role = origin")


def key_status(c, ws, name, status):
    c.execute('insert into public.workspace_secrets (user_id, name, status, ciphertext, nonce, key_id) '
              "values (%s, %s, %s, 'test', 'test', 'test') "
              'on conflict (user_id, name) do update set status = excluded.status', (ws, name, status))


def begun(c, t):
    """A message of the member its writer holds: (chat, message, lease)."""
    cid = new_chat(t['s'], t['member'], t['ws'])
    rid = str(uuid.uuid4())
    got, _ = trip(c, t, cid, rid, person=t['member'])
    return cid, rid, got['lease']


def outcome(c, t, rid, body, lease):
    with as_person(c, t['member'], t['ws']):
        return call(c, 'kalmex_request_outcome_v4', t['ws'], rid, body, lease)


def inputs(c, t, cid, kind='jobs', who='member'):
    """The one read behind a choice, as this person asks it."""
    with as_person(c, t[who], t['ws']):
        return call(c, 'kalmex_model_choice_inputs', t['ws'], kind, cid, '{}')


def chosen(c, t, cid, who='member'):
    from services.ai import selection
    return selection.decide('jobs', inputs(c, t, cid, who=who))


# ------------------------------------------------------------------ the choice

@pytest.fixture
def keyed(team):
    """The business with an Anthropic key; its settings, rules and keys are taken away after the test."""
    ws = team['ws']
    with db(team['s']) as c:
        key_status(c, ws, 'ANTHROPIC_API_KEY', 'ok')
        yield c, team
        for level in ('business', 'person', 'chat'):
            setting(c, ws, level, 'jobs', None)
        c.execute('delete from public.workspace_secrets where user_id = %s', (ws,))


def test_a_business_default_without_its_key_is_dropped_by_name_and_the_recommendation_runs(keyed):
    c, t = keyed
    setting(c, t['ws'], 'business', 'jobs', CARBON)
    got = chosen(c, t, new_chat(t['s'], t['member'], t['ws']))
    assert (got.model, got.dropped_list()) == (OPUS, [{'layer': 'business', 'model': CARBON, 'reason': 'no_key'}])


@pytest.mark.parametrize('status, runs', [('ok', True), ('needs_reentry', False), (None, False)])
def test_a_default_runs_only_while_its_key_opens(keyed, status, runs):
    """A key that must be entered again is no key: it is not named to the reader, so the default on it is dropped."""
    c, t = keyed
    setting(c, t['ws'], 'business', 'jobs', CARBON)
    if status:
        key_status(c, t['ws'], 'GOOGLE_API_KEY', status)
    cid = new_chat(t['s'], t['member'], t['ws'])
    assert ('GOOGLE_API_KEY' in inputs(c, t, cid)['keys']) is runs
    got = chosen(c, t, cid)
    assert (got.model == CARBON) is runs and bool(got.dropped) is not runs


def test_a_chats_pick_counts_only_in_its_own_chat(keyed):
    c, t = keyed
    cid, other = (new_chat(t['s'], t['owner'], t['ws']) for _ in range(2))
    setting(c, t['ws'], 'chat', 'jobs', FABLE, person=t['owner'].user_id, chat=cid)
    got = chosen(c, t, cid, 'owner')
    assert inputs(c, t, cid, who='owner')['chat'] == FABLE and (got.model, got.layer) == (FABLE, 'chat')
    assert inputs(c, t, other, who='owner')['chat'] is None and chosen(c, t, other, 'owner').model == OPUS


# ------------------------------------------------------------------ the leased commit

def test_the_leased_outcome_refuses_other_business_request_by_sql_and_rest(team):
    t = team
    s = t['s']
    outsider, other = s.owner_with_workspace('Other model choice business')
    with db(s) as c:
        _, rid, lease = begun(c, t)
        with as_person(c, outsider, other):
            assert refused(lambda: call(c, 'kalmex_request_outcome_v4', other, rid, ANSWER, lease)) == ('42501', None)
        reply = rest(s, outsider, other, 'rpc/kalmex_request_outcome_v4', 'POST', json={
            'p_user': other, 'p_request': rid, 'p_outcome': ANSWER, 'p_lease': lease,
        })
        assert (reply.status_code, reply.json()['code']) == (403, '42501')
        assert c.execute('select state, outcome from public.kalmex_requests where id = %s', (rid,)).fetchone() == ('received', None)


def test_the_leased_outcome_keeps_the_person_check_class(team):
    from db.tests.test_chat_history_isolation import read_catalog

    with db(team['s']) as c:
        classes = {row['name']: row['class'] for row in read_catalog(c)['functions']}
        assert classes['kalmex_request_outcome_v4'] == 'filtered'


@pytest.mark.parametrize('key', ['work', 'conversation', 'chosen', 'dropped'])
def test_a_key_the_writer_owns_written_first_refuses_its_commit(team, key):
    """Every key the writer owns: a member writes it first with routing_add, then the server's leased commit is refused,
    nothing is stored, and the forged value is never what a reply says ran."""
    t = team
    value = {'work': {'model': FABLE}, 'conversation': f'{FABLE}@low', 'chosen': 'chosen_by_person', 'dropped': []}[key]
    with db(t['s']) as c:
        _, rid, lease = begun(c, t)
        with as_person(c, t['member'], t['ws']):
            call(c, 'kalmex_request_routing_add', t['ws'], rid, {key: value})
        assert refused(lambda: outcome(c, t, rid, ANSWER, lease)) == ('55000', 'routing')
        assert c.execute('select state, outcome from public.kalmex_requests where id = %s', (rid,)).fetchone() == ('received', None)
        assert not c.execute('select 1 from public.kalmex_request_answers where request_id = %s', (rid,)).fetchone()


def test_routing_add_still_adds_a_key_of_its_own(team):
    t = team
    with db(t['s']) as c:
        _, rid, _ = begun(c, t)
        with as_person(c, t['member'], t['ws']):
            call(c, 'kalmex_request_routing_add', t['ws'], rid, {'measured': True})
        assert c.execute('select routing from public.kalmex_requests where id = %s', (rid,)).fetchone()[0]['measured']


def test_an_answer_goes_through_with_the_model_that_wrote_it(team):
    t = team
    with db(t['s']) as c:
        _, rid, lease = begun(c, t)
        outcome(c, t, rid, ANSWER, lease)
        routing = c.execute('select routing from public.kalmex_requests where id = %s', (rid,)).fetchone()[0]
        assert routing['conversation'] == f'{SONNET}@low'


@pytest.mark.parametrize('kind', ['delegate', None, 'work'])
def test_the_leased_outcome_starts_no_piece_of_work(team, kind):
    t = team
    with db(t['s']) as c:
        _, rid, lease = begun(c, t)
        body = {'outcome': kind, 'work': {'kind': 'think', 'title': 'Prices', 'brief': 'b'}}
        assert refused(lambda: outcome(c, t, rid, body, lease)) == ('22023', None)
        assert c.execute('select state, outcome from public.kalmex_requests where id = %s', (rid,)).fetchone() == ('received', None)
