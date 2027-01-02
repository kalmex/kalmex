"""The one rule for a slow database (services/db_retry.py), against a local server that cuts connections.

Each test names the plant it must catch. No database, no model: the server stands for the data API.
"""
from __future__ import annotations

import contextlib
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from services import db_retry


class Server:
    """A server whose behaviour per request number is scripted: 'ok', 'cut' (the request is handled, the connection is
    closed without an answer), 'cut_first' (closed before handling), 'status:NNN', or 'hold' (handled, answered late)."""

    def __init__(self, script):
        self.script, self.handled, self.seen = list(script), 0, 0
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *a):
                pass

            def _go(self):
                n = int(self.headers.get('Content-Length') or 0)
                if n:
                    self.rfile.read(n)
                outer.seen += 1
                step = outer.script.pop(0) if outer.script else 'ok'
                if step == 'cut_first':
                    return self._cut()
                if step.startswith('slow:'):
                    time.sleep(float(step.split(':')[1]))
                outer.handled += 1
                if step == 'cut':
                    return self._cut()
                if step.startswith('status:'):
                    code, said = int(step.split(':')[1]), step.split(':')[2:] or ['PGRST002']
                    body = b'{"code":"%s"}' % said[0].encode()
                else:
                    code, body = 200, b'[]'
                self.send_response(code)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _cut(self):
                self.close_connection = True
                self.connection.shutdown(2)
                self.connection.close()

            do_GET = do_POST = do_PATCH = _go

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), H)
        self.server.daemon_threads = True
        self.url = f'http://127.0.0.1:{self.server.server_port}'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(db_retry, 'BACKOFF', (0.001, 0.001, 0.001))
    monkeypatch.setattr(db_retry, 'PATIENT_BACKOFF', (0.001,))


@pytest.fixture
def served(fast):
    made = []

    def make(script):
        s = Server(script)
        made.append(s)
        return s
    yield make
    for s in made:
        s.stop()


@pytest.fixture
def client():
    c = db_retry.http_client(max_connections=4, max_keepalive=2)
    yield c
    c.close()


def test_a_read_is_asked_again_on_a_lost_connection_up_to_three_times(served, client):
    """Plant: no ask again, or a 4th ask again."""
    s = served(['cut_first', 'cut_first', 'cut_first'])
    assert client.get(s.url).status_code == 200 and s.seen == 4
    s = served(['cut_first'] * 4)
    with pytest.raises(httpx.TransportError):
        client.get(s.url)
    assert s.seen == 4


def test_a_write_the_caller_did_not_mark_is_never_asked_again_after_a_lost_answer(served, client):
    """Plant: every write asked again (a write that landed would be written twice)."""
    s = served(['cut'])
    with pytest.raises(httpx.TransportError):
        client.post(s.url, json={'a': 1})
    assert s.seen == 1 and s.handled == 1


def test_a_marked_write_is_asked_again_after_a_lost_answer(served, client):
    """Plant: `repeatable` ignored."""
    s = served(['cut'])
    with db_retry.repeatable() as asked:
        assert client.post(s.url, json={'a': 1}).status_code == 200
    assert s.seen == 2 and asked.lost is True


def test_a_write_that_never_left_is_asked_again_whatever_it_is(fast, client, caplog):
    """Nothing was sent (connection refused): asking again cannot write twice. Plant: unmarked writes never asked again."""
    s = Server([])
    url = s.url
    s.stop()                                             # nothing listens now
    with caplog.at_level('INFO', logger=db_retry.logger.name), db_retry.within(60), pytest.raises(httpx.ConnectError):   # (a refused connection takes 2 s on Windows)
        client.post(url, json={'a': 1})
    assert caplog.text.count('a database call is asked again') == 3        # unmarked write or not


def test_a_refusal_the_database_said_is_never_asked_again(served, client):
    """A status below 500 is what the database said (a PostgREST error with its code). Plant: any error asked again."""
    for code in (400, 401, 403, 404, 409, 500):
        s = served([f'status:{code}'])
        with db_retry.repeatable():
            assert client.post(s.url, json={}).status_code == code
        assert s.seen == 1, code
        assert client.get(s.url).status_code == 200


