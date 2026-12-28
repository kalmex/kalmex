"""Prune complete backup generations on dedicated, stopped-writer backup roots."""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil

RECOVERY_DAYS = 30
RETENTION_DAYS = RECOVERY_DAYS + 30


def plan(root, *, now=None):
    root = Path(root)
    if root.is_symlink() or root.is_junction() or not root.is_dir():
        raise ValueError('a real dedicated backup root is required')
    root = root.resolve()
    now = now or datetime.now(timezone.utc)
    expired, kept = [], []
    for folder in root.iterdir():
        if not folder.is_dir() or folder.is_symlink() or folder.is_junction():
            raise ValueError('backup root contains an unmanaged entry')
        # Validate every target before deleting any, including Windows junctions inside a tree.
        if folder.resolve().parent != root:
            raise ValueError('backup escaped its dedicated root')
        for entry in folder.rglob('*'):
            if entry.is_symlink() or entry.is_junction() or root not in entry.resolve().parents:
                raise ValueError('backup contains a linked path')
        manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
        when = datetime.fromisoformat(manifest['captured_at'])
        if manifest.get('version') != 1 or when.tzinfo is None or when > now:
            raise ValueError('invalid backup generation')
        if not ((folder / 'database.dump').is_file() or
                (manifest.get('kind') == 'pitr' and (folder / 'base').is_dir() and (folder / 'wal').is_dir())):
            raise ValueError('unknown backup generation')
        (expired if when <= now - timedelta(days=RETENTION_DAYS) else kept).append(folder)
    return root, expired, kept


def prune(root, *, apply=False, now=None):
    root, expired, kept = plan(root, now=now)
    if apply:
        for folder in expired:
            # Recheck the resolved target immediately before the native Python recursive removal.
            if folder.is_symlink() or folder.is_junction() or folder.resolve().parent != root:
                raise ValueError('backup target changed')
            shutil.rmtree(folder)
    return {'retention_days': RETENTION_DAYS, 'expired': len(expired), 'kept': len(kept),
            'deleted': len(expired) if apply else 0, 'backup_available': bool(kept)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', required=True, type=Path)
    p.add_argument('--apply', action='store_true')
    args = p.parse_args()
    try:
        result = prune(args.root, apply=args.apply)
        print(json.dumps(result))
        return 0 if result['backup_available'] else 1
    except Exception as exc:
        print(json.dumps({'failed': True, 'kind': type(exc).__name__}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
