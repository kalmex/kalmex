"""A small model says "I've added the task" and calls no tool (fresh installation, 27 Dec 2026): it is asked once more, and what it says then
stands only beside the plain line that nothing was changed."""
import asyncio
from types import SimpleNamespace

import pytest

from services import ai
from services.ai import local_models, selection
from services.mind import loop, words

ASKED = 'add a task: call the plumber on Monday'
CLAIM = "I've added the task to call the plumber on Monday, December 28th, 2026."


@pytest.mark.parametrize('asked, say', [
    (ASKED, CLAIM), (ASKED, 'Done! The plumber is on your list.'), (ASKED, 'The task has been created for Monday.'), (ASKED, 'Your task is now saved.'),
    ('remind me to pay the rent on Thursday', "I'll set that reminder for you - paying rent on Thursday."), ('remember that we close at 17:00', 'Got it. I just saved that note.'),
    ('tell Levi we are about to launch', "I'll write an email draft for you in Hebrew."), ('please move my meeting with Dana to 4', 'I moved the meeting.'), ('\u05ea\u05d5\u05e1\u05d9\u05e3 \u05de\u05e9\u05d9\u05de\u05d4', '\u05d4\u05d5\u05e1\u05e4\u05ea\u05d9 \u05d0\u05ea \u05d4\u05de\u05e9\u05d9\u05de\u05d4')])
def test_a_change_that_is_claimed_while_no_tool_ran_is_unfounded(asked, say):
    assert local_models.unfounded(asked, say, [])
    assert local_models.unfounded(asked, say, [{'say': '', 'calls': [{'name': 'get_tasks'}]}]), 'a read changes nothing'
    assert local_models.unfounded(asked, say, [{'say': '', 'calls': [{'name': 'save_task', 'result': '{"error": "Friday is 2027-01-01."}'}]}]), 'a refusal changes nothing'
    assert not local_models.unfounded(asked, say, [{'say': '', 'calls': [{'name': 'save_task', 'result': '{"error": "x"}'}, {'name': 'save_task', 'result': '{"state": "waiting"}', 'action': 'a'}]}])


OFFER = 'wrtie an offer to my cliens, offering 50%on all our services for the next week'


@pytest.mark.parametrize('asked, say', [
    (OFFER, "I'm ready to write the offer. One thing first: which mailbox shall I send this from? You can pick one on the draft card."),
    ('write a letter to my clients that we are closed on Friday', "I'll write the letter once your Gmail is connected in Connections. Dear Clients, we will be closed."),
    ('write an email to dana@example.com that the meeting moves to 10', "The draft won't save yet: no Gmail account is connected to this business in Connections."),
    ('send Dana a message that we launch', 'Please connect a mailbox first.'),
    ('please inform my customers that prices go up in March', 'There are no customers in your records yet. Shall we start building a customer list?'),
    ('write a reminder to a customer that the invoice is late', "I can't find any specific customers or invoices in our system right now. Which customer and which invoice are you referring to?"),
    ('write a reminder to a client about an unpaid invoice', "To write a proper reminder email, I'll need some details: the amount due and how many days overdue it is."),
    ('send a thank you note to our new clients', 'Which clients do you mean?'), ('write a reminder to Noa that her invoice is late', 'Which invoice is it?'),
    ('write a note to Dana Levi about the delay', 'What shall it say?'),
    ('tell Levi that we are about to launch', "Okay, I will write a draft to tell Levi we are about to launch. Since there is no mailbox yet, you can review the text and send it yourself, or connect an email first if you prefer that way."),
    ('tell Levi that we are about to launch', "I don't have Levi's email address on file, and the system isn't connected to an external mail server yet. Just say \"send\" and I'll draft a message.")])
def test_told_to_write_and_nothing_written(asked, say):
    assert local_models.unwritten(asked, say, [])
    assert local_models.unwritten(asked, say, [{'say': '', 'calls': [{'name': 'find_customers', 'result': '{"matches": []}'}]}]), 'a look writes nothing'
    assert not local_models.unwritten(asked, say, [{'say': '', 'calls': [{'name': 'write_draft', 'result': '{"draft_id": "d"}'}]}])
    assert local_models.unwritten(asked, say, [{'say': '', 'calls': [{'name': 'write_draft', 'result': '{"error": "This did not work."}'}]}]), 'refused: nothing is there'
    assert not local_models.unwritten(asked, say, [{'say': '', 'calls': [{'name': 'send_draft', 'result': '{"error": "It still has [Client name] in it."}'}]}]), 'refused: it says why'


@pytest.mark.parametrize('say', [
    'Found her details. I have drafted the reminder email to Noa Levi. You can find it ready in your draft box when you open your mail app.', "I've written a short reminder to Noa.",
    'The draft is ready for you to review.', 'Your email to Noa is now saved in your drafts.'])
