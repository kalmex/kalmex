"""S18 - B6, piece P1: the tool contracts (CONTRACT 8.1, 8.2; DESIGN section 8.1; ACCEPTANCE A-C1 to A-C4; ATTACKS
X55 to X58; invariants O14 and O15).

Every tool of the catalog declares its contract in one place, its `ToolSpec`: what must be known before it runs
(`needs`), how long it takes (`time_class`), where a stop may skip it (`stop_point`), what it makes (`outputs`), how
each failure reads in plain words (`failures`, code -> words key) and the one ability it belongs to (`ability`).
`abilities.tool_facts()` reads them from there. The provider tool list projects each current catalog entry's name,
description, limits and parameter schema independently of its execution metadata. Fakes only.
"""
from __future__ import annotations

import ast
import dataclasses
import json
from pathlib import Path

import pytest

from services.agent import kinds
from services.agent.tools import BY_NAME, CATALOG, ToolSpec
from tests.b6_support import BACKEND, feature, need, words

SERVICES = BACKEND / 'services'
TIME_CLASSES = ('instant', 'quick', 'long')
STOP_POINTS = ('before', 'never')
OUTPUTS = ('document', 'spreadsheet', 'image', 'video', 'draft')
NEED_KINDS = ('text', 'person', 'date', 'time', 'amount', 'choice')
ALWAYS_FAILS = ('default', 'not_connected', 'no_permission', 'timeout')
FIELDS = ('needs', 'time_class', 'stop_point', 'outputs', 'failures', 'ability')
TURN = 'turn'                     # the turn's own bookkeeping tools: one ability that is no row of the ability list

# DESIGN 8.1, the closed spec of P1: needs (keys), time class, stop point, outputs. The ability column of 8.1 was
# written before B5-P2 named the ability rows; the rows on core-dev are kept (drift list, DECISIONS P1-1).
TABLE = {
    'draft_message': (('recipient', 'purpose'), 'quick', 'before', ('draft',)),
    'create_task': (('what',), 'quick', 'never', ()),
    'add_calendar_block': (('what', 'when'), 'quick', 'never', ()),
    'delete_email': (('what',), 'quick', 'never', ()),
    'send_email': (('recipient', 'purpose'), 'quick', 'never', ()),
    'forget': (('what',), 'quick', 'never', ()),
    'create_document': (('title',), 'long', 'before', ('document',)),
    'web_search': ((), 'quick', 'before', ()),
    'browse_page': ((), 'quick', 'before', ()),
    'calculate': ((), 'instant', 'before', ()),
}


# ------------------------------------------------------------------ the test's own checker of one tool

def contract_faults(spec) -> list[str]:
    """Everything wrong with one tool's contract (empty: the tool declares all of it)."""
    faults = []
    for f in FIELDS:
        if getattr(spec, f, None) in (None, ''):
            faults.append(f'{spec.name}: no {f}')
    if faults:
        return faults
    if spec.time_class not in TIME_CLASSES:
        faults.append(f'{spec.name}: time_class {spec.time_class!r}')
    if spec.stop_point not in STOP_POINTS:
        faults.append(f'{spec.name}: stop_point {spec.stop_point!r}')
    if spec.outward and spec.stop_point != 'never':
        faults.append(f'{spec.name}: an outward tool must run to its end once started (stop_point never)')
    if not isinstance(spec.outputs, tuple) or any(o not in OUTPUTS for o in spec.outputs):
        faults.append(f'{spec.name}: outputs {spec.outputs!r}')
    fails = dict(spec.failures) if isinstance(spec.failures, (tuple, list, dict)) else {}
    for code in ALWAYS_FAILS:
        if code not in fails:
            faults.append(f'{spec.name}: no failure {code}')
    if not isinstance(spec.needs, tuple):
        faults.append(f'{spec.name}: needs is not a tuple')
    else:
        for n in spec.needs:
            for attr in ('key', 'label_key', 'kind', 'look', 'ask'):
                if not hasattr(n, attr):
                    faults.append(f'{spec.name}: a need without {attr}')
            if getattr(n, 'kind', None) not in NEED_KINDS:
                faults.append(f'{spec.name}: need kind {getattr(n, "kind", None)!r}')
            look = getattr(n, 'look', ())
            if not look or any(x != 'chat' and (x not in BY_NAME or BY_NAME[x].kind != 'read'
                                                or getattr(BY_NAME[x], 'time_class', None) not in ('instant', 'quick'))
                               for x in look):
                faults.append(f'{spec.name}: need {getattr(n, "key", "?")} looks in {look!r}')
    if not isinstance(spec.ability, str) or not spec.ability:
        faults.append(f'{spec.name}: ability {spec.ability!r}')
    return faults


def _require_fields():
    for f in FIELDS:
        need(CATALOG[0], f)
    feature('services.agent.tools', 'Need')


