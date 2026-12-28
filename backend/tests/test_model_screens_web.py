"""S10 - MODEL-SELECTOR-M4: the model screens' own node tests (frontend/src/shell/workspace/models.test.mjs: the words
of the view, the client's routes, what the quick select reads and writes), run here so each case has its own name (the
planted mistakes of db/tools/model_screens_mutations.py name them). Needs node and the web app's packages; no network, no
model. `tools/check.py --only frontend` runs the same file whole."""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SUITES = {
    'words': ROOT / 'frontend' / 'src' / 'shell' / 'workspace' / 'models.test.mjs',
}
CASES = {
    'client_routes': ('words', 'every model request goes through the backend client'),
    'old_controls_gone': ('words', 'one path: the old controls are gone from the client'),
    'quick_select_lists': ('words', 'line 6: the quick select offers the models of the kind'),
    'member_limits': ('words', 'line 9: a member may choose only what the owner allows'),
    'opus_on_replies_words': ('words', 'line 7: Opus on replies says it is made for long work'),
    'switching_cost_words': ('words', 'line 8: a switch in a warm chat asks first'),
    'every_provider_listed': ('words', 'catalogue includes unconnected providers without offering them as defaults'),
    'local_never_offered': ('words', 'the model on this computer is never a choice'),
    'quick_select_writes_this_chat': ('words', 'the quick select reads the one view and saves through one chat endpoint'),
    'your_default_names_what_runs': ('words', 'M-1: "Your default" with none set names what would run'),
    'rate_precision_for_w1': ('words', 'model comparisons and per-million prices keep the precision of each rate'),
    'use_my_default_asks_first': ('words', 'L-5: Use my default in a warm chat asks first'),
}


@pytest.fixture(scope='module')
def tap() -> dict:
    node = shutil.which('node')
    if node is None:
        pytest.skip('node is not installed')
    if not (ROOT / 'frontend' / 'node_modules' / 'react').is_dir():
        pytest.skip('the web app has no packages here (npm ci --prefix frontend); the frontend step runs the same cases')
    out = {}
    for name, suite in SUITES.items():
        text = subprocess.run([node, '--test', '--test-reporter=tap', str(suite)], cwd=ROOT / 'frontend',
                              capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300).stdout
        out[name] = {m.group(2): m.group(1) is None for m in re.finditer(r'^(not )?ok \d+ - (.+)$', text, re.M)}
    return out


@pytest.mark.parametrize('case', list(CASES))
def test_model_screen(tap, case):
    suite, start = CASES[case]
    found = [ok for name, ok in tap[suite].items() if name.startswith(start)]
    assert found == [True], f'{start}: {"failed" if found else "not run"}'
