"""Where a detail on a card comes from: the mail, page, file or calendar entry a value on it was really taken from.

    came_from(ctx, content) -> ["Dana <dana@y.example>", ...]        what the card shows as "From ..."

Only what a person reads on the card counts, and only what they did not say themselves (in any message of this chat) and
the business did not already have on record:
  an address or a phone number that stands in the source;
  an amount or a number of three digits and more; a smaller one only together with the word beside it ("95 ILS");
  a day or an hour that stands in the source, when the person named none;
  a web address that stands in the source;
  a name, three words in a row, or a whole line of two words and more, taken over from the source.
A shared everyday word, or a day that happens to be the same, is no source.

The name of an attached file is a source like these: whoever made the file chose it. It is compared with what is done, and holds back
nothing else: what was read here (`ctx.outside`) may have led the AI in more than one place, and then more is asked about.

A source without its text (a picture, a text that was cut before it was kept) can not be compared. Whatever the person did
not say themselves may come from there, so it counts as coming from there.

    persons_own(ctx, content, shown) -> bool        whether an action the person set to automatic may run without a card

A task, a calendar block or a change of one that comes only from the person's words runs
at once, with Undo, also when mails or pages were read in the chat; as soon as anything on it comes from there, it asks."""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta

from services.mind import near, words as label

NO_WORDS = ('calendar', 'id', 'ids', 'draft_id', 'revision', 'mail_id', 'thread_id', 'mailbox', 'reply_to', 'replaces', 'turn', 'kind', 'done',
            'quote', 'files', 'estimate_usd', 'limit_usd', 'from', 'new_to')
TIMES = ('start', 'end', 'due')


def _times() -> tuple:
    """Where a day or an hour of an action stands; a field that a part added to a task can hold one too."""
    from services.mind import task_fields
    return (*TIMES, *task_fields.FIELDS)


_MAIL = re.compile(r'(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+')
_SITE = re.compile(r'(?<![\w@.-])(?:https?://)?(?:www\.)?((?:[\w-]+\.)+[a-z]{2,})(?![\w@-])', re.I)
_ISO = re.compile(r'\b(\d{4})-(\d\d)-(\d\d)\b')
_CLOCK = re.compile(r'\b([01]?\d|2[0-3])[:.](\d\d)(?::\d\d)?\s*([ap]m)?\b', re.I)
_HOUR = re.compile(r'\b(1[0-2]|0?[1-9])\s*([ap]m)\b', re.I)
# an hour said as a bare number: "at 10", "15 to 17", "make it 11"
_BARE_HOUR = re.compile(r'\b(?:at|to|by|until|till|from|it|around|about|-) ?(\d{1,2})(?![\w:.]\d|\w)|\b(\d{1,2})(?= ?(?:to|until|till|-|o.clock)\b)', re.I)
_DATES = re.compile(r'\b\d{4}-\d\d-\d\d\b|\b\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?\b')
_NUMBER = re.compile(r'\d[\d,]*(?:\.\d+)?')
_WORD = re.compile(r"[^\W\d_][\w'-]*")
_MONTHS = ('jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec')
_DAY_WORDS = re.compile(r'\b(today|tonight|tomorrow|yesterday|next|this week|in \w+ (?:days?|weeks?)|days?|weeks?|month|'
                        r'mon(?:day)?|tue(?:s|sday)?|wed(?:nesday)?|thu(?:r|rs|rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?|'
                        r'jan\w*|feb\w*|mar(?:ch)?|apr\w*|may|june?|july?|aug\w*|sep\w*|oct\w*|nov\w*|dec\w*)\b', re.I)
_HOUR_WORDS = re.compile(r'\b(noon|midday|midnight|morning|afternoon|evening|tonight|now|hours?)\b', re.I)


def _flat(value, between: str = ' ') -> str:
    if isinstance(value, dict):
        return between.join(_flat(v, between) for v in value.values())
    if isinstance(value, (list, tuple)):
        return between.join(_flat(v, between) for v in value)
    return '' if value is None else str(value)


