"""Where the job worker tests write their reports, only when KALMEX_EVIDENCE_DIR is set.

    from db.tests.job_reports import write
    write('test-1.4-1-kill-mid-job.json', {...})

A relative KALMEX_EVIDENCE_DIR is read from the repository root (tests change the working folder).
Reports are JSON with plain line ends; they never hold keys, tokens, e-mail addresses or local paths.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def evidence_dir() -> Path | None:
    raw = os.getenv('KALMEX_EVIDENCE_DIR')
    if not raw:
        return None
    out = Path(raw) if Path(raw).is_absolute() else ROOT / raw
    out.mkdir(parents=True, exist_ok=True)
    return out


def write(name: str, data) -> None:
    out = evidence_dir()
    if out is not None:
        (out / name).write_text(json.dumps(data, indent=1, default=str) + '\n', encoding='utf-8', newline='\n')
