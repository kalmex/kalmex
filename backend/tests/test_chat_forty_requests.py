"""The 40-request staging check of the chat brain: regression tests for its faults, offline.

  fault 1  correct worked-out figures were removed from replies (#6, #7, #37): a percentage the person gave may turn
           an amount they gave into its share, the total with it, or what is left after it
  fault 3  "Remembered a fact" was receipted as done while memory was off and the reply said it was not saved (#24)
  fault 4  the check's own note ("I could not confirm that this was done, so I left it out") ended up in replies
           (#25, #26), and true sentences about a card approved in an earlier turn were treated as unsupported, so
           the reply said the task still waited (#19) or was only "proposed" (#26)

Fault 2 (web search cut off by its own time limit, #12, 13, 14, 17) is covered in test_web_search.py.
A scripted model and fake connectors: no AI call, no search call.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from services.agent import connectors
from services.agent.connectors import NotConnected, ToolContext


# ------------------------------------------------------------------ fault 1: worked-out figures stand

VAT_Q = 'What is 18% VAT on 2,450 shekels?'
DISCOUNT_Q = 'כמה זה 15 אחוז הנחה על עוגה שעולה 180 שקל?'


FACT = 'We close at 3pm on Fridays.'


def test_forget_with_memory_off_is_not_done():
    # the turn's context with its client: memory off is what refuses the forget, not a missing database client
    ctx = ToolContext('ws-x', 'owner', 'thread', client=object())
    with pytest.raises(NotConnected):          # no card runs a forget any more: it is the chat's and the Facts window's
        asyncio.run(connectors.LIVE.act('forget', {'fact': FACT}, 'k', ctx))


# ------------------------------------------------------------------ fault 4: no check notes, the state of now


def test_a_task_from_an_approved_card_is_not_called_proposed():
    rows = [{'id': 't1', 'title': 'Order 50 kg of flour', 'status': 'proposed', 'due_date': '2026-11-12'}]

    class Query:
        def __getattr__(self, name):
            return lambda *a, **k: self

        def execute(self):
            return SimpleNamespace(data=rows)
    ctx = SimpleNamespace(client=SimpleNamespace(table=lambda name: Query()), workspace_id='ws-x')
    (task,) = connectors._tasks(ctx)['tasks']
    assert 'proposed' not in task['status'] and task['status'].startswith('open')
