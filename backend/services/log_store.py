"""The backend's logs, kept in the EU.

Railway's own logs stay short-lived and their storage location is not stated (docs/SUBPROCESSORS.md), so
with KALMEX_LOG_STORE=on (the deploy sets it) the backend also writes its log lines into the table
kalmex_service_logs of the environment's own Supabase project (Frankfurt; migration
20261024130000_service_logs.sql):

- what: lines at KALMEX_LOG_STORE_LEVEL (default INFO) and above, from the backend's own loggers; never
  the request lines of uvicorn.access (addresses and paths of every request); every line has gone through
  the log redaction (voice_worker/log_security.py) and is cut to 4,000 characters;
- how: kept in memory and written in batches every few seconds by a background thread (never inside a
  request), with the service key in the reviewed job scope `job:service_logs`; a slow or failing database
  never slows or breaks the backend: lines wait (at most 5,000) and the oldest are dropped first;
- how long: lines older than KALMEX_LOG_RETENTION_DAYS (default 30) are deleted once an hour.
"""
from __future__ import annotations

import logging
import os
import socket
import threading
import time
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from services import db_retry
from services.background.backoff import Backoff

SKIP = ('uvicorn.access', 'httpx', 'httpcore', 'hpack', 'postgrest', 'services.log_store', 'urllib3')
LEVELS = {'DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'}


@contextmanager
def _job_scope():
    """The reviewed service-key scope of feature 1.2 for this background writer."""
    from services import supabase_client
    service_scope = getattr(supabase_client, 'service_scope', None)
    if service_scope is None:
        yield
        return
    with service_scope('job:service_logs'):
        yield


def _write_rows(rows: list[dict]):
    from services.supabase_client import get_supabase
    with _job_scope(), db_retry.within(0):
        get_supabase().table('kalmex_service_logs').insert(rows).execute()


def _delete_older(days: int):
    from services.supabase_client import get_supabase
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    with _job_scope(), db_retry.within(0):
        get_supabase().table('kalmex_service_logs').delete().lt('at', cutoff).execute()


class EuLogStore(logging.Handler):
    def __init__(self, level=logging.INFO, every: float = 5.0, batch: int = 200, capacity: int = 5000,
                 writer=_write_rows, cleaner=_delete_older, retention_days: int = 30, clock=time.monotonic):
        super().__init__(level)
        self.every, self.batch, self.writer, self.cleaner = every, batch, writer, cleaner
        self.retention_days, self.clock = retention_days, clock
        self.queue: deque = deque(maxlen=capacity)
        self.dropped = self.reported = 0
        self._retry = Backoff()
        self._retry_at = 0.0
        self._writing = threading.Lock()
        self.written = 0
        self.failures = 0
        # not "release": logging.Handler.release() frees the handler lock
        self.release_id = (os.getenv('GIT_SHA') or os.getenv('RAILWAY_GIT_COMMIT_SHA') or '')[:12]
        self.instance = (os.getenv('RAILWAY_REPLICA_ID') or socket.gethostname() or '')[:120]
        self.setFormatter(logging.Formatter('%(message)s'))
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._cleaned_at = 0.0
        # a new thread starts with an empty context: never inside a person's request
        self._thread = threading.Thread(target=self._run, name='kalmex-log-store', daemon=True)
        self._thread.start()

    def emit(self, record: logging.LogRecord):
        try:
            if record.name.startswith(SKIP) or (
                    record.name == 'kalmex.requests' and record.levelno < logging.WARNING
                    and getattr(record, 'routine_request', False)):
                return
            from voice_worker.log_security import redact
            text = redact(self.format(record))[:4000]
            with self.lock:
                self._append(record, text)
        except Exception:
            pass                         # a log line never breaks the code that logs it

    def _append(self, record, text):
        if len(self.queue) == self.queue.maxlen:
            self.dropped += 1
        self.queue.append({'at': datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
                           'level': record.levelname if record.levelname in LEVELS else 'INFO',
                           'logger': record.name[:200], 'message': text, 'release': self.release_id,
                           'instance': self.instance})
        if len(self.queue) >= self.batch:
            self._wake.set()

    def _failed(self):
        self.failures += 1
        self._retry_at = self.clock() + self._retry.failed(self.every)

    def flush_now(self) -> int:
        with self._writing:
            if self.clock() < self._retry_at:
                return 0
            with self.lock:
                rows = [self.queue.popleft() for _ in range(min(len(self.queue), self.batch))]
                dropped = self.dropped
            if not rows:
                return 0
            batch = rows
            if dropped > self.reported:
                notice = {**rows[0], 'level': 'WARNING', 'logger': 'services.log_store',
                          'message': f'Dropped {dropped - self.reported} older log lines'}
                batch = [notice, *rows]
            try:
                self.writer(batch)
            except Exception:
                self._failed()
                # New arrivals during the write are newer than every row in this batch.
                with self.lock:
                    keep = min(len(rows), self.queue.maxlen - len(self.queue))
                    self.dropped += len(rows) - keep
                    self.queue.extendleft(reversed(rows[len(rows) - keep:]))
                return 0
            self.reported = dropped
            self.written += len(batch)
            self._retry.reset()
            return len(batch)

    def _run(self):
        while not self._stop.is_set():
            delay = self._retry_at - self.clock()
            if delay > 0:
                # A full queue cannot defeat a database cooldown.
                if self._stop.wait(delay):
                    break
            else:
                self._wake.wait(self.every)
            self._wake.clear()
            while self.queue and self.flush_now():
                pass
            if self.clock() >= self._retry_at and self.clock() - self._cleaned_at > 3600:
                try:
                    self.cleaner(self.retention_days)
                except Exception:
                    self._failed()
                else:
                    self._cleaned_at = self.clock()
                    self._retry.reset()

    def close(self):
        self._stop.set()
        self._wake.set()
        super().close()


_installed: EuLogStore | None = None


def install() -> EuLogStore | None:
    """Attach the EU log store to the root logger when KALMEX_LOG_STORE is on (the deploy sets it)."""
    global _installed
    if _installed is not None or (os.getenv('KALMEX_LOG_STORE') or '').strip().lower() not in ('on', '1', 'true'):
        return _installed
    level = getattr(logging, (os.getenv('KALMEX_LOG_STORE_LEVEL') or 'INFO').upper(), logging.INFO)
    try:
        days = max(1, int(os.getenv('KALMEX_LOG_RETENTION_DAYS') or 30))
    except ValueError:
        days = 30
    _installed = EuLogStore(level=level, retention_days=days)
    logging.getLogger().addHandler(_installed)
    return _installed
