"""The offline test world of the backend tests (pytest files; tests/offline_world.py says why). Script-style files get
the same world from tools/check.py, which runs them through tests/offline_world.py."""
import runpy
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from tests.guard_collection import command
from tests.offline_world import flags_read_and_none_on as offline_flags
from tests.offline_world import socketpair_with_a_time_limit

# the database helpers of the repository (db/tools), behind everything of the backend
sys.path.append(str(Path(__file__).resolve().parents[2]))

# before any test makes an event loop: a socket pair that cannot hang the run (Windows; tests/offline_world.py)
socketpair_with_a_time_limit()


def pytest_configure(config):
    config.addinivalue_line('markers', 'needs_source(*paths): skipped in a copy of the source without these files')


def pytest_runtest_setup(item):
    root = Path(__file__).resolve().parents[2]
    for mark in item.iter_markers('needs_source'):
        absent = [path for path in mark.args if not (root / path).exists()]
        if absent:
            pytest.skip(f'not part of this copy of the source: {", ".join(absent)}')


class ScriptCheck(pytest.Item):
    def runtest(self):
        from services import feature_flags

        path = str(self.path)
        original_path = sys.path[:]
        try:
            sys.path.insert(0, str(self.path.parent))
            with patch.object(feature_flags, 'store', offline_flags()):
                runpy.run_path(path, run_name='__main__')
        except SystemExit as exc:
            if exc.code not in (None, 0):
                pytest.fail(f'Script check exited with {exc.code}', pytrace=False)
        finally:
            sys.path[:] = original_path


class ScriptFile(pytest.File):
    def collect(self):
        yield ScriptCheck.from_parent(self, name='script')


def pytest_pycollect_makemodule(module_path, parent):
    if command(module_path, sys.executable)[1] != '-m':
        return ScriptFile.from_parent(parent, path=module_path)


@pytest.fixture(autouse=True)
def flags_read_and_none_on(monkeypatch):
    from services import feature_flags as ff
    monkeypatch.setattr(ff, 'store', offline_flags())
    yield


@pytest.fixture(autouse=True)
def businesses_run_unless_paused_here(monkeypatch):
    """No database here: a business is not paused unless a test pauses it (autonomy.set_memory_pause). The product
    reads the switch and fails closed (S18 - REGISTRY-SLICE-3: the work engine reads it before every step)."""
    from services.agent import autonomy
    monkeypatch.setattr(autonomy, '_memory_default', False)
    yield


@pytest.fixture(autouse=True)
def no_model_skipped_from_another_test():
    """The skip mark of a model that paused (S10 - MODEL-SELECTOR-M5, services/ai/pauses.py) is this process's memory:
    each test starts and ends with none, as a fresh server process does."""
    from services.ai import pauses
    pauses.clear()
    yield
    pauses.clear()
