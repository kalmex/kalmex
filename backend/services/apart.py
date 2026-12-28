"""Taking apart what a stranger wrote (a page, a feed, the HTML of a mail), for a bounded time only.

    row = await apart.run(pages._parsed, got, size=got['body'])

Markup can be built so that taking it apart costs the square of its length, and no parser can be stopped from inside. A small
piece is bounded by its size and is done in a thread. Anything larger is done in a process of its own, which is ended at
SECONDS and, where the system can do it, at MEMORY. Then `TooMuch`: said like any page that can not be read."""
from __future__ import annotations

import asyncio
import importlib
import os
import pickle
import subprocess
import sys
from pathlib import Path

from services.agent.connectors import ToolFailed

SMALL, TAGS = 150_000, 8_000            # at most this long, and this many "<": under a second, however it is built
SECONDS, MEMORY = 6.0, 1 << 30
ENVIRONMENT = ('SYSTEMROOT', 'PATH', 'LD_LIBRARY_PATH', 'TEMP', 'TMP')     # no key of the server goes along


class TooMuch(ToolFailed):
    def __init__(self):
        super().__init__('this is built in a way that takes too long to read')


async def run(fn, *args, size):
    """fn(*args), a function of a module by its name; `size` is the markup it takes apart (text or bytes)."""
    if len(size) <= SMALL and size.count(b'<' if isinstance(size, bytes) else '<') <= TAGS:
        return await asyncio.to_thread(fn, *args)
    return await asyncio.to_thread(_apart, fn, args)


def _apart(fn, args):
    try:
        done = subprocess.run([sys.executable, '-c', 'from services import apart; apart.child()', fn.__module__, fn.__name__],
                              input=pickle.dumps(args), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=SECONDS, check=True,
                              cwd=Path(__file__).parent.parent, env={k: v for k, v in os.environ.items() if k.upper() in ENVIRONMENT})
        return pickle.loads(done.stdout)
    except (OSError, subprocess.SubprocessError, pickle.UnpicklingError, EOFError):
        raise TooMuch() from None


def child():
    """What the process of its own does: the call given to it, and nothing else."""
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    except ImportError:                 # Windows
        pass
    work = getattr(importlib.import_module(sys.argv[1]), sys.argv[2])
    out = pickle.dumps(work(*pickle.loads(sys.stdin.buffer.read())))
    sys.stdout.buffer.write(out)
