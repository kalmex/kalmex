"""What a run with a real model taught, each held by a test that fails without the change.

Why it failed: the real run changed the code and the tests were never brought along.
The general feature: an answer without words is never a finished job; fixed money amounts follow the model's price; a
refused plan ends in words; a missing key is said as that. The engine, planner and estimate are the real ones; the model's
rounds are scripted (no model, no network)."""
from __future__ import annotations

import asyncio
import pytest

from services.agent.connectors import NotConnected, SEARCH_NEEDS_KEY
from services.ai import selection
from services.brain import estimate
from tests.test_long_text_in_parts import note_text, vault_key
from tests.test_work_stop_engine import response


# ------------------------------------------------------------------ (c) the fixed amounts follow the model's price





def test_the_planning_floor_is_the_same_in_estimate_json_and_the_database_migration():
    import re
    from db.tools import final_schema
    # (id, tokens, planning_allowance_usd, ...)
    in_database = re.match(r"\s*\('true', '\{[^}]*\}', '([\d.]+)'", final_schema.rows('kalmex_private.work_estimate_floor'))
    assert float(in_database.group(1)) == 0.60
    assert estimate.data()['planning_allowance_usd'] == 0.60
