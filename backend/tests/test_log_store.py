"""The backend's logs kept in the EU (feature 1.10, services/log_store.py): redacted, batched, never the
request lines, never in the way of the code that logs, bounded when the database is down."""
import logging
import os
import time

import pytest

from services import log_store
from services.log_store import EuLogStore


def make(writer, **kw):
    h = EuLogStore(writer=writer, cleaner=lambda days: None, every=0.05, batch=kw.pop('batch', 3), **kw)
    return h


def record(name, level, msg):
    return logging.LogRecord(name, level, __file__, 1, msg, None, None)


def wait_for(cond, seconds=3):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_lines_are_redacted_batched_and_request_lines_stay_out():
    got = []
    h = make(lambda rows: got.extend(rows))
    try:
        h.emit(record('services.leads', logging.WARNING, 'call failed with Authorization: Bearer abc.def.ghi'))
        h.emit(record('uvicorn.access', logging.INFO, '1.2.3.4 - "GET /leads HTTP/1.1" 200'))
        h.emit(record('main', logging.ERROR, 'x' * 9000))
        assert wait_for(lambda: len(got) == 2)
        assert got[0]['level'] == 'WARNING' and got[0]['logger'] == 'services.leads'
        assert 'abc.def.ghi' not in got[0]['message']
        assert len(got[1]['message']) == 4000
        assert not any(r['logger'] == 'uvicorn.access' for r in got)
    finally:
        h.close()


def test_a_down_database_never_slows_the_backend_and_the_queue_stays_bounded():
    import threading
    calls, hanging = {'n': 0}, threading.Event()

    def down(rows):                      # a database that hangs for up to 10 s, then fails
        calls['n'] += 1
        hanging.wait(10)
        raise ConnectionError('database down')
    h = make(down, capacity=50, batch=10)
    try:
        h.emit(record('main', logging.WARNING, 'first'))
        assert wait_for(lambda: calls['n'] >= 1)                 # the writer is stuck in the database
        t0 = time.perf_counter()
        for i in range(500):
            h.emit(record('main', logging.WARNING, f'line {i}'))
        assert time.perf_counter() - t0 < 2                      # logging never waits for the database
        assert len(h.queue) == 50 and h.dropped >= 450           # bounded: the oldest lines fall off
        hanging.set()
        assert wait_for(lambda: h.failures >= 1)
    finally:
        hanging.set()
        h.close()


def test_lines_wait_and_are_written_when_the_database_is_back():
    state = {'up': False, 'rows': []}

    def flaky(rows):
        if not state['up']:
            raise ConnectionError('not yet')
        state['rows'].extend(rows)
    h = make(flaky, batch=2)
    try:
        for i in range(4):
            h.emit(record('main', logging.ERROR, f'line {i}'))
        time.sleep(0.2)
        assert state['rows'] == []
        state['up'] = True
        assert wait_for(lambda: len(state['rows']) == 4)
        assert [r['message'] for r in state['rows']] == [f'line {i}' for i in range(4)]
    finally:
        h.close()


def test_logging_through_the_handler_from_many_threads_never_blocks():
    """The real logging path (Handler.handle takes and frees the handler's lock), from several threads:
    a handler that never frees its lock makes the next line from another thread wait forever."""
    import threading
    got = []
    h = make(lambda rows: got.extend(rows), batch=50)
    log = logging.getLogger('services.rehearsal_threads')
    log.addHandler(h)
    log.setLevel(logging.INFO)
    log.propagate = False
    try:
        workers = [threading.Thread(target=lambda n=n: [log.info('thread %s line %s', n, i) for i in range(25)],
                                    daemon=True) for n in range(8)]
        for w in workers:
            w.start()
        for w in workers:
            w.join(timeout=5)
        assert not any(w.is_alive() for w in workers), 'a log line blocked'
        assert wait_for(lambda: len(got) == 200)
        assert got[0]['release'] == h.release_id
    finally:
        log.removeHandler(h)
        h.close()


def test_off_unless_the_deploy_switches_it_on(monkeypatch):
    monkeypatch.delenv('KALMEX_LOG_STORE', raising=False)
    monkeypatch.setattr(log_store, '_installed', None)
    assert log_store.install() is None
    assert not any(isinstance(h, EuLogStore) for h in logging.getLogger().handlers)


def test_overflow_during_failed_batch_keeps_newest_and_reports_once():
    import threading
    started, release = threading.Event(), threading.Event()
    calls = []

    def write(rows):
        calls.append(rows)
        if len(calls) == 1:
            started.set()
            release.wait(3)
            raise ConnectionError()

    h = EuLogStore(every=0.15, batch=3, capacity=4, writer=write, cleaner=lambda _: None)
    try:
        for i in range(3):
            h.emit(record('main', logging.INFO, str(i)))
        assert started.wait(2)
        for i in range(3, 6):
            h.emit(record('main', logging.INFO, str(i)))
        release.set()
        assert wait_for(lambda: h.failures == 1)
        assert h.dropped == 2
        h.emit(record('main', logging.INFO, '6'))
        time.sleep(0.08)
        assert len(calls) == 1
        assert wait_for(lambda: h.written == 5)
        assert [row['message'] for batch in calls[1:] for row in batch] == [
            'Dropped 3 older log lines', '3', '4', '5', '6']
    finally:
        release.set()
        h.close()


def test_request_copy_keeps_actions_and_errors_only(monkeypatch):
    from services.logs import RequestIdMiddleware

    rows = []
    h = make(rows.extend, batch=20)
    logger = logging.getLogger('kalmex.requests')
    monkeypatch.setattr(logger, 'handlers', [h])
    monkeypatch.setattr(logger, 'level', logging.INFO)
    try:
        for method, code in [('GET', 200), ('HEAD', 204), ('GET', 403), ('GET', 500), ('POST', 201)]:
            RequestIdMiddleware._line({'type': 'http', 'path': '/test', 'method': method}, 'test', code, 0)
        h.flush_now()
        assert [r['message'].split()[2] for r in rows] == ['403', '500', '201']
    finally:
        h.close()
