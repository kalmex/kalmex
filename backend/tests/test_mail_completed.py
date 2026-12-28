"""What a model leaves open in a mail although it is known (services/mind/mail.py completed): who signs, and a greeting for one customer nobody named."""
import time
from types import SimpleNamespace

import pytest

from services.mind import mail

CTX = SimpleNamespace(business=SimpleNamespace(name=r'Noa \1 Studio'))
NAME = CTX.business.name


def text(words, **more):
    return mail.completed({'subject': 'An offer', 'text': words, **more}, CTX)['text']


@pytest.mark.parametrize('sign', ['[Your name]', '[Your Name/Company name]', '[your company]', '[Your name/Company]', '[Your Name & Company Name]', '[My Business Name]',
                                  '[Your Name]\n[Your Position]\n[Your Company]', '[Your Name]\r\n[Company Name]', '[Your name], [Your business]', '[Your Name] from [Your Company]',
                                  '[Business Name]', '\n[Company name]\n', '[\u05e9\u05de\u05da]', '[\u05d4\u05e9\u05dd \u05e9\u05dc\u05da]\n[\u05e9\u05dd \u05d4\u05e2\u05e1\u05e7]'])
def test_an_open_signature_is_the_name_of_the_business_once(sign):
    assert text(f'Hello Dana,\n\nWe open at 9.\n\nBest regards,\n{sign}').split() == f'Hello Dana,\n\nWe open at 9.\n\nBest regards,\n{NAME}'.split()


@pytest.mark.parametrize('open_still', ['[Your phone number]', '[Your business address]', '[Date]', 'at [Company name]', '[your name](https://example.com)', 'your name', '[Client name]'])
def test_what_nobody_knows_stays_open(open_still):
    assert text(f'Hello Dana,\n{open_still}') == f'Hello Dana,\n{open_still}'


def test_the_subject_is_signed_too_and_a_business_without_a_name_changes_nothing():
    assert mail.completed({'subject': 'News from [Your Company]', 'text': 'Hi'}, CTX)['subject'] == f'News from {NAME}'
    args = {'subject': 'News', 'text': 'Hi Dana\n[Your name]'}
    for nobody in (SimpleNamespace(), SimpleNamespace(business=None), SimpleNamespace(business=SimpleNamespace(name=None))):
        assert mail.completed(args, nobody) == args


@pytest.mark.parametrize('hello, name', [('Dear valued client,', 'Dear [Client name],'), ('Dear Valued Customer,', 'Dear [Client name],'), ('Hi customer!', 'Hi [Client name]!'),
                                         ('Dear Client/Customer,', 'Dear [Client name],'), ('Good morning dear client,', 'Good morning [Client name],')])
def test_a_greeting_for_one_unnamed_customer_is_the_name_to_choose(hello, name):
    assert text(hello + '\n\nHalf price this week.') == name + '\n\nHalf price this week.'
    # it goes to somebody already, or answers a mail, or changes a draft: the greeting stays as it was written
    for known in ({'to': ['dana@example.com']}, {'mail_id': 'a:1'}, {'draft_id': 'd'}):
        assert text(hello, **known) == hello


@pytest.mark.parametrize('hello', ['Dear customers,', 'Dear valued clients,', 'Dear client Dana,', 'Dear Dana,', 'Hello,', 'Hello [Client name], dear client,', 'Our client,'])
def test_a_letter_to_all_and_one_with_a_name_keep_their_greeting(hello):
    assert text(hello + '\nHalf price.') == hello + '\nHalf price.'


def test_the_subject_does_not_stand_in_the_text_again():
    assert text('Subject: Half price!\n\nDear client,\nHi') == 'Dear [Client name],\nHi'
    assert text('**Subject:** Half price\nHello Dana') == 'Hello Dana'
    assert text('Subject: only this') == 'Subject: only this'
    assert text('Hello\nSubject: the offer\nBye') == 'Hello\nSubject: the offer\nBye'


def test_a_long_text_of_open_brackets_takes_no_time():
    began = time.perf_counter()
    for words in ('[' * 100_000, '[your name' * 10_000, '[your name] ' * 8_000, 'Dear ' + ' ' * 100_000):
        text(words)
    assert time.perf_counter() - began < 5
