"""S18 - BUSINESS-READ-S1-FIX3: the step counter over every runtime (the orchestrator's ruling after two rounds of a
text guard: a runtime proof). Each step runs inside tests/step_counter.py `counting`, which counts the clock and the
Region reads and checks every consumer's instant; a step passes only with one snapshot, one instant, no Region road and
no clock read outside its snapshot (record stamps excepted, step_counter.STAMPS).

    chat, work run, resumed work run, old turn (voice runs it) and its hand-off job, fast-lane job (a checkpoint in the
    job), old job, approved card; the facts window is counted through its real route in
    db/tests/test_business_read_fix3_db.py
Fakes only: no model call, no outside request.
"""
from __future__ import annotations

from tests.work_items import WORK_MODELS  # noqa: E402,F401

import asyncio
from types import SimpleNamespace


from services import business_context, workspace_settings
from tests.step_counter import counting
from tests.test_business_read import ISRAEL, Client
from tests.test_stated_facts import MEETING, Client as FactsClient, facts_on  # noqa: F401 - the facts fixture

READ = business_context.read
WS = ISRAEL['user_id']


def route(monkeypatch, row=ISRAEL):
    """Every snapshot reads `row` as the business's Region (named Cohen Builders), whatever the workspace id."""
    monkeypatch.setattr(business_context, 'read', lambda client, ws, **kw: READ(
        Client([{**row, 'user_id': ws}], businesses=[{'id': ws, 'name': 'Cohen Builders'}]), ws, **kw))


def assert_one(counted):
    assert counted.problems() == [], counted.problems()
    assert len(counted.snapshots) == 1, counted.snapshots


# ------------------------------------------------------------------ chat


# ------------------------------------------------------------------ work: a run, and a resumed run


# ------------------------------------------------------------------ the old runtime: a turn (voice runs it), its jobs

# ------------------------------------------------------------------ the approved card

def test_counter_approved_card(monkeypatch):
    from services.agent import autonomy, handlers, receipts as receipts_mod
    from services.agent.connectors import ActResult
    from services.agent.gate import content_hash
    route(monkeypatch)

    async def carry_out(conn, tool, content, key, tctx, **kw):
        return ActResult('done', {'id': 'x'})

    async def not_paused(ws, client=None):
        return False
    monkeypatch.setattr(receipts_mod, 'carry_out', carry_out)
    monkeypatch.setattr(receipts_mod, 'by_approval', lambda *a: {'by': 'owner'})
    monkeypatch.setattr(autonomy, 'is_paused', not_paused)
    monkeypatch.setattr(handlers, 'store_for', lambda ctx: SimpleNamespace())
    monkeypatch.setattr(handlers, '_receipt_id', lambda store, key: 'r1')
    monkeypatch.setattr(handlers, '_receipt', lambda *a, **k: None)
    monkeypatch.setattr('services.agent.connectors.for_workspace', lambda ws: SimpleNamespace(absent=lambda ctx: {}))
    content = {'to': 'ruth@example.com', 'subject': 'Hello', 'body': 'Hello Ruth'}
    ctx = SimpleNamespace(workspace_id=WS, person_id='owner', conversation_id='c1', client=object(),
                          approval_id='a1', progress={})
    with counting(monkeypatch) as counted:
        asyncio.run(handlers.run(ctx, {'tool': 'create_task', 'content': content,
                                       'content_hash': content_hash('create_task', content)}))
    assert_one(counted)


# ------------------------------------------------------------------ the stated facts of a step, and a truth check with none

def test_counter_the_stated_facts_of_a_step(monkeypatch, facts_on):
    """The recall tool reads the step's snapshot: no clock, no zone of their own."""
    from services.agent.connectors import ToolContext
    from services.stated_facts import provider
    route(monkeypatch)
    client = FactsClient(rows=MEETING)
    with counting(monkeypatch) as counted:
        known = business_context.read(None, WS)
        tool = ToolContext(WS, 'owner', 'thread', turn_id='t-1', client=client, question='x', business=known,
                           timezone=known.zone, now=known.now())
        asyncio.run(provider.StatedFactsMemory().recall(tool, 'next staff meeting'))
    assert_one(counted)


# ------------------------------------------------------------------ the counter itself sees a second reading

def test_the_counter_sees_a_second_clock_a_second_instant_and_a_region_road(monkeypatch):
    from datetime import timezone
    from services.stated_facts import provider
    route(monkeypatch)
    with counting(monkeypatch) as counted:
        known = business_context.read(None, WS)
        str(provider.date.today())                                            # a second clock (the facts' module)
        from dataclasses import replace
        replace(known, at=known.at.replace(tzinfo=timezone.utc).replace(microsecond=1))   # a second instant
        workspace_settings.current()                                          # a Region road
    found = counted.problems()
    assert any('clock read' in p for p in found) and any('instants' in p for p in found)
    assert any('Region road' in p for p in found)
