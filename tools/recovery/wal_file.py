"""PostgreSQL archive_command / restore_command helper. Paths are supplied by PostgreSQL.

    python -m tools.recovery.wal_file archive SOURCE DESTINATION
    python -m tools.recovery.wal_file restore SOURCE DESTINATION

Archive refuses to overwrite a different segment. Atomic publication makes retries safe.
"""
import hashlib
import os
from pathlib import Path
import shutil
import sys
import uuid


def sync_file(path):
    with Path(path).open('r+b') as handle:
        os.fsync(handle.fileno())


def sync_directory(path):
    if os.name != 'nt':
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def publish(source, target):
    if os.name == 'nt':
        import ctypes
        move = ctypes.WinDLL('kernel32', use_last_error=True).MoveFileExW
        move.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint]
        move.restype = ctypes.c_int
        if not move(str(source), str(target), 0x1 | 0x8):  # replace existing, write through
            raise OSError('durable publication failed')
    else:
        source.replace(target)
        sync_directory(target.parent)


def copy(mode, source, target):
    source, target = Path(source), Path(target)
    if mode not in ('archive', 'restore'):
        raise ValueError('invalid mode')
    if target.exists() and mode == 'archive':
        if hashlib.sha256(source.read_bytes()).digest() != hashlib.sha256(target.read_bytes()).digest():
            raise ValueError('archive collision')
        sync_file(target)
        return
    temp = target.with_name(target.name + '.' + uuid.uuid4().hex + '.partial')
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, temp)
    sync_file(temp)
    publish(temp, target)


if __name__ == '__main__':
    if sys.argv[1:] in (['--help'], ['-h']):
        for line in __doc__.splitlines()[2:4]:
            print(line.strip())
        raise SystemExit(0)
    try:
        copy(*sys.argv[1:])
    except Exception:
        # PostgreSQL sees only success/failure. Never log file contents or credentials.
        raise SystemExit(1)
