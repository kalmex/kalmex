"""A picture of a few kilobytes opens to hundreds of megabytes (4096 x 4096 from 58 KB: 271 MB; 40 megapixels from 132 KB:
389 MB). Eight at once took 3 GB of the 4 GB an installation has, and every thread the database calls run on."""
from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from routers import profile_picture
from services import chat_pictures, source_validation
from tests.pictures_fakes import FakeDb, new_id, png


class Open:
    """How many pictures are open now, and how many were at the most."""

    def __init__(self):
        self.now = self.most = 0
        self.lock = threading.Lock()

    def around(self, read):
        def slow(data):
            with self.lock:
                self.now += 1
                self.most = max(self.most, self.now)
            time.sleep(0.15)
            try:
                return read(data)
            finally:
                with self.lock:
                    self.now -= 1
        return slow


class Body:
    def __init__(self, data):
        self.data = data

    async def stream(self):
        yield self.data


@pytest.fixture
def opened(monkeypatch):
    seen = Open()
    monkeypatch.setattr(source_validation, 'chat_picture', seen.around(source_validation.chat_picture))
    monkeypatch.setattr(profile_picture, '_pixels', seen.around(profile_picture._pixels))
    monkeypatch.setattr(profile_picture, '_bucket', lambda: SimpleNamespace(
        upsert=lambda row: SimpleNamespace(execute=lambda: None)))
    return seen


def test_uploads_take_turns_and_nobody_else_waits_for_them(opened):
    who, db = SimpleNamespace(workspace_id=new_id(), person_id=new_id()), FakeDb()

    async def go():
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(4))       # where the database calls run
        chat = [chat_pictures.upload(db, new_id(), new_id(), f'{n}.png', png((40 + n, 40))) for n in range(5)]
        own = [profile_picture.put_picture(Body(png((90 + n, 90))), who) for n in range(5)]
        uploads = asyncio.gather(*chat, *own)
        await asyncio.sleep(0.05)
        began = time.perf_counter()
        await asyncio.to_thread(lambda: None)                                        # somebody else's database call
        waited = time.perf_counter() - began
        return await uploads, waited

    got, waited = asyncio.run(go())
    assert [r['mime'] for r in got[:5]] == ['image/png'] * 5 and all(r.status_code == 200 for r in got[5:])
    assert opened.most <= 2, f'{opened.most} pictures were open at once'
    assert waited < 0.1, f'a database call waited {waited:.2f} s for pictures'


def test_a_file_that_is_no_picture_is_still_refused_with_its_reason(opened):
    for data, code in ((b'not a picture', 'type'), (b'\xff\xd8\xff' + b'0' * (13 * 1024 * 1024), 'too_large')):
        with pytest.raises(chat_pictures.Refused) as got:
            asyncio.run(chat_pictures.upload(FakeDb(), new_id(), new_id(), 'holiday.jpg', data))
        assert got.value.code == code
