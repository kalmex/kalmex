"""What the person asked to open reaches their screen the moment its address is known (services/brain/stream.py): a browser lets a
tab open only for some seconds after the press, so it waits for no sentence and for no read of a busy database."""
import asyncio
import threading
import time
import uuid

from services.brain import stream

SITE = 'https://shop.example/'


class Busy:
    """A record whose second read stands in line until it is let go."""

    def __init__(self):
        self.reads, self.go = 0, threading.Event()

    def newest_seq(self):
        return 0

    def stream_page(self, cursor):
        self.reads += 1
        if self.reads > 1:
            self.go.wait(10)
        return [], []


def follow(steps=True, seconds=5.0):
    """(what opened, seconds after its address was known, whether the read still stood in line)."""
    record, cid, rid = Busy(), str(uuid.uuid4()), str(uuid.uuid4())

    async def go():
        live, known = stream.live_start(rid, cid), None

        async def tool():
            nonlocal known
            while record.reads < 2:                             # a read is under way
                await asyncio.sleep(0.01)
            known = time.monotonic()
            live.opens(SITE)
            await asyncio.sleep(1)
            record.go.set()                                     # the database answers a second later
        running, out = asyncio.create_task(tool()), []
        frames = stream.follow(record, cid, window=seconds, poll_active=0.02, poll_idle=0.02, steps=steps)
        async for frame in frames:
            if frame['type'] == 'doing':
                out.append((frame.get('open'), time.monotonic() - known, not record.go.is_set()))
            if out or record.go.is_set() and running.done():
                break
        await frames.aclose()
        await running
        return out
    try:
        return asyncio.run(go())
    finally:
        record.go.set()
        stream.live_end(rid)


def test_what_opens_does_not_wait_for_a_read_that_stands_in_line():
    (address, after, waiting), = follow()
    assert address == SITE and waiting and after < 0.5


def test_a_reader_who_is_not_the_author_is_told_of_no_address():
    assert not [address for address, _, _ in follow(steps=False) if address]
