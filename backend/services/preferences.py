"""A person's own preferences: interface language, sounds and saved layouts.

They belong to the PERSON, not to a business: the same in every business the person belongs to, and
only that person reads or changes them (person_preferences row rules: the signed-in person's own row
only). Workspace settings (services/workspace_settings.py) are the business's; these are not.

    from services import preferences
    preferences.read(person_id)                  # {'language': 'he' | None, 'sounds': {...}, 'layout': {...}}
    preferences.update(person_id, {'language': 'he', 'sounds': {'off': True}})
    preferences.save_layout(person_id, 'chat_panel', {...})
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from typing import Optional

from services import locale_defaults

TABLE = 'person_preferences'
SOUND_KEYS = {'off': bool, 'volume': float}
_KEY = re.compile(r'^[A-Za-z][A-Za-z0-9_.]{0,39}$')
MAX_LAYOUTS = 20
MAX_LAYOUT_KEYS = 200


class PreferenceError(ValueError):
    pass


def _db():
    from services.supabase_client import get_supabase
    return get_supabase()


def read(person_id: str) -> dict:
    rows = (_db().table(TABLE).select('language,sounds,layout,updated_at').eq('person_id', str(person_id))
            .limit(1).execute().data or [])
    row = rows[0] if rows else {}
    sounds = {k: v for k, v in (row.get('sounds') or {}).items() if k in SOUND_KEYS}
    return {'language': row.get('language'), 'sounds': sounds,
            'layout': row.get('layout') or {}, 'updated_at': row.get('updated_at')}


def _clean_sounds(value) -> dict:
    if not isinstance(value, dict):
        raise PreferenceError('sounds: an object')
    out = {}
    for key, v in value.items():
        kind = SOUND_KEYS.get(key)
        if kind is None:
            raise PreferenceError(f'sounds.{key}: not a sound setting')
        if kind is bool:
            out[key] = bool(v)
        else:
            try:
                f = float(v)
            except (TypeError, ValueError):
                raise PreferenceError(f'sounds.{key}: a number') from None
            if not math.isfinite(f) or not 0 <= f <= 1:
                raise PreferenceError(f'sounds.{key}: between 0 and 1')
            out[key] = round(f, 3)
    return out


def clean_layout(values) -> dict:
    """{short key: finite number} (what a dial, a deck or a set of sliders is), capped."""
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


def _write(person_id: str, row: dict) -> dict:
    row = {**row, 'person_id': str(person_id), 'updated_at': datetime.now(timezone.utc).isoformat()}
    _db().table(TABLE).upsert(row, on_conflict='person_id', returning='minimal').execute()
    return read(person_id)


def update(person_id: str, changes: dict) -> dict:
    if not isinstance(changes, dict):
        raise PreferenceError('preferences must be an object')
    row: dict = {}
    if 'language' in changes:
        language = changes['language']
        if language not in (None, '') and str(language).lower() not in locale_defaults.LANGUAGES:
            raise PreferenceError(f'language: one of {", ".join(locale_defaults.LANGUAGES)}, or empty for the business\'s')
        row['language'] = str(language).lower() if language else None
    current = None
    if 'sounds' in changes:
        current = current or read(person_id)
        row['sounds'] = {**current['sounds'], **_clean_sounds(changes['sounds'])}
    if 'layout' in changes:
        current = current or read(person_id)
        layout = changes['layout']
        if not isinstance(layout, dict):
            raise PreferenceError('layout: an object of named layouts')
        merged = dict(current['layout'])
        for name, values in layout.items():
            if not isinstance(name, str) or not _KEY.match(name):
                raise PreferenceError(f'layout.{name}: a short name')
            if values is None:
                merged.pop(name, None)
            else:
                merged[name] = clean_layout(values)
        if len(merged) > MAX_LAYOUTS:
            raise PreferenceError(f'at most {MAX_LAYOUTS} saved layouts')
        row['layout'] = merged
    if not row:
        return read(person_id)
    return _write(person_id, row)


def layout(person_id: str, name: str) -> Optional[dict]:
    return (read(person_id)['layout'] or {}).get(name)


def save_layout(person_id: str, name: str, values: dict) -> dict:
    return update(person_id, {'layout': {name: values}})['layout'].get(name, {})
