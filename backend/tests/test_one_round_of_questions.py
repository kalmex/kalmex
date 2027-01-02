"""One round of questions, held by the record. No network, no key, no real model."""
from __future__ import annotations

import uuid

import pytest

from services.brain.record import RecordRefused
from tests.chat_record_fixtures import commit
from tests.memory_record import MemoryRecord

FIELDS = [{'key': 'date', 'label': 'Which day?', 'kind': 'date', 'required': True},
          {'key': 'guests', 'label': 'How many guests?', 'kind': 'text', 'required': True},
          {'key': 'budget', 'label': 'What budget?', 'kind': 'choice', 'options': ['Small', 'Medium', 'Large'],
           'required': False}]


def test_the_record_refuses_a_second_round_for_the_same_chain():
    """The record's last word (the database's trigger kalmex_private.request_one_question_round, in the
    memory record the same rule): a model question for the request that answers a model question is refused (hint
    one_round), nothing stored; a new chain may ask again."""
    rec = MemoryRecord(conversation_id='chat-s3', author_id='p1')
    form = {'form_id': 'x', 'title': 'Details', 'fields': FIELDS[:2]}

    def asked(rid, message):
        rec.begin(rid, message)
        return commit(rec, rid, {'outcome': 'ask', 'answer': {'text': 'Two details?', 'form': {**form, 'form_id': rid}}})

    r1, r2, r3 = (str(uuid.uuid4()) for _ in range(3))
    asked(r1, 'Plan our open day')
    with pytest.raises(RecordRefused) as caught:
        asked(r2, 'Just pick for me')
    assert caught.value.hint == 'one_round' and r2 not in rec.answers
    commit(rec, r2, {'outcome': 'answer', 'answer': {'text': 'Here is the plan.'}})
    asked(r3, 'Now plan the summer fair')                     # a new chain: its first round
