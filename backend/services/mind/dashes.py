"""Kalmex writes the plain hyphen, never a long dash, whatever model writes for it.

The instruction asks for it and a small model does not always listen, so the words pass here: an answer while it is written (Stream)
and whole (short), and the texts it writes for somebody (texts). A range or a pair keeps its shape ("5-7", "Paris-London"); a dash
between words stands with a space on each side."""
from __future__ import annotations

import re

_LONG = '\u2013\u2014\u2015'
_ANY = re.compile(f'[{_LONG}]')
_RUN = rf'[{_LONG}](?:[ \t]*[{_LONG}])*'                                  # several in a row are one
_STEPS = (
    (re.compile(rf'(?m)^([ \t]*){_RUN}[ \t]*'), r'\1- '),            # a line that starts with one is a list
    (re.compile(rf'(?<=\d)[{_LONG}](?=\d)|(?<=[^\s{_LONG}])\u2013(?=[^\s{_LONG}])'), '-'),
    (re.compile(rf'[ \t]*{_RUN}[ \t]*(?=\S)'), ' - '),
    (re.compile(rf'[ \t]*{_RUN}'), ' -'),                            # the last thing of a line
)
_OPEN = re.compile(rf'[ \t]*(?:{_RUN}[ \t]*)?\Z')
# what these tools are given to write for somebody; an id, a quote or a search keeps its characters
_WRITTEN = ('subject', 'text', 'title', 'note', 'notes')
_WRITERS = frozenset({'write_draft', 'save_draft', 'send_draft', 'create_document', 'save_task', 'add_calendar_block'})


def short(text: str) -> str:
    if not text or not _ANY.search(text):
        return text
    for pattern, to in _STEPS:
        text = pattern.sub(to, text)
    return text


def texts(tool: str, args: dict) -> dict:
    if tool not in _WRITERS:
        return args
    return {k: short(v) if k in _WRITTEN and isinstance(v, str) else v for k, v in args.items()}


class Stream:
    """`on_text` with the words made short on their way: a dash waits for what follows it, with the spaces before it."""

    def __init__(self, on_text):
        self.on_text, self.held, self.before = on_text, '', '\n'

    def __call__(self, piece: str) -> None:
        text = self.held + piece
        cut = _OPEN.search(text).start()
        self.held = text[cut:]
        self._out(text[:cut])

    def _out(self, text: str) -> None:
        if text:
            text = short(self.before + text)[1:]
            self.before = text[-1]
            self.on_text(text)

    def end(self) -> None:
        held, self.held = self.held, ''
        self._out(held)

    def drop(self) -> None:
        self.held, self.before = '', '\n'
