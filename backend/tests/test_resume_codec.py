from tests.work_items import WORK_MODELS  # noqa: E402,F401
import json
from types import SimpleNamespace

import pytest

from scripts.seal_resume_backfill import backfill
from services import vault
from tests.b5_support import run


@pytest.fixture(autouse=True)
def key_ring(monkeypatch):
    monkeypatch.setattr(vault, 'key_ring', lambda: (vault.MasterKey('test', bytes(32)),))


@pytest.mark.parametrize('location', [
    ('work', 'checkpoint'), ('work', 'legacy_context'),
    ('job', 'context'), ('job', 'progress'), ('job', 'finished'),
])
def test_resume_state_is_authenticated_for_its_workspace_row_and_field(location):
    kind, field = location
    data = {'messages': [{'role': 'assistant', 'text': 'Synthetic draft'}]}
    stored = vault.seal_resume('ws', kind, 'row', field, data)
    assert 'Synthetic draft' not in json.dumps(stored)
    assert vault.open_resume('ws', kind, 'row', field, stored) == data
    for workspace, row_id, slot in [('different', 'row', field), ('ws', 'different', field), ('ws', 'row', 'different')]:
        with pytest.raises(vault.ResumeError, match='could not be resumed'):
            vault.open_resume(workspace, kind, row_id, slot, stored)
    with pytest.raises(vault.ResumeError, match='could not be resumed'):
        vault.open_resume('ws', kind, 'row', field, data)


def test_backfill_dry_run_counts_each_legacy_field_without_writing():
    checkpoint = {'messages': []}
    rows = {
        'kalmex_work_items': {'id': '01', 'checkpoint': checkpoint,
                              'plan': {'legacy_context': {'checkpoint': checkpoint}}},
        'kalmex_jobs': {'id': '02', 'context': {'checkpoint': checkpoint},
                        'progress': {'agent_checkpoint': checkpoint, 'finished': {'answer': 'Done'}}},
    }

    def execute(query, values):
        statement = query.as_string()
        assert statement.startswith('select ')
        table = next(name for name in rows if name in statement)
        row = rows[table]
        assert values in (('ws', None, None), ('ws', row['id'], row['id']))
        return SimpleNamespace(fetchall=lambda: [row] if values[1] is None else [])

    counts = backfill(SimpleNamespace(execute=execute), 'ws')
    assert len(counts) == sum(counts.values()) == 5
