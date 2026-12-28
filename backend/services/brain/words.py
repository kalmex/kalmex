"""Shared labels for records, cards and connectors."""
import json
from pathlib import Path

DATA = Path(__file__).with_name('data')
_WORDS: dict | None = None


def words(key: str, **values) -> str:
    """A sentence of services/brain/data/en.json by its dotted key (the chat.* keys are nested)."""
    global _WORDS
    if _WORDS is None:
        _WORDS = json.loads((DATA / 'en.json').read_text(encoding='utf-8'))
    node = _WORDS
    for part in key.split('.'):
        node = node.get(part) if isinstance(node, dict) else None
    if not isinstance(node, str):
        node = _WORDS.get(key)
    if not isinstance(node, str):
        raise KeyError(key)
    return node.format(**values) if values else node