def test_a_gateway_page_is_asked_again_on_a_read_and_on_a_marked_write_only(served, client):
    """502, 503, 504. Plant: an unmarked write asked again on a gateway page."""
    for code in (502, 503, 504):
        s = served([f'status:{code}', f'status:{code}'])
        assert client.get(s.url).status_code == 200 and s.seen == 3
        s = served([f'status:{code}'])
        assert client.post(s.url, json={}).status_code == code and s.seen == 1
        s = served([f'status:{code}'])
        with db_retry.repeatable():
            assert client.post(s.url, json={}).status_code == 200 and s.seen == 2


def test_a_statement_the_busy_database_ended_itself_is_asked_again_by_who_waits_for_it(served, client):
    """A 500 with its code, as PostgREST gives it for a statement whose time was over. Plant: taken for a refusal; asked again for everybody."""
    for code in db_retry.GAVE_UP:
        s = served([f'status:500:{code}'] * 2)
        with db_retry.caller('writer'), db_retry.repeatable():
            got = client.post(s.url, json={})
        assert got.status_code == 200 and got.json() == [] and s.seen == 3, code
        s = served([f'status:500:{code}'])
        with db_retry.caller('writer'):
            assert client.get(s.url).status_code == 200 and s.seen == 2, 'a read without any mark'
        for kind, mark in (('page', db_retry.repeatable), ('request', db_retry.repeatable), ('writer', contextlib.nullcontext)):
            s = served([f'status:500:{code}'])
            with db_retry.caller(kind), mark():
                got = client.post(s.url, json={})
            assert got.status_code == 500 and got.json() == {'code': code} and s.seen == 1, (kind, code)
    for said in ('42501', '23514', 'P0001', 'PGRST202'):
        s = served([f'status:500:{said}'])
        with db_retry.caller('writer'), db_retry.repeatable():
            assert client.post(s.url, json={}).json() == {'code': said} and s.seen == 1, 'a decision'


@pytest.fixture
def retry_clock(monkeypatch):
    from types import SimpleNamespace

    # Only the retry policy sees virtual time. HTTP still reaches the local server.
    pauses = []
    clock = SimpleNamespace(pauses=pauses, monotonic=lambda: sum(pauses), sleep=pauses.append)
    monkeypatch.setattr(db_retry, 'time', clock)
    monkeypatch.setattr(db_retry, 'random', SimpleNamespace(random=lambda: 0.5))
    monkeypatch.setattr(db_retry, 'PATIENT_BACKOFF', (0.1,))
    return clock


def test_the_callers_end_stops_the_asks(served, client, monkeypatch, retry_clock):
    """Inside the caller's deadline. Plant: `within` ignored."""
    monkeypatch.setattr(db_retry, 'BACKOFF', (0.3, 0.3, 0.3))
    s = served(['cut_first'] * 4)
    with db_retry.within(0.2):
        with pytest.raises(httpx.TransportError):
            client.get(s.url)
    assert s.seen == 1 and not retry_clock.pauses
    with db_retry.within(5), db_retry.within(0.2):              # the smaller end wins, and an inner one never lengthens
        s2 = served(['cut_first'] * 4)
        with pytest.raises(httpx.TransportError):
            client.get(s2.url)
        assert s2.seen == 1


def test_an_inner_end_never_lengthens_an_outer_one(served, client, monkeypatch, retry_clock):
    """The outer block is the short one and the inner block asks for more: the outer end stands. Plant: `within` takes the
    inner end."""
    monkeypatch.setattr(db_retry, 'BACKOFF', (0.3, 0.3, 0.3))
    s = served(['cut_first'] * 4)
    with db_retry.within(0.2):
        with db_retry.within(30):
            with pytest.raises(httpx.TransportError):
                client.get(s.url)
    assert s.seen == 1 and not retry_clock.pauses
    s = served(['cut_first'] * 4)
    with db_retry.caller('request', 0.2):                         # an entry's end is never lengthened by a block inside
        with db_retry.within(30):
            with pytest.raises(httpx.TransportError):
                client.get(s.url)
    assert s.seen == 1


