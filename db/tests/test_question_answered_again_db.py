"""A question whose answer failed is answered by the next message that goes through, on the real database and the real routes.
The world is test_mind_db's."""
from __future__ import annotations

import pytest

from db.tests.test_mind_db import a_new_minute, as_person, chat, say, sql, state, world  # noqa: F401 - the fixtures

pytestmark = pytest.mark.isolation
ASK = [('ask_choices', {'questions': [{'question': 'Which day suits you?', 'options': ['Saturday', 'Sunday']}]})]


def closed_by(w, cid, question):
    return state(w, cid)['requests'][question].get('form_answered_by')


@pytest.mark.parametrize('how', ['chosen again', 'retry', 'typed'])
def test_a_question_whose_answer_failed_is_answered_by_the_next_one(world, how):  # noqa: F811
    w, cid = world, chat(world)
    question = say(w, cid, 'Plan our open day', ASK, 'Which day suits you?')
    assert closed_by(w, cid, question) is None
    choice = {'ask_reply': {'question': question, 'rows': ['q1'], 'pick': False}}
    failed = say(w, cid, 'Which day suits you? Sunday', RuntimeError('the server of the AI is away'), **choice)
    got = state(w, cid)['requests'][failed]
    assert got['state'] == 'failed' and not got.get('outcome')
    more = {'chosen again': choice, 'retry': {'origin': 'retry', 'origin_ref': failed}, 'typed': {}}[how]
    said = {'typed': 'Sunday then'}.get(how, 'Which day suits you? Sunday')
    good = say(w, cid, said, 'Sunday it is.', **more)
    assert state(w, cid)['requests'][good]['state'] == 'answered'
    assert closed_by(w, cid, question) == good, 'the record still says that the failed message answered it'
    # one that was answered stays with its answer
    later = say(w, cid, 'Which day suits you? Saturday', 'Saturday then.', **choice)
    assert closed_by(w, cid, question) == good != later
