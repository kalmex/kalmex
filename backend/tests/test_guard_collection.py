import os
from pathlib import Path
import subprocess
import sys


def _collect(path):
    # A parent selection, plugin or cached failure list must not filter this separate suite.
    backend = Path(__file__).resolve().parents[1]
    env = {k: v for k, v in os.environ.items() if not k.startswith('PYTEST_')}
    env.update(PYTHONPATH=str(backend), PYTEST_DISABLE_PLUGIN_AUTOLOAD='1')
    return subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'tests.guard_collection',
                           '-p', 'no:cacheprovider', '--confcutdir', str(path.parent), str(path)],
                          cwd=path.parent, env=env, capture_output=True, text=True, timeout=120)


def test_every_python_test_is_reachable_by_its_check_runner():
    from tests.guard_collection import unreachable
    assert unreachable(('backend/', 'db/', 'tools/guards/'), [
        ('backend/tests', '**/test_*.py'), ('db/tests', '**/test_*.py'), ('db/load', 'test_*.py'), ('tools/guards', 'test_secret_scan.py')]) == []


def test_inventory_refuses_late_nested_and_shadowed_tests(tmp_path):
    from tests.guard_collection import inventory_problems
    path = tmp_path / 'test_lost.py'
    path.write_text('import unittest\nunittest.main()\ndef test_late(): pass\n'
                    'if False:\n    def test_hidden(): pass\n'
                    'def test_late(): pass\n', encoding='utf-8')
    problems = inventory_problems(path)
    assert any('after unittest.main' in p for p in problems)
    assert any('unreachable' in p for p in problems)
    assert any('shadowed' in p for p in problems)


def test_actual_collection_count_refuses_an_uncollected_class(tmp_path):
    path = tmp_path / 'test_lost.py'
    path.write_text('def test_visible(): pass\nclass Hidden:\n    def test_lost(self): pass\n', encoding='utf-8')
    result = _collect(path)
    assert result.returncode != 0
    assert '2 defined, 1 collected' in result.stderr
    assert 'test_lost' in result.stderr


def test_actual_collection_counts_mixed_parameterized_and_wrapped_tests(tmp_path):
    path = tmp_path / 'test_mixed.py'
    path.write_text('import unittest, pytest, functools\n'
                    'def wrap(fn):\n    @functools.wraps(fn)\n    def call(): return fn()\n    return call\n'
                    'class Checks(unittest.TestCase):\n    def test_method(self): pass\n'
                    '@pytest.mark.parametrize("value", [1, 2])\ndef test_values(value): assert value\n'
                    '@wrap\ndef test_wrapped(): pass\n', encoding='utf-8')
    result = _collect(path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert '4 passed' in result.stdout
