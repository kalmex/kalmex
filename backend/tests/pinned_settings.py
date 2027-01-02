"""The settings of a business without a database: put where the program keeps the ones it read, and never too old."""
import time
from dataclasses import replace

from services import workspace_settings

FOR_EVER = 10 ** 9


def pin(workspace_id, settings=None, **values):
    base = settings or replace(workspace_settings.DEFAULT, saved=True)
    fixed = replace(base, workspace_id=str(workspace_id), **values)
    workspace_settings._cache[str(workspace_id)] = (time.monotonic() + FOR_EVER, fixed)
    return fixed


def unpin(workspace_id):
    workspace_settings._cache.pop(str(workspace_id), None)
