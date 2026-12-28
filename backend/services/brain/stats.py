"""B5 statistics: caller-scoped RPC and a closed, numbers-only boundary."""
import json
import math
from datetime import date
from pathlib import Path

from services.supabase_client import get_supabase

_DATA = json.loads((Path(__file__).parent / 'data' / 'stats_keys.json').read_text())
KEYS, OUTCOMES, FLOWS, TARGETS = _DATA['keys'], _DATA['outcomes'], _DATA['flows'], _DATA['targets']
_SHAPE = json.loads((Path(__file__).parent / 'data' / 'stats_row.json').read_text())
ROW_FIELDS, BODY_FIELDS = tuple(_SHAPE['row_fields']), frozenset(_SHAPE['body_fields'])


class StatsShapeError(ValueError):
    """The database returned something outside the aggregate contract."""


class StatsRefused(ValueError):
    """A range or database access check refused the request."""


def range_ok(day_from, day_to):
    return (type(day_from) is date and type(day_to) is date
            and 0 <= (day_to - day_from).days <= 91)


def _day(value):
    if type(value) is not str:
        raise StatsShapeError('date')
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise StatsShapeError('date') from None
    if parsed.isoformat() != value:
        raise StatsShapeError('date')
    return parsed


def check(body):
    if type(body) is not dict or set(body) != BODY_FIELDS:
        raise StatsShapeError('body')
    start, end = _day(body['from']), _day(body['to'])
    if not range_ok(start, end) or type(body['rows']) is not list:
        raise StatsShapeError('range')
    seen = set()
    for row in body['rows']:
        if type(row) is not dict or set(row) != set(ROW_FIELDS) | set(KEYS):
            raise StatsShapeError('fields')
        if row['flow'] not in FLOWS or row['outcome'] not in OUTCOMES or type(row['small']) is not bool:
            raise StatsShapeError('enum')
        if row['day'] is not None and not start <= _day(row['day']) <= end:
            raise StatsShapeError('day')
        cell = (row['flow'], row['day'], row['outcome'])
        if cell in seen or (row['flow'] == FLOWS[1] and row['outcome'] != OUTCOMES[0]):
            raise StatsShapeError('cell')
        seen.add(cell)
        for key in KEYS:
            value = row[key]
            if value is not None and (type(value) not in (int, float)
                                      or (type(value) is float and not math.isfinite(value)) or value < 0):
                raise StatsShapeError('figure')
        count = row['count']
        if type(count) is not int or row['small'] != (0 < count < 3):
            raise StatsShapeError('count')
        if count < 3 and any(row[k] is not None for k in KEYS if k not in ('count', 'usd_total')):
            raise StatsShapeError('suppression')
        if any(row[k] is not None and row[k] > 1 for k in KEYS if k.endswith('_share')):
            raise StatsShapeError('share')
    if not all((flow, None, OUTCOMES[0]) in seen for flow in FLOWS):
        raise StatsShapeError('totals')
    return body


def read(workspace_id, day_from, day_to, *, client=None):
    if not range_ok(day_from, day_to):
        raise StatsRefused('bad_range')
    try:
        response = (client or get_supabase()).rpc('kalmex_brain_stats', {
            'p_user': workspace_id, 'p_from': day_from.isoformat(), 'p_to': day_to.isoformat(),
        }).execute()
    except Exception as exc:
        # 22008 and 22007: a date the database cannot use (infinite or out of range) is a bad range, never a 500
        reason = {'42501': 'forbidden', '22023': 'bad_range', '22008': 'bad_range',
                  '22007': 'bad_range'}.get(getattr(exc, 'code', None))
        if reason:
            raise StatsRefused(reason) from None
        raise
    return check(response.data)
