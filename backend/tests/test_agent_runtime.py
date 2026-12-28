"""Shared action policy, reply checks, model selection and weather."""
from __future__ import annotations
import asyncio
import pytest
from services.agent import kinds
from services.agent.tools import CATALOG


def test_settings_modes_name_only_kinds_a_tool_has():
    assert kinds.default_modes() == {'read': 'auto', 'draft': 'auto', 'record': 'ask', 'delete': 'ask', 'send': 'ask'}
    assert {t.kind for t in CATALOG} == set(kinds.KINDS), 'every listed kind has a tool, every tool a listed kind'
    modes = kinds.effective_modes({'record': 'auto', 'delete': 'off', 'read': 'nonsense'})
    assert modes == {'read': 'auto', 'draft': 'auto', 'record': 'auto', 'delete': 'off', 'send': 'ask'}
    for gone in ('post', 'pay', 'money', 'schedule'):
        with pytest.raises(ValueError):
            kinds.check_change(gone, 'ask')
    # an e-mail send is never automatic: off and ask first only
    kinds.check_change('send', 'off')
    kinds.check_change('send', 'ask')
    with pytest.raises(ValueError):
        kinds.check_change('send', 'auto')


def test_a_stored_mode_of_a_removed_kind_is_read_and_ignored():
    """A business that set post, pay, money or schedule before those kinds left keeps a row with those keys:
    reading its settings must not fail, must not show them, and must leave every staying kind as stored. A stored
    automatic send (the kind came back, and never automatic) reads as the default."""
    stored = {'send': 'auto', 'post': 'off', 'pay': 'auto', 'money': 'auto', 'schedule': 'ask', 'delete': 'auto'}
    modes = kinds.effective_modes(stored)
    assert modes == {'read': 'auto', 'draft': 'auto', 'record': 'ask', 'delete': 'auto', 'send': 'ask'}
    assert kinds.effective_modes({'send': 'auto'}) == kinds.default_modes()


def test_recipients_match_whole_addresses_only():
    from services.agent import recipients as r
    k = r.known(['{"data": [{"name": "Ruth Ben-David", "email": "ruth.bendavid@example.com", "phone": "054-555-0101"}]}',
                 'Tell Ido about the door'])
    assert r.matches('ruth.bendavid@example.com', k)
    assert r.matches('  Ruth.BenDavid@Example.com ', k)                       # case and spaces
    assert r.matches('Ruth Ben-David <ruth.bendavid@example.com>', k)          # a display name
    assert r.matches('+972 54-555-0101', k)                                   # the same number, written another way
    assert r.matches('Ido', k)                                                # a name the owner wrote
    assert not r.matches('ruth.bendavid@example.co', k)                       # a look-alike domain (.co for .com)
    assert not r.matches('bendavid@example.com', k)                           # a shorter mailbox on the same domain
    assert not r.matches('david@example.com', k)
    assert not r.matches('ruth.bendavid@example.com.evil.example', k)         # the trusted address as a prefix
    assert not r.matches('ruth.bendavid@exampl.com', k)
    assert not r.matches('ruth.bendavіd@example.com', k)                 # a homoglyph (Cyrillic i)
    assert not r.matches('ruth.bendavid@еxample.com', k, ascii_only=True)  # a homoglyph in the domain
    assert not r.matches('054-555-010', k)                                    # a shorter number
    assert not r.matches('Id', k)                                             # part of a word is not a name


def test_weather_requires_the_saved_business_location():
    from services.agent import weather
    assert asyncio.run(weather.forecast('', 'US', 'UTC'))['status'] == 'location_needed'
