"""What Kalmex itself knows of the inbox: how many are unread, which mail is the last one, and opening the one just shown.

The mailbox gives these as facts. A model that worked them out from a list counted 12 and 4 where Gmail says 11 and 9, wrote until it
was cut off, and took the last line of its own answer for the last mail. So no model is asked for them.
The mails of an answer stand under it as rows (note `mail.list`), each a link to the mail itself: a model never has to write one.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from difflib import get_close_matches

from services.agent import kinds
from services.agent.connectors import ToolFailed
from services.connectors import gmail
from services.connectors.base import ConnectorError
from services.mind import mail, near, openable, words

ROWS = 10
START = 180                 # characters of the text beside the one mail that was asked for
# "open the second one", "open the one from Harbor Cloud", "the newest?": which mail is meant is worked out from the mails that were just shown,
# never from a list of sentences. These words say what to do or nothing at all; every other word has to fit a mail, or it is for the AI.
_NOUNS = {'email', 'emails', 'mail', 'mails', 'message', 'messages', 'inbox'}
_SEES = {'what', 'whats', 'which', 'whichs', 'show', 'see', 'tell', 'give', 'who', 'whos'}
_FILL = _NOUNS | {'the', 'my', 'that', 'this', 'one', 'it', 'me', 'a', 'an', 'to', 'of', 'from', 'by', 'about', 'is', 'was', 'and', 'for', 'in', 'at', 'i', 'got',
                  'received', 'up', 'gmail', 'on', 'did', 'get', 'came', 'then', 'also', 'with', 'number', 'just', 'again', 'there', 'here'}
_NEWEST = {'last', 'latest', 'newest', 'most', 'recent', 'new'}
_NTH = {'first': 1, '1st': 1, 'second': 2, '2nd': 2, 'third': 3, '3rd': 3, 'fourth': 4, '4th': 4, 'fifth': 5, '5th': 5, 'sixth': 6, '6th': 6, 'seventh': 7,
        '7th': 7, 'eighth': 8, '8th': 8, 'ninth': 9, '9th': 9, 'tenth': 10, '10th': 10, **{str(n): n for n in range(1, 11)}}
NEWEST = 'newest'
_COUNTS = {'many', 'count', 'number', 'amount'}
_AROUND = _FILL | {'how', 'do', 'have', 'are', 'there', 'i', 'all', 'both', 'accounts', 'mailboxes', 'total', 'together', 'exactly', 'still', 'now', 'left', 'waiting', 'so'}


def counts(said: str) -> bool:
    """Whether they ask how many mails there are, unread or at all: no other word, which would mean only some of them."""
    asked = set(said.split())
    return bool(asked & _COUNTS and asked & (_NOUNS | {'unread'}) and asked <= _AROUND | _COUNTS | {'unread', 'new'})


def meant(said: str, shown: list) -> tuple[str, object] | None:
    """('open' or 'see', the mail that is meant): one of `shown` (the newest first), or NEWEST, which the mailbox is asked for. None: the
    words fit none of them, or more than one."""
    words_ = said.split()
    opens = 'open' in words_
    rest = [w for w in words_ if w not in _FILL and w not in _SEES and w != 'open']
    named = [w for w in rest if w not in _NTH and w not in _NEWEST]
    nth, newest = [_NTH[w] for w in rest if w in _NTH], any(w in _NEWEST for w in rest)
    if not words_ or len(words_) > 10 or len(nth) > 1:
        return None
    fits = [m for m in shown if all(near.best(w, set(near.words(f"{m['who']} {m['address']} {m['subject']}"))) for w in named)]
    if named and not fits:
        return None
    if nth:
        one = fits[nth[0] - 1] if nth[0] <= len(fits) else None
    elif newest:
        # "the last one" is about mails only right after an answer that showed some
        one = fits[0] if named else NEWEST if shown or _NOUNS & set(words_) else None
    elif named:
        one = fits[0] if len(fits) == 1 else None
    else:
        one = shown[0] if len(shown) == 1 and opens else None
    # what is in a mail is told by the AI, which reads it whole; Kalmex itself opens one, or says which is the newest
    return ('open' if opens else 'see', one) if one and (opens or one is NEWEST) else None


def before(ctx) -> str | None:
    """For the AI: the mails under the last answer, numbered as the person sees them, so every other way of pointing at one is understood. Who
    wrote them and their subjects stand in the read before it and never here: a stranger's words are no part of a note of Kalmex."""
    shown = _shown_before(ctx)
    return words('mail.before', mails=json.dumps([{'n': n, 'mail_id': m['id'], 'time': m['time']}
                                                  for n, m in enumerate(shown, 1)], ensure_ascii=False)) if shown else None


