"""Local hints wake durable workers; the database remains the job and claim authority.

A generation counter prevents a save between the empty read and sleep from being lost.
Timeouts still discover work created by other processes or before a restart.
"""
import asyncio
import threading


class Wakeup:
    def __init__(self):
        self._lock = threading.Lock()
        self._version = 0
        self._waiters = set()

    def version(self):
        with self._lock:
            return self._version

    def notify(self):
        with self._lock:
            self._version += 1
            waiters = list(self._waiters)
        for loop, event in waiters:
            try:
                loop.call_soon_threadsafe(event.set)
            except RuntimeError:
                pass  # A closing worker will discover persisted work after restart.

    async def wait(self, observed, timeout):
        pair = (asyncio.get_running_loop(), asyncio.Event())
        with self._lock:
            if self._version != observed:
                return
            self._waiters.add(pair)
        try:
            await asyncio.wait_for(pair[1].wait(), timeout=timeout)
        except TimeoutError:
            pass
        finally:
            with self._lock:
                self._waiters.discard(pair)


jobs = Wakeup()
email = Wakeup()
agent_events = Wakeup()
