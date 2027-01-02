"""The limits of reading figures out of a text: how much is read.

The text was written by a person or a page, so it has no shape or size that can be trusted. What lies outside these limits is
no value: it is skipped, never an error.

| Limit | Value | What happens past it |
| SOURCE_CHARS | 50,000 characters of one source text | the rest is not read |
| TOTAL_CHARS | 250,000 characters of all sources of a request | later sources are not read |
| CHUNK_CHARS | 3,000 | a longer source text is read in pieces cut at a line or sentence end (each piece read once and kept) |
| NUMBER_DIGITS | 24 digits, finite | a longer or infinite number is no value |

Deterministic; no model call.
"""
from __future__ import annotations

SOURCE_CHARS = 50_000
TOTAL_CHARS = 250_000
CHUNK_CHARS = 3_000
NUMBER_DIGITS = 24


def cut(text: str, size: int) -> tuple[str, bool]:
    """The text up to `size` characters, cut at the last white space before it; and whether anything was cut."""
    if len(text) <= size:
        return text, False
    at = max(text.rfind(' ', 0, size), text.rfind('\n', 0, size))
    return text[:at if at > size // 2 else size], True


def pieces(text: str, size: int = CHUNK_CHARS) -> list[str]:
    """A long text in pieces of at most `size`, each cut at a line end, else a sentence end, else white space."""
    out = []
    start = 0
    n = len(text)
    while n - start > size:
        hi = start + size
        at = text.rfind('\n', start + size // 3, hi)
        if at < 0:
            at = max(text.rfind('. ', start + size // 3, hi), text.rfind('? ', start + size // 3, hi),
                     text.rfind('! ', start + size // 3, hi))
            at = at + 1 if at >= 0 else -1
        if at < 0:
            at = text.rfind(' ', start + size // 3, hi)
        if at <= start:
            at = hi
        out.append(text[start:at])
        start = at
    out.append(text[start:])
    return out
