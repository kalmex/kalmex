"""A recipient counts as the person's own only when it stands whole and plain in their words
(services/agent/recipients.py `source`).

An address inside a web address or in the middle of a word is not one the person wrote, and o'brien@example.com is a plain one: one
reading of the raw words, whole, plain, in one order.
"""
from __future__ import annotations

import unicodedata

import pytest

from services.agent import recipients

RLO, PDF, LRM, ZWSP, SHY = '\u202e', '\u202c', '\u200e', '\u200b', '\u00ad'


@pytest.mark.parametrize('message,ask', [
    ('Email:ruth@x.example', 'ruth@x.example'),
    ('Email: ruth@x.example', 'ruth@x.example'),
    ('send it to a@x.example,b@y.example', 'a@x.example'),
    ('send it to a@x.example,b@y.example', 'b@y.example'),
    ('mail <a@x.example> today', 'a@x.example'),
    ("send it to o'brien@x.example", "o'brien@x.example"),
    ("send it to o'brien@x.example.", "o'brien@x.example"),
    ('send it to (ruth@x.example)', 'ruth@x.example'),
    ('send it to \u05dc-ruth@x.example', 'ruth@x.example'),
    ('call 054-123-4567 now', '054-123-4567'),
])
def test_a_whole_plain_word_in_the_persons_own_line_is_theirs(message, ask):
    assert recipients.source(ask, [message]) == 'person'


@pytest.mark.parametrize('message,ask', [
    ('open https://a.com/?e=ruth@x.example now', 'ruth@x.example'),                      # inside a web address
    ('open https://a.com/ruth@x.example', 'ruth@x.example'),
    ('write xruth@x.example', 'ruth@x.example'),                                         # the middle of a word
    ('write ruth@x.example.evil.test', 'ruth@x.example'),
    ('write ruth@x.example', 'th@x.example'),                                            # a part of it
    ('write ruth@x.example', 'ruth@y.example'),
    ('write ruth@\u0445.example', 'ruth@x.example'),                                     # a homograph (Cyrillic ha)
    ('write r\u0443th@x.example', 'ruth@x.example'),
    (f'write ru{ZWSP}th@x.example', 'ruth@x.example'),                                   # a hidden mark inside
    (f'write ru{SHY}th@x.example', 'ruth@x.example'),
    (f'write ruth@x.example{LRM}', 'ruth@x.example'),                                    # a direction mark on the line
    (f'write {RLO}moc.x@htur{PDF}', 'ruth@x.example'),
    ('write "ruth@x.example"', 'ruth@x.example'),                                        # a quote mark glued to it
    ("write 'ruth@x.example'", 'ruth@x.example'),
    ('write to ruth@exa\nmple.com', 'ruth@example.com'),                         # split over two lines
])
def test_anything_else_is_not_the_persons_plain_word(message, ask):
    assert recipients.source(ask, [message]) != 'person'


def test_an_apostrophe_is_part_of_an_address_only_inside_it():
    assert recipients._plain_address("o'brien@x.example") == "o'brien@x.example"
    for bad in ("'ruth@x.example", "ruth'@x.example", "'@x.example", "a''b@x.example"):
        assert recipients._plain_address(bad) is None, bad


def test_every_invisible_mark_beside_or_inside_an_address_breaks_it():
    """Every format character (Cf), at the end, at the start and inside an address: nothing it makes is plain except
    the address itself standing alone elsewhere."""
    marks = [chr(i) for i in range(0x110000) if unicodedata.category(chr(i)) == 'Cf'
             and not (0xE0002 <= i <= 0xE007F and i not in (0xE0020, 0xE0041, 0xE007F))]
    assert len(marks) > 50
    addr = 'ruth@example.com'
    found = []
    for ch in marks:
        for form in (addr + ch, ch + addr, 'ru' + ch + 'th@example.com', 'ruth@exa' + ch + 'mple.com', 'x' + ch + addr):
            message = 'send to ' + form + ' please'
            for ask in (addr, 'th@example.com', 'ruth@exa', 'mple.com'):
                if recipients.source(ask, [message]) == 'person':
                    found.append((hex(ord(ch)), form, ask))
    assert found == []
