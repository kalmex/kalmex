"""Which mails of an inbox a program sent, by their headers (services/connectors/gmail.automatic): they wait for no answer."""
import pytest

from services.connectors.gmail import automatic


def test_a_shared_address_of_the_business_is_no_mailing_list():
    group = {'list-id': '<info.shop.example>', 'precedence': 'list', 'list-unsubscribe': '<https://groups.google.com/a/shop.example>'}
    assert not automatic(group, 'dana@shop.example') and automatic(group, 'dana@other.example') and automatic(group)
    assert automatic({**group, 'auto-submitted': 'auto-replied'}, 'dana@shop.example')


@pytest.mark.parametrize('name', ['no-reply', 'noreply', 'do-not-reply', 'donotreply', 'No-Reply', 'NOREPLY', 'no_reply', 'do_not_reply', 'do.not.reply',
                                  'noreply-billing', 'no-reply+4711', 'donotreply.news', 'noreply2'])
def test_an_address_that_says_no_reply_waits_for_nobody(name):
    sender = {'from': f'"Accounts" <{name}@shop.example>'}
    assert automatic(sender) and automatic({'from': f'{name}@shop.example'})
    assert automatic({**sender, 'reply-to': f'Shop <{name}@mail.shop.example>'})                  # nobody there either
    assert not automatic({**sender, 'reply-to': 'Dana Weiss <dana@client.example>'})              # the form of a website
    assert not automatic({**sender, 'reply-to': f'{name}@shop.example, dana@client.example'})


@pytest.mark.parametrize('name', ['noreen', 'reply', 'replies', 'noreplyman', 'dana.noreply', 'donot', 'no'])
def test_an_address_that_only_has_the_letters_is_a_person(name):
    assert not automatic({'from': f'"No reply" <{name}@shop.example>'})
