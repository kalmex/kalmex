"""The real backend for the connection framework's crash test, started the way
production starts it (uvicorn, the full lifespan), with one optional pause for the test:

    python db/tests/connections_backend.py --port 8781 [--pause-file <file>]

With --pause-file, the backend stops just before it saves a finished sign-in (after the provider's code
exchange, before the one database transaction that stores the connection and its tokens): it writes the
file and waits, so the test can kill it exactly there. Nothing of this is in the product code.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / 'backend'


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, required=True)
    ap.add_argument('--pause-file', default='')
    a = ap.parse_args(argv)
    sys.path.insert(0, str(BACKEND))
    os.chdir(BACKEND)
    if a.pause_file:
        from services.connectors import store
        real = store.complete

        def paused(*args, **kwargs):
            Path(a.pause_file).write_text('at the save', encoding='utf-8')
            time.sleep(600)
            return real(*args, **kwargs)
        store.complete = paused
    import uvicorn
    print(f'[connections backend] starting on 127.0.0.1:{a.port}', flush=True)
    uvicorn.run('main:app', host='127.0.0.1', port=a.port, log_level='info', ws='websockets')
    return 0


if __name__ == '__main__':
    sys.exit(main())
