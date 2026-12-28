"""Structured logs and error tracking.

Every log line of the web server and the job worker is one JSON object with, at least:

    {"time": "2026-10-25T09:14:03.120Z", "level": "INFO", "logger": "kalmex.worker", "msg": "...",
     "process": "web", "workspace": "<business id or null>", "person": "<account id or null>",
     "request_id": "<id of the HTTP request, or job:<job id> inside a background job>"}

written to standard output (what the host keeps) and, unless KALMEX_LOG_DIR is "-", to a local file
(KALMEX_LOG_DIR, default ./logs) that rotates at 20 MB, five files kept. Every text goes through the
log redactor (keys, tokens, signed URLs) and every e-mail address is replaced by "[email]".

    from services.logs import configure
    configure(process='web')                     # once, at start-up
    tools/logs/search.py --workspace <id> --since 1h          # everything one business did

Errors (level ERROR and above) are also tracked: the local log is enough on a self-hosted Core 0 with no
paid service; when KALMEX_ERROR_DSN (or SENTRY_DSN) is set, each error is also sent to that
Sentry-compatible collector (Sentry, GlitchTip or any server speaking the Sentry envelope protocol) by a
background thread, with the business, the person and the request id as tags and no local variables.
"""
from __future__ import annotations

import json
import logging
import logging.handlers
import os
import queue
import re
import secrets
import threading
import time
import traceback
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

EMAIL = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
# a machine's own folders can hold a person's name (a user folder, a home folder): never in a log line
LOCAL_PATH = re.compile(r'(?:\b[A-Za-z]:[\\/]|(?<![\w.])/(?:home|Users|root|tmp|var|opt|app)/)[^\s\'"<>|,;]*')
REQUEST_ID_SHAPE = re.compile(r'^[A-Za-z0-9._:-]{8,80}$')
_request_id: ContextVar[str | None] = ContextVar('kalmex_request_id', default=None)
_process = {'name': 'web'}
_configured = {'done': False}


# ------------------------------------------------------------------ what every line carries

def clean(text) -> str:
    from voice_worker.log_security import redact
    return LOCAL_PATH.sub('[path]', EMAIL.sub('[email]', redact(text)))


def request_id() -> str | None:
    rid = _request_id.get()
    if rid:
        return rid
    try:
        from services.background.context import current_job
        job = current_job()
        return f"job:{job['id']}" if job else None
    except Exception:
        return None


def set_request_id(value: str | None):
    return _request_id.set(value)


def reset_request_id(token):
    _request_id.reset(token)


def new_request_id(offered: str | None = None) -> str:
    offered = (offered or '').strip()
    return offered if REQUEST_ID_SHAPE.match(offered) else uuid.uuid4().hex


def context_fields() -> dict:
    out = {'workspace': None, 'person': None, 'request_id': request_id()}
    try:
        from services.tenancy import current_workspace
        ctx = current_workspace()
        if ctx is not None:
            out['workspace'] = ctx.workspace_id
            out['person'] = ctx.person_id
        if out['workspace'] is None:
            from services.supabase_client import bound_workspace
            out['workspace'] = bound_workspace()
    except Exception:
        pass
    return out


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        try:
            fields = getattr(record, 'kalmex_context', None) or context_fields()
            line = {
                'time': datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(timespec='milliseconds')
                        .replace('+00:00', 'Z'),
                'level': record.levelname, 'logger': record.name, 'msg': clean(record.getMessage())[:4000],
                'process': _process['name'], **fields,
            }
            if record.exc_info and record.exc_info[0] is not None:
                line['error'] = {'type': record.exc_info[0].__name__,
                                 'message': clean(record.exc_info[1])[:1000],
                                 'where': _frames(record.exc_info[2])}
            return json.dumps(line, ensure_ascii=False, default=str)
        except Exception:
            return json.dumps({'time': datetime.now(timezone.utc).isoformat(), 'level': 'ERROR',
                               'msg': '[log omitted: formatting failed]', 'process': _process['name'],
                               'workspace': None, 'person': None, 'request_id': None})


def _frames(tb) -> list[str]:
    """file:line function of the innermost frames, relative to the backend folder (no local values)."""
    root = str(Path(__file__).resolve().parents[1])
    out = []
    for f in traceback.extract_tb(tb)[-8:]:
        name = f.filename.replace('\\', '/')
        rel = name[len(root.replace('\\', '/')) + 1:] if name.startswith(root.replace('\\', '/')) else name.rsplit('/', 1)[-1]
        out.append(f'{rel}:{f.lineno} {f.name}')
    return out


class _ContextFilter(logging.Filter):
    """Capture the context once, when the record is made (a handler on another thread sees none)."""

    def filter(self, record):
        if not hasattr(record, 'kalmex_context'):
            record.kalmex_context = context_fields()
        return True


# ------------------------------------------------------------------ the Sentry-compatible sender

