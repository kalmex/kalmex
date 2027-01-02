"""What the person asked to open in their own browser: a web page, or something Kalmex made here.

Only a verified destination opens by itself, and the screen is told its address the moment it is known (Ctx.opens), not when the
answer is written. A message that is only "open youtube" was opened by the screen in the press that sent it (by_the_screen).
Other addresses stand whole on a button. A confirmation applies to the previous answer's button alone, only while nothing from
outside was read here, and never gives the page reader permission. Which account a Google site opens with: accounts.py.
"""
from __future__ import annotations

import asyncio
import json
import re
import uuid

from services.agent.trusted_links import PERSON, SEARCH, address_of
from services.mind import accounts, actions, mail, near, openable, places, words

KINDS = {'send_draft': 'mail', 'save_draft': 'draft', 'add_calendar_block': 'entry'}


def received(ctx, mail_id: str) -> dict:
    link = ctx.mail_links.get(mail_id)
    if not link:
        return {'error': 'No mail with this id was read or listed here.', 'try': 'Use the id from search_mail or read_mail.'}
    ctx.opens(url=link, what='mail', now=True)
    return _opens('mail')


def _led(ctx, address) -> bool:
    """Whether something here that is not the person's could have chosen this address: whatever was read, or the name of an attached
    file that a part of the address stands in."""
    return bool(ctx.outside or getattr(ctx, 'aside', None) or set(near.words(address.host.replace('.', ' ')))
                & {word for _, name in getattr(ctx, 'names', ()) for word in near.words(name)})


def called(ctx, address) -> bool:
    """The front page of a site whose name the person said ("open youtube"), also with a typing mistake. A known name can
    stand before any ending, on anybody's site, so this counts only while nothing was read here that could have chosen it."""
    if _led(ctx, address) or address.path != '/' or address.query or address.port not in (80, 443):
        return False
    labels = address.host.removeprefix('www.').split('.')
    name = labels[:-2] if len(labels) > 2 and len(labels[-2]) <= 3 else labels[:-1]
    words = near.words(' '.join(m for _, m in ctx.said_here))
    said = {*words, *(a + b for a, b in zip(words, words[1:]))}
    return bool(name) and all(part in said or (not any(c.isdigit() for c in part) and near.best(part, said))
                              for part in (near.fold(label).replace('-', '') for label in name))


def shown(ctx, whole: str) -> bool:
    """The person wrote this very address, a search found it, or it is a page that was read here."""
    return ctx.links.source_of(whole) in (PERSON, SEARCH) or whole in {a.text() for a in map(address_of, (
        x['url'] for x in ctx.sources if x.get('free'))) if a}


async def by_the_screen(ctx, message: str, opened: dict) -> str | None:
    """The answer to a message that is only "open youtube" or "open settings", which the screen opened in the very press that sent
    it: no AI, and no look at the chat. None: it is anything else, or the screen says an address this site does not open at; then the
    AI answers.

    What the screen says (`opened`: the address, and whether the browser let the tab open) decides only the words. That the message
    is such a one is found here again (openable.alone), and the address is taken only when it is one Kalmex would open itself, so
    the button and the record hold what stands in the tab, and "is open" is never said of a tab that was held back."""
    if page := places.alone(message):
        if opened['address'] != page['place']:
            return None
        ctx.on_open = None
        ctx.opens(place=page['place'], name=page['title'], now=True)
        return words('open.place', name=page['title'])
    site = openable.alone(message)
    account = dict(await accounts.ways(ctx, site)).get(opened['address']) if site else None
    if account is None:
        return None
    ctx.on_open = None                                          # it was opened, or held back, already: no screen is told to open it
    ctx.opens(url=opened['address'], name=_name(opened['address'], account), now=True)
    return words('open.done' if opened['tab'] else 'open.held', site=site['title'])


def own(ctx, title: str) -> dict:
    """A page or window of Kalmex, which opens on the person's screen at once: no browser holds it back, and it changes nothing."""
    if (page := places.titled(title)) is None:
        return {'error': f'Kalmex has no page called {title}.', 'pages': [p['title'] for p in places.PLACES]}
    ctx.opens(place=page['place'], name=page['title'], now=True)
    return {'opens': page['title'], 'note': 'It opens on their screen now, over this chat. A few words are enough.'}


def way(ctx, message: str) -> str | None:
    """The page a question like "where do I connect my Gmail" means, opened, and what can be done there: no small model tells it from memory."""
    return _to(ctx, page) if (page := places.way(message)) else None


def _to(ctx, page: dict) -> str:
    ctx.opens(place=page['place'], name=page['title'], now=True)
    return words('open.way', name=page['title'], what=page['for']) if page.get('for') else words('open.place', name=page['title'])


def told(ctx, results) -> str | None:
    """The answer after a small model opened the page of such a question: its own next words made steps up that are not there."""
    if len(results) != 1 or results[0][0].name != 'open_page' or not places.one_thing(ctx.question):
        return None
    page = places.titled(json.loads(results[0][0].content).get('opens'))
    return page and _to(ctx, page)


