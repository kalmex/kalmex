"""S18 - FIGURES-F1-OPTB-FIX3C on the database: old request events corrected by appending, never by editing.

A database built with every migration in the real order and the test site's grants (the request record's `team`).
The historical board title and the work.created wire case pass through the correction the one-time pass writes
(backend/scripts/correct_historical_figure_text.py, the operator's connection); the person reads it with their own
token through the one reader (DbRecord.events_after and the board); the original event stays byte-identical; a second
run writes nothing; the database refuses an edit in place, a second correction of the same event, a correction from a
person or the server's role, and another business's read. No provider, no model, no network.
"""
from __future__ import annotations

import asyncio
import json
import uuid

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from db.tests.test_request_record import as_person, begin, db, delegate, new_chat, team  # noqa: F401

BAD = 'Stock inspection for GBP 659.26'


def _person_record(t, person, cid, ws=None):
    from services.brain.record import DbRecord
    from services.supabase_client import ScopedClient
    ws = ws or t['ws']
    return DbRecord(ScopedClient(t['s'].stack.url, t['s'].stack.anon_key, access_token=person.token,
                                 workspace_id=ws), ws, cid)


def _pass(t, apply=True):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
    from scripts.correct_historical_figure_text import correct
    with psycopg.connect(t['s'].stack.dsn(), row_factory=dict_row) as c:
        counts = asyncio.run(correct(c, t['ws'], apply=apply))
    return counts


@pytest.fixture(scope='module')
def history(team):
    """A chat of the owner with a work item whose title the model typed before the seal (stored as it was)."""
    t = team
    cid = new_chat(t['s'], t['owner'], t['ws'])
    with db(t['s']) as c:
        rid, _ = begin(c, t['owner'], t['ws'], cid, message='Check the stock list.')
        got = delegate(c, t['owner'], t['ws'], rid, title=BAD)
        event = c.execute("select id, data::text as data from public.kalmex_request_events where conversation_id = %s "
                          "and type = 'work.created'", (cid,)).fetchone()
    return {'cid': cid, 'work_item_id': got['work_item_id'], 'event_id': str(event[0]), 'stored': event[1]}


def test_dry_run_counts_and_writes_nothing(team, history):
    counts = _pass(team, apply=False)
    assert counts['needs_correction'] >= 1 and 'written' not in counts, counts
    with db(team['s']) as c:
        assert c.execute('select count(*) from public.kalmex_request_event_corrections where event_id = %s',
                         (history['event_id'],)).fetchone()[0] == 0


def test_a_second_run_writes_nothing(team, history):
    _pass(team)
    again = _pass(team)
    assert again.get('written', 0) == 0 and again.get('needs_correction', 0) == 0, again
    assert again['already_corrected'] >= 1
    with db(team['s']) as c:
        assert c.execute('select count(*) from public.kalmex_request_event_corrections where event_id = %s',
                         (history['event_id'],)).fetchone()[0] == 1
        # the writer itself refuses a second correction of the same event
        assert c.execute('select kalmex_private.request_event_correct(%s, %s, %s)',
                         (team['ws'], history['event_id'], Jsonb({'title': 'Another'}))).fetchone()[0] is False


def test_the_database_refuses_edits_and_other_writers(team, history):
    _pass(team)
    with db(team['s']) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("update public.kalmex_request_events set data = data || '{\"title\": \"x\"}' where id = %s",
                      (history['event_id'],))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("update public.kalmex_request_event_corrections set data = '{}' where event_id = %s",
                      (history['event_id'],))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute('delete from public.kalmex_request_event_corrections where event_id = %s',
                      (history['event_id'],))
        with pytest.raises(psycopg.errors.UniqueViolation):
            c.execute('insert into public.kalmex_request_event_corrections (user_id, conversation_id, event_id, '
                      "event_seq, event_type, data, reason) select user_id, conversation_id, id, seq, type, '{}', "
                      "'historical_figure_text' from public.kalmex_request_events where id = %s",
                      (history['event_id'],))
        for role in ('authenticated', 'service_role', 'anon'):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with c.transaction():
                    c.execute(f'set local role {role}')
                    c.execute('select kalmex_private.request_event_correct(%s, %s, %s)',
                              (team['ws'], history['event_id'], Jsonb({'title': 'x'})))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with as_person(c, team['owner'], team['ws']):
                c.execute("insert into public.kalmex_request_event_corrections (user_id, conversation_id, event_id, "
                          "event_seq, event_type, data, reason) values (%s, %s, %s, 1, 'work.created', '{}', "
                          "'historical_figure_text')", (team['ws'], history['cid'], str(uuid.uuid4())))


def test_another_business_reads_no_correction(team, history):
    _pass(team)
    other = _person_record(team, team['other'], history['cid'], ws=team['other_ws'])
    assert other.corrections() == {}
    member = _person_record(team, team['member'], history['cid'])
    assert member.corrections() == {}          # the owner's private chat: a member of the business reads nothing
    owner = _person_record(team, team['owner'], history['cid'])
    assert owner.corrections()
