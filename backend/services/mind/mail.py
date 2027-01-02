"""Mail tools for mind. Only the action engine calls execute after a decision."""
import logging
import re
from asyncio import Lock, gather, to_thread
from services.mail_people import getaddresses
from functools import wraps
from urllib.parse import quote

import httpx

from services.agent import connectors, kinds, recipients
from services.agent.connectors import ToolFailed
from services.connectors import gmail, store, use
from services.connectors import google_tools as google
from services.connectors import mail_records as records
from services.connectors.base import ConnectorError, NotConnected
from services.mind import near, open_places, sources

logger = logging.getLogger(__name__)

TEXT = 6000                 # characters of mail text one search gives, shared by its mails
ALSO = 12                   # the newest mails a search names beside what it found
RECENT = 25                 # the newest mails whose senders a misspelled name is held against
MAIL_HOST = 'mail.google.com'


def url(message: dict, *, draft=False) -> str | None:
    """One provider hook for received, sent and draft mail. Only connector records supply these fields."""
    box = message.get('mailbox')
    key = str(message.get('message_id' if draft else 'id') or '').partition(':')[2]
    if not key or not isinstance(box, str) or '@' not in box:
        return None
    section = 'drafts?compose=' if draft else 'all/'
    return f"https://{MAIL_HOST}/mail/u/?authuser={quote(box, safe='')}#{section}{quote(key, safe='')}"


def listed(ctx, result: dict) -> None:
    """Index only the records a mailbox returned, never the contents of a message."""
    if result.get('error'):
        return
    for item in (result, *(result.get('messages') or ()), *(result.get('also_in_the_inbox') or ())):
        if isinstance(item, dict) and isinstance(item.get('id'), str) and (link := url(item)):
            ctx.mail_links[item['id']] = link
            if 'subject' in item and getattr(ctx, 'mails_read', None) is not None:
                ctx.mails_read[item['id']] = item


class NoMailbox(ToolFailed):
    """Nothing can go out before a mailbox is connected. Writing needs none."""

    def __init__(self):
        from services.mind import words
        super().__init__(words('mail.no_mailbox'))


UNDONE = {'write_draft': 'nothing was written', 'change_draft': 'nothing was changed', 'save_draft': 'nothing was saved', 'send_draft': 'nothing was sent'}


def _tool(fn):
    @wraps(fn)
    async def run(args: dict, ctx) -> dict:
        try:
            return await fn(args, ctx)
        except NoMailbox as exc:
            return sources.Own({'error': str(exc), 'code': 'no_mailbox', 'try': 'It stays on its draft: the person copies it, saves it as a file, or connects Gmail '
                                'in Connections and sends it then.'})
        except (NotConnected, ToolFailed) as exc:
            help_text = 'Connect a mailbox in Connections.' if isinstance(exc, NotConnected) else 'Check the draft and the connected mailboxes.'
            return sources.Own({'error': str(exc), 'try': help_text})
        except Exception as exc:  # noqa: BLE001 - never return provider or database details to the model
            if isinstance(exc, ConnectorError) and (said := connectors.said(exc, 'mail', UNDONE.get(fn.__name__, ''))):
                ctx.button('connections')
                return sources.Own({'error': said, 'try': 'Tell the person which account it is and what helps.'})
            logger.warning('the mail tool %s broke (%s)', fn.__name__, type(exc).__name__)
            return sources.Own({'error': 'This did not work, and it is not known why. The mailbox itself may be fine.',
                                'try': 'Look at what was asked for (an address, a file, a date) and try once more.'})
    return run


def _view(ctx, message):
    if not message:
        raise ToolFailed('This message is unavailable.')
    seen_address(ctx, message['from'])
    return {'id': message['id'], 'mailbox': message['mailbox'], 'sender': message['from'],
            'subject': message['subject'], 'time': gmail.received_local(message, getattr(ctx, 'timezone', None)),
            'unread': 'UNREAD' in message['label_ids'], **_unsure(message)}


def _unsure(message) -> dict:
    """Said when the mailbox's company did not confirm that a mail comes from the address it names (services/connectors/arrived.py)."""
    return {} if message.get('confirmed') else {'sender_confirmed': False}


