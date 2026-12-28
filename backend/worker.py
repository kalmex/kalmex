"""The Kalmex job worker: its own process, beside the web server.

    python worker.py                        # what the deploy runs (Procfile "worker", the "worker" service of .railway/railway.ts)
    python worker.py --once                 # one dispatcher tick and one pass over the queue, then exit
    python worker.py --plugin db.tests.s11_worker_kinds --no-dispatch --no-platform   (tests)

Settings (environment): the same database settings as the web server, plus KALMEX_WORKER_CONCURRENCY (4), KALMEX_WORKER_PER_WORKSPACE (2),
KALMEX_WORKER_POLL_SECONDS (2), KALMEX_WORKER_LEASE_SECONDS (60), KALMEX_JOB_RETRY_SECONDS (30).
SIGTERM or Ctrl+C stops it gracefully: running jobs are given back for the next worker.
"""
from __future__ import annotations

from voice_worker.log_security import install as install_log_security
install_log_security()

import argparse
import asyncio
import importlib
import logging
import os
import signal
import sys


def _arguments(argv=None):
    ap = argparse.ArgumentParser(description='The Kalmex job worker')
    ap.add_argument('--plugin', action='append', default=[], help='import a module that registers job kinds')
    ap.add_argument('--no-dispatch', action='store_true', help='do not queue schedules (another worker does)')
    ap.add_argument('--no-platform', action='store_true', help='do not run the platform services')
    ap.add_argument('--only-plugins', action='store_true', help='run only the kinds the plugins register')
    ap.add_argument('--once', action='store_true', help='one tick, then exit when the queue is empty')
    ap.add_argument('--worker-id', help='the worker id (default: host, process and a random part)')
    return ap.parse_args(argv)


async def main(argv=None) -> int:
    a = _arguments(argv)
    from services.runtime_settings import require, BACKGROUND
    require(BACKGROUND)
    os.environ.setdefault('KALMEX_DB_LINES', '2')     # the web server's calls come first on a small database computer
    from services.usage.ledger import check_settings
    check_settings()             # CONTRACT 18.48 L2: a bad default month cap stops the worker before any job
    from services.logs import configure
    configure(process='worker')
    from services.logs import keep_eu_copy
    keep_eu_copy()             # S05's EU copy of the logs, when KALMEX_LOG_STORE is on
    from services.usage.meter import install as install_usage_meter
    install_usage_meter()        # feature 2.3: every paid call of every job is in the usage ledger
    log = logging.getLogger('kalmex.worker')
    from services.background import worker as w
    if not a.only_plugins:
        w.register_builtin()
    for name in a.plugin:
        importlib.import_module(name)
    # the operator's switches are read before the first job, as in main.py: "off" only from a switch that was read
    from services.feature_flags import store as switches
    if not await asyncio.to_thread(switches.refresh_now, 10.0):
        log.warning('the switches were not read at the start; they are read again with the next job')
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()

    def request_stop(*_):
        loop.call_soon_threadsafe(stop.set)
    for sig in [s for s in (getattr(signal, 'SIGTERM', None), getattr(signal, 'SIGINT', None),
                            getattr(signal, 'SIGBREAK', None)) if s is not None]:
        try:
            signal.signal(sig, request_stop)
        except (ValueError, OSError):
            pass
    worker = w.Worker(worker_id=a.worker_id, dispatch=not a.no_dispatch, platform=not a.no_platform)
    log.info('worker %s starting: %d kinds, concurrency %d, %d per business, lease %.0fs',
             worker.worker_id, len(w.HANDLERS), worker.concurrency, worker.per_workspace, worker.lease)
    if a.once:
        async def stop_when_idle():
            await asyncio.sleep(worker.poll)
            while worker.running:
                await asyncio.sleep(worker.poll)
            stop.set()
        asyncio.ensure_future(stop_when_idle())
    await worker.run(stop)
    log.info('worker %s stopped: %s', worker.worker_id, worker.stats)
    return 0


if __name__ == '__main__':
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    sys.exit(asyncio.run(main()))