_ESCAPED = re.compile(r'\\(u[0-9a-fA-F]{4}|.)', re.S)


def plain(text: str) -> str:
    """A text as it reads: a kept tool result without its field names and signs, also one that was cut in the middle."""
    if text[:1] in ('{', '[', '"'):
        try:
            text = _flat(json.loads(text), ' | ')         # a new field is a new sentence
        except ValueError:
            text = _ESCAPED.sub(lambda m: chr(int(m[1][1:], 16)) if len(m[1]) > 1 else ' ' if m[1] in 'nrt' else m[1], text)
    return ' '.join(text.split())


def tool(name: str) -> str:
    """How the result of a tool is named as a source, where the tool itself names none. A developer gave theirs a name."""
    from services.agent import custom_tools
    own = next((t.label for t in custom_tools.TOOLS if t.wire_name == name), None)
    return own or (label('source.draft') if name == 'write_draft' else label('source.tool', name=name.replace('_', ' ')))


def _named_first(whos) -> list[str]:
    """Without the names of mere tools and of nobody, where somebody is named: the person must read whose words these are. By
    these very names, for a stranger can call themselves anything."""
    from services.mind import tools
    mere = {label('source.unknown'), *(tool(t.name) for t in tools.offered())}
    return [who for who in whos if who not in mere] or list(whos)


_FIELD = re.compile(r'[a-z][a-z_]*')           # how code names a field; any other key can be a name somebody wrote
_ID = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')


class Own(dict):
    """One result that holds only Kalmex's own words and what the AI itself passed in, of a tool whose other results do not:
    a page opened, a card made, a fixed sentence of what went wrong. Nothing was read by it (tools.run)."""


def also(got: dict, more: dict) -> dict:
    """The same result with more of Kalmex's own in it: it stays what it was."""
    return type(got)({**got, **more})


def left_out(got, notes: list[str]) -> list[str]:
    """Every text and number of a tool's result, and every key in it that is no plain field name, that these notes of the tool
    do not hold: whatever a tool forgets, or was never asked to think of."""
    from services.mind.actions import CARD_NOTE
    held, out, keys = ' '.join(plain(n) for n in notes), [], []

    def walk(value):
        if isinstance(value, dict):
            for k, v in value.items():
                if not _FIELD.fullmatch(str(k)):
                    keys.append(' '.join(str(k).split()))
                walk(v)
        elif isinstance(value, (list, tuple, set, frozenset)):
            for v in value:
                walk(v)
        elif value is not None and not isinstance(value, bool):
            text = ' '.join(str(value).split())
            if text and text != CARD_NOTE and text not in held and not _ID.fullmatch(text):
                out.append(text)
    walk(got)
    # the keys as one enumeration: a single name in it reads as a name (_is_name)
    return list(dict.fromkeys([*out, *([', '.join(['', *dict.fromkeys(keys)])] if keys else [])]))


def nothing(got) -> bool:
    """An answer with nothing in it: no mail, no task, a count of none."""
    if isinstance(got, dict):
        return all(nothing(v) for v in got.values())
    return all(map(nothing, got)) if isinstance(got, (list, tuple, set, frozenset)) else not got


def _owner(part: dict) -> str | None:
    """Who or what this part of a result is from, by the field its connector filled: the sender of a mail, the address of a
    page, the title of a calendar entry. Never by anything a text says."""
    from services.connectors import arrived
    from services.mind import mail
    if isinstance(part.get('sender'), str):
        return arrived.named(mail.writer(part['sender']), part)
    if isinstance(part.get('summary'), str) and 'start' in part:
        return entry(part['summary'])
    return next((part[k][:400] for k in ('source', 'url') if isinstance(part.get(k), str)), None)


def entry(title) -> str:
    """How a calendar entry is named as a source."""
    return 'calendar: ' + str(title or '')[:60]


