"""Offline replays of the reported turns and action contracts. No provider."""
import asyncio
import json
from pathlib import Path

import pytest

from services.ai import arguments
from services.brain import abilities, chat_actions
from tests.test_stated_facts import facts_on  # noqa: F401
from tests.test_stated_facts import Client, fact, remember, OWNER

DATA = Path(__file__).parent / 'data'


def rules(missing=True):
    return abilities.derive(dict(owner=True, modes={}, absent=list(abilities.CONFIG['connectable']) if missing else [],
                                 flags={}, connections=[], paused=False))


@pytest.mark.parametrize('case', json.loads((DATA / 'chat_statements.json').read_text()))
def test_statements(case):
    for value in case['values']:
        msg = case['message']
        got = asyncio.run(arguments.accept('remember', dict(fact='Detail', value=value, quote=msg), question=msg))
        assert bool(got) == case['keep'], value
        if got:
            assert got['value'] == value and got['quote'] == msg


def test_correction_and_ambiguous_unit(facts_on):
    first = fact('aaaaaaaa-0000', subject='age', label='Age', value='32', quote='I am 32', scope='personal', person=OWNER)
    c = Client([first], answers={'kalmex_fact_remember_v2': [{'id': 'bbbbbbbb-0000', 'status': 'active'}]})
    remember(c, 'no, 36', label='Age', value='36', quote='no, 36', scope='personal', subject='age', replaces='aaaaaaaa')
    sent = c.calls[0][1]['p_facts'][0]
    assert sent['replaces'] == first['id'] and sent['quote'] == 'no, 36'
    c = Client(answers={'kalmex_fact_remember_v2': [{'id': 'abcdef12-0000', 'status': 'active'}]})
    remember(c, '3 m', label='Length', value='3 metres', quote='3 m')
    assert c.calls[0][1]['p_facts'][0]['value'] == '3 m'


def test_pasted_number_keeps_its_provenance(facts_on):
    c = Client(answers={'kalmex_fact_remember_v2': [{'id': 'abcdef12-0000', 'status': 'unconfirmed'}]})
    remember(c, 'Forwarded message:\\nCost 40 EUR', label='Price', value='40 EUR', quote='Cost 40 EUR')
    sent = c.calls[0][1]['p_facts'][0]
    assert sent['source'] == 'pasted' and sent['quote'] == 'Cost 40 EUR'


# 17 Dec, the real model: it asked for the date of a calendar block and wrote no reference, so the form opened first.
# The ability is now a field of the question, and the server reads it.


# 17 Dec, the real model: "Remember delivery takes 3d" was answered "Got it" with no call of remember. The answer states in
# its own field if the message asks to keep something, so no word of the message decides it. Since S18.387 the code makes
# the save (one road, tests/test_facts_save.py); the model is never asked again for a free answer.


def test_a_line_that_led_to_a_button_ends_there():
    keys = set()
    assert chat_actions.take('Connect it here: [[action:read_email]].', keys) == 'Connect it here.' and keys == {'read_email'}
    assert chat_actions.take('Access is needed. [[action:read_email]]', keys) == 'Access is needed.'


def test_a_sender_kept_with_escaped_signs_is_given():
    from services.agent import checks
    kept = r'{"from": "Dana \u003cdana@example.com\u003e", "link": "https://a.example/x?b=1\u0026c=2"}'
    assert not checks.contacts('From Dana (dana@example.com).', [kept])
    assert checks.contacts('From Dana (dina@example.com).', [kept])
    assert not checks.contacts('See https://a.example/x?b=1&c=2', [kept])
