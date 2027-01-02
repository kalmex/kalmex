"""The one writer of an answer's outputs (kalmex_request_output_put), on a database built with every migration and the test
site's grants.

  once     an output is added once (a second save of the same one is its replay), for the request's own chat and author,
           with one published event; its id under another request is refused
  rights   only a person who may write in the request's chat adds one; the resolver's one read (kalmex_model_choice_inputs)
           asks the same of a chat it is given
Fakes only: no model, no outside service.
"""
from __future__ import annotations

import uuid

import psycopg
import pytest

from db.tests.test_request_record import as_person, begin, call, db, team  # noqa: F401


def counts(c, rid) -> tuple:
    """(outputs, published output events) of this request."""
    return (c.execute('select count(*) from public.kalmex_request_outputs where request_id = %s', (rid,)).fetchone()[0],
            c.execute("select count(*) from public.kalmex_request_events where request_id = %s and type = 'output.added'",
                      (rid,)).fetchone()[0])


def output(title='The tender list'):
    return {'id': str(uuid.uuid4()), 'kind': 'document', 'title': title}


def message(c, t):
    return begin(c, t['owner'], t['ws'], t['owner_chat'], f'Make a list {uuid.uuid4().hex[:6]}')[0]


def put(c, t, rid, o, who='owner'):
    with as_person(c, t[who], t['ws']):
        return call(c, 'kalmex_request_output_put', t['ws'], rid, o)


def test_an_output_is_added_once_with_the_requests_own_chat_and_author(team):
    t = team
    with db(t['s']) as c:
        rid, o = message(c, t), output()
        got = put(c, t, rid, o)
        chat, author = c.execute('select conversation_id, author_id from public.kalmex_requests where id = %s', (rid,)).fetchone()
        assert (got['id'], got['kind'], got['title']) == (o['id'], 'document', o['title'])
        assert (got['conversation_id'], got['author_id']) == (str(chat), str(author))
        assert counts(c, rid) == (1, 1)
        # the same output again (a retry) is its replay: nothing new
        assert put(c, t, rid, o).get('replay') is True
        assert counts(c, rid) == (1, 1)
        # its id under another request is no replay: refused, nothing written there
        other = message(c, t)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            put(c, t, other, o)
        assert counts(c, other) == (0, 0) and counts(c, rid) == (1, 1)


@pytest.mark.parametrize('who', ['member', 'admin'])
def test_a_person_who_may_not_write_in_the_chat_adds_no_output_and_reads_no_model_choice_of_it(team, who):
    """The author passes both."""
    t = team
    with db(t['s']) as c:
        rid = message(c, t)                           # in the owner's private chat
        for fn, args in (('kalmex_request_output_put', (t['ws'], rid, output())),
                         ('kalmex_model_choice_inputs', (t['ws'], 'conversation', t['owner_chat'], None))):
            with pytest.raises(psycopg.Error) as exc:
                with as_person(c, t[who], t['ws']):
                    call(c, fn, *args)
            assert (exc.value.sqlstate, exc.value.diag.message_hint) == ('42501', 'person check'), fn
        assert counts(c, rid) == (0, 0)
        assert put(c, t, rid, output())['request_id'] == rid
        with as_person(c, t['owner'], t['ws']):
            got = call(c, 'kalmex_model_choice_inputs', t['ws'], 'conversation', t['owner_chat'], None)
        assert got['chat_author'] is True and counts(c, rid) == (1, 1)
