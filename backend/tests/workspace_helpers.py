"""Test helpers: run code as one workspace.

Code acts for the current workspace (services/tenancy.py). Each
workspace reads its connections from its own settings and vault (services/connections.py); a test
workspace made here reads them from the process environment instead (connections=True, the default),
so tests keep setting ANTHROPIC_API_KEY and the like with monkeypatch.setenv. Its time zone,
currency and language are the defaults table's unless the test pins them:

    use_settings(monkeypatch, 'owner', timezone='Asia/Jerusalem', currency='ILS')

    def test_x(monkeypatch):
        use_workspace(monkeypatch, 'owner')            # pytest style, undone after the test
"""
from contextvars import ContextVar

from services import tenancy


def _var(workspace_id, connections=True, role=None):
    return ContextVar('kalmex_workspace_test',
                      default=tenancy.WorkspaceContext(str(workspace_id), bool(connections), role))


def use_workspace(monkeypatch, workspace_id='owner', connections=True, role=None):
    monkeypatch.setattr(tenancy, '_ctx', _var(workspace_id, connections, role))


def use_settings(monkeypatch, workspace_id='owner', **values):
    """Pin the workspace settings (time zone, currency, language ...) of a test workspace."""
    from dataclasses import replace
    import time
    from services import workspace_settings
    from tests.pinned_settings import FOR_EVER
    settings = replace(workspace_settings.DEFAULT, workspace_id=str(workspace_id), saved=True, **values)
    monkeypatch.setitem(workspace_settings._cache, str(workspace_id), (time.monotonic() + FOR_EVER, settings))   # undone after the test
