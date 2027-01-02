"""The notes of an earlier answer that go with the chat's history: the mails and drafts it showed, and what can be opened. Both records
give the same ones (record.kept_notes).

No model call, no database (MemoryRecord)."""
from __future__ import annotations

import uuid

from services.brain.record import kept_notes
from tests.chat_record_fixtures import commit
from tests.memory_record import MemoryRecord

DANA = 'Your latest email is from Dana Levin (dana@example.test).'


def _outside_chat(answer: str = DANA, notes=None) -> MemoryRecord:
    """A chat whose earlier request read outside text (its routing says so), with that answer in the history."""
    rec = MemoryRecord(conversation_id=f'c-r3-{uuid.uuid4().hex[:6]}', author_id='person-1')
    old = str(uuid.uuid4())
    rec.begin(old, 'what is my last email?')
    commit(rec, old, {'outcome': 'answer', 'answer': {'text': answer, **({'notes': notes} if notes else {})},
                      'routing': {'tainted': True, 'outside': True}})
    return rec


SHOWN = [{'key': 'mail.list', 'mails': [{'id': 'c1:m1'}]}, {'key': 'mail.draft', 'draft_id': 'd1'},
         {'key': 'open', 'url': 'https://shop.example/', 'name': 'Shop'}]
OTHER = [{'key': 'mail.preview'}, {'key': 'open', 'place': 'usage'}, {'key': 'open', 'url': 'https://shop.example/', 'now': True},
         {'code': 'contact_not_given', 'kind': 'contact'}, {'draft': {'for': 'x'}}, 'text']


def test_both_records_give_a_later_turn_the_same_notes_of_an_answer():
    notes = [OTHER[0], *SHOWN, *OTHER[1:]]
    assert kept_notes(notes) == SHOWN and kept_notes(None) == []
    rec = _outside_chat(notes=notes)
    [row] = rec.chat_rows()
    assert row['answer']['notes'] == SHOWN
    from types import SimpleNamespace
    from services.brain.record import DbRecord
    tables = {'kalmex_requests': [{'id': 'q1', 'seq': 1, 'message': 'm', 'state': 'answered', 'outcome': 'answer',
                                   'routing': {}, 'author_id': 'p', 'origin': 'person'}],
              'kalmex_request_answers': [{'request_id': 'q1', 'text': DANA, 'kind': 'answer',
                                          'written_by': 'conversation', 'form': None, 'notes': notes}]}

    class Query:
        def __init__(self, name):
            self.name = name

        def __getattr__(self, _method):
            return lambda *_a, **_k: self

        def execute(self):
            return SimpleNamespace(data=tables[self.name])
    # the chat's history as the model reads it: the rows, each with its answer (the database function leaves out what a
    # forget hid; nothing is hidden here)
    history = [{**tables['kalmex_requests'][0], 'answer': tables['kalmex_request_answers'][0]}]
    client = SimpleNamespace(table=Query, rpc=lambda name, params: SimpleNamespace(
        execute=lambda: SimpleNamespace(data={'rows': history, 'next_after': None, 'hidden_after': 0})))
    [row] = DbRecord(client, 'ws', 'c').chat_rows()
    assert row['answer']['notes'] == SHOWN