class ErrorTracker(logging.Handler):
    """Sends ERROR records to a Sentry-compatible collector (KALMEX_ERROR_DSN). Never blocks the caller:
    a bounded queue and one sender thread; at most MAX_PER_MINUTE events a minute."""
    MAX_PER_MINUTE = 60

    def __init__(self, dsn: str):
        super().__init__(level=logging.ERROR)
        u = urlparse(dsn)
        project = u.path.strip('/').split('/')[-1]
        if not (u.scheme in ('http', 'https') and u.username and project):
            raise ValueError('the error DSN must look like https://<key>@<host>/<project>')
        port = f':{u.port}' if u.port else ''
        self.url = f'{u.scheme}://{u.hostname}{port}/api/{project}/envelope/'
        self.auth = f'Sentry sentry_version=7, sentry_key={u.username}, sentry_client=kalmex/1.0'
        self.queue: queue.Queue = queue.Queue(maxsize=500)
        self.sent: list[float] = []
        self.thread = threading.Thread(target=self._send_forever, name='kalmex-error-tracker', daemon=True)
        self.thread.start()

    def emit(self, record):
        try:
            if record.name.startswith(('services.logs', 'httpx', 'httpcore')):
                return
            self.queue.put_nowait(self.event(record))
        except queue.Full:
            pass
        except Exception:
            pass

    def event(self, record) -> dict:
        ctx = getattr(record, 'kalmex_context', None) or context_fields()
        from services.health import version
        ev = {'event_id': secrets.token_hex(16), 'timestamp': record.created, 'platform': 'python',
              'level': 'fatal' if record.levelno >= logging.CRITICAL else 'error', 'logger': record.name,
              'release': version(), 'environment': os.getenv('KALMEX_ENVIRONMENT') or 'production',
              'server_name': _process['name'],
              'message': {'formatted': clean(record.getMessage())[:2000]},
              'tags': {'workspace': ctx.get('workspace') or 'none', 'request_id': ctx.get('request_id') or 'none',
                       'process': _process['name']}}
        if ctx.get('person'):
            ev['user'] = {'id': ctx['person']}
        if record.exc_info and record.exc_info[0] is not None:
            frames = [{'filename': w.split(':')[0], 'lineno': int(w.split(':')[1].split(' ')[0]),
                       'function': w.split(' ', 1)[1] if ' ' in w else '', 'in_app': True}
                      for w in _frames(record.exc_info[2])]
            ev['exception'] = {'values': [{'type': record.exc_info[0].__name__,
                                           'value': clean(record.exc_info[1])[:1000],
                                           'stacktrace': {'frames': frames}}]}
        return ev

    def _send_forever(self):
        import httpx
        client = httpx.Client(timeout=10)
        while True:
            ev = self.queue.get()
            now = time.time()
            self.sent = [t for t in self.sent if now - t < 60]
            if len(self.sent) >= self.MAX_PER_MINUTE:
                continue
            self.sent.append(now)
            body = '\n'.join([json.dumps({'event_id': ev['event_id'], 'sent_at': datetime.now(timezone.utc).isoformat()}),
                              json.dumps({'type': 'event'}), json.dumps(ev, default=str)]) + '\n'
            try:
                client.post(self.url, content=body.encode(), headers={
                    'X-Sentry-Auth': self.auth, 'Content-Type': 'application/x-sentry-envelope'})
            except Exception:
                pass                    # the local log still has it


# ------------------------------------------------------------------ set-up

def log_dir() -> Path | None:
    raw = os.getenv('KALMEX_LOG_DIR', '').strip()
    if raw == '-':
        return None
    return Path(raw) if raw else Path.cwd() / 'logs'


ID_IN_PATH = re.compile(r'/(?:[0-9a-fA-F-]{8,}|\d+)(?=/|$)')

# handlers of other features that configure() keeps: the in-process error ring and S05's EU copy of the
# logs (services/log_store.py)
KEEP_HANDLERS = ('_Ring', 'EuLogStore')


class EuCopyFormatter(logging.Formatter):
    """The line of S05's EU copy (kalmex_service_logs.message): the message as before, then the business,
    person and request or job id, so one search of that table also answers what one business did:
    message like '%workspace=<id>%' and at > now() - interval '1 hour'."""

    def __init__(self):
        super().__init__('%(message)s')

    def format(self, record: logging.LogRecord) -> str:
        text = clean(super().format(record))
        try:
            fields = getattr(record, 'kalmex_context', None) or context_fields()
            tail = ' '.join(f'{k}={v}' for k, v in fields.items() if v)
        except Exception:
            tail = ''
        return f'{text} [{tail}]' if tail else text


def keep_eu_copy():
    """Switch on S05's EU copy of the logs (when KALMEX_LOG_STORE is on) with the same business, person
    and request id as the JSON lines. Called by main.py and worker.py after configure()."""
    try:
        from services import log_store
        handler = log_store.install()
    except Exception:
        return None
    if handler is not None and not getattr(handler, '_kalmex_context', False):
        handler.addFilter(_ContextFilter())
        handler.setFormatter(EuCopyFormatter())
        handler._kalmex_context = True
    return handler


