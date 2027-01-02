"""The speed and cost page: what the server lets through from the database, and that the page asks for the same figures. A fake client,
no network; the figures themselves on real rows: db/tests/test_speed_and_cost_db.py."""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path

import pytest

from services.brain import stats

PAGE = Path(__file__).resolve().parents[2] / 'frontend' / 'src' / 'shell'


def row(**over) -> dict:
    return {'day': None, 'outcome': 'all', 'small': False, **dict.fromkeys(stats.KEYS), 'count': 4, **over}


def body(*rows) -> dict:
    return {'from': '2026-11-11', 'to': '2026-11-17', 'rows': list(rows) or [row()]}


def test_the_page_and_the_server_name_the_same_figures_and_each_has_its_words():
    src = (PAGE / 'workspace' / 'brainStats.js').read_text(encoding='utf-8')
    listed = lambda name, close: re.search(rf'export const {name} = Object\.freeze\((.*?)\{close}\)', src, re.S)[1]      # noqa: E731
    assert tuple(re.findall(r'(\w+): (?:null|\d+)', listed('FIGURES', '}'))) == stats.KEYS
    assert tuple(re.findall(r"'(\w+)'", listed('OUTCOMES', ']'))) == stats.OUTCOMES
    words = json.loads((PAGE / 'i18n' / 'locales' / 'en.json').read_text(encoding='utf-8'))
    said = {k.removeprefix('ws.settings.stats.') for k in words if k.startswith(('ws.settings.stats.key.', 'ws.settings.stats.outcome.'))}
    assert said == {*(f'key.{k}' for k in stats.KEYS), *(f'outcome.{o}' for o in stats.OUTCOMES)}


def test_the_closed_shape_passes_unchanged():
    good = body(row(first_words_ms_p50=640), row(day='2026-11-12', outcome='ask', count=1, small=True, usd_total=0.12))
    assert stats.check(json.loads(json.dumps(good))) == good


BAD = {
    'an extra key': lambda: body(dict(row(), chat_id=1)),
    'a missing key': lambda: body({k: v for k, v in row().items() if k != 'usd_mean'}),
    'a text figure': lambda: body(row(first_words_ms_p50='fast')),
    'a word as an outcome': lambda: body(row(outcome='Send the tender to Dana')),
    'a title as a day': lambda: body(row(day='Solar tenders')),
    'a day that does not exist': lambda: body(row(), row(day='2026-02-30')),
    'a day outside the range': lambda: body(row(), row(day='2026-11-30')),
    'a nested object': lambda: body(row(usd_total={'chat': 0.2})),
    'a list figure': lambda: body(row(count=[1, 2])),
    'a true as a count': lambda: body(row(count=True)),
    'a count below nothing': lambda: body(row(count=-1)),
    'no number': lambda: body(row(usd_total=float('nan'))),
    'without end': lambda: body(row(usd_total=float('inf'))),
    'a share over one': lambda: body(row(failed_share=1.1)),
    'small not a bool': lambda: body(row(small='no')),
    'small where it is not': lambda: body(row(small=True)),
    'a figure of two messages': lambda: body(row(count=2, small=True, first_words_ms_p50=500)),
    'an extra top key': lambda: dict(body(), people=['Dana']),
    'the same cell twice': lambda: body(row(), row()),
    'no row for the whole range': lambda: body(row(day='2026-11-12')),
}


@pytest.mark.parametrize('case', BAD)
def test_anything_else_is_refused(case):
    with pytest.raises(stats.StatsShapeError):
        stats.check(BAD[case]())


class FakeClient:
    def __init__(self, answer=None, error=None):
        self.answer, self.error, self.calls = answer, error, []

    def rpc(self, fn, params):
        self.calls.append((fn, dict(params)))
        return self

    def execute(self):
        if self.error:
            raise type('FakeError', (Exception,), {'code': self.error})('refused')
        return type('Answer', (), {'data': self.answer})()


def test_one_call_with_three_parameters_whose_answer_is_checked():
    client = FakeClient(answer=body())
    assert stats.read('ws-1', date(2026, 11, 11), date(2026, 11, 17), client=client) == body()
    assert client.calls == [('kalmex_brain_stats', {'p_user': 'ws-1', 'p_from': '2026-11-11', 'p_to': '2026-11-17'})]
    with pytest.raises(stats.StatsShapeError):
        stats.read('ws-1', date(2026, 11, 11), date(2026, 11, 17), client=FakeClient(answer=body(row(note='hi'))))


@pytest.mark.parametrize('code, reason', [('42501', 'forbidden'), ('22023', 'bad_range'), ('22008', 'bad_range'), ('22007', 'bad_range')])
def test_what_the_database_refuses_has_its_reason(code, reason):
    """The route answers forbidden with 403 and bad_range with 422: also for a date the database can not use, never 500."""
    with pytest.raises(stats.StatsRefused) as got:
        stats.read('ws-1', date(2026, 11, 11), date(2026, 11, 17), client=FakeClient(error=code))
    assert got.value.args[0] == reason


@pytest.mark.parametrize('day_from, day_to, fits', [
    (date(2026, 11, 17), date(2026, 11, 17), True), (date(2026, 8, 18), date(2026, 11, 17), True),            # 92 days
    (date(2026, 8, 17), date(2026, 11, 17), False), (date(2026, 11, 18), date(2026, 11, 17), False),
    ('2026-11-01', '2026-11-07', False), (None, date(2026, 11, 7), False), (datetime(2026, 11, 1), date(2026, 11, 7), False),
    (date(2026, 11, 1), float('inf'), False), (date.min, date.max, False)])
def test_a_range_that_is_refused_makes_no_call(day_from, day_to, fits):
    assert stats.range_ok(day_from, day_to) is fits
    client = FakeClient(answer=body())
    if not fits:
        with pytest.raises(stats.StatsRefused) as got:
            stats.read('ws-1', day_from, day_to, client=client)
        assert got.value.args[0] == 'bad_range' and client.calls == []


def test_the_target_column_never_shrinks_below_its_head_word():
    """At 390 x 844 the head broke inside the word ("TARGE / T") because its column could shrink below it."""
    page = (PAGE / 'workspace' / 'BrainStats.jsx').read_text(encoding='utf-8')
    cols = re.search(r'data-testid="brain-stats-table" cols="([^"]+)"', page)[1]
    assert re.findall(r'minmax\([^)]*\)', cols)[1].startswith('minmax(max-content')
