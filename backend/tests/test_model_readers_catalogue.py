"""FORGET-F3 repair H1: no tool of the catalogue gives the model stored text of an earlier request, answer or research
without the one filter (docs/evidence/forget-f3/READERS.md, "Catalogue tools").

The class that failed: `research_history` returned stored answers of earlier works and no reader list named it, because
the list was made from the chat code and not from the tools. So the tool list is the source here:
  1. every tool of the catalogue is classified below: it returns stored text of works, chats or research (and which
     filtered database function it reads through), or it does not (and why). A new tool fails until it is classified;
  2. a tool that returns such text is called with a recording client and may reach the database only through its
     filtered function;
  3. no module a tool runs in names a table or function that holds stored text unfiltered, except the listed ones.
"""
import asyncio
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from services.agent.tools import BY_NAME

# tool -> the database function it reads stored text through (the filter: it leaves out what a forget hid)
FILTERED = {
    'research_history': 'kalmex_chat_research_for_model',
}
# tool -> why its output is not stored text of an earlier request, answer or research of this product
NOT_STORED_TEXT = {
    'note_plan': 'the model\'s own plan of this turn',
    'cannot_do': 'the model\'s own note of this turn',
    'what_is_available': 'connection state, written by the product',
    'calculate': 'arithmetic on the numbers it is given',
    'search_email': 'the connected mailbox (outside)',
    'read_email': 'the connected mailbox (outside)',
    'get_calendar': 'the connected calendar (outside)',
    'get_free_busy': 'the connected calendar (outside)',
    'get_payments': 'the connected payment provider (outside)',
    'get_invoices': 'the connected invoice provider (outside)',
    'get_social_metrics': 'the connected social accounts (outside)',
    'get_recent_posts': 'the connected social accounts (outside)',
    'get_business_profile': 'the business profile the person typed in its settings',
    'list_folder': 'the connected drive (outside)',
    'search_documents': 'the connected drive (outside)',
    'read_document': 'the connected drive and the chat\'s attached files (the person\'s own files, not answers)',
    'get_financials': 'the connected accounts (outside)',
    'get_sales_summary': 'the connected accounts (outside)',
    'search_crm': 'the customers table, typed in or imported by the person',
    'get_projects': 'the projects table, typed in by the person',
    'get_tasks': 'the tasks table, typed in by the person',
    'get_weather': 'the weather provider (outside)',
    'get_local_place': 'the business\'s own place setting',
    'web_search': 'the web (outside); its cache holds provider results, not the product\'s answers',
    'browse_page': 'a web page (outside)',
    'maps_lookup': 'the map provider (outside)',
    'read_image': 'the chat\'s attached file (the person\'s own picture)',
    'read_video': 'the chat\'s attached file (the person\'s own video)',
    'transcribe_audio': 'the chat\'s attached file (the person\'s own recording)',
    'transcribe_recording': 'the connected recordings (outside)',
    'recall': 'stated facts: read through the fact readers that leave out a forgotten fact (F1, F2)',
    'draft_message': 'writes a draft from its arguments, reads nothing',
    'create_image': 'writes, reads nothing stored',
    'edit_video': 'writes, reads nothing stored',
    'create_document': 'writes, reads nothing stored',
    'create_spreadsheet': 'writes, reads nothing stored',
    'prepare_payment_details': 'writes, reads nothing stored',
    'remember': 'writes a fact',
    'start_background_work': 'hands work on; the work copies its sources through the filter (opening list)',
    'add_calendar_block': 'writes to the connected calendar',
    'create_task': 'writes a task',
    'save_customer': 'writes a customer after approval, reads nothing stored',
    'delete_email': 'acts on the connected mailbox',
    'send_email': 'acts on the connected mailbox',
    'forget': 'acts on facts',
}

