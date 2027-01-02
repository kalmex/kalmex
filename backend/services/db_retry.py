"""The one rule for a slow database: no answer in time is not a refusal.

"No answer in time" read as "refused" would lose work: a read is not asked again, and a write that may have landed counts as
lost. And how long one may wait depends on who asks: a click must not wait as long as a job does.

The rule lives here, in the transport under every database client (the person's, the service key's and the job's):
`http_client()` builds the one httpx client they all share, and `RetryTransport` is the only place that asks again.

  - A read is asked again when the way broke (a timeout, a lost connection) or the data API's gateway answered 502, 503
    or 504. A read is a GET or HEAD, or a call of a database function the database itself marks stable or immutable
    (`db_read_functions.json`, generated from the migrated database by db/tools/read_functions.py: never written by hand).
  - A write is asked again only inside `repeatable()`: its caller says that the write names its own id, so asking twice
    writes once (the ledger calls of the chat, the record's writes with their ids). One that never left
    (connection refused, no connection in the pool) is asked again whatever it is: nothing was sent.
  - A statement that the busy database ended itself (GAVE_UP: its time was over, a lock, a deadlock) comes as a 500 with
    its code. Nothing of it was kept, and a patient caller asks again: a read, and a write inside `repeatable()`.
  - Any other answer is a refusal, what the database said (a PostgREST error with its code): never asked again, whoever
    asked.
  - How long one may wait is decided by the caller's kind, named at the one entry that starts it (`caller(kind)`):
        request  a web request: one end for all its database calls together (REQUEST_SECONDS, set once by the auth gate)
        page     a page read of a web request: a shorter one (PAGE_SECONDS)
        writer   the answer writer of a chat (WRITER_SECONDS): asked again until its end
        patient  work that waits rather than is lost (PATIENCE_SECONDS), such as the settlement of a paid call: a database
                 that is away is asked again until it is back
        short    a call with no kind (SHORT_SECONDS)
    An entry replaces what an outer one set (a task started by a request is not held to the request's end); a block
    inside another never lengthens it (`within`). A call made on the event loop's own thread is never patient: the loop
    is never held by a database call that waits.
  - The data API client's own retries (postgrest-py asks a read again on 503 with its own sleeps) are switched off here:
    this is the only layer that asks again.

After the retries the first error goes on unchanged; `is_away(exc)` says whether it is one of "no answer".
"""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import json
import logging
import os
import random
import threading
import time
from pathlib import Path

import httpx

logger = logging.getLogger(__name__)

RETRIES = 3                                   # a read of an ordinary caller is asked again at most 3 times (4 asks)
BACKOFF = (0.25, 0.5, 1.0)                    # seconds before the 1st, 2nd and 3rd ask again
PATIENT_BACKOFF = (0.5, 1.0, 2.0, 4.0, 5.0)   # the pauses of a patient caller; the last one repeats
AWAY_STATUS = (502, 503, 504)                 # the gateway's own "no answer" pages
GAVE_UP = ('57014', '55P03', '40P01', '40001')     # its time was over, a lock was not free, a deadlock, "changed, retry"
ASK_SECONDS = 20.0                            # one ask's read limit (the clients' timeout)
SHORT_SECONDS = 4.0                           # a call with no kind
PAGE_SECONDS = 10.0                           # a page read of a web request
REQUEST_SECONDS = 20.0                        # a web request, all its database calls together
WRITER_SECONDS = 45.0                         # the answer writer of a chat (the screen asks again after it)
LINES = 3                                     # database calls this process has under way at once (see _Lines)
LOST_SECONDS = 20.0                           # a call that got no answer in time still holds its line this long
LINE_WAIT_SECONDS = 5.0                       # the longest wait for a free line, then "never sent" (asked again)
MIN_ASK_SECONDS = 2.0                         # an ask made after the caller's end still gets this long to answer


def _patience() -> float:
    try:
        return max(1.0, float(os.getenv('KALMEX_DB_AWAY_SECONDS', '300')))
    except ValueError:
        return 300.0


