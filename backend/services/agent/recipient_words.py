"""Whether an address, a number or a name is the person's own words.

Why it failed: a recipient counted as written by the person when it stood inside something that is not their line:
pasted, quoted or forwarded text, a web address, the middle of a word, a line drawn in another order; and a plain
address with an apostrophe (o'brien@example.com) was refused as not plain.
The general feature: one reading decides it, from the raw words. The address, number or name stands whole, in plain
visible characters, in a line read in one order (services/agent/recipients.py: `plain_reading`, `checked`); and the
text it stands in is the person's own, not pasted, quoted or forwarded (services/stated_facts/terms.py:
`pasted_spans`, the same cut the saved facts use). `Email:ruth@x.example`, `a@x.example,b@y.example`, `<a@x.example>` and
`o'brien@x.example` are plain; everything else is `person_unplain` (written whole but not plainly) or None, and the
person is asked first.

Its callers: the recipient labels of the approval card (services/agent/card_recipients.py `build`) and the words
reader it asks (services/agent/owner_word.py `recipient_from_words`). Every sending stands on that card.
"""
from __future__ import annotations

from services.agent import recipients


def own_text(text: str) -> str:
    """The text without its pasted, quoted or forwarded parts: each is replaced by a line break, so what stood on both
    sides of it never joins into one word."""
    from services.stated_facts import terms
    text = str(text or '')
    spans = sorted(terms.pasted_spans(text))
    out, at = [], 0
    for start, end in spans:
        if start > at:
            out.append(text[at:start])
        out.append('\n')
        at = max(at, end)
    out.append(text[at:])
    return ''.join(out)


def source(recipient, texts) -> str | None:
    """`person` when this recipient stands whole and plain in the person's own words; `person_unplain` when it stands
    whole there but not plainly (a quote, a mark, a fold, an order that may be drawn otherwise); None otherwise, among
    them every recipient that stands only in pasted, quoted or forwarded text."""
    texts = [texts] if isinstance(texts, str) else [t for t in texts or [] if isinstance(t, str)]
    return recipients.source(recipient, [own_text(t) for t in texts])
