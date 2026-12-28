"""One path for the Usage reads (engineering rules 5 and 17; S18 - USAGE-ZONE-SPEED-EXPAND, release N).

Release N moved every Usage read to new functions beside the seven live ones (expand, then contract). Nothing in the
product may call the old ones again: no tracked file under backend/, frontend/, packages/, tools/ or deploy/ names one
of them. The parity test, which compares old and new on purpose, and this guard are the only exceptions (both live in
db/tests/). In the contract release this turns into: the old names exist nowhere
outside supabase/migrations/, and to_regprocedure of each is null.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Retiring functions, including the two v1 figures RPCs. kalmex_usage_period_open has one name and two functions.
RETIRING = ('kalmex_private.usage_zone(uuid)', 'public.kalmex_usage_period_bounds(uuid, text, date, date)',
            'public.kalmex_usage_period(uuid, text, date, date)',
            'public.kalmex_usage_readable_period(uuid, text, date, date)',
            'kalmex_private.kalmex_usage_period_open(uuid, text, date, date)',
            'public.kalmex_usage_period_open(uuid, text, date, date)', 'public.kalmex_usage_all(text, date, date)',
            'public.kalmex_usage_business_figures(uuid, text, date, date)',
            'public.kalmex_usage_figures(uuid, text, date, date)')
NAMES = sorted({sig.split('.', 1)[1].split('(', 1)[0] for sig in RETIRING})
OLD_NAME = re.compile(r'\b(' + '|'.join(NAMES) + r')\b')
SCANNED = ('backend/', 'frontend/', 'packages/', 'tools/', 'deploy/')
# the last one is the generated list of the database's read functions: it names them, it calls none
EXCEPT = {'db/tests/test_usage_twins_parity.py', 'db/tests/test_usage_one_path.py',
          'backend/services/db_read_functions.json'}


def old_calls(files: dict[str, str]) -> list[str]:
    """Every place in `files` (path to text) that names a retiring function."""
    found = []
    for path, text in sorted(files.items()):
        if not path.startswith(SCANNED) or path in EXCEPT:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if OLD_NAME.search(line):
                found.append(f'{path}:{number}: {line.strip()[:120]}')
    return found


def tracked() -> dict[str, str]:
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


def test_the_v1_names_are_the_retiring_functions():
    assert len(RETIRING) == 9
    assert NAMES == ['kalmex_usage_all', 'kalmex_usage_business_figures', 'kalmex_usage_figures',
                     'kalmex_usage_period', 'kalmex_usage_period_bounds',
                     'kalmex_usage_period_open', 'kalmex_usage_readable_period', 'usage_zone']


def test_nothing_in_the_product_calls_a_retiring_usage_function():
    files = tracked()
    assert 'backend/services/registry/reads.py' in files and 'backend/routers/usage.py' in files
    found = old_calls(files)
    assert not found, 'the Usage reads call only the new functions (kalmex_usage_bounds, kalmex_usage_figures_v2, ' \
                      'kalmex_usage_business_figures_v2, kalmex_usage_open_charges, kalmex_usage_account_total, ' \
                      'kalmex_private.business_zone):\n' + '\n'.join(found)


def test_the_guard_finds_a_planted_old_call():
    planted = {'backend/services/registry/reads.py': "client.rpc('kalmex_usage_readable_period', args)",
               'frontend/src/x.js': "rpc('kalmex_usage_all')", 'deploy/x.sql': 'select kalmex_private.usage_zone(w);',
               'tools/x.py': "'kalmex_usage_period'", 'packages/x.js': 'kalmex_usage_period_open',
               'backend/y.py': "client.rpc('kalmex_usage_bounds', args)  # new: not a finding",
               'docs/x.md': 'kalmex_usage_all (outside the scanned folders)',
               'db/tests/test_usage_twins_parity.py': 'kalmex_usage_all'}
    assert [line.split(':', 1)[0] for line in old_calls(planted)] == [
        'backend/services/registry/reads.py', 'deploy/x.sql', 'frontend/src/x.js', 'packages/x.js', 'tools/x.py']
