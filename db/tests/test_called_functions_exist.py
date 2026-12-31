"""Every database function the program asks for is in the database.

The program names a function as text (`rpc('kalmex_usage_bounds', ...)`), so nothing but the call itself would notice one
that a migration took away. Read here from the files: a name the program spells in quotes, or calls in SQL, that a migration
once made must still be a function of the database the migrations build, and a name asked by `rpc` must be a public one.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import psycopg

from db import migrate

ROOT = Path(__file__).resolve().parents[2]
SCANNED = ('backend/', 'frontend/', 'packages/', 'deploy/')
TESTS = re.compile(r'(^|/)tests/|\.test\.[a-z]+$')
MADE = re.compile(r'(?i)\bcreate\s+(?:or\s+replace\s+)?function\s+(?:(?:public|kalmex_private)\.)?(\w+)\s*\(')
SPELLED = re.compile(r"""(['"`])(\w+)\1|\b(?:public|kalmex_private)\.(\w+)\s*\(""")
ASKED = re.compile(r"""\brpc\(\s*(['"`])(\w+)\1""")


def missing(files: dict[str, str], made: set, there: set, public: set) -> list[str]:
    """Every place in `files` (path to text) that names a function the database does not have."""
    found = []
    for path, text in sorted(files.items()):
        if not path.startswith(SCANNED) or TESTS.search(path):
            continue
        names = {(m.start(), m.group(2) or m.group(3)) for m in SPELLED.finditer(text)}
        wrong = {(at, name) for at, name in names if name in made and name not in there}
        wrong |= {(m.start(1), m.group(2)) for m in ASKED.finditer(text) if m.group(2) not in public}
        found += [f'{path}:{text.count(chr(10), 0, at) + 1}: {name}' for at, name in sorted(wrong)]
    return found


def program() -> dict[str, str]:
    out = subprocess.run(['git', 'ls-files', '-z', '--', *SCANNED], cwd=ROOT, capture_output=True, check=True,
                         timeout=60).stdout.decode('utf-8')
    files = {}
    for rel in filter(None, out.split('\0')):
        path = ROOT / rel
        if not path.is_file():
            continue
        try:
            files[rel] = path.read_bytes().decode('utf-8')
        except UnicodeDecodeError:
            continue          # images and other binary files name no function
    return files


def test_every_function_the_program_names_is_in_the_database(new_db):
    _, dsn = new_db
    migrate.apply_release(dsn, shim=True, log=lambda *_: None)
    with psycopg.connect(dsn) as c:
        rows = c.execute("select n.nspname, p.proname from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
                         "where n.nspname in ('public', 'kalmex_private')").fetchall()
    public = {name for schema, name in rows if schema == 'public'}
    made = {m.lower() for file in migrate.list_migrations() for m in MADE.findall(file.sql)}
    files = program()
    named = {m.group(2) for path, text in files.items() if not TESTS.search(path) for m in ASKED.finditer(text)}
    assert 'backend/services/registry/reads.py' in files and len(named) > 50, 'the files of the program were not read'
    found = missing(files, made, {name for _, name in rows}, public)
    assert not found, 'the program names functions the database does not have:\n' + '\n'.join(found)


def test_the_check_finds_a_planted_call_of_a_function_that_left():
    planted = {'backend/services/registry/reads.py': "client.rpc('usage_old', args)\nclient.rpc('usage_new', args)",
               'backend/a.py': "CALL = 'usage_old'", 'deploy/x.sql': 'select kalmex_private.usage_old(w);',
               'frontend/src/x.js': "\n\nrpc(\n  `never_made`)", 'backend/b.py': "client.rpc('usage_inner', args)",
               'backend/tests/test_x.py': "rpc('usage_old')", 'frontend/src/x.test.mjs': "rpc('usage_old')",
               'backend/c.py': "# as usage_old did, 'any other word'", 'docs/x.md': "'usage_old' (outside the folders)"}
    assert missing(planted, {'usage_old', 'usage_new', 'usage_inner'}, {'usage_new', 'usage_inner'}, {'usage_new'}) == [
        'backend/a.py:1: usage_old', 'backend/b.py:1: usage_inner', 'backend/services/registry/reads.py:1: usage_old',
        'deploy/x.sql:1: usage_old', 'frontend/src/x.js:4: never_made']
