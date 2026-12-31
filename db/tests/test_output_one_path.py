"""One output writer: the backend writes a request's output through kalmex_request_output_put (the stop rule). No database:
the source is read."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_the_record_writes_outputs_through_the_writer_with_the_stop_rule():
    text = (ROOT / 'backend/services/brain/record.py').read_text(encoding='utf-8')
    calls = re.findall(r"_rpc\('(kalmex_request_output_\w+)'", text)
    assert calls == ['kalmex_request_output_put'], calls
