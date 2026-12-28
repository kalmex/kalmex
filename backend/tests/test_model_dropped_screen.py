"""S10 - MODEL-SELECTOR-M2-FIX: the chat screen's test of a pick that was not used (frontend/src/hud/chat2/dropped.test.mjs),
run here so each of its cases has its own name (the planted mistakes of db/tools/model_settings_mutations.py name
them). Needs node; no network, no model."""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SUITE = ROOT / 'frontend' / 'src' / 'hud' / 'chat2' / 'dropped.test.mjs'
CASES = {
    'said_not_allowed': 'a pick skipped as not_allowed is said under the reply',
    'said_no_key': 'a pick skipped as no_key is said under the reply',
    'said_not_answering': 'a pick skipped as not_answering is said under the reply',
    'said_for_the_business': "the business's own default skipped is said as the business's choice",
    'said_with_the_general_reason': 'a reason with no line of its own reads the plain general one',
    'every_reason_has_words': 'every reason line of the pack is a reason the reader can give',
    'drawn_under_the_reply': 'the one chat screen draws the line under the reply',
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
def test_dropped_screen(tap, case):
    found = [ok for name, ok in tap.items() if name.startswith(CASES[case])]
    assert found == [True], f'{CASES[case]}: {"failed" if found else "not run"}'
