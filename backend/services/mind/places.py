"""Kalmex's own pages and windows, one list (places.json), and which of them a message means.

A message that is only "open settings" opens in the press that sends it, like "open youtube" (openable.alone): the screen is given
this very list and decides alike (for_screen, frontend/src/hud/chat2/openTabs.js). A page of Kalmex comes before a website of the
same name. One typing mistake counts where only one page can be meant; everything said in another way is for the AI, which has the
list at open_page. Nothing is guarded here: a page a person has no right to says so itself, as when they open it from a menu."""
from __future__ import annotations

import json
import re
from pathlib import Path

from services.mind import can, openable

PLACES = json.loads(Path(__file__).with_name('places.json').read_bytes())['places']
# "the clients page" is "clients". The screen is given this pattern too, so it holds nothing the two languages read differently.
AROUND = r'^(?:(?:the|my|our|your) )*(.+?)(?: (?:page|window|screen|panel))*$'
_AROUND = re.compile(AROUND)
LETTERS = 6                 # a shorter word is too easily another word with one letter changed ("costs", "posts")


def _bare(name: str) -> str:
    return _AROUND.fullmatch(name)[1]


_NAMES = {_bare(name): page for page in PLACES for name in (page['title'].lower(), *page['words'])}
_NEAR = [name for name, page in _NAMES.items() if len(name) >= LETTERS and name not in page.get('strict', ())]


def one_off(a: str, b: str) -> bool:
    """The same word but for one typing mistake: a letter too many, one missing, another one, or two that changed places."""
    n = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    a, b = a[n:], b[n:]
    return a[1:] == b or a == b[1:] or a[1:] == b[1:] or (a[:2] == b[:2][::-1] and a[2:] == b[2:])


def alone(message: str) -> dict | None:
    """The page of a message that is only "open" and its name."""
    said = openable.called_alone(message)
    if said is None:
        return None
    name = _bare(said)
    if page := _NAMES.get(name):
        return page
    if openable.alone(message):
        return None
    near = {_NAMES[known]['place'] for known in _NEAR if known[0] == name[0] and one_off(name, known)}
    return next((page for page in PLACES if near == {page['place']}), None)


# the word as fast fingers write it too; alone it means the window that is open
_CLOSE = re.compile(r'\s*(?:please[\s,]+)?(?:close|clsoe|colse|cloes|clos|cloe|hide|exit)(?:\s+(.+?))??(?:[\s,]+please)?\s*[.!]?\s*', re.I | re.A)
_ANY_WINDOW = frozenset({'window', 'the window', 'this window', 'that window', 'windows', 'the windows', 'all windows', 'all the windows'})


def closes(message: str) -> dict | None:
    """The window of a message that is only "close settings"; {} for "close the window", whichever is open. A page with an address
    of its own is no window over the chat, and "close it" can mean a card: both are for the AI."""
    said = _CLOSE.fullmatch(message or '') if len(message or '') <= openable.LONGEST else None
    if said is None:
        return None
    name = ' '.join((said[1] or '').lower().split())
    if not name or name in _ANY_WINDOW:
        return {}
    page = alone('open ' + name)
    return page if page and not page['place'].startswith('/') else None


def titled(title: str) -> dict | None:
    """The page the AI names: by its title, or by any of its words."""
    return _NAMES.get(_bare(' '.join(str(title or '').lower().split()) or ' '))


GROUPS = ('day', 'work', 'business', 'kalmex', 'settings', 'system')
_ASKS_LIST = re.compile(
    r"what .{0,20}\bcan (?:you|i|we|kalmex) open|"
    r"(?:what|which) .{0,20}\b(?:pages|windows|sections|screens) (?:are there|can i open|can you open|does kalmex have|do you have)|"
    r"(?:list|show|open|all) .{0,20}\b(?:pages|windows|sections|screens)(?: of (?:kalmex|the (?:system|app)))?$")


def asks_list(message: str) -> bool:
    """Whether a short message only asks what there is to open: its answer is the list itself, and no AI writes one from memory."""
    said = ' '.join((message or '').lower().split()).rstrip('?.! ')
    return len(said) <= openable.LONGEST and len(said.split()) <= 9 and bool(_ASKS_LIST.fullmatch(said) or _ASKS_LIST.match(said) and said.endswith(('open', 'there', 'have')))