PATIENCE_SECONDS = _patience()                # how long patient work waits for the database before it gives up

SECONDS = {'short': SHORT_SECONDS, 'page': PAGE_SECONDS, 'request': REQUEST_SECONDS, 'writer': WRITER_SECONDS,
           'patient': PATIENCE_SECONDS}
_PATIENT_KINDS = ('writer', 'patient')        # asked again until the end, not for a count

# the request never left: asking again cannot write twice, for any method
_NEVER_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)

_END: contextvars.ContextVar[float | None] = contextvars.ContextVar('kalmex_db_end', default=None)
_KIND: contextvars.ContextVar[str] = contextvars.ContextVar('kalmex_db_kind', default='short')
_REPEATABLE: contextvars.ContextVar['Asked | None'] = contextvars.ContextVar('kalmex_db_repeatable', default=None)


class Asked:
    """What happened to one repeatable write: `lost` is True once an ask of it ended without an answer (it may have
    landed). A refusal that follows such an ask can mean that the row already holds our value."""

    def __init__(self):
        self.lost = False
        self.asks = 0


@contextlib.contextmanager
def caller(kind: str, seconds: float | None = None):
    """The one entry of a caller kind (see the module's list): what the calls inside may wait is decided by `kind`, and
    its end is `seconds` (the kind's own when none is given) from now for all of them together. A long-lived caller (a
    settlement, a chat's writer) has no end for the whole: each of its calls has its own, by its kind. It replaces
    what an outer entry set."""
    if kind not in SECONDS:
        raise ValueError(f'unknown caller kind {kind!r}')
    if seconds is None and kind in _PATIENT_KINDS:
        end = None                                 # a long-lived caller (a work, a writer): each call has its own end
    else:
        end = time.monotonic() + max(0.0, float(SECONDS[kind] if seconds is None else seconds))
    t1, t2 = _KIND.set(kind), _END.set(end)
    try:
        yield
    finally:
        _END.reset(t2)
        _KIND.reset(t1)


def each_call_on_its_own() -> None:
    """A long-lived stream (server-sent events, a socket) makes many database calls over minutes: no end for the whole,
    each call gets its own page-sized end. Called once at the top of the stream's own task; it changes only that task's
    context, which ends with the stream."""
    _KIND.set('page')
    _END.set(None)


@contextlib.contextmanager
def within(seconds: float):
    """The calls made inside this block are asked again only until `seconds` from now; a block inside another never
    lengthens it (the smaller end wins)."""
    end = time.monotonic() + max(0.0, float(seconds))
    outer = _END.get()
    token = _END.set(end if outer is None or end < outer else outer)
    try:
        yield
    finally:
        _END.reset(token)


@contextlib.contextmanager
def patient(seconds: float | None = None):
    """Work that waits rather than is lost: its calls are asked again until `seconds` have passed,
    not for a count. Never past an end an outer `within` set."""
    t1 = _KIND.set('patient')
    try:
        with within(PATIENCE_SECONDS if seconds is None else seconds):
            yield
    finally:
        _KIND.reset(t1)


@contextlib.contextmanager
def repeatable():
    """The write inside names its own id, so asking twice writes once: it may be asked again after a lost answer.
    Yields what happened to it (`Asked`)."""
    asked = Asked()
    token = _REPEATABLE.set(asked)
    try:
        yield asked
    finally:
        _REPEATABLE.reset(token)


def kind() -> str:
    """The caller kind in force for the calls made here (on the loop's own thread never a patient one)."""
    k = _KIND.get()
    if k in _PATIENT_KINDS and _on_loop_thread():
        return 'short'
    return k


def _on_loop_thread() -> bool:
    try:
        asyncio.get_running_loop()
        return True
    except RuntimeError:
        return False


def remaining() -> float | None:
    """Seconds left of the caller's end, or None when the caller has no end for all its calls together."""
    end = _END.get()
    return None if end is None else end - time.monotonic()


