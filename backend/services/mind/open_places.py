"""The open places of a mail ("[due date]", "[amount]"): where they are, and what Kalmex knows that can stand in one.

A model leaves such a place where a fact was not given to it. On the draft each is a row with a list and a field, like the receiver and the
name (owner, 28 Dec 2026: "options to all and a text box to fill"); the screen's own reading of the same places is
frontend/src/hud/chat2/clientText.js. Everything in a list is a fact of the business, a date counted by code, or what the person themself put into
a place of the same name before: no model makes one up."""
from __future__ import annotations

import calendar
import re
from asyncio import to_thread
from datetime import timedelta

from services import addresses, business_context, customers
from services.agent.connectors import ToolFailed
from services.connectors import google_tools as google
from services.connectors import mail_records as records
from services.connectors import store
from services.connectors.base import ConnectorError, NotConnected
from services.locale_format import fmt_date

_PLACE = re.compile(r'\[[ \t]*([^\[\]\n]{2,80}?)[ \t]*\](?!\()')
MOST = 40                   # rows of one list


def is_open(words: str) -> bool:
    """Whether what stands in brackets names something to fill in: not a tick, a number, an address or a link."""
    return sum(c.isalpha() for c in words) > 1 and '@' not in words and '://' not in words


def left(subject, text) -> list[str]:
    """What a mail leaves open, as it is written there, each once. The subject of an answer is the other's own ("Re: [Ticket 12] ...")."""
    subject = '' if re.match(r'\s*re\s*:', str(subject or ''), re.I) else str(subject or '')
    found = {}
    for m in _PLACE.finditer(f'{subject}\n{text or ""}'):
        if is_open(m[1]):
            found.setdefault(name(m[1]), m[0])
    return list(found.values())


# "[message]", "[your message here]": no fact that is missing in a mail, but the mail itself ("send an email to Dana", 28 Dec 2026)
_WHOLE = re.compile(r'(?:(?:insert|write|add|enter|type|your|the|main|short|brief|e-?mail|mail|personal|actual) )*(?:message|contents?|text|body)(?: (?:here|text|body|content|goes here|of the (?:e-?mail|mail|message)))*'
                    r'|(?:\u05ea\u05d5\u05db\u05df )?\u05d4?(?:\u05d4\u05d5\u05d3\u05e2\u05d4|\u05d8\u05e7\u05e1\u05d8|\u05ea\u05d5\u05db\u05df)')


def says_nothing(text) -> bool:
    return any(_WHOLE.fullmatch(name(place[1:-1])) for place in left('', text))


def name(label) -> str:
    """One name for "[Due  Date]" and "[due date]"."""
    return ' '.join(str(label or '').lower().split())[:80]


async def options(ctx, label: str, lang: str = 'en', signup_name: str = '') -> list[dict]:
    """[{value, note}] for the place `label`, the likely ones first: what the person put there before, then what its words ask for."""
    said = name(label)
    before = await to_thread(records.filled, ctx, said)
    business = await to_thread(business_context.read, ctx.client, ctx.workspace_id)
    make = next((make for words, make in _KINDS if words.search(said)), None)
    ask = _Ask(ctx, said, lang, business, signup_name, before)
    rows = [*([] if make is _number else [(value, '') for value in before]), *(await make(ask) if make else [])]
    out = {}
    for value, note in rows:
        value = ' '.join(str(value or '').split())
        if value:
            out.setdefault(value.casefold(), {'value': value, 'note': note if note != value else ''})
    return list(out.values())[:MOST]


class _Ask:
    def __init__(self, ctx, said, lang, business, signup_name, before):
        self.ctx, self.said, self.lang, self.business, self.signup_name, self.before = ctx, said, lang, business, signup_name, before

    def of_client(self) -> bool:
        return bool(re.search(r'client|customer|recipient|\u05dc\u05e7\u05d5\u05d7', self.said))


def _words(key, **values):
    from services.mind import words
    return words(key, **values)


async def _customers(ask, field) -> list:
    page = await to_thread(customers.list_page, ask.ctx.client, ask.ctx.workspace_id)
    return [(row.get(field), row.get('name') or '') for row in page['customers'] if row.get(field)]


async def _phone(ask):
    return await _customers(ask, 'phone') if ask.of_client() else [((ask.business.registered or {}).get('phone'), '')]


async def _email(ask):
    if ask.of_client():
        return await _customers(ask, 'email')
    try:
        return [(store.called(row), '') for row in await to_thread(google.connections, ask.ctx, google.DRAFTS)]
    except (NotConnected, ToolFailed, ConnectorError):
        return []


async def _website(ask):
    return [(ask.business.website, '')]


async def _address(ask):
    return [] if ask.of_client() else [(addresses.one_line((ask.business.registered or {}).get('address')), ''), (ask.business.city, '')]


