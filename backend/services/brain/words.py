"""Shared labels for records, cards and connectors."""
import json
from pathlib import Path

DATA = Path(__file__).with_name('data')
_WORDS: dict | None = None


def words(key: str, **values) -> str:
    """A sentence of services/brain/data/en.json by its key."""
    global _WORDS
    if _WORDS is None:
        _WORDS = json.loads((DATA / 'en.json').read_text(encoding='utf-8'))
    return _WORDS[key].format(**values) if values else _WORDS[key]