def test_a_letter_that_is_said_to_be_written_while_none_is_there(say):
    asked = 'write a reminder to Noa that her invoice is late'
    looked = [{'say': '', 'calls': [{'name': 'find_customers', 'result': '{"matches": [{"name": "Noa Levi"}]}'}]}]
    assert local_models.unfounded(asked, say, []) and local_models.unfounded(asked, say, looked)
    assert not local_models.unfounded(asked, say, [{'say': '', 'calls': [{'name': 'write_draft', 'result': '{"draft_id": "d"}'}]}])
    assert not local_models.unfounded('did you write the reminder to Noa?', say, []), 'asked about one that is there already'
    assert not local_models.unfounded('what is new today?', say, [])


def test_a_draft_that_was_refused_is_not_said_to_be_saved():
    refused = [{'say': '', 'calls': [{'name': 'write_draft', 'result': '{"error": "This did not work."}'}]}]
    asked = 'write an email to my customers that we are closed next week'
    assert local_models.unfounded(asked, "I've saved the email as a draft for you. Which mailbox would you like to use?", refused)
    assert not local_models.unfounded(asked, 'That did not work. Shall I try again?', refused)
    letter = 'Here it is:\n\nDear [Client name],\n\nI have moved our meeting to Thursday. ' + 'There will be coffee and cake. ' * 6
    assert not local_models.unfounded(asked, letter, refused) and not local_models.unwritten(asked, letter, refused), 'the text is there'


@pytest.mark.parametrize('asked, say', [
    ('can you read my mail?', 'No Gmail is connected yet. Connect Gmail in Connections.'), ('how do I send an email from here?', 'Connect a mailbox in Connections first.'),
    ('write an email', 'Who is it for, and what shall it say?'), ('send an email to Dana', 'What shall it say?'), ('send an email to my customers', 'What would you like to tell them?'),
    ('write a short mail to dana@example.com', 'What is it about?'), ('send me the last mail from Dana', 'No Gmail is connected yet.'),
    ('write an invitation to my clients for Friday', 'Here it is:\n\nDear [Client name],\n\nWe would be happy to see you on Friday at our opening. ' + 'There will be coffee and cake. ' * 6),
    ('what is new in my mail?', 'No Gmail account is connected.'), ('can you send emails?', 'Not yet: no Gmail account is connected.'),
    ('tell me what is new in my inbox', 'No Gmail is connected yet.'), ('write a note to remember the milk for the customer', 'Shall I add it as a task?'), ('write a note to remember that we close early', 'Shall I add it as a task?'),
    ('make a reminder for the client meeting on Monday', 'At what time?')])
def test_an_answer_stands_where_nothing_was_to_be_written_or_the_text_is_in_it(asked, say):
    assert not local_models.unwritten(asked, say, []) and not local_models.unfounded(asked, say, [])


@pytest.mark.parametrize('asked, say', [
    (ASKED, 'Which day do you mean?'), ('tell Levi we launch', "I'll write the email. What is his address?"), ('what can you do?', "I will write mails for you, and " + 'much more, ' * 20), (ASKED, 'It is already on your list.'), ('how do I add a task?', 'Say what it is and for when.'), ('create a slogan for my bakery', "I've created three slogans."),
    ('what did I do on Monday?', 'You added a task.'), ('how do I get more customers?', 'I have set out five ways.'), ('what tasks do I have?', 'Done tasks: none.'), ('', CLAIM)])
def test_any_other_answer_stands(asked, say):
    assert not local_models.unfounded(asked, say, [])


def before(message, answer='What shall it say?', draft=None, mail=False):
    return {'message': message, 'answer': answer, 'draft': draft, 'mail': mail or bool(draft)}


def test_the_answer_to_its_own_question_belongs_to_the_mail_that_was_asked_for():
    mail = before('send an email to Dana')
    assert local_models.continued('say have a good day', [mail]) == 'send an email to Dana: say have a good day'
    assert local_models.continued('wish her a good day', [before('Dana Levi'), before('send an email to Daan', 'Whom do you mean?')]) == 'send an email to Daan: Dana Levi. wish her a good day'
    for other in ('add a task: call Dana', 'what do I have today?', 'write an offer to Tal'):                  # a new wish is a new wish
        assert local_models.continued(other, [mail]) == other
    letter = 'Here it is:\n\nDear Dana,\n\n' + 'There will be coffee and cake. ' * 9
    for done in (before('send an email to Dana', mail=True), before('send an email to Dana', letter), before('what is new?', 'Nothing.')):      # it is written, or there never was one
        assert local_models.continued('have a good day', [done, mail]) == 'have a good day'
    assert local_models.continued('hello', []) == 'hello'


def test_a_small_model_that_answers_with_a_greeting_is_asked_once_more_for_the_mail():
    _, requests, again = answered('Have a good day!', 'write_draft', 'It is ready.', asked='say have a good day', earlier=[before('send an email to Dana')])
    assert [p.text for p in requests[1].messages[-1].parts] == [loop.NOT_WRITTEN] and again == 1


