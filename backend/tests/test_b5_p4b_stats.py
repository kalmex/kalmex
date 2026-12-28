"""S18 - B5, piece P4b (the speed and cost page): P4b's own backend tests (docs/evidence/b5/P4B-SPEC.md; CONTRACT 13,
14, the rights table of section 1; attack 81). The database test is db/tests/test_b5_p4b_stats_db.py; C10 needs P3a's
route line too.

Fakes only: the database client is a recording fake; the SQL and the screen are read as text. No model, provider,
network or database. Every case fails as "feature missing: ..." while P4b is not built.
"""
from __future__ import annotations

import importlib
import json
import re
from datetime import date
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
MIGRATION = ROOT / 'supabase' / 'migrations' / '20261118120200_brain_stats.sql'
GUARD = ROOT / 'supabase' / 'migrations' / '20261118120300_brain_stats_function_guards.sql'
SCREEN = ROOT / 'frontend' / 'src' / 'shell' / 'workspace' / 'BrainStats.jsx'
LOCALE = ROOT / 'frontend' / 'src' / 'shell' / 'i18n' / 'locales' / 'en.json'

POINTS = ('auth', 'begin', 'snapshot', 'prompt', 'pool_wait', 'model_start', 'first_token', 'outcome')
KEYS = (['count', 'first_words_ms_p50', 'first_words_ms_p90', 'complete_ms_p50', 'complete_ms_p90',
         'composer_free_ms_p50', 'composer_free_ms_p90']
        + [f'{p}_ms_{q}' for p in POINTS for q in ('p50', 'p90')]
        + ['stepped_rule_share', 'stepped_unsure_share', 'fallback_share', 'lookup_share', 'cold_share',
           'recall_skipped_share', 'failed_share', 'note_share', 'work_done_ms_p50', 'work_done_ms_p90',
           'work_stopped_share', 'work_failed_share', 'usd_total', 'usd_mean'])
OUTCOMES = ['all', 'answer', 'ask', 'cannot', 'control', 'delegate', 'think', 'quick', 'long']
ROW_FIELDS = {'flow', 'day', 'outcome', 'small'}
TARGETS = {'first_words_ms_p50': 1000, 'first_words_ms_p90': 1500, 'complete_ms_p90': 3000, 'composer_free_ms_p90': 300}


def feature(module: str, *attrs: str):
    try:
        mod = importlib.import_module(module)
    except ImportError as exc:
        pytest.fail(f'feature missing: {module} ({exc})')
    for a in attrs:
        if not hasattr(mod, a):
            pytest.fail(f'feature missing: {module}.{a}')
    return mod


def text_of(path: Path) -> str:
    if not path.is_file():
        pytest.fail(f'feature missing: {path.relative_to(ROOT).as_posix()}')
    return path.read_text(encoding='utf-8')


def row(**over) -> dict:
    out = {'flow': 'new', 'day': None, 'outcome': 'all', 'small': False}
    out.update({k: None for k in KEYS})
    out['count'] = 4
    out.update(over)
    return out


def body(*rows) -> dict:
    return {'from': '2026-11-11', 'to': '2026-11-17',
            'rows': list(rows) or [row(), row(flow='old', count=0)]}


# ------------------------------------------------------------------ the closed list

def test_p4b_closed_key_list():
    """Proves (DESIGN 3.11 "a closed key list", P4B-SPEC 2 and 6): the keys, outcomes, flows and targets are exactly
    the page's, in its order, read from the data file (no word list in stats.py, I17)."""
    stats = feature('services.brain.stats', 'KEYS', 'OUTCOMES', 'FLOWS', 'TARGETS', 'ROW_FIELDS')
    assert list(stats.KEYS) == KEYS and len(KEYS) == 37
    assert list(stats.OUTCOMES) == OUTCOMES and list(stats.FLOWS) == ['new', 'old']
    assert dict(stats.TARGETS) == TARGETS and set(stats.ROW_FIELDS) == ROW_FIELDS
    data = json.loads(text_of(BACKEND / 'services' / 'brain' / 'data' / 'stats_keys.json'))
    assert data['keys'] == KEYS and data['outcomes'] == OUTCOMES


# ------------------------------------------------------------------ the shape check (attack 81)