def listed() -> list[dict]:
    """Every page and window, in its group: [{'group', 'pages': [{'place', 'name'}]}]."""
    return [{'group': g, 'pages': [{'place': p['place'], 'name': p['title']} for p in PLACES if p['group'] == g]} for g in GROUPS]


def for_ai() -> str:
    """The list as the AI reads it at open_page: each title with the first words people use for it."""
    return '; '.join(f"{page['title']} ({', '.join(page['words'][:4])})" for page in PLACES)


# "where do I connect my Gmail", "how can I change the password", "where are my tasks": what is done and with what
_WAY = re.compile(r"(?:(?:hey|hi|hello|ok|okay|so|and|please)[ ,]+)*(?:(?:where|how) (?:do|can|could|should|would) (?:i|we)|(?:where|how) to|(?:show|tell) me (?:where|how) (?:to|i can)|(where(?: is| are|'s|s))) (.+)")
_LITTLE = frozenset(('my', 'our', 'the', 'a', 'an', 'your', 'new', 'another', 'account', 'accounts', 'here', 'please', 'now', 'in', 'to', 'of', 'for', 'with', 'kalmex'))


def _way_key(said: str) -> str:
    return ' '.join(w for w in said.split() if w not in _LITTLE)


_WAYS = {_way_key(f'{does} {what}'): page for page in PLACES for do, things in page.get('ways', {}).items() for does in do.split(', ') for what in things.split(', ')}
_ASKS_WAY = re.compile(r'\b(?:where|how (?:do|can|could|should|would|to)|which (?:page|window|menu))\b|איפה|היכן|איך|כיצד', re.I)


def way(message: str) -> dict | None:
    """The page of a question that can only mean this one. One word more ("how do I get more customers") and it is for the AI."""
    said = ' '.join((message or '').lower().replace('’', "'").split()).rstrip('?.! ') if len(message or '') <= openable.LONGEST else ''
    asked = _WAY.fullmatch(said)
    return asked and _WAYS.get(_way_key(('see ' if asked[1] else '') + asked[2]))


_NAMED = re.compile(r'\b(?:' + '|'.join(re.escape(n) for site in openable.SITES for n in site['names'] if n != 'calendar') + r')\b', re.I)
_JOINS = re.compile(r'connect|\blink|\bkeys?\b|\bmodels?\b', re.I)         # another product, but what it has to do with Kalmex


def way_line(message: str) -> str:
    """What is done on which page, beside every other short question that asks where or how: for a model on the person's computer. The large
    ones look it up with kalmex_help; a small one told it from memory and sent people to Google for the password of Kalmex (27 Dec 2026)."""
    if len(message or '') > openable.LONGEST or not _ASKS_WAY.search(message or '') or _NAMED.search(message) and not _JOINS.search(message):
        return ''
    return ('[The pages of Kalmex and what a person can do there. ' + '; '.join(f"{p['title']}: {p['for']}" for p in PLACES if p.get('for'))
            + '. When they ask where or how one of these things is done, call open_page with that page first, then say in one or two short '
              'sentences what they can do there, and nothing that does not stand here. A page is open only when open_page says so. A question '
              'about their business, or about another product, is answered as that and opens no page. No page does this, so say that Kalmex can '
              'not and open none: ' + '; '.join(f"{c['what']} (instead: {c['nearest']})" for c in can.LIST['cannot']) + '.]')


def one_thing(message: str) -> bool:
    """A question for a way and nothing beside it: the page and what is there are the whole answer."""
    return bool(way_line(message)) and not re.search(r'[,;]|\b(?:and|then)\b', message, re.I) and not _NAMED.search(message)


# "I've opened the Customers page", or the tool written out as words: "open_page with Customers"
_SAYS_OPEN = re.compile(r"\b(?:opened|open_page|(?:is|are) (?:now |already |currently )?open)\b")


def said_open(text: str) -> dict | None:
    """The one page an answer says is open."""
    said = [s for s in re.split(r'(?<=[.!?\n])', text or '') if _SAYS_OPEN.search(s)]
    named = [p for p in PLACES if p.get('for') and any(re.search(rf"\b{re.escape(p['title'])}\b", s) for s in said)]
    return named[0] if len(named) == 1 else None


def for_screen() -> dict:
    names: dict = {}
    for name, page in _NAMES.items():
        names.setdefault(page['place'], []).append(name)
    return {'around': AROUND, 'pages': [{'place': place, 'names': known, 'near': [n for n in known if n in _NEAR]}
                                        for place, known in names.items()]}
