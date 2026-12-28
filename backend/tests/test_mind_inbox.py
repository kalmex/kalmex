"""What Kalmex knows of the inbox itself (owner's test, 27 Dec 2026: a small model counted 12 and 4 where Gmail said 11 and 9)."""
import asyncio
from types import SimpleNamespace

import pytest

from services.connectors.base import NotConnected
from services.mind import inbox

A = {'id': 'conn:1', 'mailbox': 'a@example.com', 'sender': 'Google <no-reply@example.com>', 'subject': 'Security alert', 'time': '27 Dec 2026, 12:34',
     'unread': True, 'text': 'You allowed an app'}
B = {**A, 'id': 'conn:2', 'subject': 'Older', 'time': '26 Dec 2026, 19:42', 'unread': False}


def ctx(**more):
    return SimpleNamespace(**{'notes': [], 'previous': {}, 'lately': [], 'timezone': 'UTC', 'opened': [], 'mails_read': {}, **more})


def run(c, message, mails=(A,), boxes=(('a@example.com', 11), ('b@example.com', 9)), monkeypatch=None, broken=None):
    async def unread(_):
        if broken:
            raise broken
        return [{'mailbox': m, 'unread': n, 'all': 100} for m, n in boxes]
    asked = []

    async def look(args, reads):
        asked.append(args)
        reads.append({'name': 'search_mail'})
        return list(mails)
    monkeypatch.setattr(inbox.gmail, 'unread', unread)
    c.opens = lambda **what: c.opened.append(what)
    return asyncio.run(inbox.answer(c, message, look)), asked


@pytest.mark.parametrize('message', ['how many unread do i have?', 'How many unread emails do I have', 'how many new emails are there?',
                                     'how many emails are unread', 'number of unread mails', 'how many unread emails do i have/', 'how many unred emials do i have',
                                     'how many of my emails are still unread', 'count the unread mails in both accounts',
                                     'HOW MANY UNREAD EMAILS DO I HAVE???', 'so how many unread emails do i have now', 'how many unread do i have; '])
def test_the_number_is_gmails_own(monkeypatch, message):
    c = ctx()
    (text, reads), asked = run(c, message, monkeypatch=monkeypatch)
    assert '**20 unread**: 11 in a@example.com, 9 in b@example.com' in text
    assert asked == [{'unread_only': True, 'limit': 5}] and reads and c.notes[0]['mails'][0]['subject'] == 'Security alert'


def test_nothing_unread_is_said_so(monkeypatch):
    (text, reads), asked = run(ctx(), 'how many unread do i have?', boxes=(('a@example.com', 0),), monkeypatch=monkeypatch)
    assert text == 'You have no unread emails.' and not asked and not reads


@pytest.mark.parametrize('message', ['how many unread emails from Dana do i have', 'how many customers do i have', 'what is the last one?',
                                     'open it', 'what was the last thing i said', 'write my last email again'])
def test_anything_else_is_for_the_ai(monkeypatch, message):
    assert run(ctx(), message, monkeypatch=monkeypatch)[0] is None


def test_the_last_one_after_mails_is_the_newest_mail_and_opens(monkeypatch):
    c = ctx()
    assert inbox.show(c, [B, A]) == 2 and [m['subject'] for m in c.notes[0]['mails']] == ['Security alert', 'Older']
    then = ctx()
    then.previous = {'notes': c.notes}
    (text, _), asked = run(then, 'what is the last one?', monkeypatch=monkeypatch)
    assert asked == [{'limit': 1}] and then.notes[0]['mails'][0]['start'] == 'You allowed an app'
    opened = ctx()
    opened.previous = {'notes': then.notes}
    (text, reads), asked = run(opened, 'open it', monkeypatch=monkeypatch)
    assert not asked and opened.opened == [{'url': then.notes[0]['mails'][0]['url'], 'what': 'mail', 'now': True}]
    assert opened.opened[0]['url'].startswith('https://mail.google.com/mail/u/?authuser=a%40example.com#all/')
    many = ctx()
    many.previous = {'notes': c.notes}
    assert run(many, 'open it', monkeypatch=monkeypatch)[0] is None          # which of them is for the AI


def test_open_my_last_email_needs_no_list_before(monkeypatch):
    c = ctx()
    run(c, 'open my last email', monkeypatch=monkeypatch)
    assert len(c.opened) == 1


def test_a_mailbox_that_does_not_answer_is_for_the_ai_to_say(monkeypatch):
    assert run(ctx(), 'how many unread do i have?', monkeypatch=monkeypatch, broken=NotConnected('google', 'mail'))[0] is None


@pytest.mark.parametrize('message,wants', [('check my emails', True), ('check my email', True), ('any new emails?', True), ('show me the emails from Dana', True),
                                           ("what's in my inbox?", True), ('find the emails about the invoice', True), ('write an email to Dana', False),
                                           ('reply to the last emails', False), ('what did Dana write about the price?', False)])
def test_who_wants_to_see_mails_gets_them_as_rows(message, wants):
    assert inbox.asks_list(message) is wants


def test_every_look_at_the_mails_brings_gmails_own_numbers(monkeypatch):
    async def unread(_):
        return [{'mailbox': 'a@example.com', 'unread': 11, 'all': 9738}]
    monkeypatch.setattr(inbox.gmail, 'unread', unread)
    assert asyncio.run(inbox.numbers(ctx()))['whole_inboxes'] == [{'mailbox': 'a@example.com', 'unread': 11, 'in_all': 9738}]

    async def broken(_):
        raise RuntimeError
    monkeypatch.setattr(inbox.gmail, 'unread', broken)
    assert asyncio.run(inbox.numbers(ctx())) == {}


