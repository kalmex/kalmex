"""The offline test world of the backend tests: a read copy of the flags with no flag switched on.

The agent runtime's switch (services/agent/chat.py) refuses a reply when the flags cannot be read at all, and the
backend tests have no flag database, so every older chat and voice test would meet that refusal instead of the older
lane it covers. With this copy installed every flag reads "off" at once. Tests that check flag behaviour set their own
store and override it.

    pytest files: tests/conftest.py installs it for every test.
    script-style files (plain python, see tests/guard_commands.py): tools/check.py runs them through this file:
        python tests/offline_world.py tests/test_x.py
"""
import runpy
import sys
import time


def flags_read_and_none_on():
    from services import feature_flags as ff
    copy = ff.Snapshot(loaded_at=time.monotonic(), source='database', listed=True)
    return ff.FlagStore(loader=lambda: copy, ttl=3600, first_wait=2, retry=60)


def install():
    from services import feature_flags as ff
    ff.store = flags_read_and_none_on()
    socketpair_with_a_time_limit()


def socketpair_with_a_time_limit():
    """Windows only, for the test process (never product code). Every new event loop makes a socket pair through a
    local listening socket. In a long run the local ports wrap around the dynamic range, a connect from its first
    ports (49152, 49153) fails without an error, and the pair's accept() then waits for ever: a test file hangs with
    no output (seen in the planted-mistake runs, MERGE-BRAIN-WAVE VERIFY-3). The same pair as the standard library
    makes, with a 10 s limit on the accept and up to five tries on a new port each; other kinds of pair go to the
    original. The database tests have had the same limit since S13 (db/tests/conftest.py)."""
    import os
    import socket as sockets
    if os.name != 'nt' or getattr(sockets.socketpair, 'kalmex_time_limit', False):
        return
    original = sockets.socketpair

    def socketpair(family=sockets.AF_INET, type=sockets.SOCK_STREAM, proto=0):
        if family != sockets.AF_INET or type != sockets.SOCK_STREAM or proto != 0:
            return original(family, type, proto)
        for _ in range(5):
            lsock = sockets.socket(family, type, proto)
            csock = None
            try:
                lsock.bind(('127.0.0.1', 0))
                lsock.listen()
                lsock.settimeout(10)
                csock = sockets.socket(family, type, proto)
                csock.setblocking(False)
                try:
                    csock.connect(lsock.getsockname()[:2])
                except (BlockingIOError, InterruptedError):
                    pass
                csock.setblocking(True)
                ssock, _ = lsock.accept()
                ssock.setblocking(True)
                if ssock.getsockname() == csock.getpeername() and csock.getsockname() == ssock.getpeername():
                    return ssock, csock
                ssock.close()                       # someone else's connection: try again
                csock.close()
            except (TimeoutError, OSError):
                if csock is not None:
                    csock.close()
            finally:
                lsock.close()
        raise OSError('no local socket pair after five tries of 10 s each (the test process, Windows)')

    socketpair.kalmex_time_limit = True
    sockets.socketpair = socketpair


if __name__ == '__main__':
    script = sys.argv[1]
    sys.argv = sys.argv[1:]
    install()
    runpy.run_path(script, run_name='__main__')
