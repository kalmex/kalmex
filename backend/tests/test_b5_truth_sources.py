"""S18 - B5-TRUTH-SOURCES: what a turn may state (the truth ladder's one scope) and the run scripts on the role's path.

One definition, conversation.turn_scope: the person's words, the business block, the context block with the board, and
every lookup result returned to the model, each exactly as in the request that was sent; the role and both run scripts
(tools/measure/front_turn.py) judge every sentence against it through conversation.checked_release. A figure in none of
these is held as before. Structured sources are typed by exact field names (truth/data/en.json): a board entry is
self-contained, a count is a count, an identifier is never a figure. No outside request: the fake provider only.
"""
from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

import pytest

from services.agent.evidence import ladder, values
from tests.b5_fakes import text, tool
from tests.b5_support import _running

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools' / 'measure'))

BIZ = '<memory>\nBusiness: a bakery with two shops. Currency: USD.\n</memory>'


def held_spy(monkeypatch) -> list:
    """Every unit of a reply with a figure nothing gave, as (its text as shown, {'figure': codes})."""
    got = []
    real = ladder.read_unit

    def spy(sentence, scope, before='', written=None):
        unit = real(sentence, scope, before, written)
        if unit.missing:
            got.append((unit.text.strip(), {'figure': [c for c, _ in unit.missing]}))
        return unit
    monkeypatch.setattr(ladder, 'read_unit', spy)
    return got


def item(record, *, steps_done=2, steps_total=5, spent=0.42, budget=0.0, title='Tender search') -> str:
    """A running board item on a clean turn, with its steps, spend and budget."""
    wid = _running(record, title, clean=True)
    w = record.work[str(wid)]
    w['spent_usd'], w['budget_usd'] = spent, budget
    for n in range(1, steps_total + 1):
        state = 'done' if n <= steps_done else 'running' if n == steps_done + 1 else 'pending'
        record.steps[(w['id'], n)] = {'id': str(uuid.uuid4()), 'n': n, 'title': f'Step {n}', 'state': state,
                                      'counts': {}, 'summary': None}
    return wid


def answered(w, rid) -> str:
    """The model's words that stand, without Kalmex's own lines under them (record.OWN_LINES)."""
    answer = w.answer(rid) or {}
    text = str(answer.get('text') or '')
    spans = next((n['own_lines'] for n in answer.get('notes') or () if 'own_lines' in n), [])
    for start, end in reversed(spans):
        text = text[:start] + text[end:]
    return text.strip()


def ref_to(call, shown: str) -> str:
    """The reference code wrote beside `shown` in what the model was given: the model writes
    {{id}} where the amount goes, never the amount."""
    import re
    body = json.dumps(call['body'], ensure_ascii=False)
    found = re.search(r'\{\{([a-z]_[a-z2-7]+):' + re.escape(shown) + r'\}\}', body)
    return '{{' + found.group(1) + '}}' if found else '{{x9}}'


# ------------------------------------------------------------------ A1: a calculator result is a source


# ------------------------------------------------------------------ A2: a look of work (work.items one) is a source


def detail_script(reply: str, number: int = 1, look: bool = True):
    def script(call):
        if look and not call['tool_results']:
            return [tool('look', {'item': 'work.items', 'op': 'one', 'of': str(number)})]
        return [text(reply)]
    return script


# ------------------------------------------------------------------ A3: the board and the context block are sources


# ------------------------------------------------------------------ field typing by exact names (rule b, c)

# every field name the conversation's sources can carry, and how the ladder types a number in it
FIELDS = {
    # the context block and its board (conversation._prepare, prompt_front.context_block)
    'number': 'id', 'steps_total': 'number', 'steps_done': 'number', 'spent_usd': 'money',
    # a look of work (work.items one: services/registry/reads.py)
    'budget_usd': 'money', 'n': 'number',
    # calculate (services.agent.calculator)
    'result': 'number',
    # the run scripts' stand-ins and the probe's board
    'request_seq': 'id', 'work_item_id': 'id',
    # the exact-name rules themselves
    'total': 'money', 'total_usd': 'money', 'price_cents': 'money', 'outputs_count': 'number', 'id': 'id',
    'seq': 'id', 'order_total': 'number', 'total_value': 'number', 'spent': 'money',
}


@pytest.mark.parametrize('name, kind', sorted(FIELDS.items()))
def test_field_kind_by_exact_name(name, kind):
    assert values._field_kind((name,), 'en')[0] == kind


def test_m2_the_writer_table_is_in_the_data_file():
    """Every field of the conversation's tagged sources is placed by who wrote it; only person, system and checked
    work fields may support a figure."""
    from services.agent.evidence.lexicon import sources
    table = sources()['source_writers']          # S18 - TRUTH-SCOPE B6: truth/data/sources.json, not the language file
    # S18 - REGISTRY-SLICE-1: the look:<item> tables are generated from the registry (services/registry/guard.py G11)
    from services.registry import guard
    # + FOLLOW-UP-WAITS; S18 - CHAT-REMEMBER: the results of remember and forget are the fact store's own (system)
    assert set(table) == {'context', 'outside_content', 'calculate', 'work', 'wait_for_reply', 'remember', 'forget'} | set(
        guard.truth_tables(guard.load()))
    assert {who for t in table.values() for who in t.values()} <= {'person', 'system', 'checked', 'outside', 'model'}
    assert table['context']['title'] == table['outside_content']['title'] == 'model'
    # S18 - TRUTH-SCOPE B1: a work's answer reaches a look of work only when it carries the stamp (the registry's
    # read, services/registry/reads.py work.items), so the field is checked text; an unstamped answer is never placed
    # there (outside_content keeps the same rule for the other outside blocks)
    assert table['outside_content']['answer_text'] == 'checked' and table['calculate']['expression'] == 'model'


# ------------------------------------------------------------------ fix round: M4 (the frame key counts tries)


# ------------------------------------------------------------------ fix round: L1


def seven(w):
    """Seven items on the board; the tender search is item 7 and nothing on the board counts 7 of anything (the board
    fixture test_truth_scope_a reads; kept from core-dev)."""
    for i in range(6):
        item(w.record, title=f'Job {chr(65 + i)} search', steps_done=1, steps_total=2, spent=0.0)
    item(w.record, title='Tender search', steps_done=1, steps_total=2, spent=0.0)