def configure(process: str = 'web', level: int = logging.INFO, *, force: bool = False):
    """JSON lines to standard output and the local file, and the error tracker when a DSN is set."""
    if _configured['done'] and not force:
        return
    _process['name'] = process
    root = logging.getLogger()
    root.setLevel(level)
    for h in list(root.handlers):
        if getattr(h, '_kalmex', False):
            root.removeHandler(h)
    formatter, context = JsonFormatter(), _ContextFilter()
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    folder = log_dir()
    if folder is not None:
        try:
            folder.mkdir(parents=True, exist_ok=True)
            handlers.append(logging.handlers.RotatingFileHandler(
                folder / f'kalmex-{process}.jsonl', maxBytes=20 * 1024 * 1024, backupCount=5, encoding='utf-8'))
        except OSError:
            pass
    dsn = (os.getenv('KALMEX_ERROR_DSN') or os.getenv('SENTRY_DSN') or '').strip()
    if dsn:
        try:
            handlers.append(ErrorTracker(dsn))
        except Exception as exc:  # noqa: BLE001 - a wrong DSN must not stop the server
            logging.getLogger('services.logs').warning('error tracking off: %s', exc)
    for h in handlers:
        h._kalmex = True
        h.addFilter(context)
        if not isinstance(h, ErrorTracker):
            h.setFormatter(formatter)
        root.addHandler(h)
    # handlers added by uvicorn or basicConfig before us would print the same line twice, unredacted
    for h in list(root.handlers):
        if not getattr(h, '_kalmex', False) and not h.__class__.__name__.startswith(KEEP_HANDLERS):
            root.removeHandler(h)
    for name in ('uvicorn', 'uvicorn.error', 'uvicorn.access'):
        lg = logging.getLogger(name)
        lg.handlers = []
        lg.propagate = True
    logging.getLogger('uvicorn.access').setLevel(logging.WARNING)   # kalmex.requests has the request lines
    logging.getLogger('httpx').setLevel(logging.WARNING)
    logging.getLogger('httpcore').setLevel(logging.WARNING)
    _configured['done'] = True


# ------------------------------------------------------------------ the request id on every request

class RequestIdMiddleware:
    """Outermost: every HTTP request and WebSocket gets a request id (the caller's X-Request-Id when it is
    a plain id, else a new one), carried by every log line and returned in the X-Request-Id header."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] not in ('http', 'websocket'):
            return await self.app(scope, receive, send)
        offered = ''
        for k, v in scope.get('headers') or []:
            if k == b'x-request-id':
                offered = v.decode('latin-1')
                break
        rid = new_request_id(offered)
        scope.setdefault('state', {})['request_id'] = rid
        token = set_request_id(rid)
        started, status = time.perf_counter(), {'code': None}

        async def with_id(message):
            if message.get('type') == 'http.response.start':
                status['code'] = message.get('status')
                headers = list(message.get('headers') or [])
                headers.append((b'x-request-id', rid.encode()))
                message = {**message, 'headers': headers}
            await send(message)
        try:
            return await self.app(scope, receive, with_id if scope['type'] == 'http' else send)
        finally:
            try:
                self._line(scope, rid, status['code'], time.perf_counter() - started)
            except Exception:
                pass
            reset_request_id(token)

    @staticmethod
    def _line(scope, rid, code, seconds):
        """One line per request, after it ends, with the business and person the gate found (the gate's own
        context has ended by now). The path, never the query string (no token can ride in a URL anyway)."""
        who = (scope.get('state') or {}).get('principal')
        route = scope.get('route')
        # the route's template; a request refused before routing shows its path with the ids masked
        path = getattr(route, 'path', None) or ID_IN_PATH.sub('/{id}', scope.get('path', ''))
        method = 'WS' if scope['type'] == 'websocket' else scope.get('method', '')
        ctx = {'workspace': getattr(who, 'workspace_id', None), 'person': getattr(who, 'person_id', None),
               'request_id': rid}
        routine = method in ('GET', 'HEAD', 'OPTIONS', 'WS') and (code is None or code < 400)
        logging.getLogger('kalmex.requests').info(
            '%s %s %s %d ms', method, path, code if code is not None else '-', int(seconds * 1000),
            extra={'kalmex_context': ctx, 'routine_request': routine})


class ErrorCapture:
    """Innermost: an exception a route lets through is logged INSIDE the request's business context
    (so the error carries its workspace, person and request id) and answered with a plain 500 that
    names only the request id."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        started = {'sent': False}

        async def watch(message):
            if message.get('type') == 'http.response.start':
                started['sent'] = True
            await send(message)
        try:
            return await self.app(scope, receive, watch)
        except Exception:
            logging.getLogger('kalmex.errors').error('unhandled error in %s %s', scope.get('method'),
                                                     scope.get('path'), exc_info=True)
            if started['sent']:
                return
            # the code only, never words (services/refusals.py); the request id lets the log be found
            body = json.dumps({'detail': 'service_unavailable', 'code': 'service_unavailable', 'request_id': request_id()}).encode()
            await send({'type': 'http.response.start', 'status': 500,
                        'headers': [(b'content-type', b'application/json'),
                                    (b'content-length', str(len(body)).encode())]})
            await send({'type': 'http.response.body', 'body': body})
