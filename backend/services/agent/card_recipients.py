"""The approval card's recipient list (S18 - B6-P2-REDESIGN, the design ruling of 24 Nov: checks/b6-design/OPEN.md
section 4, item 2).

A recipient read from the person's words is never an allowance: it only becomes a choice on the approval card, which
the person approves as they see it. This is the one place the words reader (services/agent/owner_word.py
`recipient_from_words`) is asked, and what it finds is only the label of an entry:

  person          written plainly in the person's own words (the plain reading of services/agent/recipients.py)
  person_unplain  written whole there, but not plainly (a quote, a mark, a fold, an order that may be drawn otherwise)
  not_in_words    not in the person's words (from a record, only in text they pasted, or the model's own choice)

Each entry's `value` is the exact string the action sends, in the order the action holds them (never the reader's
canonical form): the card draws that value byte for byte in an isolated left-to-right box (frontend/src/hud/chat2/rows/
RecipientBox.jsx), so the bytes sent are the bytes drawn whatever the text around them, and the label never changes
what is sent. `checked` is the one check of a stored list: the values must be the action's recipients exactly.
"""
from __future__ import annotations

from services.agent import recipient_words
from services.agent import recipients as recipients_mod

SOURCES = ('person', 'person_unplain', 'not_in_words')


def build(tool: str, content: dict, owner) -> list[dict]:
    """[{'value', 'source'}] for the recipients of this action, each value exactly as the action sends it."""
    out = []
    texts = [e['text'] for e in owner.entries()] if owner is not None else []
    for value in recipients_mod.values_of(tool, content):
        if owner is not None and owner.recipient_from_words(value) is not None:
            source = 'person'
        elif recipient_words.source(value, texts) == 'person_unplain':
            source = 'person_unplain'
        else:
            source = 'not_in_words'
        out.append({'value': value, 'source': source})
    return out


def checked(tool: str, content: dict, entries) -> list[dict]:
    """The stored list as the card may show it, or ValueError: the values must be the action's recipients exactly, in
    order (a card never draws a string it does not send), each with one of the labels."""
    if not isinstance(entries, list):
        raise ValueError('the recipient list is not a list')
    out = []
    for e in entries:
        if not isinstance(e, dict) or not isinstance(e.get('value'), str) or e.get('source') not in SOURCES:
            raise ValueError('a recipient entry is not one value with its label')
        out.append({'value': e['value'], 'source': e['source']})
    if [e['value'] for e in out] != recipients_mod.values_of(tool, content):
        raise ValueError('the card would draw recipients the action does not send')
    return out
