"""Whether a mail really comes from the address in its From, as Gmail found when it took the mail in. Anybody can write any address there.

    confirmed(heads)             True: Gmail confirmed it. False: it looked and did not. None: nobody who counts said anything
    results(text, server)        what such a header says; proven(found, domain): whether that confirms this domain; writer(heads): the domain of the one address in From; way(text): a Received line. For another
                                 mail company, which has its own rule for what of a mail it wrote itself
    named(who, message)          who wrote it, as a card and a job name them: with a word behind it when it was not confirmed; parted(who): the two again

What counts is what Gmail wrote above the Received line with which it took the mail from somebody else. All below that line came with the mail, and its sender can write there whatever they like. Gmail writes its result
twice: above the line as ARC-Authentication-Results, and right below it as Authentication-Results, where a sender's own would stand as well. So the upper one is read (RFC 8601, RFC 8617): DMARC passed, or, for a domain without
a policy, a signature (DKIM) or a sending server (SPF) of that same domain (RFC 9989, 4.4). A mail that was forwarded or went through a mailing list often fails honestly: not confirmed says that nobody knows, and never that it
is forged."""
import re

from services.mail_people import getaddresses

LONG = 20_000                               # signs of such a header that are read; more is nothing a company writes
GMAIL = 'mx.google.com'                     # who takes a mail in for Gmail, and the name in front of what it found
_ONE = re.compile(r'(dkim|spf|dmarc)(?:/1)?=([a-z]+)$')
_RESULT, _FIELD = re.compile(r'[a-z][a-z0-9-]*(?:/\d+)?=[a-z]+'), re.compile(r'[a-z][a-z0-9.-]*')
_QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"(?=[\s;(]|$)', re.S)
# what may stand in an address, or in a signature, without quotes of its own (RFC 5322 3.2.3, dot-atom). It has to stand in quotes here when it holds a "/" or "=" (RFC 2045 5.1), as a signature and the envelope of a newsletter
# often do. None of these signs ends a value, a field, a comment or a result
_PLAIN = re.compile(r"[\w.!#$%&'*+/=?^`{|}~@-]{1,300}", re.ASCII)


def _bare(text):
    """Without its comments, without the quotes around a plain value, and without the blanks that may stand around "=", "/" and "." (RFC 8601 2.2). None when it can be read in two ways: the envelope's sender is repeated
    in it, in a comment too, and that one may hold a quote, a bracket or a semicolon of its own. A comment ends where the grammar says, so one that was made to end it goes on in quotes, and those are not plain."""
    if len(text) > LONG:
        return None
    out, depth, at, glued = [], 0, 0, False

    def gap():
        if not glued:
            out.append(' ')

    def off():
        while out and out[-1].isspace():
            out.pop()
    while at < len(text):
        sign = text[at]
        at += 1
        if sign in '()':
            depth += 1 if sign == '(' else -1
            if depth < 0:
                return None
            gap()
        elif depth:
            at += sign == '\\'                              # an escaped sign ends nothing
        elif sign.isspace():
            gap()
        elif sign == '"':
            found, before = _QUOTED.match(text, at - 1), ''.join(out[-80:]).strip()
            reason = re.search(r'(?:^|[\s;])reason=$', before)               # a sentence of the company's own
            if not found or before and not before.endswith('=') or not (reason or _PLAIN.fullmatch(found[1])):
                return None
            out.append('-' if reason else found[1])
            at, glued = found.end(), False
        elif sign == '\\':
            return None
        else:
            if glued := sign in '=/' or sign == '.' and bool(out) and out[-1].isspace():
                off()
            out.append(sign)
    return None if depth else ''.join(out)


def _domain(value):
    name = str(value or '').rpartition('@')[2].strip().strip('.').lower()
    try:
        return name.encode('idna').decode() if not name.isascii() else name
    except UnicodeError:
        return ''


def _same(one, other):
    """The same domain, or one is a part of the other. Two parts of one house are not told from two strangers under one ending without a list of all endings, so they do not count."""
    return bool(one and other) and '.' in one and '.' in other and (one == other or one.endswith('.' + other) or other.endswith('.' + one))