def answered(*rounds, local=True, asked=ASKED, earlier=()):
    """The loop with a model that gives these rounds: words, or the name of a tool. (its thought, the requests, how often the screen started again)"""
    brain = loop.Brain(selection.Choice('conversation', 'local:qwen3.5:9b' if local else 'cloud', local=object() if local else None), None, 'ws', 'person', 'turn')
    ctx = SimpleNamespace(now=None, actions={}, notes=[], form=None, asked={}, question=asked, request_id='r', before=list(earlier))
    requests, again, left = [], [], list(rounds)

    async def stream(request):
        requests.append(request)
        said = left.pop(0)
        calls = (ai.ToolCall('one', said, {}),) if said and ' ' not in said else ()
        text = '' if calls else said
        if text:
            yield ai.StreamEvent('text', text=text)
        yield ai.StreamEvent('done', response=SimpleNamespace(text=text, tool_calls=calls, message=ai.Message.assistant(*(calls or (text,))), finish_reason='tool_calls' if calls else 'stop'))

    async def act(say, calls):
        if calls[0].name == 'find_customers':
            return [(ai.ToolResult('one', 'find_customers', '{"total": 0}'), {'name': 'find_customers', 'result': '{"total": 0}'})]
        ctx.actions['a'] = {'status': 'pending', 'payload': {'tool': 'create_task'}}
        return [(ai.ToolResult('one', 'save_task', '{"state":"waiting"}'), {'name': 'save_task', 'action': 'a'})]
    brain.stream, brain.heard = stream, lambda kind: None
    thought = asyncio.run(loop.think(brain, ctx, 'system', [ai.Message.user(asked)], run_tools=act, offered=(), on_text=lambda piece: None, on_again=lambda: again.append(1)))
    return thought, requests, len(again)


def test_asked_once_more_it_calls_the_tool_and_the_card_is_the_answer():
    thought, requests, again = answered(CLAIM, 'save_task')
    assert thought.text == words('local.waiting') and len(requests) == 2 and again == 1
    assert [p.text for p in requests[1].messages[-1].parts] == [loop.NOTHING_RAN] and requests[1].tool_choice == 'auto'


def test_a_claim_that_stays_is_followed_by_the_truth():
    thought, requests, _ = answered(CLAIM, CLAIM)
    assert thought.text == f"{CLAIM}\n\n{words('local.nothing_done')}" and len(requests) == 2


def test_an_honest_second_answer_stands_alone_and_a_cloud_model_is_not_asked_twice():
    assert answered(CLAIM, 'That task is on your list already.')[0].text == 'That task is on your list already.'
    thought, requests, again = answered(CLAIM, local=False)
    assert thought.text == CLAIM and len(requests) == 1 and not again


def test_asked_once_more_it_writes_and_a_question_that_stays_is_left_alone():
    ask = 'tell Levi that we are about to launch'
    thought, requests, again = answered('I found no contact named Levi. What is the address?', 'write_draft', 'The draft is ready.', asked=ask)
    assert [p.text for p in requests[1].messages[-1].parts] == [loop.NOT_WRITTEN] and again == 1
    thought, requests, _ = answered('What is the address?', 'What shall it say about the launch?', asked=ask)
    assert thought.text == 'What shall it say about the launch?' and len(requests) == 2


def test_it_looked_for_the_customer_and_stopped_without_a_word():
    thought, requests, _ = answered('find_customers', '', 'write_draft', asked='tell Levi that we are about to launch')
    assert len(requests) == 3 and requests[2].tool_choice == 'auto' and requests[2].messages[-1].parts[-1].text == loop.NOT_WRITTEN
    assert thought.text == words('local.waiting')
    # any other question: its answer alone, as before
    thought, requests, _ = answered('find_customers', '', 'There is no Levi.', asked='is Levi a customer?')
    assert requests[2].tool_choice == 'none' and thought.text == 'There is no Levi.'


def test_a_question_never_brings_a_card_to_forget():
    from services.mind import tools
    ctx = SimpleNamespace(thinks_with='local', question='do I have a customer called Levi?', facts={'a': {}})
    assert 'question' in asyncio.run(tools.forget({'everything': True}, ctx))['error']
    for asked in ('forget everything you know', 'can you forget my address?', 'delete what you know about Dana'):
        assert not local_models.only_asks(asked)


def test_the_next_days_stand_with_their_dates_in_front_of_a_small_model():
    from datetime import datetime
    ctx = SimpleNamespace(now=datetime(2026, 12, 27, 21, 0), actions={}, asked={})
    request = local_models.for_round(ai.Request(model='local:qwen3.5:9b', effort=None, system='s', messages=(ai.Message.user('x'),), tools=(), max_output_tokens=10), ctx)
    said = str(request.system)
    assert 'December 2026, January 2027, February 2027, March 2027' in said and 'November 2027.' in said
    assert 'Sunday 2026-12-27, Monday 2026-12-28' in said and 'Friday 2027-01-01' in said and 'Sunday 2027-01-03.' in said
