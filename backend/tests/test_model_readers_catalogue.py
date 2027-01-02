"""No tool of the chat gives the AI stored text of an earlier message, answer or job without the one question whether it may still stand
there: a fact that was forgotten, a chat in the bin, somebody else's own chat.

  1. every tool is classified below: it gives stored text (and what asks the question for it), or it does not (and why). A new tool fails
     until it is classified;
  2. the tools that give stored text are called with a recording client and must have asked;
  3. nothing in services/mind names a table that holds stored answers, but the listed places, each with its reason.
"""
import asyncio
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from services.mind import jobs, tools

FILTERED = {
    'action_log': 'kalmex_actions_registry_v4 for the AI: the row of a forgotten fact has no words',
    'today': 'the words of a waiting card and the names of jobs go through kalmex_words_shown',
    'job': 'the names, steps and findings of a job go through kalmex_words_shown',
}
NOT_STORED_TEXT = {
    'search_mail': 'the connected mailbox', 'read_mail': 'the connected mailbox',
    'write_draft': 'a mail this chat wrote, by its id', 'save_draft': 'a mail this chat wrote', 'send_draft': 'a mail this chat wrote',
    'get_calendar': 'the connected calendar', 'add_calendar_block': 'writes, after a card',
    'get_tasks': 'the tasks, each typed or allowed by the person', 'save_task': 'the same tasks', 'find_customers': 'the customers, typed or allowed by the person',
    'save_customer': 'the same customers', 'remember': 'writes a fact', 'forget': 'the facts in force, read by the store\'s own reader',
    'calculate': 'arithmetic', 'get_weather': 'the weather service', 'web_search': 'the web', 'browse_page': 'a web page',
    'open_page': 'addresses and names of what was made here, no text of it', 'read_file': 'a file the person attached to this chat',
    'create_document': 'writes', 'create_picture': 'writes', 'stop_answer': 'ends an answer', 'kalmex_help': 'the product\'s own words',
    'cost': 'figures', 'close_card': 'a card of this chat', 'change_card': 'a card of this chat', 'ask_choices': 'writes a question',
}
# the functions of the database those tools, and the chat's own history, ask, and the rule each of them holds
ASKS = {'kalmex_words_shown': 'forgotten', 'kalmex_model_visible_ids': 'model_request_hidden', 'kalmex_chat_rows_for_model': 'model_request_hidden',
        'kalmex_actions_registry_v4': 'model_request_hidden'}

# where services/mind names a table of stored answers, and why no words of it reach the AI from there
STORED = ('kalmex_request_answers', 'kalmex_chat_results', 'kalmex_chat_turns', 'kalmex_research_records')
PLACES = {
    ('flow.py', 'kalmex_request_answers'): 'the steps of an answer as its author opens them on the screen',
    ('openable.py', 'kalmex_request_answers'): 'whether a handle was only offered in a question of Kalmex: a yes or no',
    ('opens.py', 'kalmex_chat_results'): 'the id and the name of a document of this chat, for its button',
}
BACKEND = Path(__file__).resolve().parents[1]


def test_every_tool_is_classified():
    assert not set(FILTERED) & set(NOT_STORED_TEXT)
    assert set(tools.TOOLS) == set(FILTERED) | set(NOT_STORED_TEXT), 'a tool that gives stored text goes into FILTERED and asks; any other says why it does not'


class Client:
    """Rows of every table, and the functions that were asked, with what."""

    def __init__(self, **rows):
        self.rows, self.asked = rows, []

    def table(self, name):
        return _Rows(self.rows.get(name, []))

    def rpc(self, name, params):
        self.asked.append((name, params))
        data = {'kalmex_words_shown': [item['text'].replace('Lavender', '[forgotten]') for item in params.get('p_items') or ()],
                'kalmex_usage_bounds': [{'timezone': 'UTC'}], 'kalmex_action_facts': {}}.get(name, {'items': [], 'count': 0})
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=data))


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    @property
    def not_(self):
        return self

    def __getattr__(self, name):
        return lambda *a, **k: self

    def execute(self):
        return SimpleNamespace(data=[dict(r) for r in self.rows], count=len(self.rows))


def context(client):
    from datetime import datetime, timezone
    return SimpleNamespace(client=client, workspace_id='ws', person_id='p-1', conversation_id='c-1', request_id='r-9', question='What waits for me?', job_id=None,
                           timezone='UTC', now=datetime(2026, 12, 30, tzinfo=timezone.utc), notes=[], of_cards=lambda rows: None, from_outside=lambda *a: None)


CARD = {'id': 'a-1', 'conversation_id': 'c-1', 'turn_id': 'r-1', 'author_id': 'p-1', 'kind': 'mind.act', 'title': 'Add a task', 'status': 'pending',
        'expires_at': '2099-01-01T00:00:00+00:00', 'created_at': '2026-12-30T08:00:00+00:00', 'decided_at': None, 'finished_at': None, 'result': None, 'error': None,
        'payload': {'tool': 'create_task', 'content': {'title': 'Order Lavender soap'}, 'zone': 'UTC'}}
JOB = {'id': 'j-1', 'user_id': 'ws', 'title': 'Lavender suppliers', 'state': 'done', 'waiting': None, 'request_id': 'r-1'}


def test_the_log_is_read_as_the_ai_may_read_it():
    client = Client()
    asyncio.run(tools.action_log({}, context(client)))
    (_, params), = [call for call in client.asked if call[0] == 'kalmex_actions_registry_v4']
    assert params['p_for_model'] is True


def test_a_waiting_card_and_a_job_lose_the_words_of_what_was_forgotten():
    client = Client(kalmex_chat_approvals=[CARD], kalmex_mind_jobs=[JOB])
    waiting = tools._waiting(context(client))
    assert waiting[0]['details'] == ['Order [forgotten] soap']
    assert [job['title'] for job in jobs.of_person(context(client))] == ['[forgotten] suppliers']
    assert [name for name, _ in client.asked] == ['kalmex_words_shown'] * 2
    assert {item['request'] for _, params in client.asked for item in params['p_items']} == {'r-1'}, 'asked for the message the words come from'


@pytest.mark.parametrize('function, asks', sorted(ASKS.items()))
def test_the_database_leaves_out_what_was_forgotten(function, asks):
    from db.tools import final_schema
    bodies = [body for name, versions in final_schema.functions().items() if name.partition('.')[2] == function for body in versions]
    assert bodies and any(asks in body for body in bodies), f'{function} does not leave out what was forgotten'


def test_no_other_place_of_the_chat_names_a_table_of_stored_answers():
    found = {(path.name, name) for path in sorted((BACKEND / 'services' / 'mind').rglob('*.py'))
             for name in STORED if re.search(rf"['\"]{name}['\"]", path.read_text(encoding='utf-8'))}
    assert found == set(PLACES), 'a new place asks services/words_shown.py or a function of the database that leaves out what was forgotten'
