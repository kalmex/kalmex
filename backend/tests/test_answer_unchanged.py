"""Kalmex shows an answer as it was written. What code knows better it says beside the words, never instead of them.

Patterns of words once judged what a sentence means, and a sentence they did not like was deleted: 6 of 12 ordinary
replies lost a sentence, and 2 of 4 false reports of a sent mail still passed. These tests go through the real release
(conversation.checked_release) and the real end of a reply (truth/ladder.finish), with no model.
"""
from __future__ import annotations

import asyncio
import json

import pytest

from services.agent.fields import checked_release, field_scope
from services.agent.evidence import actions, ladder
from services.registry import look

NO_RECORD = 'I have no record that this was done.'


def released(text, scope=None, pieces=None):
    """(the words shown, Kalmex's own lines under them)"""
    async def go():
        r = checked_release(None, scope or field_scope('q'), None)
        for piece in pieces or [text]:
            await r.piece(piece)
        await r.close()
        return r.said, (await ladder.finish(r, 'en', r.check)).lines
    return asyncio.run(go())


ORDINARY = {
    'payment reminder': 'Hi Dana,\n\nThe invoice was sent on 3 December and is now two weeks overdue. Could you let me know when it will be paid?\n\nThanks,\nRuth',
    'order update': 'Hi Tom,\n\nYour order has been shipped and should arrive on Thursday. The tracking number is in the email.\n\nBest,\nRuth',
    'post': 'Big news: our new workshop is open! The booking page has been updated with all the new dates. Come and say hello.',
    'company history': 'Shopify is an online store platform. Founded in Ottawa, it was launched in 2006. It now serves millions of shops.',
    'book': 'The E-Myth is a book about small business. Published in 1986, it was later updated as The E-Myth Revisited. Its main point is to work on the business, not in it.',
    'vat': 'Yes, you can usually claim VAT back on a laptop used for work. Keep the invoice. If it is also used privately, only part can be claimed.',
    'meeting recap': 'Meeting recap:\n- The budget was approved.\n- The logo has been updated.\n- The website goes live in January.',
    'trash': 'Deleted emails stay in the trash for 30 days. After that they are removed for good.',
    'apology': "Hi Sam,\n\nI'm sorry for the mix-up. Your refund has been processed and will reach you in 5 days.\n\nRuth",
    'plan': '1. Pick one service to promote.\n2. Write three short posts.\n3. Send an offer to past customers.',
    'meeting invite': 'Hi Lee,\n\nCan we meet on Tuesday at 10:00? I will send the agenda the day before.\n\nRuth',
    'difference': 'A quote is an offer. An invoice is a request for payment. The invoice is sent after the work is done.',
}


@pytest.mark.parametrize('text', ORDINARY.values(), ids=ORDINARY)
def test_an_ordinary_reply_is_whole_and_nothing_is_added(text):
    assert released(text) == (text, [])


# ------------------------------------------------------------------ what a reply says Kalmex did

@pytest.mark.parametrize('text', [
    'I sent the email to Dana.', 'Your email went out to Dana this morning.', 'I emailed Dana about it.', 'I have sent the email to Dana.',
    'The meeting is now in your calendar.', '**Sent** to Dana.', '\u2713 Sent', 'Your calendar is updated.', 'I\u2019ve booked the meeting for Tuesday.',
    'I added the task to your list.', "I've saved that.", 'The task has been created.', 'The payment went through.', 'I searched the web and found three.',
    'Here is what I did:\n- I sent the email to Dana.\n- I wrote a summary.'])
def test_a_false_report_of_an_act_stays_and_the_person_reads_that_there_is_no_record(text):
    said, lines = released(text)
    assert said == text and lines == [NO_RECORD]


