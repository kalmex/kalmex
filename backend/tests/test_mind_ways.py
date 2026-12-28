"""Where and how something in Kalmex is done (services/mind/places.py `way`): a model on the person's computer told it from memory, sent people
to Google for the password of Kalmex and said a page was open that was not (fresh installation, 27 Dec 2026)."""
import json
from types import SimpleNamespace

import pytest

from services.ai import local_models
from services.mind import opens, places, words
from services.mind.context import Ctx

MEANT = {
    'Where do I connect my Gmail?': 'connections', 'how can i connect my google calendar': 'connections', 'How do I link my Gmail account to Kalmex?': 'connections',
    'How do I add an AI key?': 'models', 'where do I put my OpenAI API key?': 'models', 'how do i change the model': 'models', 'where do I get a Gemini key': 'models', 'how do I get an API key?': 'models', 'how to use a local model': 'models',
    'how do i change my password?': 'security', 'How do I change my Kalmex password?': 'security',
    'where do I see what the AI costs me?': 'usage', 'how can I raise the monthly limit': 'usage',
    'how can I add a customer?': 'settings:business-profile:customers', 'Where are my customers?': 'settings:business-profile:customers',
    'where are my tasks': '/tasks', 'where is the chat history?': '/history', 'where do i find my reports': '/history?tab=results', 'where are the settings?': 'settings'}
# a question about the business, another product or more than one thing is never a page
FOR_THE_AI = ['how do I get more customers?', 'how do I find customers?', 'How do I change my Gmail password?', 'where is Hamburg?', 'how do I add a customer to the mail',
              'where can I buy a key', 'how do I get a key for the door', 'how do I delete my mails', 'connect my gmail', 'how do I change a tire', 'how can I reduce costs',
              'where are my customers from?', 'how do I add a task', '', 'how do I', 'how do i change my password and add a key', 'how do i connect ' + 'my ' * 200 + 'gmail']


@pytest.mark.parametrize('message, place', MEANT.items())
def test_a_question_that_can_only_mean_one_page_opens_it_and_says_what_is_there(message, place):
    ctx = Ctx('w', 'p', 'c', client=None)
    text = opens.way(ctx, message)
    page = next(p for p in places.PLACES if p['place'] == place)
    assert text == words('open.way', name=page['title'], what=page['for'])
    assert ctx.notes == [{'key': 'open', 'place': place, 'name': page['title'], 'now': True}]


@pytest.mark.parametrize('message', FOR_THE_AI)
def test_anything_else_is_for_the_ai(message):
    ctx = Ctx('w', 'p', 'c', client=None)
    assert opens.way(ctx, message) is None and ctx.notes == []


def test_every_question_means_one_page_and_that_page_says_what_is_there():
    said = [(places._way_key(f'{does} {what}'), p['place']) for p in places.PLACES for do, things in p.get('ways', {}).items() for does in do.split(', ') for what in things.split(', ')]
    assert len(dict(said)) == len(set(said))
    assert all(p.get('for') for p in places.PLACES if p.get('ways'))


def test_the_other_questions_get_the_pages_beside_them():
    line = places.way_line('How do I stop Kalmex from sending mails by itself?')
    assert 'What Kalmex may do: decide what' in line and 'open_page' in line
    assert 'invite another person' in line
    assert places.way_line('how do I change my Gmail password?') == '' and places.way_line('How do I connect my Instagram?') and places.way_line('where do I get a Gemini key')
    assert places.way_line('Write a mail to Dana') == '' and places.way_line('where ' * 100) == ''
    assert places.way_line('\u05d0\u05d9\u05e4\u05d4 \u05de\u05d7\u05d1\u05e8\u05d9\u05dd \u05d0\u05ea \u05d2\u05d9\u05de\u05d9\u05d9\u05dc?')


@pytest.mark.parametrize('text, place', [
    ("I've opened the Customers page for you. There, you can add a new customer.", 'settings:business-profile:customers'),
    ('The AI models window is now open on your screen.', 'models'),
    ('You can open the Customers page.', None), ('Go to Security in your Google account.', None), ('Security and Usage are open.', None), ('The shop is open. Customers like it.', None)])
def test_a_page_an_answer_says_is_open_is_opened(text, place):
    ctx = Ctx('w', 'p', 'c', client=None)
    assert opens.kept_word(ctx, text) == text
    assert [n['place'] for n in ctx.notes] == ([place] if place else [])
    ctx.notes = [{'key': 'open', 'place': 'usage', 'name': 'Usage', 'now': True}]
    opens.kept_word(ctx, text)
    assert len(ctx.notes) == 1


def test_a_tool_written_out_as_words_is_done_and_no_tool_name_stands_in_an_answer():
    ctx = Ctx('w', 'p', 'c', client=None)
    said = opens.kept_word(ctx, 'open_page with What Kalmex may do (permissions, approvals)', ['open_page', 'search_mail', 'cost'])
    assert said.startswith('What Kalmex may do is open. There you can decide') and ctx.notes[0]['place'] == 'agent'
    ctx = Ctx('w', 'p', 'c', client=None)
    assert opens.kept_word(ctx, 'Search your mail for old leads (search_mail) or `cost` (cost).', ['search_mail', 'cost']) == 'Search your mail for old leads or `cost` (cost).'


def opened(question, *results, page='Security'):
    ctx = Ctx('w', 'p', 'c', client=None)
    ctx.question = question
    results = results or [('open_page', {'opens': page, 'note': '...'})]
    return local_models.receipt(ctx, [(SimpleNamespace(name=name, content=json.dumps(got), is_error=False), {}) for name, got in results]), ctx.notes


def test_a_page_a_small_model_opened_for_a_question_is_told_by_kalmex():
    text, notes = opened('where can I turn on two step sign in')
    assert text.startswith('Security is open. There you can change the password') and [n['place'] for n in notes] == ['security']
    assert opened('where can I turn on two step sign in and what is new?')[0] is None           # more than one thing: the model goes on
    assert opened('open my customers', page='Customers')[0] is None
    assert opened('How do I connect my Instagram?', page='Connections')[0] is None                # the model says that this one is not there
    assert opened('where is the shop?', ('open_page', {'error': 'x'}))[0] is None
    assert opened('where do I see it?', ('open_page', {'opens': 'Security'}), ('get_tasks', {}))[0] is None