def is_away(exc: BaseException | None) -> bool:
    """Whether this error is "no answer in time" (a timeout, a lost connection, a gateway page) and not something the
    database said."""
    if exc is None:
        return False
    if isinstance(exc, (httpx.TransportError, httpx.TimeoutException)):
        return True
    code = str(getattr(exc, 'code', '') or '')
    if code.isdigit() and int(code) in AWAY_STATUS:
        return True
    return type(exc).__name__ == 'WriteNotLanded'


def _pause(n: int, k: str) -> float:
    table = PATIENT_BACKOFF if k in _PATIENT_KINDS else BACKOFF
    base = table[min(n, len(table) - 1)]
    return base * (0.75 + random.random() * 0.5)


def ask(send, *, read: bool, away=lambda result: False, close=lambda result: None):
    """The one loop of the rule: `send()` makes one ask and returns its result or raises. A timeout or a lost connection
    (`is_away`), or a result that `away` calls a gateway's "no answer", is asked again: a read always, a write only inside
    `repeatable()`, one that never left whatever it is; for an ordinary caller at most `RETRIES` times, for a patient one
    until its end, and never past the caller's end. The transport below and the test doubles of a database client both ask
    through here, so there is one loop."""
    scope = _REPEATABLE.get()
    k = kind()
    end = _END.get()
    if end is None or (k != _KIND.get() and k == 'short'):
        end = time.monotonic() + SECONDS[k]          # no end for the whole (or a patient one on the loop): its own
    n = 0
    while True:
        if scope is not None:
            scope.asks += 1
        try:
            result = send()
        except Exception as exc:  # noqa: BLE001 - classified below; anything but "no answer" goes on unchanged
            if isinstance(exc, _NEVER_SENT):
                lost = False
            elif is_away(exc):
                lost = True
            else:
                raise
            error = exc
        else:
            if not away(result):
                return result
            lost, error = True, None
        pause = _pause(n, k)
        again = (time.monotonic() + pause < end) and (k in _PATIENT_KINDS or n < RETRIES)
        if not (read or scope is not None or not lost) or not again:
            if error is None:
                return result                          # the gateway's page, as it was
            if n:
                logger.warning('the database did not answer after %d more asks (%s)', n, type(error).__name__)
            raise error
        if error is None:
            close(result)
        if scope is not None and lost:
            scope.lost = True
        logger.info('a database call is asked again (%s, ask %d)', type(error).__name__ if error else 'a gateway page', n + 2)
        time.sleep(pause)
        n += 1


# ------------------------------------------------------------------ the read functions (generated)

_READS_FILE = Path(__file__).with_name('db_read_functions.json')
_reads: frozenset | None = None


def read_functions() -> frozenset:
    """The database functions the database itself marks stable or immutable (they cannot write): asked again like a read.
    Generated from the migrated database by `python -m db.tools.read_functions`; a database test regenerates it and fails
    when this file is stale."""
    global _reads
    if _reads is None:
        try:
            _reads = frozenset(json.loads(_READS_FILE.read_text(encoding='utf-8'))['functions'])
        except (OSError, ValueError, KeyError):
            logger.error('db_read_functions.json is missing or unreadable: no function is asked again as a read')
            _reads = frozenset()
    return _reads


def _is_read(request: httpx.Request) -> bool:
    if request.method in ('GET', 'HEAD'):
        return True
    if request.method == 'POST':
        path = request.url.path
        at = path.rfind('/rpc/')
        return at >= 0 and path[at + len('/rpc/'):] in read_functions()
    return False


