"""S10 - MODEL-SELECTOR-M5: the screens' tests of a reply handed over and of the mover's notices
(frontend/src/hud/chat2/handover.test.mjs), run here so each case has its own name (the planted mistakes of
db/tools/model_selector_m5_mutations.py name them). Needs node; no network, no model."""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SUITE = ROOT / 'frontend' / 'src' / 'hud' / 'chat2' / 'handover.test.mjs'
CASES = {
    'handover_said': 'a reply handed over names the model that answered and the one that was not answering',
    'no_handover_no_line': 'a reply not handed over says nothing of a handover',
    'handover_drawn': 'the one chat screen draws the handover line under the reply',
    'moved_said': "the mover's notices are said once each",
    'moved_here': "the quick select shows this chat's notice and the person's own",
    'moved_drawn': 'both model screens draw the notices and close one through the one route',
}


@pytest.fixture(scope='module')
def tap() -> dict:
    node = shutil.which('node')
    if node is None:
        pytest.skip('node is not installed')
    out = subprocess.run([node, '--test', '--test-reporter=tap', str(SUITE)], cwd=ROOT / 'frontend',
                         capture_output=True, text=True, timeout=120).stdout
    return {m.group(2): m.group(1) is None for m in re.finditer(r'^(not )?ok \d+ - (.+)$', out, re.M)}


@pytest.mark.parametrize('case', list(CASES))
def test_handover_screen(tap, case):
    found = [ok for name, ok in tap.items() if name.startswith(CASES[case])]
    assert found == [True], f'{CASES[case]}: {"failed" if found else "not run"}'