# ------------------------------------------------------------------ A-C1, X55: every tool has every field

@pytest.mark.parametrize('name', [t.name for t in CATALOG])
def test_a_c1_contract_fields_every_tool(name):
    """A-C1 (O15): the tool declares needs, time class, stop point, outputs, failures (with default, not_connected,
    no_permission, timeout) and its ability."""
    _require_fields()
    assert contract_faults(BY_NAME[name]) == []


def test_x55_a_tool_added_without_contract_fields_fails():
    """X55: a new tool written the way every tool was written before B6 is caught by the same checker."""
    _require_fields()
    bare = ToolSpec('new_tool', 'read', 'A new read.', {'type': 'object', 'properties': {}}, 'Read something new')
    assert contract_faults(bare), 'a tool without its contract passed'
    assert contract_faults(dataclasses.replace(BY_NAME['search_email'], failures=(('default', 'failure.default'),)))


def test_a_c1_failure_words_exist():
    """A-C1 (plain words, CONTRACT 8.4): every failure code of every tool names a line of the failure words file, and
    every need's label is a line of the need words file."""
    _require_fields()
    fail_words, need_words = words('failures_en.json'), words('needs_en.json')
    for spec in CATALOG:
        for code, key in dict(spec.failures).items():
            assert isinstance(fail_words.get(key), str) and fail_words[key].strip(), (spec.name, code, key)
        for n in spec.needs:
            assert isinstance(need_words.get(n.label_key), str) and need_words[n.label_key].strip(), (spec.name, n.key)


def test_a_c1_closed_spec_values():
    """DESIGN 8.1, the closed spec: the needs, time class, stop point and outputs of the tools the table names."""
    _require_fields()
    for name, (needs, time_class, stop, outputs) in TABLE.items():
        spec = BY_NAME[name]
        assert tuple(n.key for n in spec.needs) == needs, name
        if time_class is not None:
            assert spec.time_class == time_class, name
        assert spec.stop_point == stop and spec.outputs == outputs, name
    recipient = next(n for n in BY_NAME['draft_message'].needs if n.key == 'recipient')
    assert recipient.kind == 'person' and recipient.ask is True and recipient.look[-1] == 'chat'
    purpose = next(n for n in BY_NAME['draft_message'].needs if n.key == 'purpose')
    assert purpose.kind == 'text' and purpose.look == ('chat',)


# ------------------------------------------------------------------ A-C2, X56: outward tools never stop half way

def test_a_c2_every_outward_tool_runs_to_its_end():
    """A-C2 (O15, O10): every outward tool (a kind that leaves Kalmex or changes the business's systems) has
    stop_point never; every read may be skipped by a stop (before)."""
    _require_fields()
    for spec in CATALOG:
        if kinds.KINDS[spec.kind].outward:
            assert spec.stop_point == 'never', spec.name
        if spec.kind == 'read':
            assert spec.stop_point == 'before', spec.name


def test_x56_planted_send_email_with_before_is_caught():
    """X56: `create_task` declared `stop_point: before` is caught."""
    _require_fields()
    planted = dataclasses.replace(BY_NAME['create_task'], stop_point='before')
    assert any('stop_point never' in f for f in contract_faults(planted))


# ------------------------------------------------------------------ A-C3, X57: one source of tool facts

def test_a_c3_tool_facts_are_the_toolspec_values():
    """A-C3 (O15): `abilities.tool_facts()` gives, per tool, exactly the values its ToolSpec declares."""
    _require_fields()
    ab = feature('services.brain.abilities', 'tool_facts', 'derive')
    facts = ab.tool_facts()
    assert facts, 'no tool facts'
    for name, f in facts.items():
        spec = BY_NAME[name]
        for key in ('kind', 'ability', 'time_class', 'stop_point'):
            assert f.get(key) == getattr(spec, key), (name, key)
        assert f.get('outputs') == list(spec.outputs), name
        assert f.get('failures') == dict(spec.failures), name
        assert f.get('contract_needs') == [{'key': n.key, 'label_key': n.label_key, 'kind': n.kind,
                                            'look': list(n.look), 'ask': n.ask} for n in spec.needs], name
    assert set(facts) == {t.name for t in CATALOG if t.ability != TURN}


def test_a_c3_every_tool_in_exactly_one_ability():
    """O15, CONTRACT 7.1: every tool belongs to exactly one ability: the ability rows list exactly the tools whose
    ToolSpec names that row, and the only tools in no row are the turn's own bookkeeping tools."""
    _require_fields()
    ab = feature('services.brain.abilities', 'derive')
    from tests.test_b5_p2_abilities import inputs
    rows = ab.derive(inputs())
    in_rows = [t for r in rows for t in r['tools']]
    assert len(in_rows) == len(set(in_rows)), 'a tool in two rows'
    for r in rows:
        assert r['tools'] == [t.name for t in CATALOG if t.ability == r['key']], r['key']
    keys = {r['key'] for r in rows}
    for spec in CATALOG:
        assert spec.ability in keys or spec.ability == TURN, spec.name
    assert {t.name for t in CATALOG if t.ability == TURN} == {'note_plan', 'cannot_do', 'what_is_available'}