def test_a_patient_caller_asks_until_its_end_not_for_a_count(served, client, retry_clock):
    """The work's calls. Plant: patient counted like a plain caller (3)."""
    s = served(['cut_first'] * 8)
    with db_retry.patient(30):
        assert client.get(s.url).status_code == 200
    assert s.seen == 9
    retry_clock.pauses.clear()
    s = served(['cut_first'] * 100)
    with db_retry.patient(0.5):
        with pytest.raises(httpx.TransportError):
            client.get(s.url)
    assert s.seen == 5 and retry_clock.pauses == [0.1] * 4


def test_what_counts_as_no_answer():
    class Api(Exception):
        def __init__(self, code):
            self.code = code
    assert db_retry.is_away(httpx.ReadTimeout('x')) and db_retry.is_away(httpx.ConnectError('x'))
    assert db_retry.is_away(httpx.RemoteProtocolError('x')) and db_retry.is_away(Api('503'))
    assert not db_retry.is_away(Api('23514')) and not db_retry.is_away(Api('55000')) and not db_retry.is_away(Api('400'))
    assert not db_retry.is_away(RuntimeError('x')) and not db_retry.is_away(None)


def test_the_rule_sits_under_every_database_client():
    """The three clients are built by db_retry.http_client, and the rule wraps the client's own transport. Plant: a client
    built beside it (or a httpx release that moves the transport)."""
    from services import supabase_client
    from services.background import job_client
    for http in (supabase_client._shared_user_http(), job_client._shared_http(), db_retry.http_client()):
        assert isinstance(http._transport, db_retry.RetryTransport)


# ------------------------------------------------------------------ the caller's kind

def test_a_web_request_has_one_end_for_all_its_database_calls_together(served, client, monkeypatch):
    """Two calls of one request, each hanging: the request's end covers both, a second call is not given a new one. Plant:
    the end counted per call (a click waited 297 s)."""
    monkeypatch.setattr(db_retry, 'MIN_ASK_SECONDS', 0.1)
    s = served(['slow:3', 'slow:3', 'slow:3'])
    began = time.monotonic()
    with db_retry.caller('request', 0.6):
        for _ in range(2):
            with pytest.raises(httpx.ReadTimeout):
                client.get(s.url)
    assert time.monotonic() - began < 1.3, 'two hanging calls took longer than the request end and one short ask'


def test_the_kind_decides_how_long_and_how_often_a_call_is_asked_again(served, client):
    """No kind: the short end and a count. A page and a request: a count inside their end. A writer and patient work: until
    their end. Plant: any kind patient, or a kind that leaks to its caller's caller."""
    s = served(['cut_first'] * 100)
    with pytest.raises(httpx.TransportError):
        client.get(s.url)                                  # no kind
    assert s.seen == 4
    for kind in ('page', 'request'):
        s = served(['cut_first'] * 100)
        with db_retry.caller(kind), pytest.raises(httpx.TransportError):
            client.get(s.url)
        assert s.seen == 4, kind
    for kind in ('writer', 'patient'):
        s = served(['cut_first'] * 8)
        with db_retry.caller(kind):
            assert client.get(s.url).status_code == 200
        assert s.seen == 9, kind
    assert db_retry.kind() == 'short' and db_retry.remaining() is None     # nothing leaked out of the entries


def test_a_task_started_by_a_request_is_not_held_to_the_requests_end(served, client):
    """The entry of a background task replaces the request's end (it is not shortened by the click that started it).
    Plant: `caller` that takes the smaller of two ends."""
    s = served(['cut_first'] * 8)
    with db_retry.caller('request', 0.05):
        time.sleep(0.1)                                    # the request's end has passed
        with db_retry.caller('writer'):
            assert client.get(s.url).status_code == 200
    assert s.seen == 9


def test_the_event_loop_is_never_held_by_a_patient_wait(served, client):
    """A call made on the loop's own thread is not patient, whatever kind the task entered with. Plant: kind() ignores the
    loop (a lease release on the loop waited 48 s and froze the API)."""
    import asyncio
    s = served(['cut_first'] * 100)

    async def on_the_loop():
        with db_retry.caller('patient'):
            with pytest.raises(httpx.TransportError):
                client.get(s.url)
    asyncio.run(on_the_loop())
    assert s.seen == 4


