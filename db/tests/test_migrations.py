"""The migrations and the start file, on an empty database.

The files are in order and clean, and a second run applies nothing and changes nothing.
"""
import re

from db import migrate
from db.inventory import inventory


def quiet(*_):
    pass


def test_migration_files_are_ordered_and_clean():
    files = migrate.list_migrations()
    start = migrate.read_baseline()
    versions = [m.version for m in files]
    kept = [v for v in start.versions if v > start.upgrade_from]     # what an upgrade needs is in every copy
    assert kept and set(versions) >= set(kept)
    assert versions == sorted(versions) and len(set(versions)) == len(versions)
    for m in files:
        text = m.sql
        assert '\u2014' not in text and '\u2013' not in text, f'long dash in {m.path.name}'
        assert not re.search(r'(?im)^\s*(begin|commit)\s*;\s*$', text), f'top-level transaction line in {m.path.name}'
        assert text.lstrip().startswith('--'), f'{m.path.name} has no provenance header'


def test_second_run_applies_no_files_and_keeps_schema(new_db):
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=quiet)
    before = inventory(dsn)
    again = migrate.apply_release(dsn, shim=True, log=quiet)
    assert again.applied == []
    assert again.skipped == len(migrate.list_migrations())
    assert inventory(dsn) == before
