"""The people in a mail's header. The header is written by whoever sends the mail, and Python's own reader calls itself once for every
"(" or ":" in it: 2 KB of them end in a RecursionError, and one such mail in the inbox ended every search that found it (26 Dec 2026).
Nobody is taken from a header that can not be read. Every place that reads people from a header imports from here
(backend/tests/test_mail_people.py)."""
from __future__ import annotations

from email import utils


def getaddresses(values) -> list[tuple[str, str]]:
    try:
        return utils.getaddresses(values)
    except RecursionError:
        return [('', '')]


def parseaddr(value: str) -> tuple[str, str]:
    try:
        return utils.parseaddr(value)
    except RecursionError:
        return '', ''
