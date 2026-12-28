"""The mutation harness exercises the same JavaScript gate test as the frontend suite."""
from pathlib import Path
import subprocess


def test_kit_reference_is_developer_only():
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        ['node', '--test', 'frontend/src/shell/dev/reference.test.mjs'], cwd=root,
        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30,
    )
    assert result.returncode == 0, 'kit_reference developer gate failed: ' + result.stdout[-1000:]
