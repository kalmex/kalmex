"""Exercise the real Supabase HTTP client against a local, disposable server."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import concurrent.futures
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import httpx
import pytest

from services import supabase_client


@pytest.fixture
def database(monkeypatch):
    monkeypatch.setenv('KALMEX_STRICT_SERVICE_SCOPE', '0')   # connection pooling, not scope names, is tested here
    requests = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_GET(self):
            requests.append((self.command, self.headers.get("apikey")))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"[]")

        def do_POST(self):
            requests.append((self.command, self.headers.get("apikey")))
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            # The write could have succeeded before the connection was lost.
            self.connection.shutdown(socket.SHUT_RDWR)
            self.connection.close()
            self.close_connection = True

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("SUPABASE_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-key")
    monkeypatch.setattr(supabase_client, "_client", None)
    yield requests
    if supabase_client._client is not None:
        supabase_client._client.options.httpx_client.close()
    server.shutdown()
    server.server_close()
    thread.join()


def test_parallel_initialization_and_reads_share_one_bounded_http1_pool(database):
    with patch.object(httpx, "Client", wraps=httpx.Client) as factory:
        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
            clients = list(pool.map(lambda _: supabase_client.get_supabase(), range(30)))
        assert len({id(client) for client in clients}) == 1
        assert factory.call_count == 1
        options = factory.call_args.kwargs
        assert options["http2"] is False
        assert options["limits"].max_connections == 40
        assert options["timeout"].pool == 5
        with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(lambda _: clients[0].table("tasks").select("id").execute().data, range(30)))
        assert results == [[]] * 30
        assert database == [("GET", "test-key")] * 30


def test_lost_write_response_is_not_replayed_and_next_read_recovers(database):
    client = supabase_client.get_supabase()
    with pytest.raises(httpx.RemoteProtocolError):
        client.table("tasks").insert({"title": "test"}).execute()
    assert client.table("tasks").select("id").execute().data == []
    assert database == [("POST", "test-key"), ("GET", "test-key")]


def test_failed_initialization_closes_transport_and_allows_next_attempt(database):
    real_create = supabase_client.create_client
    with patch.object(supabase_client, "create_client", side_effect=ValueError("setup")) as create:
        with pytest.raises(ValueError, match="setup"):
            supabase_client.get_supabase()
        assert create.call_args.kwargs["options"].httpx_client.is_closed
    assert supabase_client._client is None
    assert supabase_client.create_client is real_create
    assert supabase_client.get_supabase().table("tasks").select("id").execute().data == []
