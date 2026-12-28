"""Filesystem integrity checks shared by recovery and System check."""
import hashlib
import json
from pathlib import Path


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def files(root, *, ignore=None):
    root = Path(root).resolve()
    out = {}
    for directory, dirs, names in root.walk():
        blocked = set(ignore(directory, dirs + names)) if ignore else set()
        dirs[:] = sorted(set(dirs) - blocked)
        for name in sorted(set(dirs + names) - blocked):
            p = directory / name
            if p.is_symlink() or p.is_junction():
                raise ValueError('linked files are not supported')
            if p.is_file():
                out[p.relative_to(root).as_posix()] = digest(p)
    return out


def path_in(root, name):
    root = Path(root).resolve()
    p = root / name
    if p.is_absolute() and (p.resolve() == root or root not in p.resolve().parents):
        raise ValueError('unsafe backup path')
    if '\\' in name or ':' in name or '..' in name.split('/'):
        raise ValueError('unsafe backup path')
    return p


def verify(folder):
    folder = Path(folder).resolve()
    manifest = folder / 'manifest.json'
    if manifest.is_symlink() or manifest.is_junction():
        raise ValueError('linked files are not supported')
    m = json.loads(manifest.read_text(encoding='utf-8'))
    if not isinstance(m, dict) or m.get('version') != 1 or not isinstance(m.get('hashes'), dict):
        raise ValueError('unsupported backup')
    actual = files(folder)
    actual.pop('manifest.json', None)
    if actual != m['hashes']:
        raise ValueError('backup integrity check failed')
    for name in m['hashes']:
        path_in(folder, name)
    if 'database.dump' not in actual or 'rows/storage.objects.json' not in actual:
        raise ValueError('backup is incomplete')
    return m