_LOOKS = re.compile(rf"(?:check|show|list|see|read|get|find|search|look|go over|summari[sz]e|give me|any|are there|do i have|whats|what is|what are|did i get)\b.*\b(?:e-?mails|mails|inbox|mailbox|my e-?mail|my mail)\b.*")
_WRITES = re.compile(r"\b(?:write|send|reply|answer|draft|forward|delete|save|how many)\b")


_WORDS = ('unread', 'emails', 'email', 'mails', 'mail', 'inbox', 'latest', 'newest', 'message', 'messages', 'many', 'open', 'check', 'have')
_PROPER = {'meny': 'many', 'last': 'last', 'often': 'often'}          # too short to be guessed, or a word of its own


def _said(message: str) -> str:
    """The message in plain words: no signs at all, and a mistyped word of the inbox as it is meant. "how many unread emails do i have/" went
    to the model because of its last sign, and the model counted wrong."""
    if len(str(message or '')) > openable.LONGEST:
        return ''                                          # no short question about the inbox: the AI reads it
    text = re.sub(r"[^\w\s-]+", ' ', str(message or '').lower().replace('\u2019', "'").replace("'", '')).replace('_', ' ')
    said = ' '.join(w if w in _WORDS or len(w) < 4 else _PROPER.get(w) or next(iter(get_close_matches(w, _WORDS, 1, 0.8)), w) for w in text.split())
    return re.sub(r'^(?:(?:please|can you|could you|ok|hey|kalmex|so|and) )+|(?: (?:please|now|today|right now))+$', '', said)


def asks_list(message: str) -> bool:
    """A short message that wants to see mails: they stand under the answer as rows."""
    said = _said(message)
    return len(said.split()) <= 12 and bool(_LOOKS.fullmatch(said)) and not _WRITES.search(said)


async def numbers(ctx) -> dict:
    """Gmail's own numbers of each inbox, beside every look at the mails, whatever was asked: a list holds only a part, and a small model
    counted it three times and was wrong each time. A look never fails for them."""
    try:
        return {'whole_inboxes': [{'mailbox': b['mailbox'], 'unread': b['unread'], 'in_all': b['all']} for b in await gmail.unread(ctx)],
                'how_many': 'whole_inboxes is exact. The messages below are only some of them: never count those.'}
    except Exception:  # noqa: BLE001 - the look itself says what is wrong with the connection
        return {}


def show(ctx, found) -> int:
    """These mails under the answer, the newest first, beside those an earlier look of this answer put there."""
    note = next((n for n in ctx.notes if n.get('key') == 'mail.list'), None)
    rows = {m['id']: m for m in (note or {}).get('mails') or ()}
    for m in found or ():
        if link := mail.url(m):
            name, _, address = mail.writer(m.get('sender')).rpartition(' <')
            rows[m['id']] = {'id': m['id'], 'who': name or address, 'address': address.rstrip('>'), 'subject': str(m.get('subject') or '')[:300],
                             'time': str(m.get('time') or ''), 'unread': bool(m.get('unread')), 'mailbox': m['mailbox'], 'url': link}
    if not rows:
        return 0
    if note is None:
        ctx.notes.append(note := {'key': 'mail.list'})
    note['mails'] = sorted(rows.values(), key=lambda m: _at(m['time']), reverse=True)[:ROWS]
    note['today'] = _now(ctx).partition(',')[0]
    return len(note['mails'])


def _at(time: str) -> datetime:
    try:
        return datetime.strptime(time, '%d %b %Y, %H:%M')
    except ValueError:
        return datetime.min


def _now(ctx) -> str:
    return gmail.received_local({'internal_ms': datetime.now(timezone.utc).timestamp() * 1000}, getattr(ctx, 'timezone', None))


def _listed(notes) -> list:
    return next((n.get('mails') or [] for n in notes or () if n.get('key') == 'mail.list'), [])


def _shown_before(ctx) -> list:
    return _listed(ctx.previous.get('notes'))


def _shown_lately(ctx, said: str) -> list:
    """The mails of the last few answers: every one of them by its name, a number only in the newest list."""
    lists = [mails for notes in ctx.lately if (mails := _listed(notes))]
    if any(w in _NTH for w in said.split()):
        return lists[0] if lists else []
    return list({m['id']: m for mails in reversed(lists) for m in mails}.values())


