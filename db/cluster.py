"""Throwaway PostgreSQL cluster for database tests (plain Postgres, no Docker).

Finds the server binaries in this order:
  1. KALMEX_PG_BIN (a folder that holds initdb, pg_ctl and postgres)
  2. the `pgserver` Python package (PostgreSQL 16 with pgvector, installed by db/requirements.txt)
  3. the checkout or main repository's .venv pgserver
  4. initdb on PATH
The cluster lives in a temp folder, listens on 127.0.0.1 only, uses trust auth for the local
"postgres" user and is deleted on stop. Never point this at a real database.
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

EXE = '.exe' if os.name == 'nt' else ''


SERVER = ('initdb', 'pg_ctl', 'postgres')


def _has_binaries(folder: Path, tools=SERVER) -> bool:
    return all((folder / f'{tool}{EXE}').is_file() for tool in tools)


def _repo_venvs(root: Path):
    yield root / '.venv'
    if (root / '.git').is_file():  # linked worktree
        try:
            result = subprocess.run(['git', 'rev-parse', '--path-format=absolute', '--git-common-dir'],
                                    cwd=root, capture_output=True, text=True, timeout=5, check=False)
        except (OSError, subprocess.SubprocessError):
            return
        if result.returncode == 0:
            common = Path(result.stdout.strip())
            if common.name == '.git':
                yield common.parent / '.venv'


def find_bin(tools=SERVER) -> Path:
    """The folder that holds `tools`. A test cluster needs the server; a backup names only its own program, because an
    installed copy ships the client programs without a server."""
    env = os.getenv('KALMEX_PG_BIN')
    if env:
        folder = Path(env).resolve()
        if _has_binaries(folder, tools):
            return folder
        raise RuntimeError(f'KALMEX_PG_BIN needs a folder containing {", ".join(tools)}. Correct or unset it.')
    try:
        import pgserver
        folder = Path(pgserver.__file__).resolve().parent / 'pginstall' / 'bin'
        if _has_binaries(folder, tools):
            return folder
    except ImportError:
        pass
    root = Path(__file__).resolve().parents[1]
    for venv in _repo_venvs(root):
        sites = [venv / 'Lib' / 'site-packages', *sorted((venv / 'lib').glob('python*/site-packages'))]
        for site in sites:
            folder = site / 'pgserver' / 'pginstall' / 'bin'
            if _has_binaries(folder, tools):
                return folder
    found = shutil.which(tools[0])
    if found and _has_binaries(Path(found).parent, tools):
        return Path(found).resolve().parent
    raise RuntimeError('No PostgreSQL binaries found. Set KALMEX_PG_BIN or install db/requirements.txt into .venv')


def _in_use(port: int) -> bool:
    """A listener answers here (Windows can let a second socket bind a port another server listens on)."""
    with socket.socket() as s:
        s.settimeout(0.2)
        return s.connect_ex(('127.0.0.1', port)) == 0


def free_port(preferred: int = 55432) -> int:
    for port in [preferred] + list(range(preferred + 1, preferred + 50)):
        if _in_use(port):
            continue
        with socket.socket() as s:
            try:
                s.bind(('127.0.0.1', port))
                return port
            except OSError:
                continue
    raise RuntimeError('no free port')


class Cluster:
    def __init__(self, bin_dir: Path | None = None, port: int | None = None):
        self.bin = Path(bin_dir) if bin_dir else find_bin()
        self.port = port or free_port(int(os.getenv('KALMEX_PG_PORT', '55432')))
        self.dir = Path(tempfile.mkdtemp(prefix='kalmex-pg-'))
        self.data = self.dir / 'data'
        self.log = self.dir / 'server.log'
        self.started = False

    def _run(self, *args, check=True):
        return subprocess.run([str(self.bin / (args[0] + EXE)), *args[1:]], capture_output=True, text=True, check=check)

    def start(self) -> 'Cluster':
        self._run('initdb', '-D', str(self.data), '-U', 'postgres', '-A', 'trust', '-E', 'UTF8', '--no-locale')
        for attempt in range(5):
            # timezone=UTC: the server's own setting, so a test database never takes the machine's zone (or the
            # zone data shipped in the PostgreSQL folder) and timestamps read back the same everywhere
            # jit=off: the database Kalmex ships has no JIT library. Ubuntu's PostgreSQL has one, and spent 0.9 s on compiling
            # a read that takes 0.02 s (/usage/ledger under the row rules, 28 Dec 2026)
            opts = (f'-p {self.port} -c listen_addresses=127.0.0.1 -c fsync=off -c full_page_writes=off '
                    '-c max_connections=60 -c timezone=UTC -c log_timezone=UTC -c jit=off')
            # The server inherits our handles: never capture pg_ctl start output (it would block on the
            # still-open pipe until the server stops). The server log goes to self.log.
            r = subprocess.run([str(self.bin / f'pg_ctl{EXE}'), '-D', str(self.data), '-l', str(self.log), '-o', opts,
                                '-w', '-t', '60', 'start'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
            if r.returncode == 0:
                self.started = True
                return self
            # Another server (a parallel test run) took the port between the check and the start:
            # move to the next free port instead of failing the whole run.
            if 'could not create any TCP/IP sockets' not in self.read_log() or attempt == 4:
                break
            self.port = free_port(self.port + 1)
        raise RuntimeError('postgres did not start: ' + self.read_log())

    def read_log(self) -> str:
        try:
            return self.log.read_text(encoding='utf-8', errors='replace')[-4000:]
        except OSError:
            return ''

    def version(self) -> str:
        return self._run('postgres', '--version').stdout.strip()

    def dsn(self, db: str = 'postgres', user: str = 'postgres') -> str:
        return f'postgresql://{user}@127.0.0.1:{self.port}/{db}'

    def create_db(self, name: str):
        import psycopg
        with psycopg.connect(self.dsn(), autocommit=True) as c:
            c.execute(f'drop database if exists "{name}" with (force)')
            c.execute(f'create database "{name}"')

    def drop_db(self, name: str):
        import psycopg
        with psycopg.connect(self.dsn(), autocommit=True) as c:
            c.execute(f'drop database if exists "{name}" with (force)')

    def stop(self):
        if self.started:
            self._run('pg_ctl', '-D', str(self.data), '-m', 'immediate', '-w', 'stop', check=False)
            self.started = False
        for _ in range(10):
            try:
                shutil.rmtree(self.dir)
                break
            except OSError:
                time.sleep(0.5)

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()