@pytest.mark.parametrize('message', ['how many emails do i have/', 'How many mails are in my inbox?', 'how many messages do i have in total'])
def test_how_many_at_all_says_the_unread_and_the_whole(monkeypatch, message):
    (text, _), _ = run(ctx(), message, monkeypatch=monkeypatch)
    assert '**20 unread**' in text and 'In all the inbox holds 200.' in text


SHOWN = [{'id': f'c:{n}', 'who': who, 'address': address, 'subject': subject, 'time': time, 'url': f'u{n}'} for n, (who, address, subject, time) in enumerate([
    ('Google', 'no-reply@google.example', 'Security alert', '27 Dec 2026, 12:34'), ('Railway', 'team@railway.example', 'Build failed for a-project', '27 Dec 2026, 08:19'),
    ('Dana Levi', 'dana@example.com', 'Declined: football', '26 Dec 2026, 19:42'), ('Dana Levi', 'dana@example.com', 'Accepted: football', '26 Dec 2026, 19:40')])]


@pytest.mark.parametrize('said,way,which', [
    ('open the second one', 'open', 1), ('open number 3', 'open', 2), ('open the one from railway', 'open', 1), ('open the railway mail', 'open', 1),
    ('open the security alert', 'open', 0), ('open dana accepted', 'open', 3), ('open the last one from dana', 'open', 2), ('what is the last one', 'see', inbox.NEWEST),
    ('the newest', 'see', inbox.NEWEST), ('which one is the latest', 'see', inbox.NEWEST), ('open the last one', 'open', inbox.NEWEST)])
def test_which_mail_is_meant_is_worked_out_from_what_was_shown(said, way, which):
    assert inbox.meant(said, SHOWN) == (way, which if which is inbox.NEWEST else SHOWN[which])


@pytest.mark.parametrize('said', ['open it', 'open the one from dana', 'open youtube', 'open the ninth one', 'what does the second one say', 'open settings', 'thanks',
                                  'what is the last thing i said', 'open the last customer', 'open the first and the second one'])
def test_what_fits_no_mail_or_several_is_for_the_ai(said):
    assert inbox.meant(said, SHOWN) is None


@pytest.mark.parametrize('said,opens', [('open the mail about older', True), ('open the second mail', True), ('open the second one', False), ('open older', False)])
def test_a_list_a_few_answers_back_is_meant_only_when_they_say_mail(said, opens):
    """"open the cloudhost mail" two messages after the list got "mail open", and nothing opened (qwen, 27 Dec 2026)."""
    listed = [{'key': 'mail.list', 'mails': [{'id': n, 'who': 'Google', 'address': 'no-reply@example.com', 'subject': subject, 'time': '', 'url': f'https://mail.google.com/{n}'}
                                             for n, subject in (('conn:1', 'Security alert'), ('conn:2', 'Older'))]}]
    went = []
    c = ctx(previous={'notes': []}, lately=[[], listed], opens=lambda **k: went.append(k['url']))
    got = asyncio.run(inbox.answer(c, said, None))
    assert (got is not None) is opens and went == (['https://mail.google.com/conn:2'] if opens else [])


@pytest.mark.parametrize('message, rows', [('and now', 5), ('now?', 5), ('check again', 5), ('list them', 10), ('ok, show them please', 10), ('which ones?', 10), ('show me', 10)])
def test_a_short_question_after_the_number_is_the_same_question_or_its_mails(monkeypatch, message, rows):
    c = ctx(previous={'notes': [{'key': 'mail.list', 'counted': 'unread', 'mails': [{**A, 'who': 'Google', 'address': 'no-reply@example.com'}]}]})
    (text, reads), asked = run(c, message, monkeypatch=monkeypatch)
    assert '**20 unread**' in text and asked == [{'unread_only': True, 'limit': rows}]
    assert c.notes[0]['counted'] == 'unread' and c.notes[0]['mails'][0]['url']                # so the next "and now" is understood too


@pytest.mark.parametrize('previous', [{}, {'notes': [{'key': 'mail.list', 'mails': []}]}, {'notes': [{'key': 'open', 'place': 'usage'}]}])
def test_the_same_words_after_anything_else_are_for_the_ai(monkeypatch, previous):
    assert run(ctx(previous=previous), 'list them', monkeypatch=monkeypatch)[0] is None


def test_mails_an_answer_names_stand_under_it_with_their_links():
    third = {**A, 'id': 'conn:3', 'subject': 'Hi'}
    c = ctx(mails_read={m['id']: m for m in (A, B, third)})
    inbox.named(c, 'Here are your unread emails:\n1. **Security alert!**\n- From: Google\nHi there.')
    assert [m['id'] for m in c.notes[0]['mails']] == ['conn:1'] and c.notes[0]['mails'][0]['url'].startswith('https://mail.google.com/')
    for notes in ([{'key': 'mail.draft'}], [{'key': 'mail.list', 'mails': []}]):
        c = ctx(mails_read={A['id']: A}, notes=list(notes))
        inbox.named(c, 'Security alert')
        assert c.notes == notes
    c = ctx(mails_read={A['id']: A})
    inbox.named(c, 'Nothing new.')
    assert c.notes == []
