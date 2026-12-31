"""Helpers of the acceptance tests for outward actions, sending and recipients.

A test of a part that is built runs as an ordinary test. A part that is not built yet has no test here; whoever builds
it writes its test then.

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
    """The code a test needs; a clear failure (not an error) while it is missing."""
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