def _split(value, parts: dict, rest: list) -> None:
    """The parts of a kept result by who they are from. `rest`: what no field gives to one of those it was read from; also
    the whole of a mail whose writer is not among them, for the names inside it are its own text."""
    if isinstance(value, dict):
        if who := _owner(value):
            parts[who].append(value) if who in parts else rest.append(_flat(value, ' | '))
            return
        value = [v for k, v in value.items() if k not in ('left_out', 'shortened')]
    if isinstance(value, list):
        for v in value:
            _split(v, parts, rest)
    elif isinstance(value, (str, int, float)) and not isinstance(value, bool):
        rest.append(str(value))


def foreign(ctx) -> list:
    """[(who, its text)] of all that stands in front of the AI and is not the person's: what was read here, and the names of files."""
    return [*ctx.outside, *getattr(ctx, 'names', ())]


def _sources(ctx) -> tuple[list, list]:
    """([(who, what it said)], [who said something that can not be compared]). A result kept for later answers stands once
    for all its mails; what of it can not be given to one of them is from somebody, but nobody is named for it."""
    texts, out, nobody = {}, [], []
    for who, text in foreign(ctx):
        if text:
            texts.setdefault(text, {})[who] = None
    for text, whos in texts.items():
        parts, rest = {who: [] for who in whos}, []
        try:
            _split(json.loads(text), parts, rest)
        except ValueError:
            pass
        if not any(parts.values()):                         # no field says it: one source is the source of it all, of several none
            out.append((*whos, plain(text))) if len(whos) == 1 else nobody.append(plain(text))
            continue
        out += [(who, ' '.join(_flat(part, ' | ').split())) for who, part in parts.items() if part]
        if rest:
            nobody.append(' '.join(' | '.join(rest).split()))
    return ([*((label('source.unknown'), text) for text in nobody), *out],
            list(dict.fromkeys(who for who, t in ctx.outside if not t)))


def told(ctx, url: str) -> str | None:
    """Who wrote this very address in something read here: a mail, the text of a page, a file; else where it stands beside that, on
    a customer's record or on an answer Kalmex offered. None: nobody did."""
    from services.agent.trusted_links import _links_in, _typed_without_scheme, address_of
    want = address_of(url)
    if want is None:
        return None
    known_first = [*sorted(_sources(ctx)[0], key=lambda source: source[0] == label('source.unknown')),
                   *((where, plain(text)) for where, text in getattr(ctx, 'aside', ()))]
    return next((who for who, text in known_first if want.host in text.casefold()
                 and (want in map(address_of, _links_in(text)) or want in _typed_without_scheme(text))), None)


def _sites(text: str) -> set[str]:
    return {m[1].casefold().removeprefix('www.') for m in _SITE.finditer(text)}


_ITEM = re.compile(r'\s*(?:[-*\u2022]|\d+[.)])\s')            # how a line of a list begins


def speaks_of(sentence: str, what: str) -> bool:
    """Whether a word of `what` stands in this sentence, in some form: the longer one may be on either side (open, opening)."""
    said, words = set(near.words(sentence)), set(near.words(what))
    return any(near.best(w, said) for w in words) or any(near.best(w, words) for w in said)


def asks_for(message: str, title: str) -> bool:
    """Whether this very message names what the title says: at least half of the title's words stand in it. A "thanks" starts nothing,
    whatever was read before it."""
    said, words = set(near.words(message)), near.words(title)
    return bool(words) and 2 * sum(bool(near.best(w, said)) for w in words) >= len(words)


def _heading(message: str, line: int) -> list[str]:
    """What the list is about that this line belongs to: the line above its items, or, where the items have no sign, the line of the
    same paragraph that ends in a colon."""
    item = bool(_ITEM.match(message, line))
    for row in reversed(message[:line].splitlines()):
        if item and row.strip() and not _ITEM.match(row) or not item and row.rstrip().endswith(':'):
            return [row.strip()]
        if not item and not row.strip():
            break
    return []