def test_the_data_api_clients_own_retries_are_off(served, client):
    """postgrest-py asks a GET again on 503 by itself (3 more, with sleeps of 1, 2, 4 s): 16 asks for one read. Only the
    rule asks again. Plant: the library's retries left on."""
    from postgrest import SyncPostgrestClient
    s = served(['status:503'] * 40)
    api = SyncPostgrestClient(s.url + '/rest/v1', http_client=client)
    began = time.monotonic()
    with pytest.raises(Exception):
        api.from_('t').select('*').execute()
    assert s.seen == 4 and time.monotonic() - began < 3


def test_a_function_the_database_marks_stable_is_asked_again_like_a_read(served, client):
    """A POST to a function in the generated list (stable or immutable) is a read; any other POST is a write. Plant: the
    list ignored (every POST a write), or every POST a read."""
    names = db_retry.read_functions()
    assert 'kalmex_chat_page' in names and 'kalmex_session_touch' not in names
    s = served(['cut_first'])
    assert client.post(s.url + '/rest/v1/rpc/kalmex_chat_page', json={}).status_code == 200 and s.seen == 2
    s = served(['cut'])
    with pytest.raises(httpx.TransportError):
        client.post(s.url + '/rest/v1/rpc/kalmex_session_touch', json={})
    assert s.seen == 1 and s.handled == 1


def test_no_more_than_the_set_number_of_calls_are_under_way_at_once(monkeypatch):
    """Ten calls at once made the small database computer swap for a minute. Every call is still answered."""
    import threading
    import time
    import httpx
    from services import db_retry

    monkeypatch.setenv('KALMEX_DB_LINES', '3')
    monkeypatch.setattr(db_retry, '_lines', db_retry._Lines())
    lock, now, most = threading.Lock(), [0], [0]

    def answer(request):
        with lock:
            now[0] += 1
            most[0] = max(most[0], now[0])
        time.sleep(0.02)
        with lock:
            now[0] -= 1
        return httpx.Response(200, json=[])

    clients = [httpx.Client(transport=db_retry.RetryTransport(httpx.MockTransport(answer))) for _ in range(2)]
    got = []
    threads = [threading.Thread(target=lambda c: got.append(c.get('http://db/x').status_code), args=(clients[i % 2],))
               for i in range(24)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert got == [200] * 24 and most[0] == 3


def test_a_call_without_an_answer_keeps_its_line_and_one_line_stays_in_use(monkeypatch):
    """Every ask again woke one more session of a database that was still busy with the first ask.
    Plant: release the line of a lost call at once (most = 4)."""
    import threading
    import time
    import httpx
    from services import db_retry

    monkeypatch.setenv('KALMEX_DB_LINES', '3')
    monkeypatch.setattr(db_retry, 'LOST_SECONDS', 0.4)
    monkeypatch.setattr(db_retry, 'LINE_WAIT_SECONDS', 2.0)
    lines = db_retry._Lines()
    request = httpx.Request('GET', 'http://db/x')

    def lost():
        try:
            with lines.one(request):
                raise httpx.ReadTimeout('no answer', request=request)
        except httpx.ReadTimeout:
            pass
    for _ in range(3):
        lost()                                   # two lines are held, the third is free again
    lock, now, most = threading.Lock(), [0], [0]

    def work():
        with lines.one(request):
            with lock:
                now[0] += 1
                most[0] = max(most[0], now[0])
            time.sleep(0.02)
            with lock:
                now[0] -= 1
    began = time.monotonic()
    threads = [threading.Thread(target=work) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert most[0] == 1 and time.monotonic() - began < 0.4
    time.sleep(0.5)                              # the database is done with them: all three lines are back
    threads = [threading.Thread(target=work) for _ in range(9)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert most[0] == 3


def test_a_full_line_is_a_call_that_was_never_sent(monkeypatch):
    import httpx
    import pytest
    from services import db_retry
    monkeypatch.setenv('KALMEX_DB_LINES', '1')
    monkeypatch.setattr(db_retry, 'LINE_WAIT_SECONDS', 0.01)
    lines = db_retry._Lines()
    request = httpx.Request('POST', 'http://db/rpc/write')
    with lines.one(request):
        with pytest.raises(httpx.PoolTimeout) as caught:
            with lines.one(request):
                pass
    assert db_retry.is_away(caught.value) and isinstance(caught.value, db_retry._NEVER_SENT)
    with lines.one(request):
        pass
