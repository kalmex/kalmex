from tests.work_items import WORK_MODELS  # noqa: E402,F401
import json

import pytest

from services import vault
from tests.chat_record_fixtures import run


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
