"""Test helpers for feature 1.2: run code as one workspace.

Before feature 1.2, tests set a single owner-account setting to make code act for "the owner". That
setting is gone: code now acts for the current workspace (services/tenancy.py). Since feature 1.3 each
workspace reads its connections from its own settings and vault (services/connections.py); a test
workspace made here reads them from the process environment instead (connections=True, the default),
so tests keep setting INSTAGRAM_ACCESS_TOKEN and the like with monkeypatch.setenv. Its time zone,
currency and language are the defaults table's unless the test pins them:

    use_settings(monkeypatch, 'owner', timezone='Asia/Jerusalem', currency='ILS')

    def test_x(monkeypatch):
        use_workspace(monkeypatch, 'owner')            # pytest style, undone after the test

    with as_workspace('owner'):                        # a block
        ...

    pin_workspace('owner')                             # script-style test files (own process)
"""
from contextvars import ContextVar

from services import tenancy


def _var(workspace_id, connections=True, role=None):
    return ContextVar('kalmex_workspace_test',
                      default=tenancy.WorkspaceContext(str(workspace_id), bool(connections), role))


def use_workspace(monkeypatch, workspace_id='owner', connections=True, role=None):
    monkeypatch.setattr(tenancy, '_ctx', _var(workspace_id, connections, role))


class as_workspace:
    """A with-block, or start()/stop() for unittest setUp (like unittest.mock.patch)."""

    def __init__(self, workspace_id='owner', connections=True, role=None):
        self.var = _var(workspace_id, connections, role)
        self.old = None

    def start(self):
        self.old = tenancy._ctx
        tenancy._ctx = self.var
        return self

    def stop(self):
        tenancy._ctx = self.old

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()


def pin_workspace(workspace_id='owner', connections=True, role=None):
    tenancy._ctx = _var(workspace_id, connections, role)


def use_settings(monkeypatch, workspace_id='owner', **values):
    """Pin the workspace settings (time zone, currency, language ...) of a test workspace."""
    from dataclasses import replace
    from services import workspace_settings
    settings = replace(workspace_settings.DEFAULT, workspace_id=str(workspace_id), saved=True, **values)
    monkeypatch.setitem(workspace_settings._pinned, str(workspace_id), settings)   # undone after the test


def pin_settings(workspace_id='owner', **values):
    """Script-style test files: pin the settings for the rest of the process."""
    from services import workspace_settings
    return workspace_settings.pin(workspace_id, **values)
