"""A mail as a model gives it, made to what it stands for: the same for every model, by what is there and never by how the person said it
(services/mind/mail.py `whole`, owner's tests of 28 Dec 2026)."""
import asyncio
from types import SimpleNamespace

import pytest

from services import customers
from services.agent.connectors import ToolFailed
from services.mind import context, mail

OLD = {'id': 'd1', 'sent': None, 'sending': None, 'body': {'subject': 'Good day', 'text': 'My own words.', 'to': ['dana@example.com'], 'from': 'box@example.com', 'files': [{'id': 'f1', 'name': 'a.png'}]}}
WAS = {'subject': 'Good day', 'text': 'My own words.', 'to': ['dana@example.com'], 'from': 'box@example.com', 'files': ['f1']}


@pytest.fixture(autouse=True)
def world(monkeypatch):
    def get(ctx, draft_id):
        if draft_id != 'd1':
            raise ToolFailed('This draft is unavailable in this chat.')
        return OLD

    async def people(ctx, said=''):
        return [{'name': 'Tal Stone', 'email': 'tal@example.org'}, {'name': '', 'email': 'info@example.org'}]

    async def boxes(ctx):
        return ['box@example.com', 'mynoa1990@example.com']
    monkeypatch.setattr(mail.records, 'get', get)
    monkeypatch.setattr(mail, 'people', people)
    monkeypatch.setattr(mail, 'mailboxes', boxes)
    monkeypatch.setattr(customers, 'list_page', lambda *_: {'customers': [{'name': 'Dana Levi', 'email': 'dana@example.com'}, {'name': 'Dana Stone', 'email': 'dana2@example.com'}]})
    monkeypatch.setitem(OLD, 'sent', None)


def given(asked, last='d1', **args):
    ctx = SimpleNamespace(question=asked, client=None, workspace_id='w', last_mail=last, business=None)
    return asyncio.run(mail.whole(args, ctx)), ctx.told


@pytest.mark.parametrize('asked', ['add a pic of a heart to her', 'heart picture please', 'can she get a little heart with it', '\u05ea\u05d5\u05e1\u05d9\u05e3 \u05dc\u05d1'])
def test_a_file_comes_beside_the_others_and_leaves_the_words(asked):
    got, told = given(asked, draft_id='d1', text='My own words. And a red heart for you.', subject='A heart', files=['f2'])
    assert got == {'draft_id': 'd1', 'files': ['f1', 'f2']} and 'word for word' in told['words']
    # a number that was made up means the newest mail, unless a whole new one was written
    assert given(asked, draft_id='heart_1', text='Else.', files=['f2'])[0] == {'draft_id': 'd1', 'files': ['f1', 'f2']}
    assert given(asked, draft_id='heart_1', text='Else.', subject='S', files=['f2'])[0] == {'text': 'Else.', 'subject': 'S', 'files': ['f2']}
    assert given(asked, draft_id='d1', remove_files=['A.png'])[0] == {'draft_id': 'd1', 'files': []}


def test_other_words_are_written_when_they_were_asked_for():
    both = 'add a heart and write that I miss her'
    got, told = given(both, draft_id='d1', text='I miss you.', files=['f2'], text_asked='Write that I miss her')
    assert got == {'draft_id': 'd1', 'text': 'I miss you.', 'files': ['f1', 'f2']} and not told
    assert 'text' not in given(both, draft_id='d1', text='I miss you.', files=['f2'], text_asked='make it romantic')[0], 'words the person never said'
    # nothing else changes: the words are what it is about, however it was said
    assert given('hmm, more like a poem', draft_id='d1', text='Roses are red.')[0] == {'draft_id': 'd1', 'text': 'Roses are red.'}
    assert given('in hebrew', draft_id='d1', text='T', subject='S')[0] == {'draft_id': 'd1', 'text': 'T', 'subject': 'S'}


@pytest.mark.parametrize('who, address', [('mynoa1990', 'mynoa1990@example.com'), ('noagmail1990', 'mynoa1990@example.com'), ('Tal', 'tal@example.org'), ('tal stone', 'tal@example.org'), ('Dana Levi', 'dana@example.com'), ('new@example.org', 'new@example.org')])
def test_who_a_mail_goes_to_is_found_by_the_tool(who, address):
    assert given('x', draft_id='d1', to=[who])[0] == {'draft_id': 'd1', 'to': [address]}
    assert given('x', subject='S', text='T', to=who)[0]['to'] == [address]
    # sent already: the same mail once more, with its words and its files
    OLD['sent'] = {'id': 'g1'}
    got, told = given('x', draft_id='d1', to=[who], text='What I remember of it.')
    assert got == ({**WAS, 'to': [address]} if address != 'dana@example.com' else {**WAS, 'text': 'What I remember of it.'}) and 'sent already' in told['new']


def test_one_more_like_it_leaves_the_first_one_as_it_is():
    got, told = given('same thing but for tal', draft_id='d1', to=['tal'], another=True)
    assert got == {**WAS, 'to': ['tal@example.org']} and 'stays' in told['new'], 'a new mail, with the words and the files of the first'


def test_who_nobody_knows_or_two_share_is_left_to_the_person():
    for who in ('Dana', 'Zorg'):
        got, told = given('x', draft_id='d1', to=[who])
        assert got == {'draft_id': 'd1', 'to': []} and who in told['not_known']
    assert given('x', draft_id='d1', **{'from': 'mynoa1990'})[0] == {'draft_id': 'd1', 'from': 'mynoa1990@example.com'}


def test_what_the_last_answers_asked_back_is_told_with_the_next_message():
    def one(message, answer, wrote=False):
        return {'message': message, 'answer': answer, 'draft': None, 'mail': wrote}
    asks = [one('Dana', 'What shall it say?'), one('send an email to dina', 'Whom do you mean? \U0001f642')]
    assert context._still_asked(asks) == 'send an email to dina - Dana'
    assert context._still_asked([one('hello', 'Hello.'), *asks]) == context._still_asked([one('hello', 'Shall I?', True), *asks]) == context._still_asked([]) == ''
