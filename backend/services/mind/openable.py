"""Which web addresses may be opened without asking. This is the one place that lets an address in: the words of the person, a
handle they saved in words of their own, and what was read in this chat without a card. An address allowed on a card stays with
its card (`by_card`), and what another chat or a background job of one read is only text here. Whoever wants an address in asks
here; nothing else in this folder writes to the list (backend/tests/test_mind_openable.py reads the code for that)."""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

from services.agent import words
from services.agent.trusted_links import PERSON, SEARCH, PersonMessage, address_of
from services.mind import near
from services.stated_facts import store, terms


SITES = json.loads(Path(__file__).with_name('sites.json').read_bytes())['sites']
_SHORT = frozenset(n for site in SITES for n in site['names'] if len(n) < 3)      # "ig": near.words leaves so short a word out
# The whole message is "open" or "go to" and a name, whatever its case, with "please" or a dot. The screen is given this very
# pattern (accounts.for_screen) and reads it the same way: letters of ASCII alone, and no other space than these.
ALONE = r'^[ \t\r\n]*(?:please[ \t\r\n,]+)?(?:open|go[ \t]+to)[ \t]+(.+?)(?:[ \t\r\n,]+please)?[ \t\r\n]*[.]?[ \t\r\n]*$'
_ALONE = re.compile(ALONE, re.I | re.A)
# A longer message is no short command, and no pattern is run over it: spaces fit several parts of such a pattern, so its time grows with the
# cube of the length, and one message of 1,600 signs held the whole server for eight seconds (security reading, 27 Dec 2026).
LONGEST = 200


def _bare(host: str) -> str:
    return host.removeprefix('www.')


def _spoken(texts) -> set[str]:
    """The words of these texts, and two that stand beside each other: "google maps"."""
    out = set()
    for text in texts:
        row = near.words(text or '')
        out.update(row, (f'{a} {b}' for a, b in zip(row, row[1:])), _SHORT & set(re.findall(r'\w+', near.fold(text or ''))))
    return out


def _whole(text) -> dict[str, str]:
    """The words of a text as a handle is one: without the signs around them, by their small letters."""
    return {w.strip('@.,;:!?()[]"\'').casefold(): w.strip('@.,;:!?()[]"\'') for w in words.words(str(text or ''))}


def called_alone(message: str) -> str | None:
    """The name in a message that is only "open" and a name, in small letters."""
    said = _ALONE.fullmatch(message) if len(message) <= LONGEST else None
    return re.sub(r'[ \t\r\n]+', ' ', said[1].lower()) if said else None


def alone(message: str) -> dict | None:
    """The site of a message that is only "open youtube": what the screen opens in the press that sends it, before any AI. Safe
    because the words are the whole message, typed and sent by the person in that press, and the address is the one of sites.json:
    nothing that was read is looked at, and nothing beside the name is taken from the message."""
    name = called_alone(message)
    return next((site for site in SITES if name in site['names']), None)


def _way(address, site: dict) -> bool:
    return any((_bare(way.host), way.path.rstrip('/')) == (_bare(address.host), address.path.rstrip('/'))
               for way in map(address_of, (site['address'], *site.get('also', ()))))


def front(address) -> dict | None:
    """The site whose front page this address is, written in one of the ways of sites.json."""
    if not address or address.scheme != 'https' or address.port != 443 or address.query:
        return None
    return next((site for site in SITES if _way(address, site)), None)


def _asks(ctx, url: str):
    """The address the AI names for a site or a handle, when it is a plain one and a person is there who may have named it."""
    address = address_of(url)
    if not address or address.scheme != 'https' or address.port != 443 or address.query or '#' in url or '?' in url or '%' in url:
        return None
    return None if getattr(ctx, 'job_id', None) or not hasattr(ctx, 'typed_here') else address


def _handle(address, site: dict) -> str | None:
    """The handle this address holds on this site, in small letters."""
    if 'profile' not in site or not any(_bare(address_of(x).host) == _bare(address.host) for x in (site['address'], *site.get('also', ()))):
        return None
    handle = re.fullmatch(r'/@?([a-zA-Z0-9_][a-zA-Z0-9_.-]{1,60})/?', address.path)
    return handle and handle[1].casefold()


def _profile(site: dict, handle: str) -> str:
    return address_of(address_of(site['address']).text() + site['profile'] + handle).text()


def named(ctx, url: str) -> str | None:
    """A well-known site the person names, or a handle they typed on one. The address is the one in sites.json: the AI only says
    which site it means, so after a mail or page was read nobody else can choose where the name leads or put a word into it."""
    if (address := _asks(ctx, url)) is None:
        return None
    typed = ctx.typed_here or [ctx.question]
    here = _spoken(typed[-1:])
    for site in SITES:
        if _way(address, site) and any(n in here or near.best(n, here) for n in site['names']):
            return address_of(site['address']).text()
        if (handle := _handle(address, site)) and (own := _whole(typed[-1]).get(handle)):
            fields = (ctx.previous.get('form') or {}).get('fields') or ()
            asked = _spoken([*typed[-2:], ctx.previous.get('text'), *(f.get('label') for f in fields)])     # "send me your Instagram handle"
            if any(n in asked for n in site['names']):
                return _profile(site, own)
    return None


