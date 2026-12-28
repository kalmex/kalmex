"""Search the structured logs: everything one business did, in one command.

    python tools/logs/search.py --workspace <business id> --since 1h            # the web server and the worker
    python tools/logs/search.py --request <request id>                          # one request, every process
    python tools/logs/search.py --workspace <id> --level ERROR --since 24h --text "spending"
    python tools/logs/search.py --dir <folder> ...                              # default: KALMEX_LOG_DIR or backend/logs

Reads every kalmex-*.jsonl file in the folder (the rotated ones too): one JSON object per line with time,
level, logger, msg, process, workspace, person and request_id (services/logs.py). Prints the matching
lines in time order, then a summary (lines, processes, requests, errors, seconds the search took). On a
host that keeps standard output instead (Railway), the same filters work on its exported log file:
--file <path>.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LEVELS = {'DEBUG': 10, 'INFO': 20, 'WARNING': 30, 'ERROR': 40, 'CRITICAL': 50}


def since(value: str) -> datetime:
    m = re.fullmatch(r'(\d+)\s*([smhd])', value.strip())
    if not m:
        return datetime.fromisoformat(value.replace('Z', '+00:00'))
    n, unit = int(m.group(1)), m.group(2)
    key = {'s': 'seconds', 'm': 'minutes', 'h': 'hours', 'd': 'days'}[unit]
    return datetime.now(timezone.utc) - timedelta(**{key: n})


def files(folder: Path, single: str | None) -> list[Path]:
    if single:
        return [Path(single)]
    return sorted(folder.glob('kalmex-*.jsonl*'))


def search(paths, *, workspace=None, request=None, after=None, level=None, text=None, person=None):
    out = []
    floor = LEVELS.get((level or 'DEBUG').upper(), 10)
    needle = text.lower() if text else None
    for path in paths:
        with open(path, encoding='utf-8', errors='replace') as f:
            for line in f:
                if workspace and workspace not in line:
                    continue                    # cheap first pass: most lines are skipped here
                if request and request not in line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if workspace and row.get('workspace') != workspace:
                    continue
                if request and row.get('request_id') != request:
                    continue
                if person and row.get('person') != person:
                    continue
                if LEVELS.get(str(row.get('level')), 0) < floor:
                    continue
                if needle and needle not in str(row.get('msg', '')).lower():
                    continue
                if after is not None:
                    try:
                        if datetime.fromisoformat(str(row['time']).replace('Z', '+00:00')) < after:
                            continue
                    except (KeyError, ValueError):
                        continue
                out.append(row)
    out.sort(key=lambda r: r.get('time', ''))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--dir', default=os.getenv('KALMEX_LOG_DIR') or str(ROOT / 'backend' / 'logs'))
    ap.add_argument('--file', help='one log file (for example an export of the host\'s standard output)')
    ap.add_argument('--workspace')
    ap.add_argument('--request')
    ap.add_argument('--person')
    ap.add_argument('--since', default='1h', help='1h, 30m, 2d or an ISO time')
    ap.add_argument('--level')
    ap.add_argument('--text')
    ap.add_argument('--json', action='store_true', help='print the summary as JSON only')
    a = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass
    t0 = time.monotonic()
    paths = files(Path(a.dir), a.file)
    rows = search(paths, workspace=a.workspace, request=a.request, after=since(a.since), level=a.level, text=a.text,
                  person=a.person)
    took = time.monotonic() - t0
    summary = {'lines': len(rows), 'files_read': len(paths), 'seconds': round(took, 3),
               'processes': sorted({str(r.get('process')) for r in rows}),
               'requests': len({r.get('request_id') for r in rows if r.get('request_id')}),
               'errors': sum(1 for r in rows if LEVELS.get(str(r.get('level')), 0) >= 40)}
    if not a.json:
        for r in rows:
            print(f"{r.get('time')} {r.get('level'):<7} {r.get('process')} {r.get('request_id') or '-'} "
                  f"{r.get('logger')}: {r.get('msg')}")
    print(json.dumps(summary))
    return 0


if __name__ == '__main__':
    sys.exit(main())
