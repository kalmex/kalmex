from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OLD = re.compile(r'kalmex_work_action_claim(?!_v2)\b')
# where the old name may still stand in release N: its own definitions, the guards and lock list that must keep
# covering it while it exists, the tests of its isolation and of this swap, the contract step, and this guard
ALLOWED = ('supabase/', 'db/tools/function_guards.py', 'db/tools/lock_order.py', 'db/tools/old_steps.json', 'db/tests/', 'docs/',
           'backend/services/service_key_allowlist.py', 'backend/tests/test_b5_p3a_fix1.py',
           # the planted mistake S1F2-P3 that puts the old call back, to prove the tests catch it
           'db/tools/work_life_mutations.py')


def tracked() -> list[str]:
    out = subprocess.run(['git', 'ls-files', 'backend', 'frontend', 'packages', 'tools', 'deploy', 'db'], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    return [p for p in out.splitlines() if p.endswith(('.py', '.js', '.jsx', '.mjs', '.ts', '.sql', '.json'))]


def test_no_caller_claims_an_action_through_the_old_function():
    found = []
    for rel in tracked():
        if rel.startswith(ALLOWED):
            continue
        text = (ROOT / rel).read_text(encoding='utf-8', errors='replace')
        if OLD.search(text):
            found.append(rel)
    assert found == [], f'kalmex_work_action_claim is still called from: {found}'


def test_no_plan_claim_remains_on_the_service_key_list():
    text = (ROOT / 'backend/services/service_key_allowlist.py').read_text(encoding='utf-8')
    names = set(re.findall(r"'(kalmex_work_action_claim\w*)'", text))
    assert not names, names
