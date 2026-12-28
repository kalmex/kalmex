"""S18 - WORK-HANDOFF-S3 acceptance 4, the database's last word: one round of questions per request chain
(supabase/migrations/20261128160000_one_question_round.sql). The database holds it with no conversation in the test."""
from __future__ import annotations

import psycopg
import pytest

from db.tests.test_request_record import begin, call, db, new_chat, team  # noqa: F401

FIELDS = [{'key': 'date', 'label': 'Which day?', 'kind': 'date', 'required': True},
          {'key': 'guests', 'label': 'How many guests?', 'kind': 'text', 'required': True}]


def _ask(c, ws, rid, purpose=None):
    form = {'form_id': rid, 'title': 'The open day', 'fields': FIELDS, **({'purpose': purpose} if purpose else {})}
    if purpose:
        form['fields'] = [{'key': 'choice', 'kind': 'choice', 'required': True, 'options': ['Yes', 'No']}]
    return call(c, 'kalmex_request_outcome', ws, rid, {'outcome': 'ask', 'answer': {'text': 'Two details first?',
                                                                                   'form': form}})


def _answer_kind(c, rid):
    row = c.execute('select kind from public.kalmex_request_answers where request_id = %s', (rid,)).fetchone()
    return row[0] if row else None


def test_a_second_round_of_questions_is_refused_for_the_same_chain(team):
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        r1, _ = begin(c, owner, ws, cid, 'Plan our studio open day')
        _ask(c, ws, r1)
        assert _answer_kind(c, r1) == 'ask'
        r2, _ = begin(c, owner, ws, cid, 'Just pick for me')
        with pytest.raises(psycopg.Error) as caught:
            _ask(c, ws, r2)
        assert caught.value.sqlstate == '55000' and caught.value.diag.message_hint == 'one_round'
        assert _answer_kind(c, r2) is None
        state = c.execute('select state from public.kalmex_requests where id = %s', (r2,)).fetchone()[0]
        assert state == 'received'                                  # nothing stored: the answer can still come
        call(c, 'kalmex_request_outcome', ws, r2, {'outcome': 'answer', 'answer': {'text': 'Here is the plan.'}})
        assert _answer_kind(c, r2) == 'answer'


def test_a_new_chain_may_ask_and_a_code_built_form_is_not_a_round(team):
    s, ws, owner = team['s'], team['ws'], team['owner']
    cid = new_chat(s, owner, ws)
    with db(s) as c:
        r1, _ = begin(c, owner, ws, cid, 'Plan the summer fair')
        _ask(c, ws, r1)
        r2, _ = begin(c, owner, ws, cid, 'Stop the search')
        _ask(c, ws, r2, purpose='confirm')                           # the confirm card of a stop: not a question round
        assert _answer_kind(c, r2) == 'ask'
        r3, _ = begin(c, owner, ws, cid, 'Now plan the winter fair')
        _ask(c, ws, r3)                                              # its newest earlier request was the confirm card
        assert _answer_kind(c, r3) == 'ask'


def test_the_round_is_read_per_chat(team):
    s, ws, owner = team['s'], team['ws'], team['owner']
    first, second = new_chat(s, owner, ws), new_chat(s, owner, ws)
    with db(s) as c:
        r1, _ = begin(c, owner, ws, first, 'Plan our open day')
        _ask(c, ws, r1)
        r2, _ = begin(c, owner, ws, second, 'Plan the shop party')
        _ask(c, ws, r2)                                              # another chat: its own first round
        assert _answer_kind(c, r2) == 'ask'


def _seq(c, rid):
    return c.execute('select seq from public.kalmex_requests where id = %s', (rid,)).fetchone()[0]


def test_the_round_never_reads_another_chat(team):
    """CK-3 (check L4): the newest earlier request is read in this chat only. Request numbers count per chat, so the
    test makes chat B's numbers skip one of this person's (its middle request moved to another member, as a raw write
    of the test): chat A's question then holds the one number between B's earlier answer and B's new request. B's new
    request is not a second round: its question stands (with the chat filter removed, A's question would refuse it)."""
    s, ws, owner = team['s'], team['ws'], team['owner']
    a_chat, b_chat = new_chat(s, owner, ws), new_chat(s, owner, ws)
    with db(s) as c:
        b1, _ = begin(c, owner, ws, b_chat, 'Hello')
        call(c, 'kalmex_request_outcome', ws, b1, {'outcome': 'answer', 'answer': {'text': 'Hello there.'}})
        bx, _ = begin(c, owner, ws, b_chat, 'Thanks')
        call(c, 'kalmex_request_outcome', ws, bx, {'outcome': 'answer', 'answer': {'text': 'Glad to help.'}})
        with c.transaction():                     # the test's own raw arrangement, rules off for this one write
            c.execute('set local session_replication_role = replica')
            c.execute('update public.kalmex_requests set author_id = %s where id = %s', (team['admin'].user_id, bx))
        a0, _ = begin(c, owner, ws, a_chat, 'A first message')
        call(c, 'kalmex_request_outcome', ws, a0, {'outcome': 'answer', 'answer': {'text': 'Hello.'}})
        a1, _ = begin(c, owner, ws, a_chat, 'Plan our open day')
        _ask(c, ws, a1)
        b2, _ = begin(c, owner, ws, b_chat, 'Plan the shop party')
        assert _seq(c, b1) < _seq(c, a1) < _seq(c, b2), (_seq(c, b1), _seq(c, a1), _seq(c, b2))
        _ask(c, ws, b2)
        assert _answer_kind(c, b2) == 'ask'
