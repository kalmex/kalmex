"""Exercise the request actually sent to the HTTP fake."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from services.brain.record import DbRecord, RecordRefused


def test_record_rechecks_rights_and_stops_on_refusal():
    record = DbRecord(None, 'business', 'chat')
    for status in [403, 404]:
        denied = Exception()
        denied.code = str(status)
        for failures in [[denied], [TimeoutError(), denied]]:
            query = Mock()
            query.execute.side_effect = failures
            with pytest.raises(RecordRefused):
                record._rows(query)
            assert query.execute.call_count == len(failures)


def test_access_is_checked_again_after_a_gateway_failure(monkeypatch):
    from routers import brain_v2

    client = Mock()
    query = client.table.return_value.select.return_value
    query.eq.return_value = query.limit.return_value = query
    failure = Exception()
    failure.code = '500'
    query.execute.side_effect = [failure, SimpleNamespace(data=[])]
    monkeypatch.setattr(brain_v2, 'get_supabase', lambda: client)
    assert not brain_v2._readable('business', 'chat')
    assert query.execute.call_count == 2
