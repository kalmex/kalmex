"""S18 - WORK-HANDOFF-S1-FIX (design point M2, engineering rules 5 and 17): one output writer. Every caller of the
backend, the web app and the tools writes a request's output through kalmex_request_output_put (the stop rule); the
live kalmex_request_output_add stays one release for the previous backend and is dropped by
docs/evidence/work-handoff/next-release/request_output_add_contract.sql. No database: the tracked files are read."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OLD = 'kalmex_request_output_add'
# where the old name may still stand in release N: its own definitions, the guards and lock list that must keep
# covering it while it exists, the tests of its isolation, the contract step, and this guard
ALLOWED = ('supabase/', 'db/tools/function_guards.py', 'db/tools/lock_order.py', 'db/tools/old_steps.json', 'db/tests/',
           'docs/', 'backend/services/brain/record.py')


def tracked() -> list[str]:
    out = subprocess.run(['git', 'ls-files', 'backend', 'frontend', 'packages', 'tools', 'deploy', 'db'], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    return [p for p in out.splitlines() if p.endswith(('.py', '.js', '.jsx', '.mjs', '.ts', '.sql', '.json'))]


def test_no_caller_writes_an_output_through_the_old_function():
    found = []
    for rel in tracked():
        if rel.startswith(ALLOWED):
            continue
        text = (ROOT / rel).read_text(encoding='utf-8', errors='replace')
        if OLD in text:
            found.append(rel)
    assert found == [], f'{OLD} is still called from: {found}'


def test_the_record_writes_outputs_through_the_writer_with_the_stop_rule():
    text = (ROOT / 'backend/services/brain/record.py').read_text(encoding='utf-8')
    calls = re.findall(r"_rpc\('(kalmex_request_output_\w+)'", text)
    assert calls == ['kalmex_request_output_put'], calls
