"""What Kalmex keeps for one person, the same in every business: figures by a short name.

    from services import preferences
    preferences.layout(person_id, 'news_told')                       # {'day': 20261228} or None
    preferences.save(person_id, {'news_told': {'day': 20261228}})    # the other names stay

One row of person_preferences for each person; only that person reads or changes it (its row rules).
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone

TABLE = 'person_preferences'
_KEY = re.compile(r'^[A-Za-z][A-Za-z0-9_.]{0,39}$')
MAX_LAYOUTS = 20
MAX_LAYOUT_KEYS = 200


class PreferenceError(ValueError):
    pass


def _db():
    from services.supabase_client import get_supabase
    return get_supabase()


def read(person_id: str) -> dict:
    rows = _db().table(TABLE).select('layout').eq('person_id', str(person_id)).limit(1).execute().data or []
    return dict((rows[0].get('layout') if rows else None) or {})


def clean_layout(values) -> dict:
    """{short key: finite number}, capped."""
    if not isinstance(values, dict):
        raise PreferenceError('a layout is an object')
    out = {}
    for k, v in values.items():
        if len(out) >= MAX_LAYOUT_KEYS:
            break
        if not isinstance(k, str) or not _KEY.match(k):
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            continue
        out[k] = round(float(v), 6)
    return out


def layout(person_id: str, name: str) -> dict | None:
    return read(person_id).get(name)


def save(person_id: str, layouts: dict) -> dict:
    for name in layouts:
        if not isinstance(name, str) or not _KEY.match(name):
            raise PreferenceError(f'{name!r}: a short name')
    kept = {**read(person_id), **{name: clean_layout(values) for name, values in layouts.items()}}
    if len(kept) > MAX_LAYOUTS:
        raise PreferenceError(f'at most {MAX_LAYOUTS} names')
    _db().table(TABLE).upsert({'person_id': str(person_id), 'layout': kept, 'updated_at': datetime.now(timezone.utc).isoformat()},
                              on_conflict='person_id', returning='minimal').execute()
    return kept
