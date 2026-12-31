"""Explicit offline acceptance harness. Never selected by the normal compose file."""
from contextlib import contextmanager
import os
import socket
import sys

FAKE_KEY = 'fake-offline-key'

@contextmanager
def provider():
    import httpx
    from db.tests.chat_stream_fakes import StreamingProvider
    from routers import self_host
    from tools.journeys.chat_front_fake import install

    fake = StreamingProvider(pieces=4, delay=0.05, first_delay=0.05)
    install(fake)
    original = self_host.check_key

    async def check(provider, key):
        if key != FAKE_KEY:
            return {'provider': provider, 'status': 'rejected'}
        return await original(provider, key, transport=httpx.MockTransport(fake))

    self_host.check_key = check
    try:
        with fake.installed():
            yield fake
    finally:
        self_host.check_key = original


def main():
    if sys.argv[1:] in (['--help'], ['-h']):
        print('Usage: python -m tools.self_host.fake_backend [worker | HOST PORT]')
        print('Requires KALMEX_OFFLINE_ACCEPTANCE=1. Started only by deploy/self-host/acceptance.yaml.')
        sys.exit(0)
    if os.getenv('KALMEX_OFFLINE_ACCEPTANCE') != '1':
        print('Offline acceptance must be explicitly enabled with KALMEX_OFFLINE_ACCEPTANCE=1.', file=sys.stderr)
        sys.exit(2)
    # The compose acceptance network also blocks egress. Deny public addresses in-process.
    connect = socket.socket.connect
    def local_only(sock, address):
        import ipaddress
        if sock.family not in (socket.AF_INET, socket.AF_INET6):
            return connect(sock, address)
        host = address[0]
        ip = ipaddress.ip_address(socket.gethostbyname(host))
        if not (ip.is_private or ip.is_loopback):
            raise OSError('outside network disabled for acceptance')
        return connect(sock, address)
    socket.socket.connect = local_only
    with provider():
        if len(sys.argv) > 1 and sys.argv[1] == 'worker':
            import asyncio
            import worker
            sys.exit(asyncio.run(worker.main([])))
        else:
            import uvicorn
            host, port = sys.argv[1:] if len(sys.argv) == 3 else ('0.0.0.0', '8000')
            uvicorn.run('main:app', host=host, port=int(port), access_log=False)


if __name__ == '__main__':
    main()
