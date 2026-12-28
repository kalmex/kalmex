"""The database as this source leaves it, as text: the start file (supabase/baseline) and every change after it.

For tests that hold the code to the database without starting one. Every copy of the source has these files, also the
published one, and the newest definition counts, not the one of the change that first made it.
"""
from __future__ import annotations

import re
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


@cache
def text() -> str:
    start = sorted((ROOT / 'supabase' / 'baseline').glob('*.sql'))[-1]
    later = [p for p in sorted((ROOT / 'supabase' / 'migrations').glob('*.sql')) if p.name[:14] > start.stem]
    return '\n'.join(p.read_text(encoding='utf-8') for p in (start, *later))


@cache
def functions() -> dict:
    """{'schema.name': [every definition of it, oldest first]}, each from its create line to the end of its body"""
    out = {}
    for m in re.finditer(r'^create (?:or replace )?function ([\w.]+)\(.*?as (\$\w*\$).*?\2[^;]*;', text(), re.S | re.I | re.M):
        out.setdefault(m[1].lower(), []).append(m[0])
    return out


def function(name: str, has: str = '') -> str:
    """The newest definition of a function; with `has`, the newest whose text holds it (one of several signatures)."""
    return [d for d in functions()[name] if has in d][-1]


def rows(table: str) -> str:
    """The rows the source puts into a table, as they are written there."""
    found = re.findall(r'^insert into ' + re.escape(table) + r' \([^)]*\) values\n(.*?);$', text(), re.S | re.I | re.M)
    assert found, f'{table}: no rows in the start file'
    return '\n'.join(found)