def own_sentences(message: str, quote: str) -> str:
    """The person's whole sentences that this quote stands in, none left out, with the heading above a line of a list: a part alone
    can say the opposite ("We pay Dana on Fridays. Not anymore!")."""
    at = message.find(quote)
    if at < 0:
        return ''
    ends = [m.end() for m in re.finditer(r'[.!?]+(?=\s|$)|\n+', message)]
    whole = [(start, said) for start, end in zip([0, *ends], [*ends, len(message)])
             if start < at + len(quote) and end > at and (said := message[start:end].strip())]
    line = message.rfind('\n', 0, whole[0][0]) + 1 if whole else 0
    return ' '.join([*_heading(message, line), *(said for _, said in whole)])


def _name_words(text: str) -> set[str]:
    """An apostrophe inside a word joins it. A lone letter is not evidence of its source."""
    return {w.casefold() for w in re.findall(r"\w+(?:'\w+)*", text.replace('\u2019', "'")) if len(w) > 1 or w.isdigit()}


def own_name(ctx, about: str, sentence: str) -> str:
    """What a fact is called: as the AI calls it, unless a word of that comes from what was read here and not from the person. Then the
    first words of their sentence, as many as tell it from the facts there are: a fact of the same name takes the other one's place."""
    said, read = ({w for _, text in texts for w in _name_words(text)} for texts in (ctx.said_here, foreign(ctx)))
    if about.strip() and not (_name_words(about) - said) & read:
        return about
    words, taken = re.findall(r"[\w'\u2019-]+", sentence), {str(r.get('label')).casefold() for r in ctx.facts}
    return next((name for n in range(5, len(words)) if (name := ' '.join(words[:n])).casefold() not in taken), ' '.join(words))


def _numbers(text: str) -> list[tuple[str, str]]:
    """(number, the word beside it) of a text without its dates, hours and addresses."""
    text = _CLOCK.sub(' ', _DATES.sub(' ', _MAIL.sub(' ', text)))
    out = []
    for m in _NUMBER.finditer(text):
        number = m[0].replace(',', '').rstrip('.')
        number = number.rstrip('0').rstrip('.') if '.' in number else number
        beside = _WORD.match(text[m.end():].lstrip(' '))
        out.append((number, beside[0].casefold() if beside else ''))
    return out


def _clocks(text: str) -> set[str]:
    out, text = set(), re.sub(r'(?<=\d)T(?=\d\d:)', ' ', text)
    for m in [*_CLOCK.finditer(text), *_HOUR.finditer(text)]:
        parts = m.groups()
        hour, minute, half = (int(parts[0]), parts[1], parts[2]) if len(parts) == 3 else (int(parts[0]), '00', parts[1])
        if half:
            hour = hour % 12 + (12 if half.lower() == 'pm' else 0)
        out.add(f'{hour:02d}:{minute}')
    return out


def _has_day(text: str, day: date) -> bool:
    month = _MONTHS[day.month - 1]
    return day.isoformat() in text or bool(re.search(
        rf'\b0?{day.day}(?:st|nd|rd|th)?\.? (?:of )?{month}|\b{month}\w* 0?{day.day}\b|\b0?{day.day}[./]0?{day.month}\b', text, re.I))


def _runs(text: str) -> set[tuple]:
    words = [w.casefold() for w in _WORD.findall(text)]
    return {tuple(words[i:i + 3]) for i in range(len(words) - 2) if sum(len(w) > 4 for w in words[i:i + 3]) >= 2}


def _names(text: str) -> set[str]:
    return {w for w in _WORD.findall(text) if len(w) > (3 if w.isupper() else 2) and w[0].isupper() and not _DAY_WORDS.fullmatch(w)}


def _is_name(word: str, who: str, text: str) -> bool:
    """Written as a name there: in who it is from, or with a capital in the middle of a sentence."""
    return bool(re.search(rf'\b{re.escape(word)}\b', who) or re.search(rf'[a-z,] {re.escape(word)}\b', text))


def _once(names: list[str]) -> list[str]:
    """Each source once: a card that came from another card names the other one's sources in one line ("the file a, the file a, ...")."""
    out = []
    for who in names:
        parts = who.split(', ')
        out += [p for p in (parts if len(parts) > len(set(parts)) or any(p in names for p in parts) else [who])]
    return list(dict.fromkeys(out))


