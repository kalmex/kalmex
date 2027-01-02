"""Who wrote an answer is never taken from its caller, and no answer carries a stamp of a check. No outside request, no AI."""
from __future__ import annotations

import uuid

import pytest


def test_the_writer_of_an_answer_is_never_taken_from_its_caller():
    from services.brain.record import RecordRefused
    from tests.chat_record_fixtures import commit
    from tests.memory_record import MemoryRecord
    rec = MemoryRecord(conversation_id='chat-forge', author_id='person-1')
    rid = str(uuid.uuid4())
    rec.begin(rid, 'Find a flour price')
    with pytest.raises(RecordRefused):
        rec.answer(rid, {'kind': 'answer', 'text': 'Mill Co asks $9,999 a month.', 'written_by': 'work'})
    assert rid not in rec.answers
    commit(rec, rid, {'outcome': 'answer', 'basis': 'chat', 'answer': {'text': 'Hi.', 'written_by': 'work', 'checked_by': 'ladder'}})
    assert rec.answers[rid]['written_by'] == 'conversation' and 'checked_by' not in rec.answers[rid]


def test_the_database_takes_no_writer_and_no_stamp_from_a_caller():
    import re
    from db.tools import final_schema
    core = final_schema.function('kalmex_private.request_answer_core')
    answer = final_schema.function('kalmex_private.kalmex_request_answer')
    outcome = final_schema.function('kalmex_private.kalmex_request_outcome_v4')
    assert "v_by <> 'conversation'" in core and "'written_by', 'conversation'" in outcome
    assert "coalesce(p_answer ->> 'written_by', 'conversation') <> 'conversation'" in answer
    stamped = [name for name, defs in final_schema.functions().items() if 'checked_by' in defs[-1]]
    assert not stamped, stamped
    given = re.findall(r'^grant [^;]* on function kalmex_private\.request_answer_core\([^;]*;', final_schema.text(), re.I | re.M)
    assert not any('authenticated' in g or 'anon' in g or 'public' in g.split(' to ')[-1] for g in given), given
