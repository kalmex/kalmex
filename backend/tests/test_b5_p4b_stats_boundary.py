"""Additional fail-closed cases for the aggregate response boundary."""
import pytest

from services.brain import stats
from tests.test_b5_p4b_stats import body, row


@pytest.mark.parametrize('override', [
    {'count': True}, {'count': -1}, {'usd_total': float('nan')},
    {'usd_total': float('inf')}, {'small': True}, {'cold_share': 1.1},
    {'count': 2, 'small': True, 'first_words_ms_p50': 500},
    {'day': '2026-02-30'}, {'day': '2026-11-30'},
])
def test_closed_stats_reject_invalid_numbers_and_suppression(override):
    with pytest.raises(stats.StatsShapeError):
        stats.check(body(row(**override), row(flow='old', count=0)))


def test_closed_stats_requires_totals_and_unique_cells():
    for answer in (body(row()), body(row(), row(), row(flow='old', count=0))):
        with pytest.raises(stats.StatsShapeError):
            stats.check(answer)


# ------------------------------------------------------------------ fix round 1

import json  # noqa: E402
import re  # noqa: E402
from datetime import date, datetime  # noqa: E402
from pathlib import Path  # noqa: E402

from tests.test_b5_p4b_stats import FakeClient  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


def test_the_web_app_holds_the_same_figure_list():
    """L5: the screen reads its own copy of the figure list (the repository's way, as addresses.js); it equals the
    backend's data file exactly, so a key added on one side only fails here."""
    src = (ROOT / 'frontend' / 'src' / 'shell' / 'workspace' / 'brainStatsKeys.js').read_text(encoding='utf-8')
    table = json.loads(re.search(r'// STATS-START\n(.*?)\n// STATS-END', src, re.S).group(1)
                       .split('=', 1)[1].strip().rstrip(';'))
    data = json.loads((ROOT / 'backend' / 'services' / 'brain' / 'data' / 'stats_keys.json').read_text(encoding='utf-8'))
    assert table == data
    page = (ROOT / 'frontend' / 'src' / 'shell' / 'workspace' / 'BrainStats.jsx').read_text(encoding='utf-8')
    assert 'backend/' not in page and 'stats_keys.json' not in page


@pytest.mark.parametrize('day_from,day_to', [
    ('2026-11-01', '2026-11-07'), (date(2026, 11, 1), '2026-11-07'), (None, date(2026, 11, 7)),
    (datetime(2026, 11, 1), date(2026, 11, 7)), (date(2026, 11, 1), float('inf')),
    (date.min, date.max), (date.max, date.min),
])
def test_read_refuses_what_is_not_a_bounded_date_range_without_a_call(day_from, day_to):
    """L2: anything but two dates at most 92 days apart is `bad_range` (the route's 422) before any call."""
    client = FakeClient(answer=None)
    with pytest.raises(stats.StatsRefused) as got:
        stats.read('ws-1', day_from, day_to, client=client)
    assert got.value.args[0] == 'bad_range' and client.calls == []


@pytest.mark.parametrize('code', ['22008', '22007', '22023'])
def test_read_maps_unusable_dates_from_the_database_to_bad_range(code):
    """L2: a date the database cannot use (infinite, out of range) answers bad_range, never an unmapped error (500)."""
    with pytest.raises(stats.StatsRefused) as got:
        stats.read('ws-1', date(9999, 12, 25), date(9999, 12, 31), client=FakeClient(error=code))
    assert got.value.args[0] == 'bad_range'


def test_the_target_column_never_shrinks_below_its_head_word():
    """L7: at 390 x 844 the Target head broke inside the word ("TARGE / T") because its column could shrink to a
    fixed 4rem. The column's minimum is its content (max-content), so the word stays whole at any width; the
    journey (tools/journeys/b5_p4b_stats.mjs) also looks for a one-word head drawn over two lines."""
    page = (ROOT / 'frontend' / 'src' / 'shell' / 'workspace' / 'BrainStats.jsx').read_text(encoding='utf-8')
    cols = re.search(r'data-testid="brain-stats-table" cols="([^"]+)"', page).group(1)
    tracks = re.findall(r'minmax\([^)]*\)|repeat\([^)]*\)\)|\S+', cols)
    assert tracks[1].startswith('minmax(max-content'), tracks