BAD = [
    ('an extra key', lambda: body(dict(row(), chat_id=1))),
    ('a missing key', lambda: body({k: v for k, v in row().items() if k != 'usd_mean'})),
    ('a text figure', lambda: body(row(first_words_ms_p50='fast'))),
    ('a word as an outcome', lambda: body(row(outcome='Send the tender to Dana'))),
    ('a title as a day', lambda: body(row(day='Solar tenders'))),
    ('a nested object', lambda: body(row(usd_total={'chat': 0.2}))),
    ('a list figure', lambda: body(row(count=[1, 2]))),
    ('small not a bool', lambda: body(row(small='no'))),
    ('an extra top key', lambda: dict(body(), people=['Dana'])),
    ('an unknown flow', lambda: body(row(flow='member'))),
]


def test_p4b_check_accepts_the_shape():
    """Proves (P4B-SPEC 3 and 6): a body of the closed shape passes unchanged, null figures included."""
    stats = feature('services.brain.stats', 'check', 'StatsShapeError')
    good = body(row(), row(day='2026-11-12', outcome='delegate', count=1, small=True, usd_total=0.12),
                row(flow='old', count=0))
    assert stats.check(json.loads(json.dumps(good))) == good


@pytest.mark.parametrize('case', BAD, ids=[c[0] for c in BAD])
def test_p4b_check_refuses_anything_else(case):
    """Proves (attack 81, I16): numbers only; a key outside the list, a word, a nested object or an unknown enum is
    refused (fail closed), never passed on to the screen."""
    stats = feature('services.brain.stats', 'check', 'StatsShapeError')
    with pytest.raises(stats.StatsShapeError):
        stats.check(case[1]())


# ------------------------------------------------------------------ read: one RPC, refusals mapped

class FakeError(Exception):
    def __init__(self, code):
        super().__init__(f'database refused {code}')
        self.code = code


class FakeClient:
    def __init__(self, answer=None, error=None):
        self.answer, self.error, self.calls = answer, error, []

    def rpc(self, fn, params):
        self.calls.append((fn, dict(params)))
        owner = self

        class Call:
            def execute(self):
                if owner.error:
                    raise FakeError(owner.error)
                return type('Answer', (), {'data': owner.answer})()
        return Call()


def test_p4b_read_sends_three_parameters_and_checks():
    """Proves (P4B-SPEC 4 and 6): one RPC kalmex_brain_stats with exactly p_user, p_from, p_to as ISO dates on the
    person's client; the answer goes through check."""
    stats = feature('services.brain.stats', 'read', 'StatsRefused', 'StatsShapeError')
    client = FakeClient(answer=body())
    got = stats.read('ws-1', date(2026, 11, 11), date(2026, 11, 17), client=client)
    assert got == body()
    assert client.calls == [('kalmex_brain_stats', {'p_user': 'ws-1', 'p_from': '2026-11-11', 'p_to': '2026-11-17'})]
    with pytest.raises(stats.StatsShapeError):
        stats.read('ws-1', date(2026, 11, 11), date(2026, 11, 17), client=FakeClient(answer=body(row(note='hi'))))


@pytest.mark.parametrize('code,reason', [('42501', 'forbidden'), ('22023', 'bad_range')])
def test_p4b_read_maps_refusals(code, reason):
    """Proves (C10 rights, P4B-SPEC 4): the database's 42501 is `forbidden` (the route's 403) and 22023 `bad_range`
    (422)."""
    stats = feature('services.brain.stats', 'read', 'StatsRefused')
    with pytest.raises(stats.StatsRefused) as got:
        stats.read('ws-1', date(2026, 11, 11), date(2026, 11, 17), client=FakeClient(error=code))
    assert got.value.args[0] == reason


def test_p4b_range_rule():
    """Proves (P4B-SPEC 3): from <= to and at most 92 days; a refused range makes no call."""
    stats = feature('services.brain.stats', 'range_ok', 'read', 'StatsRefused')
    assert stats.range_ok(date(2026, 11, 17), date(2026, 11, 17))
    assert stats.range_ok(date(2026, 8, 18), date(2026, 11, 17))          # 92 days
    assert not stats.range_ok(date(2026, 8, 17), date(2026, 11, 17))      # 93 days
    assert not stats.range_ok(date(2026, 11, 18), date(2026, 11, 17))
    client = FakeClient(answer=body())
    with pytest.raises(stats.StatsRefused):
        stats.read('ws-1', date(2026, 11, 18), date(2026, 11, 17), client=client)
    assert client.calls == []


# ------------------------------------------------------------------ the migration and its guard (as text)

