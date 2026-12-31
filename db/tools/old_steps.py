"""Which functions the database changes from before the start file created and dropped.

    python db/tools/old_steps.py        writes db/tools/old_steps.json

The published source holds one start file (supabase/baseline) in place of the changes an installation never needs.
The function guards and the isolation tests read from every change which functions it made or dropped: in a copy
without a change's file that comes from old_steps.json. The list covers the files the archive leaves out
(supabase/migrations/.gitattributes), as far as they touch a function. Those never change again, so the list does not
either (db/tests/test_old_steps.py holds it to the files).
"""
from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / 'supabase' / 'migrations'
LIST = Path(__file__).with_suffix('.json')
MADE = re.compile(r'\bcreate\s+(?:or\s+replace\s+)?function\s+public\.(\w+)\s*\(', re.I)
DROPPED = re.compile(r'\bdrop\s+function\s+(?:if\s+exists\s+)?([^;]*);', re.I)          # one statement can name many
NAME = re.compile(r'\bpublic\.(\w+)\s*\(', re.I)
PRIVATE = re.compile(r'create\s+(?:or\s+replace\s+)?function\s+kalmex_private\.(\w+)\s*\([^)]*\)\s*returns\s+(\w+)', re.I)


def read(text: str) -> dict:
    """{'made': public functions, 'dropped': public functions it drops and does not make again, 'private': functions in
    kalmex_private that are no trigger}"""
    made = set(MADE.findall(text))
    dropped = {name for names in DROPPED.findall(text) for name in NAME.findall(names)}
    return {'made': sorted(made), 'dropped': sorted(dropped - made),
            'private': sorted({name for name, result in PRIVATE.findall(text) if result.lower() != 'trigger'})}


@cache
def listed() -> dict:
    return json.loads(LIST.read_text(encoding='utf-8'))['files']


def functions(path: Path) -> dict:
    """What `read` says about one change: from its file, else from the list."""
    if path.is_file() or path.parent != MIGRATIONS:
        return read(path.read_text(encoding='utf-8'))
    start = sorted((ROOT / 'supabase' / 'baseline').glob('*.json'))[-1]
    assert path.name in json.loads(start.read_text(encoding='utf-8'))['files'], f'{path.name}: no such change'
    return {'made': [], 'dropped': [], 'private': [], **listed().get(path.name, {})}


def every_change() -> list[Path]:
    """Every change that touches a function in order, those of the list included."""
    return [MIGRATIONS / name for name in sorted({p.name for p in MIGRATIONS.glob('*.sql')} | set(listed()))]


def make() -> dict:
    left_out = [line.split()[0] for line in (MIGRATIONS / '.gitattributes').read_text(encoding='utf-8').splitlines()
                if line.endswith('.sql export-ignore')]
    said = {name: read((MIGRATIONS / name).read_text(encoding='utf-8')) for name in left_out}
    return {name: {k: v for k, v in x.items() if v} for name, x in said.items() if any(x.values())}


if __name__ == '__main__':
    files = make()
    LIST.write_text('{"about": "Written by db/tools/old_steps.py. Never edit it by hand.",\n "files": {\n'
                    + ',\n'.join(f'  {json.dumps(k)}: {json.dumps(v)}' for k, v in files.items()) + '\n }}\n', encoding='utf-8', newline='\n')
    print(f'{len(files)} changes with functions, {LIST.stat().st_size} bytes')