def _of(texts) -> list[dict]:
    """The sites with profiles these texts name."""
    said = _spoken(texts)
    return [site for site in SITES if 'profile' in site and any(n in said for n in site['names'])]


async def saved(ctx, url: str) -> str | None:
    """A handle that is the whole value of a saved fact of this person or their business counts like one they typed: "check my IG".
    The site is one of sites.json that has profiles, and this very message names it, in the person's own typed words.

    Nobody else gets a word in, also after something was read here. The AI can only point at a value that is saved, nothing can be
    put into the address. A value that may be something else (a code, a name) is no handle: it begins with @, or the person's own
    words for the fact name this very site; and a handle of one site is not tried on another. What the AI called the fact does not
    make it one. And the handle is the person's own word (`_own_word`): that a fact is saved says only that they pressed yes, and a
    mail or a page may have put it there."""
    if (address := _asks(ctx, url)) is None:
        return None
    here = _spoken((ctx.typed_here or [ctx.question])[-1:])
    for site in SITES:
        if not (handle := _handle(address, site)) or not any(n in here for n in site['names']):
            continue
        for fact in getattr(ctx, 'facts', ()):
            value = str(fact.get('value') or '').strip()
            theirs = fact.get('scope') == 'business' or str(fact.get('person_id')) == str(ctx.person_id)
            if value.removeprefix('@').casefold() != handle or not theirs:
                continue
            # in the Facts window they typed the value under its name
            own = _of([store.person_words(fact), fact.get('label') if fact.get('source_kind') == 'screen' else ''])
            about = own + _of([fact.get('label')])
            if (site in own or value.startswith('@') and (site in about or not about)) and await _own_word(ctx, fact, handle):
                return _profile(site, value.removeprefix('@'))
    return None


async def _own_word(ctx, fact: dict, handle: str) -> bool:
    """Whether the person who saved this fact wrote the handle themselves: in the Facts window, or in the message the fact comes
    from. Not when it stands there only in a text they pasted or forwarded, or in an answer or a question Kalmex had offered them,
    whose words can come from a mail. A message this person can not read (a colleague's own chat, one that is gone) proves nothing."""
    if handle not in _whole(store.person_words(fact)):
        return False
    return fact.get('source_kind') == 'screen' or await asyncio.to_thread(_typed_in_chat, ctx.client, ctx.workspace_id, fact, handle)


def _typed_in_chat(client, workspace_id: str, fact: dict, handle: str) -> bool:
    turn = fact.get('source_turn_id')
    rows = (client.table('kalmex_requests').select('message,origin,conversation_id,created_at').eq('user_id', workspace_id)
            .eq('id', str(turn)).limit(1).execute().data or []) if turn else []
    if not rows or rows[0]['origin'] not in ('person', 'retry'):            # a tapped card or a word of Kalmex itself
        return False
    message, pasted = rows[0]['message'], terms.pasted_spans(rows[0]['message'])
    typed = ''.join(' ' if any(a <= n < b for a, b in pasted) else c for n, c in enumerate(message)) if pasted else message
    if handle not in _whole(typed):
        return False
    forms = (client.table('kalmex_request_answers').select('form').eq('user_id', workspace_id)
             .eq('conversation_id', str(rows[0]['conversation_id'])).not_.is_('form', 'null').lt('created_at', rows[0]['created_at'])
             .order('created_at', desc=True).limit(200).execute().data or [])
    offered = json.dumps([r['form'] for r in forms], ensure_ascii=False)
    return handle not in offered.casefold()


def by_card(ctx, url) -> bool:
    """Whether this address was allowed on a card of this chat. That yes is for this address alone: the page behind it may
    offer a link for every answer it wants, so its links ask for themselves, and nothing else of its site is fetched."""
    from services.mind import actions
    address = address_of(url)
    return address is not None and any(
        (payload := row.get('payload') or {}).get('tool') == 'open_link' and payload['content'].get('address') == address.text()
        and actions.state_of(row) == 'done' for row in getattr(ctx, 'actions', {}).values())


def said(ctx, message: str, ref: str) -> None:
    """The addresses the person wrote."""
    ctx.links.add_person_message(PersonMessage(message, ref))


def read(ctx, url, *, page: str | None = None, label: str | None = None, by_name: bool = False) -> bool:
    """An address a web tool found or read in this chat; with `page`, one that page led to, or its link `label`. Refused when
    a card allowed it or that page, or it was read by its `named` address alone. True: it opens without asking now."""
    if by_name or not isinstance(url, str) or by_card(ctx, url) or page is not None and by_card(ctx, page):
        return False
    if page is None:
        ctx.links.merge([{'url': url, 'source': SEARCH, 'ref': 'read here'}])
    else:
        ctx.links.add_page_link(url, page, label=label)
    return ctx.links.source_of(url) is not None


def found_again(ctx, answer: dict) -> None:
    """The addresses an earlier answer of this chat kept, those of them that opened without asking then."""
    for x in answer.get('links') or ():
        if x.get('free') is True:
            read(ctx, x.get('url'))
