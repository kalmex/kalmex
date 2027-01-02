"""An action of the chat whose yes was given (services/mind/actions.py), carried out by the program's own code against a calendar and a
customer list that answer as the test says, and the usage ledger as its readers ask it. Not a test file; production never loads it."""
from __future__ import annotations

import asyncio
import uuid

from services import chat_approvals
from services.agent import autonomy, connectors
from services.agent.connectors import ToolContext
from services.agent.store import receipt_view
from services.connectors import calendar
from services.mind import actions

# every action of Kalmex that services/agent/connectors.py `act` carries out, with content its card could hold, and what is there when it went well
CONTENT = {
    'add_calendar_block': {'title': 'Supplier meeting', 'start': '2026-11-20T10:00:00', 'end': '2026-11-20T11:00:00'},
    'save_customer': {'name': 'Tom Baker', 'email': 'tom@example.com'},
}
MADE = {'add_calendar_block': {'event_id': 'e-1', 'calendar': 'office@example.com'}, 'save_customer': {'customer_id': 'c-1', 'name': 'Tom Baker', 'saved': 'added'}}


class Provider:
    """`said[tool]`: what the calendar or the customer list answers (its receipt, an error it raises, or a coroutine function to wait for);
    `asked`: every time one of them was asked, with the content it was given."""

    def __init__(self, monkeypatch):
        self.said, self.asked = {}, []

        async def add_event(ctx, content, key):
            said = self._answer('add_calendar_block', content, key)
            return await said() if callable(said) else said
        monkeypatch.setattr(calendar, 'add_event', add_event)
        monkeypatch.setattr(connectors, '_save_customer', lambda ctx, content: self._answer('save_customer', content))

    def _answer(self, tool, content, key=None):
        self.asked.append((tool, content, key))
        said = self.said.get(tool, MADE[tool])
        if isinstance(said, BaseException):
            raise said
        return said


class World:
    """One business with that provider. It is the database client of the run too: it keeps the card's end and the line of the
    Action log as the two functions of the database take them."""

    def __init__(self, monkeypatch):
        self.ws, self.paused = 'approved-' + uuid.uuid4().hex[:8], False
        self.provider, self.row, self.lines = Provider(monkeypatch), None, []

        async def settings(workspace_id, client):
            return {'modes': {}}, self.paused

        async def context(client, workspace_id, person_id, conversation_id, request_id=None):
            return ToolContext(workspace_id, person_id, conversation_id, client=client)
        monkeypatch.setattr(autonomy, 'ability_settings', settings)
        monkeypatch.setattr(actions, 'context_of', context)

    def rpc(self, name, params):
        if name == 'kalmex_chat_approval_finish':
            self.row.update(status='done' if params['p_ok'] else 'failed', error=params['p_error'], result=params['p_result'])
            data = dict(self.row)
        else:
            assert name == 'kalmex_request_receipt_record', name
            data = {'id': f'r{len(self.lines) + 1}', 'approval_id': params['p_approval'], 'outcome_key': params['p_key'],
                    **params['p_entry']}
            self.lines.append(data)
        return type('Call', (), {'execute': lambda _: type('Out', (), {'data': data})()})()

    def approve(self, tool, content=None):
        """The yes, carried out: (the card, its line in the Action log or None), each as its readers get it."""
        aid = str(uuid.uuid4())
        self.row = {'id': aid, 'conversation_id': 'c1', 'turn_id': 'q1', 'author_id': 'owner', 'kind': actions.KIND,
                    'title': tool, 'status': 'approved', 'result': None, 'error': None,
                    'payload': {'tool': tool, 'content': content or CONTENT[tool], 'request_id': 'q1'}}
        final = asyncio.run(chat_approvals.execute(self, self.ws, dict(self.row), 'claim', 'owner'))
        card = chat_approvals.view(final, 'owner')
        return card, receipt_view(self.lines[-1], card) if self.lines else None


# ------------------------------------------------------------------ the cost, by tag

class Ledger:
    """The usage ledger's rows behind the queries `cost_by_tag` makes: whether the caller can read what the tag
    names (the turn, the receipt or the job: `readable` holds the ids this caller's row rules let through), then
    the tag's charges, page by page."""

    def __init__(self, rows, readable=()):
        self.rows, self.readable, self.pages = rows, {str(x) for x in readable}, 0

    def table(self, name):
        assert name in ('kalmex_usage_ledger', 'kalmex_chat_turns', 'kalmex_agent_receipts', 'kalmex_jobs')
        return _Query(self, name)


class _Query:
    def __init__(self, ledger, name):
        self.ledger, self.name, self.filters, self.window = ledger, name, {}, None

    def select(self, *_):
        return self

    def eq(self, column, value):
        self.filters[column] = value
        return self

    def in_(self, column, values):
        assert column == 'id'
        self.many = [str(v) for v in values]
        return self

    def order(self, *_, **__):
        return self

    def limit(self, *_):
        return self

    def range(self, start, end):
        self.window = (start, end)
        return self

    def execute(self):
        if self.name != 'kalmex_usage_ledger':
            self.ledger.asked = getattr(self.ledger, 'asked', 0) + 1
            wanted = getattr(self, 'many', None) or [str(self.filters.get('id'))]
            found = [{'id': ref} for ref in wanted if ref in self.ledger.readable]
        else:
            found = [r for r in self.ledger.rows if all(r.get(k) == v for k, v in self.filters.items())]
            assert self.window is not None, 'the charges are read in pages'
            self.ledger.pages += 1
            found = found[self.window[0]:self.window[1] + 1]

        class Out:
            data = found
        return Out()
