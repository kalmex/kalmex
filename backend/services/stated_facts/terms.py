"""The words of facts: the name a fact is kept under, and the parts of a message that are pasted, quoted or forwarded."""
from __future__ import annotations

import re
import unicodedata
import uuid

SUBJECT = re.compile(r'^[a-z0-9][a-z0-9_.:-]{0,119}$')


# where pasted, quoted or forwarded text starts inside a message
_PASTE_START = re.compile(
    r'^-{2,}\s*(?:forwarded|original) message|^begin forwarded message|^(?:from|sent|to|subject|date):\s'
    r'|^>|^-{3,}\s*$|^(?:here is|here\'s|this is) (?:what|the (?:mail|email|e-mail|message|text|post|ad|page))'
    r'|^(?:he|she|they|the supplier|the customer|[A-Z][a-z]+) (?:wrote|writes|sent|said in (?:his|her|their) message):'
    r'|^הודעה (?:שהועברה|מקורית)|^(?:מאת|נשלח|אל|נושא):\s|^(?:הנה|זה) מה ש\S+ (?:כתב|כתבה|שלח|שלחה)',
    re.I | re.M)


# the person says they paste, copy or forward a text, then a colon: what follows is that text ("Pasting the text
# of our old website, just so you know: ...")
_PASTE_SAID = re.compile(
    r'(?<!\w)(?:past(?:e|ed|ing)|copied|copying|forward(?:ed|ing)|'
    r'מדביק|מדביקה|הדבקתי|מעתיק|מעתיקה|העתקתי|מעביר|מעבירה|העברתי)(?!\w)[^.:\n]{0,160}:', re.I)
# a text inside single quotation marks of 40 characters or more (an apostrophe inside a word does not end it)
_SINGLE_QUOTED = re.compile(r"(?:(?<=[\s:(])|^)['‘‚]((?:[^'‘’\n]|(?<=\w)['’](?=\w)){40,})['’](?=[\s.,;!?)]|$)", re.M)


def pasted_spans(message: str) -> list[tuple[int, int]]:
    """The parts of the message that are pasted, quoted or forwarded text: from a forwarding header, a quoted line
    ("> ..."), a line that introduces someone else's text, or the person's own word that they paste, copy or forward
    a text, to the end of that block (an empty line ends a quoted block of "> " lines); text inside double quotation
    marks of 80 characters or more, or single ones of 40 or more."""
    text = message or ''
    spans = []
    for m in _PASTE_START.finditer(text):
        start = m.start()
        if text[start:start + 1] == '>':
            end = start
            for line in text[start:].splitlines(keepends=True):
                if not line.lstrip().startswith('>'):
                    break
                end += len(line)
        else:
            end = len(text)
        spans.append((start, end))
    for m in _PASTE_SAID.finditer(text):
        spans.append((m.end(), len(text)))
    for m in re.finditer(r'["“„«]([^"”»]{80,})["”»]', text):
        spans.append((m.start(1), m.end(1)))
    for m in _SINGLE_QUOTED.finditer(text):
        spans.append((m.start(1), m.end(1)))
    return spans


def subject(value: str, label: str) -> str:
    """A short lowercase dotted key for a thing (basic_tune_up.price), made from what the model gave or the label."""
    text = unicodedata.normalize('NFKD', (value or '').strip().lower())
    text = re.sub(r'[^a-z0-9_.:-]+', '_', text).strip('_.:-')
    if not SUBJECT.match(text or ''):
        text = re.sub(r'[^a-z0-9]+', '_', unicodedata.normalize('NFKD', (label or '').lower())).strip('_')
        text = ('fact.' + text)[:120] if text else 'fact.' + uuid.uuid4().hex[:8]
    return text[:120]
