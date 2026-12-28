"""Helpers of the B6 acceptance tests (S18 - B6, outward actions, sending and recipients).

The design is `<home>\\Kalmex\\checks\\b6-design\\` (DESIGN.md, ACCEPTANCE.md, ATTACKS.md). Piece P0 wrote every test
of ACCEPTANCE.md and every attack of ATTACKS.md first. A test of a piece that is built (P1, P2) runs as an ordinary
test. The tests of pieces not built yet (P3 onward, written ahead and strictly expected to fail) were removed in
S18.330 (tag `dead-code-before-cut`); the piece that builds one writes its test then.

`feature()` asks for the code a test needs; while it is missing the test FAILS with "feature missing: ..." (never an
import error), so every red test is red for a reason a person can read.
"""
from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
DATA = BACKEND / 'services' / 'brain' / 'data'
MIGRATIONS = ROOT / 'supabase' / 'migrations'

def feature(module: str, *attrs: str):
    """The B6 code a test needs; a clear failure (not an error) while it is missing."""
    try:
        mod = importlib.import_module(module)
    except ImportError as exc:
        pytest.fail(f'feature missing: {module} ({exc})')
    for a in attrs:
        if not hasattr(mod, a):
            pytest.fail(f'feature missing: {module}.{a}')
    return mod


def need(obj, name: str):
    """A field or a seam on an existing object; a clear failure (not an error) while it is missing."""
    if not hasattr(obj, name):
        pytest.fail(f'feature missing: {type(obj).__name__}.{name}')
    return getattr(obj, name)


def migration(stem: str) -> Path:
    """A migration of a later piece (by its name without the time stamp); a clear failure while it is missing."""
    found = sorted(MIGRATIONS.glob(f'*_{stem}.sql'))
    if not found:
        pytest.fail(f'feature missing: supabase/migrations/*_{stem}.sql')
    return found[-1]


def words(name: str) -> dict:
    path = DATA / name
    if not path.is_file():
        pytest.fail(f'feature missing: services/brain/data/{name}')
    return json.loads(path.read_text(encoding='utf-8'))