async def _company(ask):
    ours = [] if ask.of_client() else [(ask.business.name, '')]
    return ours if re.search(r'\b(your|our|my)\b', ask.said) else [*ours, *await _customers(ask, 'company')]


async def _sender(ask):
    return [(ask.signup_name, ''), (ask.business.name, '')]


async def _count(ask):
    unit = next((unit for unit in ('hour', 'week', 'month', 'year', 'day') if unit in ask.said), 'day' if '\u05d9\u05de\u05d9\u05dd' in ask.said else '')
    return [(n, '') for n in {'hour': (1, 2, 24, 48), 'day': (3, 7, 14, 30), 'week': (1, 2, 3, 4), 'month': (1, 3, 6, 12), 'year': (1, 2, 3, 5)}.get(unit, (1, 2, 5, 10))]


async def _percent(ask):
    return [(f'{n}%', '') for n in (10, 15, 20, 25, 30, 50)]


async def _money(ask):
    return [(one.get('price'), one['name']) for one in ask.business.sells]


async def _service(ask):
    return [(one['name'], one.get('price') or '') for one in ask.business.sells]


async def _date(ask):
    today = ask.business.today()
    if re.search(r'\b(week)?day\b|\u05d9\u05d5\u05dd', ask.said):
        return [(fmt_date(today + timedelta(n), language=ask.lang, style='full'), _words('place.today') if not n else _words('place.tomorrow') if n == 1 else '') for n in range(8)]
    end = today.replace(day=calendar.monthrange(today.year, today.month)[1])
    near = [(today, _words('place.today')), (today + timedelta(1), _words('place.tomorrow'))]
    later = [*((today + timedelta(n), _words('place.in_days', n=n)) for n in (7, 14, 30)), (end, _words('place.month_end'))]
    due = re.search(r'due|deadline|until|expir|valid|end|\u05e2\u05d3', ask.said)
    return [(fmt_date(day, language=ask.lang, style='long'), note) for day, note in ([*later, *near] if due else [*near, *later])]


async def _time(ask):
    return [(f'{hour:02}:00', '') for hour in range(9, 19)]


async def _number(ask):
    """An invoice, an order: the next one after the last, then those used before."""
    newest = ask.before[0] if ask.before else ''
    after = re.sub(r'\d{1,15}$', lambda m: str(int(m[0]) + 1).zfill(len(m[0])), newest)
    return [*([(after, '')] if after != newest else []), *((value, '') for value in ask.before)]


# by the words of the place, the first that fits
_KINDS = [(re.compile(pattern), make) for pattern, make in (
    (r'\b(number|count) of\b|\bhow many\b|\bquantity\b|^(x |n )?(hours|days|weeks|months|years)\b|\u05de\u05e1\u05e4\u05e8 \u05d4?\u05d9\u05de\u05d9\u05dd', _count),
    (r'\b(tele)?phone|\bmobile\b|\bcell\b|whatsapp|\u05d8\u05dc\u05e4\u05d5\u05df', _phone),
    (r'\be-?mail\b|\u05d0\u05d9\u05de\u05d9\u05d9\u05dc|\u05d3\u05d5\u05d0', _email),
    (r'\bweb ?site\b|^(the |your |our )?(link|url)$|\u05d0\u05ea\u05e8', _website),
    (r'percent|discount(?! (amount|price|code))|%|\u05d0\u05d7\u05d5\u05d6|\u05d4\u05e0\u05d7\u05d4', _percent),
    (r'\b(amount|price|cost|total|fee|sum|balance|budget|deposit)s?\b|\u05e1\u05db\u05d5\u05dd|\u05de\u05d7\u05d9\u05e8|\u05e2\u05dc\u05d5\u05ea', _money),
    (r'\b(dates?|deadline|(week)?day|expir\w*|valid until)\b|\u05ea\u05d0\u05e8\u05d9\u05da|\u05d9\u05d5\u05dd', _date),
    (r'\b(times?|hours?)\b|\u05e9\u05e2\u05d4', _time),
    (r'\b(service|product|item|package|plan|treatment)s?\b|\u05e9\u05d9\u05e8\u05d5\u05ea|\u05de\u05d5\u05e6\u05e8', _service),
    (r'\baddress\b|\blocation\b|\bplace\b|\bvenue\b|\u05db\u05ea\u05d5\u05d1\u05ea', _address),
    (r'\b(your|my|our|sender)\b.*\bname\b|\bsignature\b|\u05e9\u05de\u05da|\u05d4\u05e9\u05dd \u05e9\u05dc\u05da', _sender),
    (r'\b(company|business|organi[sz]ation)\b|\u05d7\u05d1\u05e8\u05d4|\u05e2\u05e1\u05e7', _company),
    (r'\b(number|no|id|reference|ref|code)\b|#|\u05de\u05e1\u05e4\u05e8', _number),
)]
