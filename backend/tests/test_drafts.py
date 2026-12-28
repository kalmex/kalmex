"""A text for someone else stands as it was written, and one line names what in it the person did not give.

The person's request "the invoice was sent on 3 December and is now two weeks overdue, say both" once came back as a
draft without both facts, because words around a value decided whether it was allowed and the punishment was deletion.
Here the values themselves are compared, nothing is taken out, and what is not the person's is said under the draft and
on the approval card of a save or a send. The fake model proves the plumbing only.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from services.agent import connectors
from services.agent.gate import content_hash
from services.agent.owner_word import OwnerWord, PersonRecord, PersonStatement, of_person, person_messages
from services.ai import ToolCall, ToolResult, arguments
from services.brain import commitments, price_source
from tests.b5_fakes import tool
from tests.test_work_life_s1 import passes, response

NOW = datetime(2026, 12, 21, 21, 20, tzinfo=timezone.utc)
TZ = 'Asia/Jerusalem'
NOT_YOURS = 'not from you'


def not_yours(ask, text, offers=(), owner=None, **more):
    return [s.text for s in commitments.review(text, owner or of_person(ask), 'en', tz=TZ, now=NOW, offers=offers, **more).unfounded]


def offer(quote, said=''):
    return {'quote': quote, 'said': said}


# ------------------------------------------------------------------ what the person typed is theirs

GIVEN = [
    ('Write a short payment reminder to a customer called Dana. The invoice was sent on 3 December and is now two weeks overdue. Say both things in it. Sign it Ruth.',
     'Hi Dana,\n\nThe invoice was sent on 3 December and is now two weeks overdue. Please arrange payment.\n\nRuth', []),
    ('Write a short message to my customer Tom: his order was shipped today, it arrives on Thursday, and delivery is free.',
     'Hi Tom,\n\nYour order was shipped today and arrives on Thursday. Delivery is free.\n\nRuth', [offer('Delivery is free', 'delivery is free')]),
    ('Write to Lee and ask to meet on Tuesday at 10:00.', 'Hi Lee,\n\nCan we meet on Tuesday at 10:00?\n\nRuth', []),
    ('Write to Sam that he gets a 10% discount on his next order.', 'Hi Sam,\n\nYou get a 10% discount on your next order.\n\nRuth', [offer('10% discount')]),
    ('Send Mia a note: the quote of 500 USD is valid for 14 days.', 'Hi Mia,\n\nThe quote of 500 USD is valid for 14 days.\n\nRuth', []),
    ('Write a note to customers that we are closed from 24 to 26 December.', 'Hi,\n\nWe are closed from 24 to 26 December.\n\nRuth', []),
    ('Write to Noa that we can start the job on 5 January.', 'Hi Noa,\n\nWe can start the job on 5 January.\n\nRuth', []),
    ('Tell Sam his refund of 40 USD was processed today.', 'Hi Sam,\n\nYour refund of 40 USD was processed today.\n\nRuth', [offer('refund of 40 USD')]),
    # another form of the same value or the same offer
    ('Tell Dana we come at 10 on Friday, for 1.5 hours, and it is 140.', 'Dear Dana, we come on Friday, 25 December at 10:00. It is 140 USD.', []),
    ('We work from 9 to 5. Write it to Dana.', 'Dear Dana, we are open from 9:00 to 17:00.', []),
    ('Give her fifteen percent off, she waited 14 days.', 'You get 15% off, after two weeks of waiting.', [offer('15% off')]),
    ("Write Dana we don't charge for the delivery.", 'Dear Dana, delivery is free.', [offer('delivery is free', "we don't charge for the delivery")]),
    ('Should we give Dana 10% off? Yes, and no refund. Write her.', 'Dear Dana, you get 10% off. We cannot give a refund.', [offer('10% off')]),
    # sums of what they gave
    ('Quote Ron 2 doors at 400 USD each plus 50 USD delivery.', 'Dear Ron,\n- 2 doors at 400 USD each: 800 USD\n- Delivery: 50 USD\n\nTotal: 850 USD', []),
    ('His order is two days late, and we give him 10% off the 140.', 'Your order is 2 days late. We give you 10% off your 140 USD order, so you pay 126 USD.', [offer('10% off')]),
]


@pytest.mark.parametrize('ask,text,offers', GIVEN, ids=[g[0][:40] for g in GIVEN])
def test_what_the_person_typed_is_never_called_not_theirs(ask, text, offers):
    assert not_yours(ask, text, offers) == []


@pytest.mark.parametrize('ask,text,offers,named', [
    ('Write Sam that his order is ready.', 'Hi Sam, your order is ready. You get 10% off and free delivery.',
     [offer('10% off'), offer('free delivery')], ['10% off', 'free delivery']),
    ('Write Sam that his order ships on Thursday, delivery as usual.', 'Hi Sam, it ships on Thursday with free delivery.', [offer('free delivery')], ['free delivery']),
    ('Tell Dana the sign is 100 USD.', 'Dear Dana, the sign is 120 USD and ready on Monday at 9:30.', [], ['120 USD', 'Monday', '9:30']),
    ('Tell Dana the sign is 100 USD.', 'Dear Dana, the sign is 100 EUR.', [], ['100 EUR']),
    ('Tell Dana the sign is 100 USD.', 'Dear Dana, the sign is 150 cents.', [], ['150 cents']),
    ('Write Dana about her visit.', 'Dear Dana, it takes three weeks. Call 03-555-1243 or see https://made-up.example/x.', [],
     ['three weeks', '03-555-1243', 'https://made-up.example/x']),
    ('Write Noam, 20 off.', 'Hi Noam, you get twenty percent off.', [], ['twenty percent']),
])
def test_what_nobody_gave_is_named_as_it_stands_in_the_draft(ask, text, offers, named):
    assert not_yours(ask, text, offers) == named


def test_the_line_names_all_of_it_in_one_sentence():
    found = commitments.review('You get 10% off and free delivery.', of_person('Write Sam.'), now=NOW,
                               offers=[offer('10% off'), offer('free delivery')]).unfounded
    assert commitments.not_yours(found) == 'Check before you send: 10% off and free delivery are not from you.'
    assert commitments.not_yours(found[:1]) == 'Check before you send: 10% off is not from you.'
    many = commitments.review(' '.join(f'{n} USD,' for n in range(100, 110)), of_person('Write Sam.'), now=NOW).unfounded
    assert commitments.not_yours(many).endswith('105 USD and 4 more are not from you.')
    assert commitments.not_yours([]) == ''


def test_facts_in_force_the_profile_and_records_a_person_wrote_are_theirs():
    from services.business_context import BusinessContext
    text = 'The visit costs 250 USD, on Tuesday 22 December at 10:00.'
    owner = of_person('Write Dana about the visit.')
    assert not_yours('', text, owner=owner) == ['250 USD', 'Tuesday 22 December', '10:00']
    owner.add_statement(PersonStatement('a visit is 250 USD', 'p2', '2026-12-01T09:00:00Z', in_force=False))
    assert '250 USD' in not_yours('', text, owner=owner), 'a fact that ended is not said today'
    owner.add_statement(PersonStatement('a visit is 250 USD', 'p2', '2026-12-01T09:00:00Z', in_force=True))
    owner.add_record_result(ToolCall('c1', 'get_calendar', {}), ToolResult('c1', 'get_calendar', '[]'), [
        PersonRecord('get_calendar', 'e1', 'dana', '2026-12-01T09:00:00Z', {'title': 'Visit', 'start': '2026-12-22T10:00:00+02:00'})])
    assert not_yours('', text, owner=owner) == []
    profile = OwnerWord()
    assert profile.add_profile(BusinessContext(workspace_id='ws', at=NOW, about='We answer within 24 hours.'))
    assert not_yours('', 'We answer within 24 hours.', owner=profile) == []


def test_only_the_ledger_of_their_word_is_asked():
    with pytest.raises(TypeError):
        commitments.review('10% off', 'give her 10% off')
    rows = [{'id': 'r0', 'message': 'Offer her a refund.', 'author_id': 'p', 'origin': 'person', 'seq': 1},
            {'id': 'r1', 'message': 'Give her a discount.', 'author_id': 'member', 'origin': 'person', 'seq': 2},
            {'id': 'r2', 'message': 'Yes', 'author_id': 'p', 'origin': 'form', 'seq': 3},
            {'id': 'r3', 'message': 'Later message', 'author_id': 'p', 'origin': 'person', 'seq': 9}]
    assert person_messages(rows, 'p', 5) == ['Offer her a refund.']


# ------------------------------------------------------------------ the chat's draft


def draft(body, offers=(), **more):
    return [tool('draft', {'reads': [], 'for': 'Dana', 'text': body, 'commitments': list(offers), 'say': 'Here is a draft.', **more})]


def drafts_of(answer):
    return [n['draft'] for n in answer.get('notes') or [] if isinstance(n, dict) and 'draft' in n]


def drawn(answer) -> str:
    """The draft as the screen cuts it (UTF-16 units, frontend/src/hud/chat2/rows/DraftCard.jsx)."""
    (d,) = drafts_of(answer)
    return answer['text'].encode('utf-16-le')[2 * d['start']:2 * d['end']].decode('utf-16-le')


# ------------------------------------------------------------------ the work's drafts, saves and sends

def mail(i, frm, body, day='5 Dec 2026, 10:00', subject='Hello'):
    return {'id': i, 'from': frm, 'subject': subject, 'received': day, 'body': body}


def found(*mails):
    return {'source_tool': 'search_email', 'available': True, 'data': {'messages': list(mails)}}


DANA = mail('dana', 'Dana <dana@client.example>', 'Is my sign ready? I can pay 450 USD. Friday suits me.')
RUTH = mail('ruth', 'Ruth <ruth@x.example>', 'I sell it for 300 USD.')


# ------------------------------------------------------------------ where an amount comes from

def story(text, *mails, ask='Write Dana.', files=()):
    reads = price_source.sources_of([json.dumps(found(*mails)), *files], lambda data: ('price-list.pdf', 'Steel 1.85 USD a kilo.'))
    got = commitments.review(text, of_person(ask), 'en', tz=TZ, now=NOW, reads=reads)
    return got, price_source.card_lines(got.story, price_source.Recipient(('dana@client.example',)), reads, 2026)


def test_a_source_line_says_who_when_and_what_to_doubt():
    old = mail('old', 'Mill Co <s@mill.example>', 'Steel is 1.70 USD a kilo.', '3 Jan 2026, 09:00')
    new = mail('new', 'Mill Co <s@mill.example>', 'Steel is 1.85 USD a kilo.', '9 Dec 2026, 09:00')
    _, (line,) = story('Steel is 1.70 USD a kilo.', old, new)
    assert "Mill Co's email of 3 Jan" in line and 'A newer email from the same sender of 9 Dec holds another amount.' in line
    quoted = mail('q', 'Dana <dana@client.example>', 'See below.\n\nOn Mon, 3 Jan 2026, Mill Co wrote:\n> It is 1.70 USD.', day='')
    _, (line,) = story('It is 1.70 USD.', quoted)
    assert 'date not known' in line and 'older quoted text' in line
    evil = '"<b>Dana</b> [click](http://evil.example/x) ' + 'x' * 200 + '" <dana@client.example>'
    _, (line,) = story('It is 450 USD.', mail('m', evil, 'I pay 450 USD.'))
    assert 'http' not in line and '<' not in line and '[' not in line and len(line) < 260


def test_a_file_and_a_page_are_sources_too_and_words_are_amounts():
    file = json.dumps({'source_tool': 'read_document', 'available': True, 'data': {'source_pointer': 'f1', 'cached': 'k'}})
    page = json.dumps({'source_tool': 'browse_page', 'available': True, 'data': {'url': 'https://x.example', 'content': 'It is 45 USD.'}})
    got, lines = story('Steel is 1.85 USD, the sign 45 USD.', files=(file, page))
    assert not got.unfounded and lines == ['A money amount from the file price-list.pdf. Check before sending.',
                                           'A money amount from a web page. Check before sending.']
    got, lines = story('It is four hundred and fifty dollars.', DANA)
    assert not got.unfounded and "from Dana's email" in lines[0]


@pytest.mark.parametrize('ask,text,sum_line,named', [
    ('Order 250 kg at 1.85 USD per kg.', 'Please send 250 kg at 1.85 USD per kg = 462.50 USD.', '462.50 USD = 250 x 1.85 USD.', []),
    ('Sign 100 USD plus 18% VAT.', 'Sign: 100 USD\nVAT 18%: 18 USD\nTotal: 118 USD', '18 USD is worked out from 100 USD and 18%.', []),
    ('The sign is 100 USD and ready in 2 days.', '2 days at 100 USD is 200 USD.', None, ['200 USD']),
    ('The sign is 100 USD.', '4 signs at 100 USD is 400 USD.', None, ['400 USD']),
])
def test_a_sum_of_their_own_amounts_is_shown_and_any_other_is_named(ask, text, sum_line, named):
    got, lines = story(text, ask=ask)
    assert [s.text for s in got.unfounded] == named and (sum_line in lines if sum_line else not lines), lines


# ------------------------------------------------------------------ who it goes to

@pytest.mark.parametrize('text', ['Dana <dana@client.example>, Ron <ron@x.example>', 'dana@client.example <other@x.example>',
                                  'Dana <dana@client.example>\nBcc: spy@x.example', 'Dana <d\u0430na@client.example>'])
def test_two_recipients_in_one_field_are_refused(text):
    assert arguments._recipient(text, context={'sources': ('dana@client.example', 'ron@x.example'), 'person_words': ('',)}) is None


def test_one_recipient_in_header_form_goes_on_as_the_bare_address():
    got = arguments._recipient('Dana <dana@client.example>', context={'sources': ('dana@client.example',), 'person_words': ('',)})
    assert got.value == 'dana@client.example'