CONTRACT_KEYS = frozenset(FIELDS) | {'tools', 'contract_needs'}


def _tool_names_in(node) -> list[str]:
    out = []
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        out = [e.value for e in node.elts if isinstance(e, ast.Constant) and e.value in BY_NAME]
    return out


def second_tables_py(source: str, where: str) -> list[str]:
    """A table of tool facts in Python: a literal that maps tool names to contract fields, or rows that list tools
    beside a time class, needs or an ability."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Dict):
            continue
        keys = [k.value for k in node.keys if isinstance(k, ast.Constant)]
        tool_keys = [k for k in keys if k in BY_NAME]
        for k, v in zip(node.keys, node.values):
            if isinstance(k, ast.Constant) and k.value in BY_NAME and isinstance(v, ast.Dict):
                inner = {x.value for x in v.keys if isinstance(x, ast.Constant)}
                if inner & set(FIELDS):
                    found.append(f'{where}:{node.lineno} facts of {k.value}')
        if len(tool_keys) >= 3 and all(isinstance(v, ast.Constant) and v.value in TIME_CLASSES + STOP_POINTS + ('think',)
                                       for k, v in zip(node.keys, node.values)
                                       if isinstance(k, ast.Constant) and k.value in BY_NAME):
            found.append(f'{where}:{node.lineno} time classes or stop points by tool')
        if 'tools' in keys and set(keys) & (set(FIELDS) - {'ability'}):
            v = node.values[keys.index('tools')] if None not in node.keys else None
            if v is not None and _tool_names_in(v):
                found.append(f'{where}:{node.lineno} a row of tools with their facts')
    return found


def second_tables_json(data, where: str) -> list[str]:
    found = []
    if isinstance(data, dict):
        tools_ = data.get('tools')
        if isinstance(tools_, list) and any(t in BY_NAME for t in tools_ if isinstance(t, str)):
            found.append(f'{where}: a row that lists tools ({", ".join(t for t in tools_ if t in BY_NAME)[:80]})')
        for k, v in data.items():
            if k in BY_NAME and isinstance(v, dict) and set(v) & set(FIELDS):
                found.append(f'{where}: facts of {k}')
            found += second_tables_json(v, f'{where}.{k}')
    elif isinstance(data, list):
        for i, v in enumerate(data):
            found += second_tables_json(v, f'{where}[{i}]')
    return found


def all_second_tables() -> list[str]:
    found = []
    for path in sorted(SERVICES.rglob('*.py')):
        if path == SERVICES / 'agent' / 'tools.py':
            continue
        found += second_tables_py(path.read_text(encoding='utf-8'), path.relative_to(BACKEND).as_posix())
    for path in sorted(SERVICES.rglob('*.json')):
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except ValueError:
            continue
        found += second_tables_json(data, path.relative_to(BACKEND).as_posix())
    return found


def test_one_source_of_tool_facts():
    """A-C3 (O15, X57): no second table of tool facts anywhere in the services (Python literals and data files), and
    `tool_facts` reads no data file."""
    assert all_second_tables() == []
    ab = feature('services.brain.abilities', 'tool_facts')
    tree = ast.parse(Path(ab.__file__).read_text(encoding='utf-8'))
    body = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'tool_facts')
    calls = {getattr(c.func, 'id', getattr(c.func, 'attr', '')) for c in ast.walk(body) if isinstance(c, ast.Call)}
    assert not calls & {'_data', 'open', 'load', 'loads', 'read_text', 'read_bytes'}, calls


def test_x57_planted_second_table_in_abilities_is_caught():
    """X57: a second tool-facts table kept in abilities.py, or a row of tools with their time class in a data
    file, is found by the scan."""
    source = (SERVICES / 'brain' / 'abilities.py').read_text(encoding='utf-8')
    planted = source + "\nFACTS = {'create_task': {'time_class': 'quick', 'needs': ['what']}}\n"
    assert second_tables_py(planted, 'abilities.py')
    planted = source + "\nSTOPS = {'create_task': 'never', 'delete_email': 'never', 'web_search': 'before'}\n"
    assert second_tables_py(planted, 'abilities.py')
    assert second_tables_json({'abilities': [{'key': 'x', 'tools': ['create_task'], 'time_class': 'quick'}]}, 'a.json')


# ------------------------------------------------------------------ A-C4, X58: the provider tool contract
