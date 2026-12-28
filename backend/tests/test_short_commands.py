"""A message that is only a short command is found at once, however the message is built: "close x", 1,600 spaces and two letters held the
whole server for eight seconds, for everybody on it (security reading, 27 Dec 2026)."""
import subprocess
import sys

import pytest

from services.mind import inbox, openable, places, tools

SLOW = ['close x' + ' ' * 16_000 + '\nq q', 'open x' + ' ' * 16_000 + '\nq q', 'please ' * 4_500, 'now ' * 8_000, 'show ' * 6_400, 'mail ' * 6_400,
        ' ' * 32_000, 'x' + '\t \r\n' * 8_000 + 'x', 'what ' + 'a ' * 16_000]
ALL = ('places.closes', 'places.alone', 'places.asks_list', 'openable.called_alone', 'openable.alone', 'inbox.asks_list', 'inbox._said', 'tools.asks_news')


def test_no_message_holds_the_server():
    # in a process of its own: a pattern that runs away can not be stopped from inside
    code = ('import sys; sys.path.insert(0, "."); from tests import test_short_commands as t; from services.mind import inbox, openable, places, tools\n'
            'for name in t.ALL:\n    for text in t.SLOW: eval(name)(text)')
    subprocess.run([sys.executable, '-c', code], check=True, timeout=40)


@pytest.mark.parametrize('said,place', [('close settings', 'settings'), ('please close the window', None), ('  close   settings . ', 'settings')])
def test_a_short_command_is_still_found(said, place):
    assert places.closes(said) == {} if place is None else places.closes(said)['place'] == place


def test_a_long_message_that_begins_like_one_is_for_the_ai():
    long = 'open the report about ' + 'the garden and ' * 20
    assert openable.called_alone(long) is None and places.closes('close ' + long) is None
    assert not inbox.asks_list('show my emails ' + 'please ' * 60) and not places.asks_list(long) and not tools.asks_news(long)