def came_from(ctx, content: dict) -> list[str]:
    return _once(_came_from(ctx, content))


def _came_from(ctx, content: dict) -> list[str]:
    read = {k: v for k, v in content.items() if k not in NO_WORDS and v not in (None, '', [], {})}
    sources, dark = _sources(ctx)
    if not (sources or dark) or not read:
        return []
    typed = ' '.join([*(m for _, m in ctx.said_here), *map(str, ctx.person_words)])
    block = ctx.business.for_block() if getattr(ctx, 'business', None) is not None else {}
    own = ' '.join([typed, _flat(block), *(str(f.get('value') or '') + ' ' + str(f.get('label') or '') for f in ctx.facts)])
    text = ' '.join(_flat(v) for k, v in read.items() if k not in TIMES)
    when = ' '.join(_flat(v) for k, v in read.items() if k in _times())
    said = own.casefold()
    numbers = {n for n, _ in _numbers(own)}
    hits, unknown = [], False       # for each value: the sources it stands in; whether one stands in none of them

    def found(test, detail=True):
        nonlocal unknown
        there = [who for who, said_there in sources if test(who, said_there)]
        if there:
            hits.append(there)
        elif detail:
            unknown = True
    for address in {a.casefold() for a in _MAIL.findall(text)}:
        if address not in said:
            found(lambda _, t: address in t.casefold())
    for site in _sites(_MAIL.sub(' ', text)) - _sites(own):
        found(lambda _, t: site in _sites(t))
    for number, beside in set(_numbers(text)):
        if number in numbers or (len(number) == 4 and number.startswith('20') and abs(int(number) - ctx.now.year) < 3):
            continue
        if len(number.replace('.', '')) > 2:
            found(lambda _, t: any(n == number for n, _ in _numbers(t)))
        elif beside:
            found(lambda _, t: (number, beside) in _numbers(t))
    hour = _HOUR_WORDS.search(typed) or re.search(r'\b(?:at|to|by|until|till|from|it|-) ?\d{1,2}\b', typed, re.I) or _clocks(typed)
    if not hour:
        for clock in _clocks(when + ' ' + text) - {'00:00'}:
            found(lambda _, t: clock in _clocks(t))
    if not (_DAY_WORDS.search(typed) or _DATES.search(typed)):
        for y, m, d in set(_ISO.findall(when)):
            day = date(int(y), int(m), int(d))
            # an hour without a day means the next time it is that hour: today or tomorrow is no detail of a source
            if day != ctx.now.date() and not (hour and day == ctx.now.date() + timedelta(days=1)):
                found(lambda _, t: _has_day(t, day))
    known = {w.casefold() for w in _WORD.findall(own)}
    for name in _names(text):
        if name.casefold() not in known:
            found(lambda who, t: _is_name(name, who, t))
    for line in (v for k, v in read.items() if k not in TIMES and isinstance(v, str)):
        words = ' '.join(w.casefold() for w in _WORD.findall(line))
        if words.count(' ') and any(len(w) > 3 for w in words.split()) and words not in ' '.join(w.casefold() for w in _WORD.findall(own)):
            found(lambda _, t: f' {words} ' in f" {' '.join(w.casefold() for w in _WORD.findall(t))} ", False)
    typed_runs = _runs(own)
    mine = _runs(text) - typed_runs
    if mine:
        found(lambda _, t: bool(mine & _runs(t)), False)
    weight = {who: sum(who in there for there in hits) for there in hits for who in there}
    out = []
    for there in hits:                                      # one value came from one place: the one that gave the most
        best = max(reversed(_named_first(there)), key=lambda who: weight[who])
        if best not in out:
            out.append(best)
    return [*out, *(who for who in dark if unknown and who not in out)][:6]