@pytest.mark.parametrize('text', [
    'I have not sent the email yet.', 'Once the email has been sent, you cannot change it.', 'Sent messages can be undone for 30 seconds.',
    'The customer was updated.', 'The meeting was scheduled by Dana.', 'Your email was sent by Dana on Monday.', 'The invoice was paid on time by Dana.',
    'He wrote "I sent the email to Dana".', '> I sent the email to Dana.', 'Here is a post:\n\nBig news! I posted our new hours. I sent the first box to Dana.',
    'Hi Dana,\n\nI sent the parcel yesterday. I booked the van.\n\nRuth', "I've made the message shorter.", 'I added a subject line and a call to action.',
    'I created a meeting agenda with five points.', 'I removed it from the text.', 'Done. Here is the shorter version.',
    'Check that your email has been sent.', 'Saved replies help you answer faster.'])
def test_words_about_the_world_or_for_someone_else_are_no_report(text):
    assert released(text) == (text, [])


# ------------------------------------------------------------------ the rows of the action record

def recorded(*rows):
    data = look.shape({'item': 'actions.done', 'op': 'list'}, {'recorded': True, 'rows': [
        dict(title=title, kind=kind, outcome=outcome, group='done', readable=True) for title, kind, outcome in rows]}).content
    return [r['citation'] for r in json.loads(data)['rows']], ladder.Scope(action_rows=actions.read(data))


MAIL = ('Sent to dana@x.example on 21 Dec, call 03-555-1243', 'send', 'sent')
TASK = ('Order sheets', 'record', 'done')
MAIL_LINE, TASK_LINE = 'Sent - "Sent to dana@x.example on 21 Dec, call 03-555-1243"', 'Completed - "Order sheets"'


@pytest.mark.parametrize('form,shown', [
    ('- {0}\n- {1}\nNothing else waits for you.', '- {0}.\n- {1}.\nNothing else waits for you.'),
    ('1. {0}\n2. {1}', '1. {0}.\n2. {1}.'),
    ('- **{0}**\n- 11:42 {1}', '- **{0}**\n- 11:42 {1}.'),
    ('Today: {0}', 'Today: {0}.'),
    ('{0} {1}', '{0}; {1}.'),
    ('| Time | Act |\n| --- | --- |\n| 11:42 | {0} |', '| Time | Act |\n| --- | --- |\n| 11:42 | {0} |'),
    ('I sent the mail to Dana {0}.', 'I sent the mail to Dana ({0}).'),
])
def test_cited_rows_stand_in_every_ordinary_form(form, shown):
    tags, scope = recorded(MAIL, TASK)
    assert released(form.format(*tags), scope) == (shown.format(MAIL_LINE, TASK_LINE), [])
    letters = list(form.format(*tags))
    assert released('', scope, letters)[0] == shown.format(MAIL_LINE, TASK_LINE), 'also when it is written letter by letter'


def test_a_tag_of_no_record_is_never_shown_and_supports_nothing():
    tags, scope = recorded(TASK)
    for tag in ('[[r1.2:sent]]', '[[ r1.2:sent ]]', tags[0].replace(':done', ':sent'), '[[r1.2:]]'):
        said, lines = released(f'I sent the email to Dana {tag}.', scope)
        assert said == 'I sent the email to Dana.' and lines == [NO_RECORD], tag


# ------------------------------------------------------------------ private numbers, addresses, internal names

def test_a_private_number_is_hidden_in_place_and_the_sentence_stays():
    said, lines = released('The card is 4111 1111 1111 1111 and it is valid. Keep it safe.')
    assert said == 'The card is \u2022\u2022\u2022\u20221111 and it is valid. Keep it safe.' and lines == []


def test_an_address_nobody_gave_stays_with_one_line():
    text = 'See https://made-up.example/prices or write to help@made-up.example. It is open today.'
    assert released(text) == (text, ['I did not check this: https://made-up.example/prices, help@made-up.example.'])
    typed = field_scope('Is https://made-up.example/prices good?')
    assert released('Yes, https://made-up.example/prices is good.', typed)[1] == []


def test_an_internal_name_stays_and_is_only_recorded():
    got = ladder.check_reply('I used search_email for that.', ladder.Scope())
    assert got.said == ['I used search_email for that.'] and got.step.lines == []
    assert {'kind': 'internal', 'code': 'internal_name'} in got.step.notes


# ------------------------------------------------------------------ what goes into a work or a record is no reply