@pytest.mark.needs_source('supabase/migrations/20261118120200_brain_stats.sql')
def test_p4b_migration_objects_and_rights():
    """Proves (P4B-SPEC 4 and 5): the private function with its signature, the owner and admin check reused, the
    business's zone, the two indexes, the rights; no column of words read, no zone literal, no table or trigger, about
    200 lines."""
    sql = text_of(MIGRATION)
    low = sql.lower()
    assert len(sql.splitlines()) <= 220
    assert re.search(r'function\s+kalmex_private\.kalmex_brain_stats\s*\(\s*p_user\s+uuid\s*,\s*p_from\s+date\s*,'
                     r'\s*p_to\s+date\s*\)\s*returns\s+jsonb', low)
    assert 'security definer' in low and "set search_path = ''" in low
    assert 'kalmex_private.sees_business_totals(p_user)' in low and "'42501'" in low and "'22023'" in low
    assert 'kalmex_private.workspace_zone(p_user)' in low and 'kalmex_private.local_day(' in low
    assert re.search(r'index\s+(if\s+not\s+exists\s+)?kalmex_requests_by_time\s+on\s+public\.kalmex_requests\s*\(\s*user_id\s*,\s*created_at', low)
    assert re.search(r'index\s+(if\s+not\s+exists\s+)?kalmex_chat_turns_by_time\s+on\s+public\.kalmex_chat_turns\s*\(\s*user_id\s*,\s*created_at', low)
    assert re.search(r'revoke\s+all\s+on\s+function\s+kalmex_private\.kalmex_brain_stats\(uuid,\s*date,\s*date\)\s+from\s+'
                     r'public,\s*anon,\s*authenticated', low)
    assert 'create table' not in low and 'create trigger' not in low and 'alter table' not in low
    for col in ('.message', '.reply', '.title', '.text', '.brief', '.ack', '.live_text', '.summary'):
        assert col not in low, f'the stats read a column of words: {col}'
    assert not re.search(r"'(asia|europe|america|africa|australia|pacific)/", low), 'a zone literal'
    assert 'kalmex:contract' not in low and 'kalmex:reviewed' not in low


@pytest.mark.needs_source('supabase/migrations/20261118120300_brain_stats_function_guards.sql')
def test_p4b_guard_part_registered():
    """Proves (review 2 section 5 (b), 18.18 item 5, P4B-SPEC 5): P4b's own generated guard part, number 21, from its
    own migration; the public guard checks the business first and is callable by the signed-in role."""
    import sys
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    guards = importlib.import_module('db.tools.function_guards')
    parts = [p for p in guards.PARTS if Path(str(p.out)).name == GUARD.name]
    if not parts:
        pytest.fail('feature missing: the brain stats part in db/tools/function_guards.py PARTS')
    part = parts[0]
    assert part.number == 21 and part.until == '20261118120200' and part.sources == (MIGRATION.name,)
    sql = text_of(GUARD).lower()
    assert re.search(r'function\s+public\.kalmex_brain_stats\s*\(\s*p_user\s+uuid\s*,\s*p_from\s+date\s*,\s*p_to\s+date\s*\)', sql)
    assert 'kalmex_private.require_workspace_access(' in sql and 'kalmex_private.kalmex_brain_stats(' in sql
    assert re.search(r'grant\s+execute\s+on\s+function\s+public\.kalmex_brain_stats\([^)]*\)\s+to\s+authenticated,\s*'
                     r'service_role', sql)


# ------------------------------------------------------------------ the screen (as text)

def test_p4b_screen_ids_states_and_words():
    """Proves (P4B-SPEC 7): the page's test ids, its four states, the three ranges, a row per key, and every key's label
    and the state words in the English locale; the Settings category is the owner's and admin's only."""
    jsx = text_of(SCREEN)
    for needle in ('data-testid="brain-stats"', 'brain-stats-table', 'brain-stats-days', 'brain-stats-row-',
                   'brain-stats-day-', 'brain-stats-range-', '/brain/v2/stats', 'data-target', 'data-state'):
        assert needle in jsx, needle
    for state in ('loading', 'error', 'empty', 'data'):
        assert f"'{state}'" in jsx or f'"{state}"' in jsx, state
    words = json.loads(LOCALE.read_text(encoding='utf-8'))
    for key in KEYS:
        assert words.get(f'ws.settings.stats.key.{key}'), key
    for key in ('ws.settings.cat.speed', 'ws.settings.stats.noData', 'ws.settings.stats.small',
                'ws.settings.stats.forbidden'):
        assert words.get(key), key
    settings = (ROOT / 'frontend' / 'src' / 'shell' / 'workspace' / 'SettingsWindows.jsx').read_text(encoding='utf-8')
    assert 'BrainStats' in settings and "'speed'" in settings
