import asyncio

from services.background import outbox


def test_stale_window_cannot_overlap_the_delivery_deadline():
    assert outbox.SENDING_STALE.total_seconds() >= 2 * outbox.DELIVERY_DEADLINE + 30


def test_expired_claim_does_not_call_provider(monkeypatch):
    async def run():
        async def send(_payload):
            raise AssertionError('A claim past its deadline called the provider')

        monkeypatch.setattr(outbox, 'DELIVERY_DEADLINE', 0)
        assert await outbox._send_claimed(send, {}, asyncio.get_running_loop().time()) == (
            False, 'delivery deadline exceeded',
        )

    asyncio.run(run())
