"""A loop over all businesses asks the database once for their settings, not once for each (14 Dec: 188 reads a minute
on the test site with nobody on it)."""
import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from services import supabase_client, workspace_settings as ws
from services.background.dispatcher import Dispatcher

IDS = [f'00000000-0000-0000-0000-{i:012d}' for i in range(120)]


class Table:
    def __init__(self, db):
        self.db, self.ids = db, []

    def select(self, *_):
        return self

    def limit(self, *_):
        return self

    def eq(self, _key, value):
        self.ids = [value]
        return self

    def in_(self, _key, values):
        self.ids = list(values)
        return self

    def execute(self):
        self.db.reads.append(list(self.ids))
        if self.db.broken and len(self.ids) > 1:
            raise RuntimeError('away')
        return SimpleNamespace(data=[{'user_id': i, 'timezone': 'Asia/Tokyo'} for i in self.ids if i != IDS[7]])


@pytest.fixture
def db(monkeypatch):
    fake = SimpleNamespace(reads=[], broken=False)
    monkeypatch.setattr(supabase_client, 'get_supabase', lambda: SimpleNamespace(table=lambda _name: Table(fake)))
    ws.forget()
    yield fake
    ws.forget()


def test_the_dispatcher_runs_every_schedule_of_the_registry():
    assert {s.key: s.every or s.window for s in Dispatcher().schedules} == {
        'recovery_expiry': 3600, 'chat_memory': 60, 'chat_erase': 3600, 'ai_model_lists': (3, 24),
        'connection_health': 900, 'outbox_release': 60}


def test_many_settings_are_one_read_for_a_hundred_and_the_same_answer_as_one_by_one(db):
    assert ws.load_many(IDS + [IDS[0], None]) == 120
    assert [len(r) for r in db.reads] == [100, 20]
    together = {i: ws.load(i) for i in IDS}
    assert len(db.reads) == 2, 'nothing is read again one by one'
    ws.forget()
    assert together == {i: ws.load(i) for i in IDS}, 'also for the business that saved nothing'
    assert together[IDS[0]].timezone == 'Asia/Tokyo' and together[IDS[7]].workspace_id == IDS[7]


def test_a_fresh_one_is_not_read_again(db):
    ws.load_many(IDS)
    assert ws.load_many(IDS) == 0 and len(db.reads) == 2


@pytest.mark.parametrize('broken, reads', [(False, 2), (True, 121)])
def test_a_tick_reads_them_together_and_falls_back_to_one_by_one(db, monkeypatch, broken, reads):
    db.broken = broken
    d = Dispatcher([])
    seen = []

    async def businesses():
        return [SimpleNamespace(workspace_id=i) for i in IDS]

    async def nothing(*_):
        return {}

    def due(workspaces, now, *_):
        seen.extend(ws.load(w.workspace_id).timezone for w in workspaces)
        return []
    monkeypatch.setattr(d, 'workspaces', businesses)
    monkeypatch.setattr(d, 'demand', nothing)
    monkeypatch.setattr(d, 'holders', nothing)
    monkeypatch.setattr(d, 'due', due)
    asyncio.run(d.tick(datetime(2026, 12, 14, tzinfo=timezone.utc)))
    assert len(seen) == 120 and seen[0] == 'Asia/Tokyo'
    assert len(db.reads) == reads