# after "how many unread mails do I have": the same question once more, or its mails
_AGAIN = frozenset(('now', 'again', 'check again', 'once more', 'look again', 'refresh', 'what about', 'how about'))
_THEM = frozenset(('list', 'list them', 'list all', 'list them all', 'show', 'show them', 'show me', 'show me them', 'show all', 'show them all', 'which', 'which ones', 'which are they',
                   'what are they', 'who from', 'from who', 'from whom', 'who are they from', 'see them', 'let me see', 'let me see them'))


def _counted(ctx) -> str | None:
    """'unread' or 'all': what the answer before this one counted."""
    return next((n.get('counted') for n in ctx.previous.get('notes') or () if n.get('key') == 'mail.list'), None)


def named(ctx, text: str) -> None:
    """The mails read for this message that its answer names by their subject stand under it as rows, so each has its link, however they were
    asked for and whichever model wrote ("list them" got a typed list with no links)."""
    if any(n.get('key') in ('mail.list', 'mail.draft') for n in ctx.notes):          # a draft's card shows its mail
        return
    plain = lambda t: ' ' + ' '.join(re.sub(r'[\W_]+', ' ', str(t or '').casefold()).split()) + ' '  # noqa: E731
    said = plain(text)
    show(ctx, [m for m in ctx.mails_read.values() if len(subject := plain(m.get('subject'))) >= 8 and subject in said])


async def answer(ctx, message: str, look) -> tuple[str, list] | None:
    """The answer to such a message and the reads behind it, or None: anything else is for the AI. `look(args)` is one search_mail,
    recorded as if the AI had asked for it, so the next message knows these mails."""
    if kinds.off(ctx, 'read'):                                  # the AI says so, when it is told at its look
        return None
    said, before_ = _said(message), _shown_before(ctx)
    try:
        if counts(said):
            return await _count(ctx, look, 'unread' in said.split() or 'new' in said.split())
        if (said in _AGAIN or said in _THEM) and (counted := _counted(ctx)):
            return await _count(ctx, look, counted == 'unread', ROWS if said in _THEM else 5)
        point = meant(said, before_)
        if point is None and _NOUNS & set(said.split()):       # they say "mail", so one of a few answers back is meant
            point = meant(said, _shown_lately(ctx, said))
        if point is not None:
            way, which = point
            return await _last(ctx, look, way == 'open') if which is NEWEST else (_opened(ctx, which['url']), [])
    except (ConnectorError, ToolFailed):
        return None                                             # no mailbox, or it does not answer: the AI says what is wrong
    return None


async def _count(ctx, look, unread_alone: bool, rows: int = 5):
    boxes = await gmail.unread(ctx)
    total, in_all = sum(b['unread'] for b in boxes), sum(b['all'] for b in boxes)
    every = '' if unread_alone else ' ' + words('mail.in_all', total=f'{in_all:,}')
    if not total:
        return words('mail.unread.none') + every, []
    reads = []
    found = await look({'unread_only': True, 'limit': rows}, reads)
    if show(ctx, found):
        next(n for n in ctx.notes if n.get('key') == 'mail.list')['counted'] = 'unread' if unread_alone else 'all'
    each = ', '.join(f"{b['unread']} in {b['mailbox']}" for b in boxes)
    text = words('mail.unread.one', total=total, mailbox=boxes[0]['mailbox']) if len(boxes) == 1 else words('mail.unread.all', total=total, each=each)
    return text + every + '\n\n' + words('mail.unread.newest'), reads


async def _last(ctx, look, opens: bool):
    reads = []
    found = await look({'limit': 1}, reads)
    if not found or not show(ctx, found):
        return None
    note = next(n for n in ctx.notes if n.get('key') == 'mail.list')
    if opens:
        return _opened(ctx, note['mails'][0]['url']), reads
    note['mails'][0]['start'] = ' '.join(str(found[0].get('text') or '').split())[:START]
    return words('mail.last'), reads


def _opened(ctx, url: str) -> str:
    ctx.opens(url=url, what='mail', now=True)
    return words('mail.opened')


def from_result(result) -> list:
    """The mails of a kept search_mail result."""
    try:
        got = json.loads(result.content)
    except (TypeError, ValueError):
        return []
    return [m for m in got.get('messages') or () if isinstance(m, dict) and m.get('id') and m.get('mailbox')] if isinstance(got, dict) else []