class _Lines:
    """How many database calls of this process are under way at once, over all its clients together.

    The data API opens one database session per call under way, up to its pool, and each session holds its own copy of
    the plans of our functions. Opening the home screen asked for ten at once: on a small database computer (measured:
    426 MB) that pushed the memory to disk and every call then waited 10 to 60 seconds. A call takes milliseconds, so a
    short line is served faster than ten at once. `KALMEX_DB_LINES` sets another number for a larger computer.

    A call whose answer did not come in time is over for us, not for the database: its session goes on with it.
    While the memory of the sessions came back from the disk, every ask again woke one more of them, up to all ten,
    for a minute and more. So the line of such a call stays taken for `LOST_SECONDS`; one line always stays in use."""

    def __init__(self):
        self._free, self._lock, self._count, self._held = None, threading.Lock(), 0, 0

    def _hold(self, gate: threading.BoundedSemaphore) -> bool:
        with self._lock:
            if self._held >= self._count - 1:
                return False
            self._held += 1

        def free():
            with self._lock:
                self._held -= 1
            gate.release()
        timer = threading.Timer(LOST_SECONDS, free)
        timer.daemon = True
        timer.start()
        return True

    def _gate(self) -> threading.BoundedSemaphore:
        with self._lock:
            if self._free is None:
                try:
                    count = int(os.getenv('KALMEX_DB_LINES') or LINES)
                except ValueError:
                    count = LINES
                self._count = max(1, count)
                self._free = threading.BoundedSemaphore(self._count)
            return self._free

    @contextlib.contextmanager
    def one(self, request: httpx.Request):
        gate = self._gate()
        if not gate.acquire(timeout=LINE_WAIT_SECONDS):
            raise httpx.PoolTimeout('no free database line', request=request)
        held = False
        try:
            yield
        except httpx.ReadTimeout:
            held = self._hold(gate)
            raise
        finally:
            if not held:
                gate.release()


_lines = _Lines()


def _gave_up(response: httpx.Response, read: bool) -> bool:
    if response.status_code != 500 or not (read or _REPEATABLE.get()) or kind() not in _PATIENT_KINDS:
        return False
    try:
        return json.loads(response.read()).get('code') in GAVE_UP
    except (ValueError, AttributeError):             # a page, not the data API's answer
        return False


class RetryTransport(httpx.BaseTransport):
    """The rule, as a transport: every database client sends through it."""

    def __init__(self, inner: httpx.BaseTransport):
        self._inner = inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        base, read = dict(request.extensions.get('timeout') or {}), _is_read(request)

        def send():
            with _lines.one(request):
                # one end for all of a caller's calls together: an ask gets what is left of it (at least MIN_ASK_SECONDS)
                left = remaining()
                if left is not None and base:
                    limit = max(MIN_ASK_SECONDS, left)
                    request.extensions['timeout'] = {**base, 'read': min(base.get('read') or limit, limit),
                                                     'write': min(base.get('write') or limit, limit)}
                response = self._inner.handle_request(request)
                return response, response.status_code in AWAY_STATUS or _gave_up(response, read)
        return ask(send, read=read, away=lambda got: got[1], close=lambda got: got[0].close())[0]

    def close(self) -> None:
        self._inner.close()


def _library_retries_off() -> None:
    """postgrest-py asks a GET again on 503 or 520 with its own sleeps (1, 2, 4 s), on top of this rule: 16 asks for one
    read. Only this layer asks again."""
    try:
        from postgrest.base_request_builder import RequestConfig
    except ImportError:                              # no data API client in this process: nothing to switch off
        return
    RequestConfig.should_retry = lambda self, response, attempt_count: False


_library_retries_off()


def http_client(*, max_connections: int = 40, max_keepalive: int = 20, keepalive_expiry: float = 5.0) -> httpx.Client:
    """The one HTTP client of a database client: HTTP/1.1, the shared limits, and the rule underneath. The rule wraps
    the client's own transports (and the proxy mounts the environment names), so the client keeps every httpx default;
    a test (test_db_retry.py) fails if a httpx release moves them."""
    client = httpx.Client(http2=False, timeout=httpx.Timeout(ASK_SECONDS, connect=5.0, pool=5.0),
                          limits=httpx.Limits(max_connections=max_connections, max_keepalive_connections=max_keepalive,
                                              keepalive_expiry=keepalive_expiry),
                          follow_redirects=True)
    client._transport = RetryTransport(client._transport)
    for pattern, transport in list(client._mounts.items()):
        if transport is not None:
            client._mounts[pattern] = RetryTransport(transport)
    return client
