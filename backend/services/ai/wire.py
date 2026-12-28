"""Small wire helpers shared by the adapters: server-sent events, JSON bodies, redaction, hashing."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Iterable

_KEYLIKE = re.compile(r'(sk-[A-Za-z0-9_\-]{8,}|AIza[0-9A-Za-z_\-]{20,}|ya29\.[0-9A-Za-z_\-]+|[A-Za-z0-9_\-]{40,})')


class SSEParser:
    """Server-sent events, one line at a time: feed() returns the (event name, data) pairs completed."""

    def __init__(self):
        self.name, self.data = '', []

    def feed(self, line: str) -> list[tuple[str, str]]:
        line = line.rstrip('\r\n')
        if line == '':
            return self.flush()
        if line.startswith(':'):
            return []
        field, _, value = line.partition(':')
        value = value[1:] if value.startswith(' ') else value
        if field == 'event':
            self.name = value
        elif field == 'data':
            self.data.append(value)
        return []

    def flush(self) -> list[tuple[str, str]]:
        done = [(self.name, '\n'.join(self.data))] if self.data else []
        self.name, self.data = '', []
        return done


class LineParser:
    """One JSON object per line (Ollama's own streaming format): feed() returns the ('', line) pairs completed."""

    def feed(self, line: str) -> list[tuple[str, str]]:
        line = line.strip()
        return [('', line)] if line else []

    def flush(self) -> list[tuple[str, str]]:
        return []


def parse_json(raw: bytes | str) -> Any:
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None


def redact(text: str, secrets: Iterable[str] = (), limit: int = 300) -> str:
    """Shorten provider text and remove anything that looks like a key."""
    text = str(text or '')
    for secret in secrets:
        if secret:
            text = text.replace(secret, '[redacted]')
    return _KEYLIKE.sub('[redacted]', text)[:limit]


def user_hash(user: str) -> str:
    """A stable one-way marker for provider abuse controls; the real identity never leaves Kalmex."""
    return hashlib.sha256(('kalmex:' + user).encode('utf-8')).hexdigest()[:32] if user else ''


def loads_arguments(raw: str | dict | None) -> dict | None:
    """Tool call arguments as a dict, or None when they are not a JSON object."""
    if isinstance(raw, dict):
        return raw
    if raw in (None, ''):
        return {}
    value = parse_json(raw)
    return value if isinstance(value, dict) else None
