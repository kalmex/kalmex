"""Restore the newest verified backup to a new disposable database during the monthly drill."""
import argparse
import json
import os
from datetime import datetime
from pathlib import Path
from tools.recovery.backup import verify, full_restore


def latest(root, verify_backup=verify):
    candidates = list(Path(root).glob('*/manifest.json'))
    if not candidates:
        raise ValueError('No backup manifests found')
    # A corrupt newest backup must fail the drill, not silently select an older one.
    selected = max(candidates, key=lambda p: datetime.fromisoformat(json.loads(p.read_text())['captured_at']))
    verify_backup(selected.parent)
    return selected.parent


def drill(root, target_dsn, target_files, *, disposable=False, select=latest, restore=full_restore):
    if not disposable or not target_dsn:
        raise ValueError('An explicitly disposable empty database is required')
    backup = select(root)
    result = restore(target_dsn, backup, target_files)
    if result.get('rto_pass') is not True or result.get('rpo_pass') is not True:
        raise ValueError('Restore missed recovery targets')
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--backups', required=True)
    p.add_argument('--files', required=True)
    p.add_argument('--disposable', action='store_true')
    a=p.parse_args()
    try:
        result=drill(a.backups, os.environ.get('KALMEX_DRILL_DSN'), a.files, disposable=a.disposable)
        print(json.dumps(result))
        return 0
    except Exception as exc:
        print('Monthly restore failed: '+type(exc).__name__)
        return 1


if __name__=='__main__':
    raise SystemExit(main())
