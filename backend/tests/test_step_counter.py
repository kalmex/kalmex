"""The step counter over an approved action (a runtime proof beside the text guard). The step
runs inside tests/step_counter.py `counting`, which counts the clock and the Region reads and checks every consumer's instant;
a step passes only with one snapshot, one instant, no Region road and no clock read outside its snapshot (record stamps
excepted, step_counter.STAMPS). No model call, no outside request.
"""
from __future__ import annotations

from services import business_context, workspace_settings
from tests.approved_action import CONTENT, World
from tests.step_counter import counting
from tests.test_business_read import ISRAEL, Client

READ = business_context.read
WS = ISRAEL['user_id']


def route(monkeypatch, row=ISRAEL):
    """Every snapshot reads `row` as the business's Region (named Cohen Builders), whatever the workspace id."""
    monkeypatch.setattr(business_context, 'read', lambda client, ws, **kw: READ(
        Client([{**row, 'user_id': ws}], businesses=[{'id': ws, 'name': 'Cohen Builders'}]), ws, **kw))


def assert_one(counted):
    assert counted.problems() == [], counted.problems()
    assert len(counted.snapshots) == 1, counted.snapshots


# ------------------------------------------------------------------ the approved card

def test_counter_approved_card(monkeypatch):
    from services.mind import actions
    context_of = actions.context_of
    world = World(monkeypatch)
    monkeypatch.setattr(actions, 'context_of', context_of)              # the program's own snapshot, not the world's stand-in
    route(monkeypatch)
    with counting(monkeypatch) as counted:
        card, _ = world.approve('save_customer', CONTENT['save_customer'])
    assert card['state'] == 'done' and len(world.provider.asked) == 1
    assert_one(counted)


# ------------------------------------------------------------------ the counter itself sees a second reading

def test_the_counter_sees_a_second_clock_a_second_instant_and_a_region_road(monkeypatch):
    from datetime import timezone
    from services.stated_facts import store
    route(monkeypatch)
    with counting(monkeypatch) as counted:
        known = business_context.read(None, WS)
        str(store.date.today())                                               # a second clock (the facts' module)
        from dataclasses import replace
        replace(known, at=known.at.replace(tzinfo=timezone.utc).replace(microsecond=1))   # a second instant
        workspace_settings.current()                                          # a Region road
    found = counted.problems()
    assert any('clock read' in p for p in found) and any('instants' in p for p in found)
    assert any('Region road' in p for p in found)
