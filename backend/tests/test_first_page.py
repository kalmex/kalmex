"""The first page of an own installation (owner's test, 27 Dec 2026: "how do i get to first page?"): without any account it makes the first."""
import asyncio

import pytest

from routers import account_security as page


@pytest.fixture
def server(monkeypatch):
    state = {'open': True}

    async def rpc(name, args):
        assert name == 'kalmex_sign_up_open'
        return state['open']
    monkeypatch.setattr(page, '_rpc', rpc)
    monkeypatch.setenv('KALMEX_SELF_HOST', '1')
    for name in ('KALMEX_SMTP_HOST', 'KALMEX_ALLOW_SIGNUP'):
        monkeypatch.delenv(name, raising=False)
    return state


def entry():
    return asyncio.run(page.entry())


def test_an_installation_without_an_account_opens_on_the_page_that_makes_one(server):
    assert entry()['first'] is True
    server['open'] = False                      # its owner has an account: sign-up is closed
    got = entry()
    assert 'first' not in got and got['sign_up'] is False


@pytest.mark.parametrize('said', ['true', '1', ' True '])
def test_one_that_was_opened_to_more_people_opens_on_the_page_to_log_in(server, monkeypatch, said):
    monkeypatch.setenv('KALMEX_ALLOW_SIGNUP', said)
    got = entry()
    assert 'first' not in got and got['sign_up'] is True


def test_a_hosted_kalmex_says_nothing_of_its_accounts(server, monkeypatch):
    monkeypatch.delenv('KALMEX_SELF_HOST')
    assert entry() == {'sign_up': True, 'reset_mail': True}
