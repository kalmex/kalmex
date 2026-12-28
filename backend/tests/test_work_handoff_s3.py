"""S18 - WORK-HANDOFF-S3: answer in the chat by need, one round of questions (codex WORK-HANDOFF-S3.md "What done
means" 1 to 7; design checks/design-work-handoff Part 3 (b), Part 8 S3, the owner rulings of 26 Nov 2026).

The fakes prove the plumbing only: what the real model chooses is R3's (docs/evidence/work-handoff, the
script tools/measure/work_handoff_r3.py). Here: a reply the chat can write is committed whole as the answer, at
any length up to ANSWER_MAX, streamed from its first sentence; a reply too long for the chat (its length, its length
bound, or the chat's answer time computed from the answer length) goes to background work at once with the fixed
line; a hand-off to work is the model's act alone (no rule lifts a draft); one round of questions, held by the role
and by the record. No network, no key, no real model.
"""
from __future__ import annotations

import uuid
import pytest

from services.brain.record import RecordRefused
from tests.memory_record import MemoryRecord
from tests.b5_fakes import act, text

FIELDS = [{'key': 'date', 'label': 'Which day?', 'kind': 'date', 'required': True},
          {'key': 'guests', 'label': 'How many guests?', 'kind': 'text', 'required': True},
          {'key': 'budget', 'label': 'What budget?', 'kind': 'choice', 'options': ['Small', 'Medium', 'Large'],
           'required': False}]
ASK = act('ask', title='The open day', fields=FIELDS, say='A few details change the plan.')
PLAN = 'Assumptions: a small event on Saturday.\nHere is the open day plan. ' + 'Each hour has one demo, one tasting and one short talk. ' * 30


def _story(words: int) -> str:
    sentence = 'The baker opened the shop before dawn and the street smelled of bread. '
    return (sentence * (words // len(sentence.split()) + 1)).strip()


# ------------------------------------------------------------------ 1. what the chat can write is answered in it

IN_THE_CHAT = {   # the request: the model's reply (as the real model's shape: plain text), after a lookup if any
    'Should I raise my prices next month?': [text('Raise them a little, and say why. ' * 8)],
    'Plan the shop opening day': [text(PLAN)],
    'Tell me a short story about a baker': [text(_story(250))],
    'Write me a long story about the bakery': [text(_story(1800))],
    'Draft a reply to the angry customer': [text('Here is a draft. Nothing was sent. ' + 'We are sorry. ' * 20)],
    'Summarise this text: the oven broke twice this week and the repair took a day': [
        text('The oven broke twice, and each repair took a day.')],
    'Give me three tips in Spanish': [text('Tres consejos. Uno: hornea temprano. Dos: limpia. Tres: sonrie.')],
}


# ------------------------------------------------------------------ 2. a tool, a page, a send: work with one line

TO_WORK = {
    'Research several suppliers and produce a report': ('long', [], 'I will prepare the report.'),
    'Delete the old price list mail': ('quick', ['delete_email'], 'Kalmex will ask your approval, then delete the mail.'),
}


# ------------------------------------------------------------------ 3. a long answer: room, time, the hand-off


# ------------------------------------------------------------------ 4. one round of questions


def test_acc4_the_record_refuses_a_second_round_for_the_same_chain():
    """Acceptance 4, the record's last word (the database's trigger kalmex_private.request_one_question_round, in the
    memory record the same rule): a model question for the request that answers a model question is refused (hint
    one_round), nothing stored; a code-built form is not a round; a new chain may ask again."""
    rec = MemoryRecord(conversation_id='chat-s3', author_id='p1')
    form = {'form_id': 'x', 'title': 'Details', 'fields': FIELDS[:2]}

    def asked(rid, message, purpose=None):
        rec.begin(rid, message)
        return rec.outcome(rid, {'outcome': 'ask', 'answer': {'text': 'Two details?', 'form': {
            **form, 'form_id': rid, **({'purpose': purpose} if purpose else {})}}})

    r1, r2, r3, r4 = (str(uuid.uuid4()) for _ in range(4))
    asked(r1, 'Plan our open day')
    with pytest.raises(RecordRefused) as caught:
        asked(r2, 'Just pick for me')
    assert caught.value.hint == 'one_round' and r2 not in rec.answers
    rec.outcome(r2, {'outcome': 'answer', 'answer': {'text': 'Here is the plan.'}})
    asked(r3, 'Now plan the summer fair')                     # a new chain: its first round
    rec.begin(r4, 'Stop the search')
    rec.outcome(r4, {'outcome': 'ask', 'answer': {'text': 'Stop it?', 'form': {
        'form_id': r4, 'purpose': 'confirm', 'fields': [{'key': 'choice', 'kind': 'choice', 'options': ['Yes', 'No']}]}}})


# ------------------------------------------------------------------ 5 and 6. the one rule, by need, in SYSTEM only

NEED_RULES = ('only when the reply needs what you cannot do here',
              'A reply longer than about 2,000 words is work too',
              'The kind of words a request uses decides nothing; only these needs do.',
              'Ask once: when the context block holds asked_once',
              'A short answer never waits for a question: assume what is missing, answer, and say in one line what you '
              'assumed.')
OLD_RULES = ('you never do slow work yourself', 'A big writing job starts as work at once', 'advice with consequences',
             'anything that needs depth')


# ------------------------------------------------------------------ 7. first sentence speed, the price of a long answer


# ------------------------------------------------------------------ 8. the R3 run's script, proven on fakes