def results(text, server):
    """[(what was looked at, how it ended, {field: value})] of a header with this name in front; None: another one wrote it, or it is not plain."""
    front, *parts = (_bare(text) or '').split(';')
    name = front.split()
    if not name or name[0].lower() != server or len(name) > 2 or len(name) == 2 and not name[1].isdigit():       # the version of the form may stand behind it
        return None
    parts = [p.split() for p in parts if p.strip()]
    if parts == [['none']]:
        return []
    out = []
    for first, *more in parts:              # "dkim=pass header.i=@a.example header.s=s1": a result, then its fields, each once. Anything else is a word somebody put in
        fields = [word.partition('=') for word in more]
        if not _RESULT.fullmatch(first.lower()) or not all(_FIELD.fullmatch(k.lower()) and eq for k, eq, _ in fields) or len({k.lower() for k, *_ in fields}) < len(fields):
            return None
        if found := _ONE.fullmatch(first.lower()):
            if found[1] == 'spf' and (len(fields) != 1 or any(v.count('@') > 1 for _, _, v in fields)):      # the stranger's own address, whole: it is always named, and nothing stands beside it
                return None
            out.append((found[1], found[2], {k.lower(): v for k, _, v in fields}))
    return out


def proven(found, domain):
    of = lambda what: [(how, fields) for name, how, fields in found if name == what]  # noqa: E731
    dmarc, spf = of('dmarc'), of('spf')
    if len(dmarc) > 1 or len(spf) > 1:      # a company looks once; two are a header somebody wrote into
        return False
    if dmarc and dmarc[0][0] != 'none':     # none: the domain has no policy; Google leaves dmarc out then
        return dmarc[0][0] == 'pass' and _same(_domain(dmarc[0][1].get('header.from')), domain)
    return any(how == 'pass' and _same(_domain(f.get('header.d') or f.get('header.i')), domain) for how, f in of('dkim')) or \
        any(how == 'pass' and _same(_domain(f.get('smtp.mailfrom')), domain) for how, f in spf)


def writer(heads):
    """The domain of the one address in From; '' when there are two, or none that can be read."""
    lines = [str(h.get('value') or '') for h in heads if str(h.get('name')).lower() == 'from']
    people = [a for _, a in getaddresses(lines) if '@' in a] if len(lines) == 1 else []
    return _domain(people[0]) if len(people) == 1 else ''


def way(text):
    """(from whom, by whom) a Received line says that a mail came; '' for what it does not say."""
    text, out = str(text)[:LONG], {}
    for _ in range(5):                      # comments in comments
        text = re.sub(r'\([^()]*\)', ' ', text)
    words = iter(text.lower().split())
    for word in words:
        if word in ('from', 'by') and word not in out:
            out[word] = next(words, '').strip('.;')
    return out.get('from', ''), out.get('by', '')


def confirmed(heads):
    """`heads`: [{name, value}] as Gmail gives them, the topmost first; Received and ARC-Authentication-Results have to be among them."""
    heads = [h for h in heads or () if isinstance(h, dict)]
    lines = [(str(h.get('name')).lower(), str(h.get('value') or '')) for h in heads]
    # a line that says from nobody is Gmail's own way inside; the first one that does is the one with which it took the mail in
    door = next((n for n, (name, text) in enumerate(lines) if name == 'received' and way(text)[0]), None)
    if door is None or way(lines[door][1])[1] != GMAIL:
        return None
    chain = next((text for name, text in lines[:door] if name == 'arc-authentication-results'), '')
    link = re.match(r'\s*i\s*=\s*\d{1,2}\s*;', chain)          # its place in the chain
    if not link:
        return None
    found, domain = results(chain[link.end():], GMAIL), writer(heads)
    if found is None:
        return None if _bare(chain) is not None else False
    return bool(domain) and proven(found, domain)


def named(who, message):
    from services.mind import words
    return words('source.not_confirmed', who=who) if message.get('sender_confirmed') is False else who


def parted(who):
    """(the writer alone, whether named() says of them that they were not confirmed)."""
    from services.mind import words
    mark = words('source.not_confirmed', who='')
    return (who[:-len(mark)], True) if who.endswith(mark) else (who, False)