@_tool
async def search_mail(args, ctx):
    query = str(args.get('query') or '').strip()
    query = f'({query})' if query and args.get('unread_only') else query or 'in:inbox'
    if args.get('unread_only'):
        query += ' is:unread'
    limit = max(1, min(100, int(args.get('limit', 10))))
    looking = bool(str(args.get('query') or '').strip()) and not args.get('exact')
    found, newest = await gather(gmail.search(ctx, query, limit, args.get('mailbox')), _newest(ctx, args.get('mailbox'), looking))
    how = {}
    if looking and not found and not found.failed:
        found, how = await _nearly(ctx, query, limit, args.get('mailbox')) or (found, how)
    room = max(80, min(1000, TEXT // max(1, len(found))))
    rows = [{**_view(ctx, item), **_start(item, room)} for item in found]
    if len(rows) > 1:
        rows[0]['newest'] = True
    have = {item['id'] for item in found}
    also = [{'id': m['id'], 'mailbox': m['mailbox'], 'time': gmail.received_local(m, getattr(ctx, 'timezone', None)),
             'sender': m['from'], 'subject': m['subject'], **_unsure(m)}
            for m in newest if m['id'] not in have]
    return {**how, 'messages': rows, 'failed': found.failed, **({'also_in_the_inbox': also} if also else {})}


async def _newest(ctx, mailbox, looking):
    """What else came lately: beside the first search of a message, never a reason for it to fail."""
    listed = getattr(ctx, 'listed', set())
    if not looking or mailbox in listed:
        return []
    listed.add(mailbox)
    try:
        return await gmail.search(ctx, 'in:inbox', ALSO, mailbox, whole=False)
    except Exception:  # noqa: BLE001 - the search itself says what is wrong with the connection
        return []


def _start(item, room) -> dict:
    """The text of a found mail, so it need not be read once more; `cut` when there is more of it."""
    text = ' '.join((item['body'] or item['snippet'] or '').split())
    names = [a['name'] for a in item['attachments']]
    return {'text': text[:room], **({'cut': True} if len(text) > room else {}), **({'attachments': names} if names else {})}


async def _nearly(ctx, query, limit, mailbox):
    """Nothing fits the search as it was asked: the same with its names as they are really written, else the mails that
    hold any of its words. (the mails, how they were found), or None."""
    from services import customers
    recent, known = await gather(gmail.search(ctx, '', RECENT, mailbox, whole=False), to_thread(
        customers.names, ctx.client, ctx.workspace_id, 1000))
    known = {w for text in (*known, *(m['from'] for m in recent), *(m['subject'] for m in recent)) for w in near.words(text)}
    written = near.respelled(query, known)
    ways = [(other, note) for other, note in (
        (written, 'Nothing is written like this. These are for'),
        (near.any_word(written or query), 'No mail holds all of this. These hold a part of it:')) if other]
    for (other, note), found in zip(ways, await gather(*(gmail.search(ctx, other, limit, mailbox) for other, _ in ways))):
        if found:
            return found, {'found_nothing_for': query, 'note': f'{note} {other}'}
    return None


def _header(value) -> list[str]:
    """The addresses of a received mail's own header. Many programs write the address as the name too: a name is never one."""
    try:
        return [a for _, address in getaddresses([str(value or '')]) for a, _ in recipients.envelope_addresses(address)]
    except recipients.AddressRefused:
        return []


_QUOTED = re.compile(r'"(?:[^"\\]|\\.)*"', re.S)


def _from(sender) -> list[str]:
    """The address a received mail really came from: at most one. A header that holds a second address outside quotes was made
    to be read in two ways, so nobody is taken from it."""
    addresses = _header(sender)
    return addresses if len(addresses) == 1 and len(re.findall(r'<[^<>]*@[^<>]*>', _QUOTED.sub('', str(sender)))) < 2 else []


def writer(sender) -> str:
    """Who wrote a mail, as a card names them: by the one address its header really gives. The name beside it is the sender's
    own text: it stands there only when it can be taken for nothing but a name."""
    from services.mind import words
    addresses = _from(sender)
    if not addresses:
        return words('source.unknown')
    name = getaddresses([str(sender)])[0][0].strip()
    plain = name and len(name) <= 80 and name.isprintable() and not set(name) & set('@<>|"')
    return f'{name} <{addresses[0]}>' if plain else addresses[0]


def seen_address(ctx, sender) -> None:
    """Who really sent a mail of this chat may be written to; an address inside a mail's text may not."""
    seen = getattr(ctx, 'addresses', None)
    if seen is not None:
        seen.update(a.lower() for a in _from(sender))


@_tool
async def read_mail(args, ctx):
    item = await gmail.read(ctx, args['id'])
    return {**_view(ctx, item), **{k: item[k] for k in ('to', 'cc', 'thread_id', 'body', 'attachments', 'pictures')}}


def _connected(rows) -> list[str]:
    """One that did not answer a moment ago is one of them: whether a mail goes, its company says when it is asked."""
    return [store.called(r) for r in rows if not use.lost(r, google.DRAFTS) and recipients.email_of(store.called(r))]


async def mailboxes(ctx) -> list[str]:
    """The mailboxes a mail of this person can leave through, the one they used last first; none is an empty list."""
    try:
        found = _connected(await to_thread(google.connections, ctx, google.DRAFTS))
    except (NotConnected, ToolFailed):
        return []
    last = await to_thread(records.last_sender, ctx)
    return sorted(found, key=lambda a: a != last)


async def _choices(ctx, body, drafting=False):
    """The mailboxes this can leave through, the likely one first. `drafting`: none is needed yet ("write an email" is a
    draft; a new installation has no mailbox, and its first offer was refused for that)."""
    try:
        rows = await to_thread(google.connections, ctx, google.DRAFTS)
    except NotConnected:                                # not one account at all
        rows = []
    except ToolFailed:                                  # a member: the owner's mailbox is not theirs
        if not drafting:
            raise
        rows = []
    receivers = {a.lower() for a in body['to']}
    available = _connected(rows)
    if not available and drafting:
        body.pop('from', None)
        return []
    lost = {store.called(r).lower(): why for r in rows if (why := use.lost(r, google.DRAFTS))}
    if why := lost.get(str(body.get('from') or '').lower()) or not available and next(iter(lost.values()), None):
        raise why                                       # it needs a new sign-in, and says so
    if not available:
        raise NoMailbox()
    named = [a for a in available if a.lower() == str(body.get('from') or '').lower()]
    if body.get('from') and not named:
        raise ToolFailed(f"{body['from']} is not a mailbox Kalmex can send from. Connected: {', '.join(available)}.")
    last = await to_thread(records.last_sender, ctx)
    received = body.get('mailbox') if body.get('mail_id') else None
    likely = dict.fromkeys(a for a in [received, last, *available] if a in available)
    if named:                                                       # the person said which one
        return [*named, *(a for a in likely if a not in named)]
    return sorted(likely, key=lambda a: a.lower() in receivers)      # the receiver's own address stands last


def _addressed(to) -> list:
    """Of what a draft is written to, what is an address. A name alone, or nothing, stays open: the person picks it on the draft."""
    return [value for value in (to if isinstance(to, list) else [to]) if isinstance(value, str) and '@' in value]


async def _direct(ctx, to) -> tuple[list, list]:
    """The receivers of a new mail, and those of them the person has to look at: not typed or saved by them, no customer, no sender met in
    this chat, never written to. A mail somebody sent can bring such an address, so it stands marked on the card where the person sends;
    no draft is refused for it (they typed the name without "@gmail.com" and got no draft)."""
    from services import customers
    values = to if isinstance(to, list) else [to]
    addresses = gmail._addresses([address for value in values
                                  for address, _ in recipients.envelope_addresses(value)], 'recipient')
    said = getattr(ctx, 'person_words', None) or ctx.question
    said = [text.lower() for text in ([said] if isinstance(said, str) else [*said, *(str(f.get('value') or '') for f in getattr(ctx, 'facts', ()))])]      # an address has no capitals
    if not addresses:
        raise ToolFailed('A mail needs an address.')
    return addresses, [a for a in addresses if not recipients.source(a, said) and a.lower() not in getattr(ctx, 'addresses', ())
                       and not await to_thread(customers.duplicate, ctx.client, ctx.workspace_id, {'email': a}) and not await _written_to(ctx, a)]


# where a name still has to be chosen, as write_draft asks for it (the screen's list: frontend/src/hud/chat2/clientText.js)
_OPEN_NAME = re.compile(r"\[\s*(?:the\s+)?(?:client|customer|recipient)(?:['\u2019]?s)?(?:\s+(?:full\s+|first\s+)?name)?\s*\]|\[\s*\u05e9\u05dd\s+\u05d4?\u05dc\u05e7\u05d5\u05d7\u05d4?\s*\]", re.I)
# What a model leaves open in a mail although it is known: who writes ("[Your Name/Company]", one after the other too), and a greeting made for
# one customer whom nobody named ("Dear valued client"). 7 letters of a small model: 3 ended in the first, 2 began with the second.
_WORD = r"(?:your|my|our|the|sender(?:['\u2019]?s)?|full|first|last|name|company(?:['\u2019]?s)?|business(?:['\u2019]?s)?|organi[sz]ation|team|here|and|or)"
_OURS = (rf"\[[ \t]*(?=[^\]\n]{{0,60}}\b(?:your|my|our|sender)\b)(?=[^\]\n]{{0,60}}\b(?:name|company|business|organi[sz]ation|team)\b){_WORD}(?:[ \t/&,|-]{{1,4}}{_WORD}){{0,9}}[ \t]*\](?!\()"
         r"|\[[ \t]*(?:\u05e9\u05de\u05da|\u05d4\u05e9\u05dd[ \t]+\u05e9\u05dc\u05da|\u05e9\u05dd[ \t]+(?:\u05d4\u05e2\u05e1\u05e7|\u05d4\u05d7\u05d1\u05e8\u05d4)(?:[ \t]+\u05e9\u05dc\u05da)?)[ \t]*\]")
_BESIDE = r"\[[ \t]*(?:(?:your|my|our)[ \t]+(?:job[ \t]+)?(?:title|position|role)|(?:company|business)(?:[ \t]+name)?)[ \t]*\]"
_SIGNED = re.compile(rf"(?:{_OURS})(?:[ \t]*(?:[,/|-]|\r?\n)?[ \t]*(?:(?:at|from|of)[ \t]+)?(?:{_OURS}|{_BESIDE})){{0,4}}", re.I)
_CLOSING = re.compile(r"(,[ \t]*(?:\r?\n[ \t]*){1,3})\[[ \t]*(?:the[ \t]+)?(?:company|business)(?:[ \t]+name)?[ \t]*\](?=[ \t]*(?:\r?\n|\Z))", re.I)      # "Best regards," and then it
_SUBJECT = re.compile(r"\A\s*[*_]{0,3}(?:subject|\u05e0\u05d5\u05e9\u05d0)[*_]{0,3}[ \t]*:[^\n]*\n\s*(?=\S)", re.I)
_ANYONE = re.compile(r"\A(\s*(?:dear|hi|hello|hey|good[ \t]+(?:morning|afternoon|evening))[ \t]+)(?:(?:our|my)[ \t]+)?(?:(?:valued|dear|esteemed|loyal|respected)[ \t]+)?"
                     r"(?:client|customer)(?:[ \t]*/[ \t]*(?:client|customer))?(?=[ \t]*(?:[,:;!.-]|\r?\n|\Z))", re.I)


def _best(who: str, known) -> str | None:
    """The one address these words mean: the address itself, a name, or the part before the @, also a little misspelled. Two that fit alike are none."""
    asked = near.words(re.sub(r'(?i)(?:@|\b)?(?:gmail|hotmail|outlook|mail)(?:\.com)?', '', who)) or near.words(who)
    scored = {}
    for name, email in known:
        parts = [*near.words(name), near.fold(email.partition('@')[0])]
        score = min((max((near.closeness(word, part) for part in parts), default=0) for word in asked), default=0)
        if score >= near.CLOSE:
            scored[email.lower()] = max(score, scored.get(email.lower(), 0))
    top = sorted(scored.items(), key=lambda one: -one[1])
    return top[0][0] if top and (len(top) == 1 or top[0][1] > top[1][1]) else None


async def _meant(ctx, to) -> tuple[list, list]:
    """The addresses of who a mail is to go to, as a model gives them: an address, or only what the person said ("Tal", "dana.c"). (the addresses,
    the words nobody is known by)."""
    said = [str(value).strip() for value in (to if isinstance(to, list) else [to]) if str(value or '').strip()]
    names = [value for value in said if '@' not in value]
    if not names or kinds.off(ctx, 'read'):                 # nobody is looked up: the person picks on the draft
        return [value for value in said if '@' in value], names
    from services import customers
    theirs, boxes, mine, *found = await gather(to_thread(customers.addresses, ctx.client, ctx.workspace_id), mailboxes(ctx), people(ctx), *(people(ctx, name) for name in names[:3]))
    known = theirs + [('', box) for box in boxes] + [(p['name'], p['email']) for some in (mine, *found) for p in some]
    got = await to_thread(lambda: {name: _best(name, known) for name in names})             # some thousand names take a moment
    return [address for value in said if (address := got.get(value, value))], [name for name in names if not got[name]]


async def _there(ctx, args: dict) -> dict | None:
    """The mail of this chat a call is about: the one it names; the newest one when it made a number up for something that is no whole new mail."""
    if not args.get('draft_id'):
        return None
    for draft_id in (args['draft_id'], None if args.get('subject') and args.get('text') else getattr(ctx, 'last_mail', None)):
        try:
            return await to_thread(records.get, ctx, draft_id) if draft_id else None
        except ToolFailed:
            continue
        except Exception:  # noqa: BLE001 - not known now: who changes the mail says why it did not work
            return None
    return None


def _their_words(ctx, quote) -> bool:
    said = ' '.join(str(quote or '').casefold().split())
    return len(said) > 2 and said in ' '.join(str(getattr(ctx, 'question', '') or '').casefold().split())


async def whole(args: dict, ctx) -> dict:
    """A mail as a model gives it, made to what it stands for, the same for every model. Who it goes to can be a name. A change of a mail that is there
    keeps every part that was not asked for: files come beside those it has, and its text changes together with something else only when the model
    names the person's words that ask for it (a picture was asked for, and the letter came back with other words). One
    that was sent already is written once more, as it was. `ctx.told`: what the model has to know of it."""
    args, quote, less, another = dict(args), args.get('text_asked'), args.get('remove_files'), args.get('another') is True
    for key in ('text_asked', 'remove_files', 'another'):
        args.pop(key, None)
    ctx.told = {}
    if args.get('to'):
        args['to'], unknown = await _meant(ctx, args['to'])
        if unknown:
            ctx.told['not_known'] = f"Nobody is known as {', '.join(unknown)}: the person chooses who it goes to on the draft."
    if args.get('from') and '@' not in str(args['from']):
        args['from'] = _best(str(args['from']), [('', box) for box in await mailboxes(ctx)]) or args['from']
    old = await _there(ctx, args)
    if not old:                                             # a change of a mail nobody finds stays one, and is told so; a whole mail is a new one
        if args.get('subject') and args.get('text'):
            args.pop('draft_id', None)
        return completed(args, ctx)
    body, ids = old['body'], lambda files: [str(f['id'] if isinstance(f, dict) else f) for f in files or []]
    if args.get('files') or less:
        gone = {str(one).casefold() for one in less or []}
        has = [str(f['id']) for f in body.get('files') or [] if not {str(f['id']).casefold(), str(f.get('name')).casefold()} & gone]
        args['files'] = list(dict.fromkeys([*has, *ids(args.get('files'))]))
    else:
        args.pop('files', None)
    is_now = {'to': body['to'], 'from': body.get('from') or body.get('mailbox'), 'files': ids(body.get('files'))}
    different = [k for k in is_now if args.get(k) and args[k] != is_now[k]] or 'files' in args and args['files'] != is_now['files']
    if different and not _their_words(ctx, quote) and any(k in args and args[k] != body[k] for k in ('text', 'subject')):
        for key in ('text', 'subject'):
            args.pop(key, None)
        ctx.told['words'] = 'Its subject and its text stand word for word as they were. Only when the person asked for other words too: call again with them, and what they said for it in text_asked.'
    if old['sent'] or old['sending'] or another:
        args.pop('draft_id')
        args = {**{k: body[k] for k in ('subject', 'text', 'to', 'from') if body.get(k)}, 'files': ids(body.get('files')), **args}
        ctx.told['new'] = f"This is a new mail with the same words and files; the first one {'was sent already' if old['sent'] else 'was tried already' if old['sending'] else 'stays as it is'}."
        return args
    return completed({**args, 'draft_id': str(old['id'])}, ctx)


def completed(args: dict, ctx) -> dict:
    """The mail a model wrote, with what it left open although it is known. Only for a model's words: what the person typed on a draft stays theirs."""
    out, name = dict(args), str(getattr(getattr(ctx, 'business', None), 'name', None) or '').strip()
    if isinstance(out.get('text'), str) and out.get('subject'):
        out['text'] = _SUBJECT.sub('', out['text'], count=1)            # it stands in its own line already
    for key in ('subject', 'text'):
        if name and isinstance(out.get(key), str):
            out[key] = _CLOSING.sub(lambda m: m[1] + name, _SIGNED.sub(lambda _: name, out[key]))
    if isinstance(out.get('text'), str) and not (out.get('to') or out.get('mail_id') or out.get('draft_id')) and not _OPEN_NAME.search(out['text']):
        out['text'] = _ANYONE.sub(lambda m: m[1] + '[Client name]', out['text'], count=1)
    return out


PEOPLE = 25                 # mails of each kind that the choice of a receiver is read from


async def people(ctx, said: str = '') -> list[dict]:
    """[{name, email}]: whom they wrote to, then who wrote to them, the newest first and each address once, for the choice on a draft. `said`:
    only those Gmail finds by these words. No mailbox, or one that does not answer, is an empty list: the customers are there without it."""
    word = ' '.join(re.findall(r'[\w@.+-]+', str(said or ''))[:4]).strip('-')            # never an operator of Gmail's search
    looks = (f'in:sent to:({word})' if word else 'in:sent', f'in:inbox from:({word}) {gmail.NO_TABS}' if word else f'in:inbox {gmail.NO_TABS}')
    found = await gather(*(gmail.search(ctx, look, PEOPLE, whole=False) for look in looks), return_exceptions=True)
    out = {}
    for mails, field in zip(found, ('to', 'from')):
        if isinstance(mails, BaseException):
            if not isinstance(mails, (ConnectorError, ToolFailed, httpx.HTTPError)):
                raise mails
            continue
        for m in mails:
            header = str(m.get(field) or '')
            if gmail._nobody(header):
                continue
            for name, address in getaddresses([header]):
                if (good := _header(address)) and recipients.email_of(good[0]):
                    name = ' '.join(name.replace('"', '').split())[:120]
                    old = out.setdefault(good[0].lower(), {'name': '', 'email': good[0]})
                    old['name'] = old['name'] or ('' if '@' in name else name)
    return list(out.values())


async def _written_to(ctx, address: str) -> bool:
    """Whether a mail went to this address before, or it is a mailbox of their own. Who only wrote to them does not count: anybody can."""
    if kinds.off(ctx, 'read'):                              # not known: it stays marked for the person
        return False
    try:
        if address.lower() in {store.called(r).lower() for r in await to_thread(google.connections, ctx, google.DRAFTS)}:
            return True
        return bool(await gmail.search(ctx, f'in:sent to:{address}', 1, whole=False))
    except (ConnectorError, ToolFailed, httpx.HTTPError):
        return False


async def _reply(ctx, mail_id):
    reply = await gmail.reply_context(ctx, mail_id)
    return reply


def _target(reply):
    # Only the envelope sender can supply a recipient without the person's words.
    own = store.called(reply['row']).lower()
    senders = gmail._addresses(_from(reply['from']), 'sender')
    if len(senders) != 1:
        raise ToolFailed('The message has no single sender.')
    if senders == [own] and reply['sent']:          # Gmail's own mark: anyone can write this address into a mail's From
        targets = [a for a in _header(reply['to']) if a.lower() != own]
        return gmail._addresses(targets, 'recipient')
    return senders


async def _body(ctx, args, old=None, drafting=False):
    body = dict(old['body']) if old else {}
    if 'mail_id' in args and old:
        raise ToolFailed('Start another draft to answer a different mail.')
    if args.get('mail_id'):
        reply = await _reply(ctx, args['mail_id'])
        subject = gmail._one_line(reply['subject'], 'subject')
        body.update(mail_id=args['mail_id'], thread_id=reply['thread_id'], mailbox=store.called(reply['row']),
                    subject=subject if subject.lower().startswith('re:') else 'Re: ' + subject, to=_target(reply))
    if args.get('to') or (old and 'to' in args):
        if body.get('mail_id'):
            raise ToolFailed('Choose either a mail to answer or a new recipient.')
        to = _addressed(args['to']) if drafting else args['to']
        body['to'], unknown = await _direct(ctx, to) if to or not drafting else ([], [])
        body.pop('new_to', None)
        if unknown:
            from services.mind import words
            body['new_to'] = words('mail.new_to', address=', '.join(unknown))
    if args.get('subject') or (old and 'subject' in args):
        body['subject'] = gmail._one_line(args['subject'], 'subject')
    if 'text' in args:
        body['text'] = args['text']
        if not hasattr(ctx, 'own_text') and open_places.says_nothing(body['text']):          # an AI's words; what the person typed is theirs
            raise ToolFailed('This mail says nothing: its message is left open. Ask the person in one short question what it shall say.')
    if args.get('from'):
        body['from'] = gmail._one_line(args['from'], 'sender')
    if old and 'text' in args and args['text'] != old['body']['text']:          # an AI's other words can be taken back in the window
        body.pop('before', None)
        if not hasattr(ctx, 'own_text'):
            body['before'] = old['body']['text']
    if getattr(ctx, 'filled', None):                    # what the person put into its open places: offered to them on the next draft
        body['filled'] = {**(body.get('filled') or {}), **ctx.filled}
    if drafting:
        body.setdefault('to', [])                       # the person picks who it goes to on the draft itself
    if not (body.get('to') or drafting) or not body.get('subject') or not isinstance(body.get('text'), str) or not body['text'].strip():
        raise ToolFailed('A draft needs a subject and text.' if drafting else 'A mail needs a recipient, a subject and text.')
    body['files'], _ = await to_thread(records.attachments, ctx, args.get('files', body.get('files', [])))
    choices = await _choices(ctx, body, drafting)
    if not body.get('mail_id'):
        body['mailbox'] = choices[0] if choices else None
    return body, choices


async def _write(ctx, args, old=None):
    body, choices = await _body(ctx, args, old, drafting=True)
    return await to_thread(records.write, ctx, body, old), choices


def _content(draft, sender):
    body = draft['body']
    return {'draft_id': draft['id'], 'revision': draft['revision'], 'from': sender, 'to': ', '.join(body['to']),
            'subject': body['subject'], 'text': body['text'], 'files': body['files'],
            **{k: body[k] for k in ('new_to', 'mail_id', 'thread_id', 'mailbox') if body.get(k)}}


@_tool
async def write_draft(args, ctx):
    draft, choices = await _write(ctx, args)
    return _content(draft, choices[0] if choices else '')


@_tool
async def change_draft(args, ctx):
    old = await to_thread(records.get, ctx, args['draft_id'])
    draft, choices = await _write(ctx, args, old)
    return _content(draft, choices[0] if choices else '')


async def stored(ctx, draft_id: str) -> dict:
    """A mail as it stands now, whoever changed it last: what its window shows."""
    body = (await to_thread(records.get, ctx, draft_id))['body']
    return {'subject': body['subject'], 'text': body['text'], 'to': ', '.join(body['to']), 'from': body.get('from') or body.get('mailbox') or '',
            'files': [f['name'] for f in body['files']], 'before': body.get('before') or ''}


async def _asked(ctx, tool, body, sender):
    """The card this very mail already has: one that waits, or any of the job that asks again after a restart. A mail given
    whole makes a draft of its own each time, so its card is known by what the mail says."""
    from services.mind import actions
    for row in list(getattr(ctx, 'actions', {}).values()):
        payload = row.get('payload') or {}
        content = payload.get('content') or {}
        if payload.get('tool') != tool or sender and content.get('from') != sender or not (
                actions.state_of(row) == 'waiting' or (ctx.job_id and payload.get('job_id') == ctx.job_id)):
            continue
        if content.get('to') == ', '.join(body['to']) and all(content.get(k) == body.get(k) for k in (
                'subject', 'text', 'files', 'mail_id')) and (
                await to_thread(records.get, ctx, content['draft_id']))['revision'] == content['revision']:
            return actions.brief(row)
    return None


async def _ask(ctx, tool, args):
    async with ctx.__dict__.setdefault('mail_door', Lock()):         # two of one round are one after the other
        return await _card(ctx, tool, args)


# Which account a mail leaves through, for a host where two accounts can have one address. It sets what is asked: card(ctx, names) -> what
# the card keeps, line(kept, name) -> its field "Through", same(ctx, kept, name, row) -> whether `row` is still that account.
ACCOUNTS = None


async def _approved(ctx, name, action_id) -> dict:
    """For gmail.send_mail: whether the account it is about to use is the one on the card the yes was given to."""
    if not ACCOUNTS:
        return {}
    from services.mind import actions
    row = await to_thread(actions.one, ctx.client, ctx.workspace_id, action_id) or {}
    kept = ((row.get('payload') or {}).get('shown') or {}).get('mailbox') or {}
    return {'approved': lambda account: ACCOUNTS.same(ctx, kept, name, account)}


async def _card(ctx, tool, args):
    from services.mind import actions

    if not args.get('draft_id'):
        body, choices = await _body(ctx, args)
        if body.get('new_to'):                          # a stranger's mail can name an address: it is seen on a draft before any card to send it
            raise ToolFailed(body['new_to'])
        if card := await _asked(ctx, tool, body, choices[0] if args.get('from') else None):
            return card
        draft = await to_thread(records.write, ctx, body)
    else:
        if set(args) != {'draft_id'}:
            raise ToolFailed('Change the draft before asking for approval.')
        draft = await to_thread(records.get, ctx, args['draft_id'])
        body = draft['body']
        if not body.get('to'):
            raise ToolFailed('This draft goes to nobody yet. The person picks the customer on the draft, or says who it is for.')
        if not draft['sent'] and actions.unsure(ctx, draft['sending'] or draft['saving']):
            draft = await to_thread(records.write, ctx, body)           # nobody knows what became of it: a copy of it asks, and one that was sent is looked for (actions._tried)
        if draft['sent'] or draft['sending'] or draft['saving'] or (tool == 'save_draft' and draft['saved']):
            raise ToolFailed('This action already started. Check Gmail before preparing another draft.')
        if (draft['saved'] or {}).get('became') == 'sent':
            raise ToolFailed('This draft was sent from Gmail already. Write a new one for another mail.')
        if body.get('mail_id'):
            await _reply(ctx, body['mail_id'])
        choices = await _choices(ctx, body)
        files, _ = await to_thread(records.attachments, ctx, body['files'])
        if files != body['files']:
            raise ToolFailed('A file changed. Update the draft and approve it again.')
    if tool == 'send_draft' and _OPEN_NAME.search(f"{body['subject']}\n{body['text']}"):
        raise ToolFailed('This draft still has [Client name] in it. The person chooses the name on the draft, or says it.')
    # The person's own press with the text as they see it is theirs, brackets too; what the AI sends, and a draft nobody filled in, waits.
    if tool == 'send_draft' and not getattr(ctx, 'own_text', False) and (still := open_places.left(body['subject'], body['text'])):
        raise ToolFailed(f"This draft still has {', '.join(still[:6])} in it. The person fills it in on the draft, or says it here.")
    named = {'shown': {'mailbox': await ACCOUNTS.card(ctx, choices)}} if ACCOUNTS else {}
    return await actions.ask(ctx, tool, _content(draft, choices[0]), choices={'from': choices}, **named)


@_tool
async def save_draft(args, ctx):
    return await _ask(ctx, 'save_draft', args)


@_tool
async def send_draft(args, ctx):
    return await _ask(ctx, 'send_draft', args)


TOOLS = {fn.__name__: fn for fn in (search_mail, read_mail, write_draft, change_draft, save_draft, send_draft)}


async def run(args: dict, ctx) -> dict:
    data = dict(args)
    fn = TOOLS.get(data.pop('tool', None))
    if not fn:
        return {'error': 'Unknown mail tool.', 'try': 'Choose a mail tool.'}
    return await fn(data, ctx)


async def execute(ctx, tool, content, action_id):
    """Private approved-action handler. Never registered as an AI tool."""
    try:
        return await _execute(ctx, tool, content, action_id)
    except ConnectorError as exc:                # the mailbox could not be used: Gmail was not asked, or it refused
        raise ToolFailed(connectors.said(exc, 'drafts', UNDONE[tool]) or f'{exc}, so {UNDONE[tool]}.') from exc


async def became(ctx, content, action_id, since: int) -> str | None:
    """'gone' or 'sent' for a saved draft the person deleted or sent in Gmail itself; None while it is there or nobody can say. Once
    known it is kept with the draft, and Gmail is not asked again."""
    draft = await to_thread(records.get, ctx, content['draft_id'])
    saved = draft['saved'] or {}
    if saved.get('became') or not saved.get('id'):
        return saved.get('became')
    now = await gmail.draft_now(ctx, saved, str(action_id), content.get('to') or '', content.get('subject') or '', since)
    if now in ('gone', 'sent'):
        await to_thread(records.note_saved, ctx, draft, {**saved, 'became': now})
        return now
    return None


KNOWN = 60, 2 * 24 * 3600      # seconds after a try in which Sent says for sure that a mail did not go: Gmail shows by then what it took, and the look goes back two days (gmail.SENT_LOOK)


async def ended(ctx, tool, content, action_id, since=None) -> tuple[dict | None, bool]:
    """What became of an approved mail whose server stopped, or whose end nobody confirmed: (its result, whether it is known that nothing
    happened). The draft is held under the action's id before Gmail is asked, so a draft that was not held was never handed over. `since`:
    the seconds since it was tried, when the person wants it once more; what surely did not go then lets go of its draft."""
    field = {'save_draft': 'saving', 'send_draft': 'sending'}[tool]
    draft = await to_thread(records.get, ctx, content['draft_id'])
    same = draft['revision'] == content['revision']
    result = draft['sent' if field == 'sending' else 'saved']
    if same and result and result['mailbox'] == content['from']:
        return result, False
    if draft[field] != str(action_id):
        return None, same or field == 'sending'            # a draft that was changed after it was saved forgets that it was
    try:
        found, sure = await gmail.find_sent(ctx, str(action_id), content['from']) if field == 'sending' else None, field == 'sending'
    except gmail.NoAnswer:
        found, sure = None, False
    nothing = not found and sure and since is not None and KNOWN[0] <= since <= KNOWN[1]
    if found or nothing:
        await to_thread(records.finish, ctx, draft, field, str(action_id), found)
    return found, nothing


async def _execute(ctx, tool, content, action_id):
    field = {'save_draft': 'saving', 'send_draft': 'sending'}[tool]
    key = str(action_id)
    draft = await to_thread(records.get, ctx, content['draft_id'])
    body = draft['body']
    if not action_id or content != _content(draft, content['from']) or content['from'] not in await _choices(ctx, {**body, 'from': content['from']}):
        raise ToolFailed('The approved draft changed. Ask for approval again.')
    reply = await _reply(ctx, body['mail_id']) if body.get('mail_id') else None
    if reply and (reply['thread_id'] != body['thread_id'] or store.called(reply['row']) != body['mailbox']
                  or _target(reply) != body['to']):
        raise ToolFailed('The original message changed.')
    files, parts = await to_thread(records.attachments, ctx, body['files'])
    if files != content['files']:
        raise ToolFailed('A file changed. Update the draft and approve it again.')
    approved = await _approved(ctx, content['from'], action_id)
    if not await to_thread(records.claim, ctx, draft, field, key):
        current = await to_thread(records.get, ctx, draft['id'])
        result = current['sent' if field == 'sending' else 'saved']
        if current['revision'] == draft['revision'] and result and result['mailbox'] == content['from']:
            return result
        if current['sending'] == key and (result := await gmail.find_sent(ctx, key, content['from'])):
            await to_thread(records.finish, ctx, draft, field, key, result)      # it went out, then the server stopped
            return result
        raise gmail.NoAnswer('Check Gmail. This draft changed or another approval is in progress.')
    try:
        result = await gmail.send_mail(ctx, content, key, files=parts, reply=reply, save=field == 'saving',
                                       saved=(draft['saved'] or {}).get('id') or '', **approved)
    except (ToolFailed, ConnectorError, httpx.HTTPError) as exc:       # a lost answer to the sending itself is NoAnswer
        await to_thread(records.finish, ctx, draft, field, key)
        if isinstance(exc, httpx.HTTPError):
            raise ToolFailed('The connection to Gmail broke before the mail was handed over.') from exc
        raise
    try:
        await to_thread(records.finish, ctx, draft, field, key, result)
    except Exception as exc:
        raise gmail.NoAnswer('Gmail confirmed the action but its receipt could not be saved.') from exc
    return result
