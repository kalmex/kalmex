"""Extra cache checks and executable P2 planted mistakes, all offline."""
import asyncio
from copy import deepcopy
from pathlib import Path

import pytest

from tests import test_b5_p2_abilities as acceptance


def test_cache_removal_key_change_chat_and_copy(monkeypatch):
    ab = acceptance.feature('services.brain.abilities')
    src = acceptance.FakeSources(absent=[], connections=[acceptance.CONNECTED])
    cache = ab.Cache()
    run = asyncio.run
    original = run(cache.get('ws', 'person', sources=src))
    original[0]['status'] = 'never'
    original[0]['tools'].clear()
    assert run(cache.get('ws', 'person', sources=src))[0]['status'] == 'yes'
    assert run(cache.get('ws', 'person', sources=src))[0]['tools']
    before = ab.version(run(ab.read_inputs('ws', 'person', sources=src)))
    src.state.update(connections=[], absent=['read_email', 'search_email'])
    assert ab.version(run(ab.read_inputs('ws', 'person', sources=src))) != before
    assert run(cache.get('ws', 'person', sources=src))[0]['status'] == 'needs_connection'
    before = ab.version(run(ab.read_inputs('ws', 'person', sources=src)))
    src.state['absent'] = []  # The environment mailbox key changes availability without a stored row.
    assert ab.version(run(ab.read_inputs('ws', 'person', sources=src))) != before
    assert run(cache.get('ws', 'person', sources=src))[0]['status'] == 'yes'
    assert ab.version(run(ab.read_inputs('ws', 'person', sources=src, chat=False))) != ab.version(
        run(ab.read_inputs('ws', 'person', sources=src, chat=True)))


def test_cache_expiry_and_invalidation_rederive(monkeypatch):
    ab = acceptance.feature('services.brain.abilities')
    now = [10.0]
    cache = ab.Cache(clock=lambda: now[0])
    calls = []
    derive = ab.derive
    def counted(inputs):
        calls.append(1)
        return derive(inputs)
    monkeypatch.setattr(ab, 'derive', counted)
    src = acceptance.FakeSources()
    def get():
        return asyncio.run(cache.get('ws', 'p', sources=src))
    get()
    get()
    assert len(calls) == 1
    now[0] += 60
    get()
    assert len(calls) == 2
    cache.invalidate('ws')
    get()
    assert len(calls) == 3
    cache.invalidate()
    get()
    assert len(calls) == 4


def test_version_includes_data_and_catalog(monkeypatch):
    ab = acceptance.feature('services.brain.abilities')
    inputs = acceptance.inputs()
    baseline = ab.version(inputs)
    read = Path.read_bytes
    for name in ('abilities.json', 'en.json', 'planned.json'):
        with monkeypatch.context() as patch:
            patch.setattr(Path, 'read_bytes', lambda p, target=name: read(p) + (b' ' if p.name == target else b''))
            assert ab.version(inputs) != baseline
    with monkeypatch.context() as patch:
        patch.setattr(ab.tools, 'CATALOG', list(reversed(ab.tools.CATALOG)))
        assert ab.version(inputs) != baseline


def test_derive_does_not_mutate_and_unknown_row():
    ab = acceptance.feature('services.brain.abilities')
    inputs = acceptance.inputs()
    before = deepcopy(inputs)
    rows = ab.derive(inputs)
    assert inputs == before
    assert ab.row(rows, 'teleport') is None
    found = ab.row(rows, 'read_email')
    found['tools'].clear()
    assert ab.row(rows, 'read_email')['tools']


# Each mutation is executed in an isolated namespace. The unchanged acceptance assertion must fail.
PLANTS = [
    ('mode ignored', 'abilities', "== kinds.OFF:", "== 'impossible':",
     'test_p2_status_derivation', 7),
    ('missing connector allowed', 'abilities', "if spec.name in inputs['absent']:", 'if False:',
     'test_p2_status_derivation', 2),
    ('pause ignored', 'abilities', "if inputs['paused'] and spec.outward", 'if False and spec.outward',
     'test_p2_paused_switches_off_only_outward_rows', None),
    ('referral allowed', 'abilities', "'no_referral': status in ('planned', 'never')", "'no_referral': False",
     'test_p2_closed_list_and_row_schema', None),
    ('lookup unbounded', 'abilities', 'sorted(matches)[:5]', 'sorted(matches)',
     'test_p2_lookup_ability_bad_queries_and_cap', None),
    ('cache ignores inputs', 'abilities', "'inputs': inputs", "'inputs': None",
     'test_p2_cache_key_changes_on_every_event', 0),
]


@pytest.mark.parametrize('plant', PLANTS, ids=[p[0] for p in PLANTS])
def test_planted_mistake_caught(plant, monkeypatch):
    import sys
    import types
    _, name, old, new, check, argument = plant
    module = acceptance.feature('services.brain.' + name)
    source = Path(module.__file__).read_text(encoding='utf-8')
    assert old in source
    mutant = types.ModuleType(module.__name__)
    mutant.__file__ = module.__file__
    exec(compile(source.replace(old, new, 1), module.__file__, 'exec'), mutant.__dict__)
    monkeypatch.setitem(sys.modules, module.__name__, mutant)
    if check == 'test_p2_status_derivation':
        argument = acceptance.STATUS_CASES[argument]
    elif check == 'test_p2_cache_key_changes_on_every_event':
        argument = acceptance.EVENTS[argument]
    with pytest.raises(AssertionError):
        getattr(acceptance, check)(*(() if argument is None else (argument,)))
