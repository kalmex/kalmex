"""Exercise the request actually sent to the HTTP fake."""
import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from services.answer_reads import Kind, read
from services.brain.record import DbRecord, RecordRefused
from tests.chat_record_fixtures import run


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


def test_extra_and_exhausted_reads_and_cancellation():
    async def exercise():
        timing = {}
        fail = Mock(side_effect=TimeoutError())
        assert await read(fail, Kind.EXTRA, 1, timing, 'costs') is None
        assert timing['costs_skipped'] and fail.call_count == 1
        with pytest.raises(TimeoutError):
            await read(fail, Kind.NEEDED, 0, timing, 'choice')
        assert fail.call_count == 1
        started = asyncio.Event()
        async def retry():
            started.set()
            await asyncio.Event().wait()
        load = Mock(side_effect=[ConnectionError(), retry()])
        task = asyncio.create_task(read(load, Kind.NEEDED, 1, timing, 'history'))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert load.call_count == 2
    run(exercise())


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