def _unsaid_time(ctx, content: dict) -> bool:
    """A day or an hour of this action stands in something read, and the person did not say this very one. The card may
    leave such a source out (the person named some other day); running without a yes may not."""
    typed, now = ' '.join(m for _, m in ctx.said_here), ctx.now.date()
    texts, dark = _sources(ctx)
    texts = [t for _, t in texts]
    hours = {int(n) for m in _BARE_HOUR.finditer(typed) for n in m.groups() if n}
    clocks = _clocks(typed) | ({'12:00'} if re.search(r'\b(noon|midday)\b', typed, re.I) else set())
    ahead = {int(n) for n in re.findall(r'\bin (\d{1,2}) days?\b', typed, re.I)}

    def said_clock(clock):
        hour, minute = int(clock[:2]), clock[3:]
        return clock in clocks or (minute == '00' and bool({hour, hour % 12 or 12} & hours))

    def said_day(day):
        days = (day - now).days
        if (days == 1 and (re.search(r'\btomorrow\b', typed, re.I) or hours or clocks)) or days in ahead or _has_day(typed, day):
            return True                             # an hour without a day is the next time it is that hour
        near_day = 0 < days <= (14 if re.search(r'\bnext\b', typed, re.I) else 7)
        return bool(near_day and re.search(rf'\b({day:%a}|{day:%A})\b', typed, re.I)
                    or re.search(rf'\b(?:the|on) {day.day}\b(?![:.]\d)|\b{day.day}(?:st|nd|rd|th)\b', typed, re.I))

    start, end = str(content.get('start') or ''), str(content.get('end') or '')
    # the end of a block follows from its start when the person said how long, or nothing at all (the usual hour)
    follows = bool(start and end) and (re.search(r'\bfor (an?|half|\d+)\b', typed, re.I) or _minutes(start, end) == 60)
    for name in _times():
        value = _flat(content.get(name))
        if any(day != now and not said_day(day) and (dark or any(_has_day(t, day) for t in texts))
               for day in {date(int(y), int(m), int(d)) for y, m, d in _ISO.findall(value)}):
            return True
        if not (name == 'end' and follows) and any(
                not said_clock(c) and (dark or any(c in _clocks(t) for t in texts)) for c in _clocks(value) - {'00:00'}):
            return True
    return False


def _minutes(start: str, end: str) -> float | None:
    try:
        return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() / 60
    except (ValueError, TypeError):
        return None


def _named(message: str, task: str) -> bool:
    """Whether these words of the person name this task: every word of its title, or one of four letters or more. A change
    that sets a state asks it of their newest message, and is theirs only when nothing was read for that message: a mail can
    name a task as well. A mail read earlier could still close a task they only name: known and left, for the change stands on
    its card with one press to undo it, and tasks run at once also after mails were read."""
    said, title = set(near.words(message)), near.words(task)
    hit = [w for w in title if near.best(w, said) is not None]
    return bool(title) and (len(hit) == len(title) or any(len(w) > 3 for w in hit))


def persons_own(ctx, content: dict, shown: dict | None = None) -> bool:
    state, task = content.get('done') or content.get('status'), (shown or {}).get('task') or ''
    if state and ctx.read_now:                          # whatever else it carries: what was read now may have asked for it
        return False
    if not foreign(ctx):
        return True
    messages = [m for _, m in ctx.said_here] or [ctx.question]
    if state and not _named(messages[-1], task):
        return False
    if came_from(ctx, content) or _unsaid_time(ctx, content):
        return False
    said = set(near.words(' '.join(m for _, m in ctx.said_here)))
    # of what stands in both the value counts, not how Kalmex words it on the card: "at that time" of a reminder nobody has to have said
    words = near.words(' '.join(_flat(v) for k, v in {**{k: v for k, v in (shown or {}).items() if k != 'task'}, **content}.items()
                                if k not in (*NO_WORDS, *TIMES, 'status')))
    if not words and task:                              # a state, or a day and an hour, which are the person's own already
        return bool(state) or _named(' '.join(messages), task)
    # the AI may word it anew ("Call the insurance company"), but what it is about must stand in what the person wrote; all
    # of it, beside something that can not be compared
    mine = sum(near.best(w, said) is not None for w in words)
    return bool(words) and (mine == len(words) if any(not t for _, t in ctx.outside) else 2 * mine > len(words))