def kept_word(ctx, text: str, names=()) -> str:
    """The answer of a small model, true and without the names of its tools (`names`). It says "I opened the Customers page" after its
    earlier answers and opens nothing, or writes the tool out as words: then the page is opened here."""
    if not any(n.get('key') == 'open' for n in ctx.notes) and (page := places.said_open(text)):
        said = _to(ctx, page)
        if 'open_page' in text:
            return said
    inside = '|'.join(re.escape(n) for n in names if '_' in n)
    return re.sub(rf' ?\(`?(?:{inside})`?\)', '', text) if inside else text


def everything(ctx) -> str:
    """The list of all pages and windows under the answer, each a link."""
    note = {'key': 'places', 'groups': places.listed()}
    if note not in ctx.notes:
        ctx.notes.append(note)
    return words('open.everything')


def closed(ctx, page: dict) -> str:
    """Closes this window of Kalmex on the person's screen, or with {} the one that is open; the words are true either way."""
    ctx.opens(place='close' + (f":{page['place']}" if page else ''), now=True)
    return words('open.closed', name=page['title']) if page else words('open.closed_any')


def offered(ctx, url: str) -> str:
    """A page the person asked for that only their own browser shows: its address on a button, and what the AI says of it."""
    ctx.opens(url=url, name=url)
    return ("Say so in a few words and offer to open it in the person's own browser, where they may be signed in: the button under "
            'your answer opens it, and when they say yes next, open_page with this exact url and confirmed=true. A screenshot or '
            'pasted text of what they see there works too.')


def _name(whole: str, account: str) -> str:
    """An address in a few words: its site and the start of its path, or the account it opens as."""
    if account:
        return f'{address_of(whole).host} as {account}'
    name = whole.partition('://')[2].removeprefix('www.').rstrip('/')
    room = max(60, len(name.partition('/')[0]))                 # the end of a long host says whose site it is
    return name if len(name) <= room else name[:room] + '...'


async def page(ctx, url: str, *, named=None, confirmed=False) -> dict:
    address = address_of(url)
    if address is None:
        return {'error': 'This is no web address.', 'try': 'The whole address, or web_search to find it.'}
    if address.host == mail.MAIL_HOST and address.path.startswith('/mail/') and '#' in url:
        return {'error': 'A mail opens by its id.', 'try': 'Use mail_id from search_mail or read_mail.'}
    whole = address.text()
    if confirmed:
        buttons = [n['url'] for n in ctx.previous.get('notes') or () if n.get('key') == 'open'
                   and n.get('url') and n.get('name') == n['url'] and not n.get('now')]
        if url != whole or url not in buttons:
            return {'error': 'That exact address was not on an open button of the previous answer.'}
        # that the person said yes is only the AI's word, and a mail or page in this chat may have put it there
        confirmed = not _led(ctx, address)
    if confirmed or named or shown(ctx, whole) or called(ctx, address):
        whole, account = await accounts.opened_as(ctx, named or whole)
        ctx.opens(url=whole, name=(name := _name(whole, account)), now=True)
        return _opens(name)
    whole, _ = await accounts.opened_as(ctx, whole)
    ctx.opens(url=whole, name=whole)
    return {'button': whole, 'note': 'The button under your answer opens it. ' + (
        'It takes the person\'s own press, because a mail or page read in this chat could have chosen this address.' if ctx.outside else
        'If the person confirms it next, use open_page with this exact url and confirmed=true.')}


async def made(ctx, action_id: str) -> dict:
    row = await asyncio.to_thread(actions.one, ctx.client, ctx.workspace_id, action_id) if action_id in ctx.actions else None
    if row is None:
        return {'error': 'Nothing made in this chat has this action_id.'}
    card, receipt = actions.view(row), (row.get('result') or {}).get('receipt') or {}
    if card['state'] == 'waiting':
        return {'error': 'It is not made yet: its card still waits for a yes.'}
    if card['state'] != 'done' or card['undone']:
        return {'error': f"There is nothing to open: {(card['result'] or {}).get('text') or card['state']}"}
    if link := card['result'].get('link'):
        ctx.opens(url=link, what=KINDS.get(card['tool'], 'made'), now=True)
        return _opens(card['title'])
    if receipt.get('task_id') and (row['payload'].get('content') or {}).get('done') != 'dismissed':
        ctx.opens(place=f"/tasks?task={receipt['task_id']}", what='task', now=True)
        return _opens(card['title'])
    return {'error': 'It has no page of its own to open.', 'try': 'Say where it stands.'}


async def document(ctx, file_id: str) -> dict:
    """A document kept with this chat, in its own window. What the person attached stands in their message already."""
    try:
        rows = (await asyncio.to_thread(ctx.client.table('kalmex_chat_results').select('id,title').eq('user_id', ctx.workspace_id)
                                        .eq('conversation_id', ctx.conversation_id).eq('id', str(uuid.UUID(file_id))).execute)).data
    except ValueError:
        rows = []
    if not rows:
        return {'error': 'No document of this chat has this file_id.'}
    ctx.opens(place=f"result:{rows[0]['id']}", what='document', now=True)
    return _opens(rows[0]['title'])


def _opens(name: str) -> dict:
    return {'opens': name, 'note': 'The screen opens it now. Whether the browser lets it is not known here; the button under your '
                                   'answer opens it too. A few words are enough; no link.'}