# the stored-text tables and readers a tool module may not touch directly: they are read only through the filtered
# functions. (file under backend/, name) pairs listed here are the reviewed exceptions, each with its reason.
STORED = ('kalmex_research_records', 'kalmex_chat_research_list', 'kalmex_request_answers', 'kalmex_chat_results',
          'kalmex_work_items', 'kalmex_work_plans', 'kalmex_work_steps', 'kalmex_chat_sessions')
EXCEPTIONS = {
    # the chat's own request and turn rows: attachment listing, the outside mark, trusted links (urls), never answers
    ('services/agent/store.py', 'kalmex_requests'): 'routing.outside mark only',
    ('services/agent/store.py', 'kalmex_chat_turns'): 'links, attachments, outside mark; person_words has no caller',
    # S18.308: the person's own words decide which private values they typed themselves; no model ever sees them
    ('services/agent/search_privacy.py', 'kalmex_requests'): 'compared with a search query in code, never given to a model',
}
ROOTS = ('services/agent', 'services/web_search.py', 'services/page_reader.py')
BACKEND = Path(__file__).resolve().parents[1]


def test_every_tool_of_the_catalogue_is_classified():
    classified = set(FILTERED) | set(NOT_STORED_TEXT)
    assert set(BY_NAME) == classified, (
        f'unclassified tools: {sorted(set(BY_NAME) - classified)}; classified but gone: {sorted(classified - set(BY_NAME))}. '
        'A tool that returns stored text of works, chats or research goes into FILTERED with its filtered function '
        'and a reader row in docs/evidence/forget-f3/READERS.md; any other tool says why it does not.')
    assert not set(FILTERED) & set(NOT_STORED_TEXT)


@pytest.mark.parametrize('tool, function', sorted(FILTERED.items()))
def test_a_tool_that_returns_stored_text_reads_only_through_its_filter(tool, function):
    from services import web_search
    from services.agent import connectors
    calls = []

    class Query:
        def select(self, *a): return self
        def eq(self, *a): return self
        def ilike(self, *a): return self
        def order(self, *a, **k): return self
        def range(self, *a): return self
        def execute(self): return SimpleNamespace(data=[])

    class Client:
        def rpc(self, name, params):
            calls.append(('rpc', name))
            return Query()

        def table(self, name):
            calls.append(('table', name))
            return Query()

    ctx = connectors.ToolContext('ws', 'person', 'chat', client=Client())
    asyncio.run(connectors.LIVE.call(tool, {}, ctx))
    assert calls == [('rpc', function)], f'{tool} reached the database by {calls}'
    assert hasattr(web_search, 'history')


@pytest.mark.parametrize('function', sorted(set(FILTERED.values())))
def test_the_filtered_function_applies_the_hidden_request_filter(function):
    bodies = []
    for path in sorted((BACKEND.parent / 'supabase').glob('**/*.sql')):
        text = path.read_text(encoding='utf-8')
        # the start file writes its key words in capitals; a published copy has it and only the newer migrations
        if found := re.search(rf'(?i)create (?:or replace )?function public\.{function}\(.*?\bas (\$\w*\$)(.*?)\1', text, re.S):
            bodies.append((path.name, found.group(2)))
    assert bodies, f'no database file defines {function}'
    body = max(bodies)[1]
    assert ('model_is_hidden' in body or 'model_request_hidden' in body) and 'model_chat_affected' in body, (
        f'{function} does not read the model filter')


def test_no_tool_module_reads_stored_text_around_the_filter():
    found = []
    for root in ROOTS:
        base = BACKEND / root
        files = [base] if base.is_file() else sorted(base.rglob('*.py'))
        for path in files:
            rel = path.relative_to(BACKEND).as_posix()
            text = path.read_text(encoding='utf-8')
            for name in STORED + ('kalmex_requests', 'kalmex_chat_turns'):
                if re.search(rf"['\"]{name}['\"]", text) and (rel, name) not in EXCEPTIONS:
                    found.append((rel, name))
    assert not found, (f'{found}: a module a tool runs in reads stored text of works, chats or research without the '
                       'filter; read it through a filtered database function (and list it in READERS.md)')
