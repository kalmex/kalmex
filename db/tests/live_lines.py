"""Helpers of the live line tests: a second backend process on the same database, a reader of one live
line that records every frame with its time, and the writes that make notes. Not a test file.

    second_backend(s)          the real backend in a process of its own (uvicorn, no lifespan), on the stack's database
    Line(url, person, ws)      GET /brain/v2/live in a thread: .frames [(monotonic time, frame)], .status, .close()
    settings_note(s, ws, ...)  a note written by a worker-bound client (a job's client bound to the business)
    event(c, person, ws, cid)  one approval.opened event in a chat, as the person (two notes for each reader)
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

import httpx
import psycopg

ROOT = Path(__file__).resolve().parents[2]
CRLF, LF = '\r\n', '\n'
BACKEND = ROOT / 'backend'


def db(s):
    return psycopg.connect(s.stack.dsn(), autocommit=True)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


class Process:
    def __init__(self, proc, port):
        self.proc, self.port, self.url = proc, port, f'http://127.0.0.1:{port}'

    def stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(15)
        except Exception:  # noqa: BLE001
            self.proc.kill()
            self.proc.wait(15)


def second_backend(s, extra: dict | None = None) -> Process:
    """The backend as a second process on the same PostgREST and database (lifespan off: no background loops; the live
    watcher and the access watch start with the first live line, as in any process)."""
    port = free_port()
    env = {**os.environ, **s.stack.backend_env(), 'PYTHONPATH': str(BACKEND), 'PYTHONUTF8': '1', **(extra or {})}
    proc = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'main:app', '--host', '127.0.0.1', '--port', str(port),
                             '--lifespan', 'off', '--log-level', 'warning'], cwd=str(BACKEND), env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise AssertionError('the second backend process ended at start')
        try:
            if httpx.get(f'http://127.0.0.1:{port}/health', timeout=2).status_code == 200:
                return Process(proc, port)
        except httpx.HTTPError:
            time.sleep(0.5)
    proc.kill()
    raise AssertionError('the second backend process did not start')


def parse_block(block: str):
    lines = [x for x in block.split('\n') if x]
    if not lines:
        return None
    if all(x.startswith(':') for x in lines):
        return {'type': 'keepalive'} if any('keepalive' in x for x in lines) else None
    data = '\n'.join(x[5:].lstrip() for x in lines if x.startswith('data:'))
    return json.loads(data) if data else None


class Line:
    """One live line read in a thread, as a tab reads it: every frame with the time it arrived. A plain HTTP/1.1
    socket, so close() ends a read that waits (shutting the socket down) at once, and 300 lines open in a moment."""

    def __init__(self, url: str, person, ws: str, after=None, headers: dict | None = None):
        from urllib.parse import urlencode, urlsplit
        self.url, self.person, self.ws = url, person, ws
        self.frames: list[tuple[float, dict]] = []
        self.status: int | None = None
        self.body = ''
        self.content_type = ''
        self.opened = time.monotonic()
        self.ended = threading.Event()
        self.error = None
        self.sock = None
        parts = urlsplit(url)
        query = '' if after is None else '?' + urlencode({'after': after})
        h = {'Host': parts.netloc, 'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws,
             'Accept': 'text/event-stream', 'Connection': 'close', **(headers or {})}
        head = [f'GET /brain/v2/live{query} HTTP/1.1'] + [f'{k}: {v}' for k, v in h.items()]
        self.request = (CRLF.join(head) + CRLF + CRLF).encode('latin-1')
        self.address = (parts.hostname, parts.port)
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        try:
            self.sock = socket.create_connection(self.address, timeout=30)
            self.sock.settimeout(None)
            self.sock.sendall(self.request)
            raw = b''
            end = (CRLF + CRLF).encode()
            while end not in raw:
                got = self.sock.recv(65536)
                if not got:
                    return
                raw += got
            head, rest = raw.split(end, 1)
            lines_ = head.decode('latin-1').split(CRLF)
            self.status = int(lines_[0].split()[1])
            headers = {k.strip().lower(): v.strip() for k, v in (x.split(':', 1) for x in lines_[1:] if ':' in x)}
            self.content_type = headers.get('content-type', '')
            chunked = 'chunked' in headers.get('transfer-encoding', '').lower()
            body = _Body(self.sock, rest, chunked)
            if self.status != 200:
                self.body = b''.join(body).decode('utf-8', 'replace')
                return
            buffer = ''
            for piece in body:
                buffer += piece.decode('utf-8', 'replace').replace(CRLF, LF)
                while LF + LF in buffer:
                    block, buffer = buffer.split(LF + LF, 1)
                    frame = parse_block(block)
                    if frame is not None:
                        self.frames.append((time.monotonic(), frame))
        except Exception as exc:  # noqa: BLE001 - closed by the test, or the server went away
            self.error = exc
        finally:
            self.ended.set()

    def types(self) -> list[str]:
        return [f['type'] for _, f in self.frames]

    def notes(self) -> list[dict]:
        return [f for _, f in self.frames if f['type'] == 'note']

    def first(self, kind: str):
        return next((f for _, f in self.frames if f['type'] == kind), None)

    def wait_for(self, test, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if test(self):
                return True
            if self.ended.is_set():
                return test(self)
            time.sleep(0.02)
        return test(self)

    def ready(self, seconds: float = 30) -> dict:
        assert self.wait_for(lambda x: x.first('ready') is not None or (x.status not in (None, 200)), seconds), \
            (self.status, self.body, self.error, self.frames)
        assert self.status == 200, (self.status, self.body)
        return self.first('ready')

    def close(self):
        sock = self.sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        self.thread.join(15)


class _Body:
    """The response body as it arrives: plain, or HTTP/1.1 chunks."""

    def __init__(self, sock, rest: bytes, chunked: bool):
        self.sock, self.buf, self.chunked = sock, rest, chunked

    def _more(self) -> bool:
        got = self.sock.recv(65536)
        if not got:
            return False
        self.buf += got
        return True

    def __iter__(self):
        crlf = CRLF.encode()
        if not self.chunked:
            if self.buf:
                yield self.buf
                self.buf = b''
            while self._more():
                yield self.buf
                self.buf = b''
            return
        while True:
            while crlf not in self.buf:
                if not self._more():
                    return
            size_line, self.buf = self.buf.split(crlf, 1)
            size = int(size_line.split(b';')[0].strip() or b'0', 16)
            if size == 0:
                return
            while len(self.buf) < size + 2:
                if not self._more():
                    return
            yield self.buf[:size]
            self.buf = self.buf[size + 2:]


@contextmanager
def lines(*items):
    try:
        yield items
    finally:
        for x in items:
            x.close()


def settings_note(s, ws: str, paused: bool) -> None:
    """A change of What Kalmex may do written by a worker-bound client: the service key bound to the business (a job's
    client, services/background/job_client.py). It writes one settings.permissions note for every member."""
    from services.background.job_client import WorkspaceBoundClient
    client = WorkspaceBoundClient(ws, s.stack.url, s.stack.service_key)
    client.table('kalmex_agent_settings').upsert({'paused': paused}, on_conflict='user_id').execute()


@contextmanager
def as_person(c, person, ws):
    with c.transaction():
        c.execute('set local role authenticated')
        c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(person.claims),))
        c.execute("select set_config('request.headers', %s, true)", (json.dumps({'x-kalmex-workspace': ws}),))
        yield c


def event(c, person, ws: str, cid: str, approval: str | None = None, work: str | None = None) -> None:
    """One approval.opened event in the chat, written by its author with their own rights (kalmex_request_event_v2): an
    actions.waiting note and a work.items note for each reader of the chat (blind work.items to admins who are not)."""
    data = {'approval_id': approval or str(uuid.uuid4()), 'work_item_id': work or str(uuid.uuid4())}
    with as_person(c, person, ws):
        c.execute('select public.kalmex_request_event_v2(%s, %s, null, %s, %s, %s)',
                  (ws, cid, 'approval.opened', json.dumps(data), str(uuid.uuid4())))


def mark(c, ws: str, person) -> int:
    got = c.execute('select seq from kalmex_private.live_marks where user_id = %s and person_id = %s',
                    (ws, person.user_id)).fetchone()
    return int(got[0]) if got else 0


def newest_note(c, ws: str, person) -> int:
    got = c.execute('select max(seq) from public.kalmex_live_notes where user_id = %s and person_id = %s',
                    (ws, person.user_id)).fetchone()
    return int(got[0] or 0)


def p95(values: list[float]) -> float:
    xs = sorted(values)
    return xs[min(len(xs) - 1, max(0, int(round(0.95 * len(xs) + 0.5)) - 1))]
