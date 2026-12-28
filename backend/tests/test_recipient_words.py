"""S18.339 part 3: a recipient counts as the person's own only when it stands whole, plain and in the person's own
lines (services/agent/recipient_words.py).

Why it failed: an address inside a web address, a quoted or pasted email, or the middle of a word could be taken as
written by the person; and o'brien@example.com was refused as not plain.
The general feature: one reading of the raw words, whole, plain, one order, the person's own text only.
"""
from __future__ import annotations

import unicodedata

import pytest

from services.agent import recipient_words as rw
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
    assert rw.source(ask, [message]) == 'person'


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
    ('> ruth@x.example', 'ruth@x.example'),                                              # a quoted mail
    ('Here is what she wrote:\n> please reply to ruth@x.example', 'ruth@x.example'),
    ('-----Original Message-----\nFrom: ruth@x.example\nHi', 'ruth@x.example'),          # forwarded text
    ('Pasting the email, just so you know: write to ruth@x.example', 'ruth@x.example'),  # pasted text
    ('write to ruth@exa\nmple.com', 'ruth@example.com'),                         # split over two lines
])
def test_anything_else_is_not_the_persons_plain_word(message, ask):
    assert rw.source(ask, [message]) != 'person'


def test_the_persons_own_line_beside_a_pasted_one_still_counts():
    message = 'Please write to ruth@x.example about this.\n\n> also cc dana@y.example'
    assert rw.source('ruth@x.example', [message]) == 'person'
    assert rw.source('dana@y.example', [message]) is None


def test_text_before_and_after_a_pasted_block_never_joins_into_one_word():
    message = 'ru\n> pasted line\nth@x.example'
    assert rw.source('ruth@x.example', [message]) is None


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
                if rw.source(ask, [message]) == 'person':
                    found.append((hex(ord(ch)), form, ask))
    assert found == []


def test_the_card_labels_an_address_that_stands_only_in_pasted_text_as_not_the_persons():
    from services.agent import card_recipients
    from services.agent.owner_word import OwnerWord
    pasted = 'Answer this mail:\n> From: ruth@x.example\n> Can you confirm?'

    def label(text):
        owner = OwnerWord()
        assert owner._add('message', text, 'p', '', 't1')
        return [e['source'] for e in card_recipients.build('send_email', {'to': 'ruth@x.example'}, owner)]
    assert label('Write to ruth@x.example please') == ['person']
    assert label(pasted) == ['not_in_words']
