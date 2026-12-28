import asyncio
from unittest.mock import patch
import pytest


@pytest.mark.asyncio
async def test_connection_reuse_does_not_mix_foreground_capacity_or_request_credentials():
    from services.provider_http import get,close
    first=get();background=get(background=True)
    assert get() is first
    assert background is not first
    assert 'authorization' not in first.headers and not first.cookies
    await close()
    assert first.is_closed and background.is_closed
    fresh=get()
    assert fresh is not first
    await close()


@pytest.mark.asyncio
async def test_clients_are_never_reused_by_another_event_loop():
    from services.provider_http import get,close
    first=get()
    def other():
        async def run():
            second=get()
            distinct=second is not first
            await close()
            return distinct
        return asyncio.run(run())
    assert await asyncio.to_thread(other)
    assert not first.is_closed
    await close()
