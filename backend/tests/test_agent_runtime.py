"""What Kalmex may do by itself, and weather without a place."""
from __future__ import annotations
import asyncio
import pytest
from services.agent import kinds
from services.mind.actions import MODE


def test_the_settings_name_only_kinds_there_are_and_every_action_is_of_one():
    assert kinds.default_modes() == {'read': 'auto', 'draft': 'auto', 'record': 'ask', 'delete': 'ask', 'send': 'ask'}
    assert set(MODE.values()) == {k.key for k in kinds.KINDS.values() if k.outward}, 'every acting kind has an action, every action a listed kind'
    modes = kinds.effective_modes({'record': 'auto', 'delete': 'off', 'read': 'nonsense', 'draft': 'ask'})
    assert modes == {'read': 'auto', 'draft': 'auto', 'record': 'auto', 'delete': 'off', 'send': 'ask'}
    for gone in ('post', 'pay', 'money', 'schedule'):
        with pytest.raises(ValueError):
            kinds.check_change(gone, 'ask')
    # an e-mail send is never automatic: off and ask first only
    kinds.check_change('send', 'off')
    kinds.check_change('send', 'ask')
    with pytest.raises(ValueError):
        kinds.check_change('send', 'auto')
    # nobody is asked before each look and each draft: these two are on or off
    for kind in ('read', 'draft'):
        assert kinds.KINDS[kind].modes == ('off', 'auto')
        with pytest.raises(ValueError):
            kinds.check_change(kind, 'ask')


def test_a_stored_mode_of_a_removed_kind_is_read_and_ignored():
    """A business that set post, pay, money or schedule before those kinds left keeps a row with those keys:
    reading its settings must not fail, must not show them, and must leave every staying kind as stored. A stored
    automatic send (the kind came back, and never automatic) reads as the default."""
    stored = {'send': 'auto', 'post': 'off', 'pay': 'auto', 'money': 'auto', 'schedule': 'ask', 'delete': 'auto'}
    modes = kinds.effective_modes(stored)
    assert modes == {'read': 'auto', 'draft': 'auto', 'record': 'ask', 'delete': 'auto', 'send': 'ask'}
    assert kinds.effective_modes({'send': 'auto'}) == kinds.default_modes()


def test_weather_requires_the_saved_business_location():
    from services.agent import weather
    assert asyncio.run(weather.forecast('', 'US', 'UTC'))['status'] == 'location_needed'
