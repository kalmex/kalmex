"""What a call is expected to cost before it runs (estimate.json), in tokens."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def data() -> dict:
    return json.loads(Path(__file__).with_name('estimate.json').read_text(encoding='utf-8'))


def unseen_ceiling() -> dict:
    """The expected size of a picture and of a document page."""
    return data()['unseen']
