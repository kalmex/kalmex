"""S18 - TRUTH-SCOPE, Part A: what may support a statement (one projection of every source), the calculator's operands
(one rule for both roles) and checked work answers on the engine path (checks/design-truth-scope DESIGN.md sections 1
to 4, acceptance lines A1 to A5).

A1 the projection, through the live role: a phone, an invoice reference or a version that only a model wrote (a work
   title, a recalled fact) supports nothing anywhere: not the typed fields, not the identifier tokens, not the phone
   digits, not the versions, not the contact check; the same in the person's own words is shown; labels still keep
   two items' spends apart.
A2 the operands: one function (calculator.operands_sourced) for the conversation and the agent's gate: no free
   numbers, a unit factor only between units the person named, 100 only beside a percent, read from the projection.
A3 work answers: the engine checks the work model's words with the work's own scope before it stores them.
A4 a look of work's answer_text is label only until the stamp (Part B).
A5 turn_scope's own cost on the kinds board.
No outside request: the fake provider, a fake work database and a scripted work model only.
"""
from __future__ import annotations

from tests.work_items import WORK_MODELS  # noqa: E402,F401

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from services.agent.evidence import ladder, projection
from tests.test_b5_truth_sources import item

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND.parent / 'tools' / 'measure'))


def titled(w, title: str, **kw) -> str:
    """A running board item whose title the model wrote (set after the item exists: the stand-in's own request
    message never carries it, so the only place the title's figure is in is the title)."""
    wid = item(w.record, title='Supplier work', **kw)
    w.record.work[str(wid)]['title'] = title
    return wid


# ================================================================== A1: the projection


LOOK = ('look', {'item': 'work.items', 'op': 'one', 'of': '1'})


# ================================================================== A2: the calculator's operands


# ================================================================== A3: work answers on the engine path


class WorkDb:
    ws = 'ws-truth-scope'

    def __init__(self):
        self.answers = []

    def answer(self, wid, lease, answer):
        self.answers.append(answer)
        return {}

    def update(self, wid, lease, change):
        return {}


class Lease:
    token, stop, pause = 'lease-1', False, False

    def beat(self):
        return {}


def response(words: str = '', calls=()):
    from services.ai import Message, Text, ToolCall
    from services.ai.sealed import ModelText
    calls = [ToolCall(f'c{i}', n, dict(a)) for i, (n, a) in enumerate(calls)]
    parts = ([Text(words)] if words else []) + calls
    return SimpleNamespace(text=ModelText(words), tool_calls=calls, message=Message('assistant', tuple(parts)),
                           usage=SimpleNamespace(output_tokens=10))


def web_result(monkeypatch, results=None, fail: str | None = None):
    from services import web_search
    from services.agent.connectors import ToolFailed

    async def search(ctx, query, fresh=False):
        if fail is not None:
            raise ToolFailed(fail)
        return {'results': results or []}
    monkeypatch.setattr(web_search, 'search', search)


QUOTE = [{'title': 'Mill Co flour price list', 'url': 'https://mill.example/prices',
          'snippet': 'Mill Co: bakery flour at $7,450 a month for 10 tonnes.', 'published_at': '2026-11-20'}]


# ================================================================== A4: answer_text is label only


def test_a4_answer_text_is_model_in_the_writer_table():
    """Part B moved the gate from the table to the read: a look of work gives a work's answer only when it
    carries the stamp (services/registry/reads.py work.items), so the table's
    answer_text is checked text and an unstamped answer never reaches it."""
    tab = projection.table('outside_content')
    assert tab['answer_text'] == 'checked' and 'answer_text' in projection.supporting(tab)


# ================================================================== A5: the projection's cost on the chat path


# ================================================================== fix round after the independent check (F1 to F4, L10)


def echo_search(monkeypatch, results):
    """web_search as the product returns it: the model's own query comes back in the result (web_search.py)."""
    from services import web_search

    async def search(ctx, query, fresh=False):
        return {'query': query, 'provider': 'fake', 'results': results, 'searched': True,
                'status': 'ok' if results else 'no_results'}
    monkeypatch.setattr(web_search, 'search', search)


TENDERS = [{'title': 'Solar tenders', 'url': 'https://t.example', 'snippet': 'Open solar tenders in the north.'}]


def test_f3_a_read_tools_own_records_keep_their_fields():
    """The name rule is the read tool's top level only: a calendar event's own start (an argument name of
    get_calendar) below it stays the tool's data."""
    from tests.older_rows import envelope
    text = envelope('get_calendar', {'start': '2026-11-23', 'events': [{'title': 'Supplier call',
                                                                        'start': '2026-11-24T10:30:00'}]})
    got = projection.project_text(text, 'en', None, {'start': '2026-11-23', 'end': '2026-11-30'})
    assert '2026-11-24T10:30:00' in got and '"start":"2026-11-23"' not in got


def _clear_reader():
    from services.agent.evidence import values
    for f in (values._grammar, values._read, values._read_source, values._sources):
        f.cache_clear()


# ---- a record's own name, and the counts of a read (dry run of 14 Dec: "What did you do today?")

def _actions_scope():
    rows = [{'title': 'Order 20 sheets of 3 mm aluminium', 'group': 'done', 'cost_usd': None},
            {'title': 'Create a task: pay 2 invoices', 'group': 'waiting'}, {'title': '4500', 'group': 'done'}]
    raw = json.dumps({'item': 'actions.done', 'op': 'list', 'recorded': True, 'count': 11,
                      'counts': {'done': 6, 'waiting': 3, 'failed': 2, 'not_confirmed': 0}, 'rows': rows})
    return ladder.Scope(question='What did you do today?', business=True, names=projection.record_names(raw),
                        sources=(projection.project_text(raw, 'en', 'look:actions.done'),))


@pytest.mark.parametrize('line, missing', [
    ('Today I logged 11 actions: 6 done, 3 waiting, 2 failed.', []),
    ('Created the task "Order 20 sheets of 3 mm aluminium".', []),
    ('Waiting for you: pay 2 invoices.', []),
    ('The order was for 20 sheets.', ['20']),          # the name supports no figure elsewhere
    ('The total is 4500 units.', ['4500']),            # a title that is a bare figure is no name
])
def test_a_records_name_and_the_counts_of_a_read_stand(line, missing):
    scope = _actions_scope()
    assert [line[a:b].split()[0] for a, b, _ in ladder.ungiven(line, scope)] == missing
