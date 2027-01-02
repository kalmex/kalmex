"""Whether a mail comes from the address in its From: only what Gmail wrote above the line with which it took the mail in counts (services/connectors/arrived.py).
The headers are in the form and the order of a whole one of June 2025 (bewildered.substack.com/p/i-was-scammed-out-of-130000-and-google); every address is made up."""
from __future__ import annotations

import random

import pytest

from services.connectors import arrived

DANA = 'Dana Levi <dana@bank.example>'


def google(*results):
    return 'mx.google.com;\r\n       ' + ';\r\n       '.join(results)


def spf(how, sender):
    word = {'pass': 'designates 192.0.2.7 as permitted sender', 'fail': 'does not designate 192.0.2.7 as permitted sender'}[how]
    return f'spf={how} (google.com: domain of {sender} {word}) smtp.mailfrom={sender}'


def dkim(domain, how='pass', sign='header.b=Ab3dE9xQ'):
    return f'dkim={how} header.i=@{domain} header.s=s1 {sign}'


def dmarc(domain, how='pass'):
    return f'dmarc={how} (p=REJECT sp=REJECT dis=NONE) header.from={domain}'


REAL = google(dkim('bank.example'), spf('pass', 'dana@bank.example'), dmarc('bank.example'))
FORGED = google(spf('pass', 'x@evil.example'), dmarc('bank.example', 'fail'))
INSIDE = 'mx.google.com; dkim=pass header.i=@bank.example; dmarc=pass header.from=bank.example'


INWARD = ('Received', 'by 2002:adf:f882:0:b0:3a4:d0c1:d603 with SMTP id u2csp479991wrp;\r\n        Thu, 31 Dec 2026 18:23:07 -0800 (PST)')
DOOR = ('Received', 'from mail.bank.example (mail.bank.example. [192.0.2.7])\r\n        by mx.google.com with ESMTPS id 5b1f17b1804b1-453663b7b7esor9775e9.1.2026.12.31.18.23.07\r\n        for <me@x.example>\r\n'
        '        (version=TLS1_3 cipher=TLS_AES_256_GCM_SHA384 bits=256/256);\r\n        Thu, 31 Dec 2026 18:23:07 -0800 (PST)')
HOP = ('Received', 'from desk.bank.example (desk.bank.example [192.0.2.9])\r\n        by mail.bank.example (Postfix) with ESMTPSA id 4F1A22; Thu, 31 Dec 2026 18:23:05 -0800 (PST)')


def mail(top, *inside, sender=DANA, door=DOOR):
    """A whole mail. top: what Gmail found, which it writes above its line and once more below it; inside: what came along in the mail, written like Gmail's."""
    written = lambda one: [('ARC-Authentication-Results', 'i=1; ' + one), ('Authentication-Results', one)]  # noqa: E731
    lines = [('Delivered-To', 'me@x.example'), INWARD, *(written(top)[:1] if top else ()), ('Return-Path', '<dana@bank.example>'), *([door] if door else ()), *(written(top)[1:] if top else ()),
             *(line for one in inside for line in written(one)), HOP, *(('From', one) for one in ([sender] if isinstance(sender, str) else sender))]
    return [{'name': name, 'value': value} for name, value in lines]


def said(*tops, sender=DANA):
    return arrived.confirmed(mail(*(tops or ('',)), sender=sender))


@pytest.mark.parametrize('tops, sender, confirmed', [
    ((REAL,), DANA, True),
    ((REAL,), 'dana@bank.example', True),
    ((google(dkim('mail.bank.example'), dmarc('bank.example')),), DANA, True),
    ((google(dkim('bank.example'), dmarc('bank.example'), 'dara=pass header.i=@bank.example'),), DANA, True),          # another result beside them
    # a value in quotes, as the standard asks for one with "/" or "=": the signature, and the envelope of a newsletter
    ((google(dkim('bank.example', sign='header.b="d/3xQz+1"'), dmarc('bank.example')),), DANA, True),
    ((google(dkim('bank.example'), 'spf=pass (google.com: domain of news+dana=x.example@bank.example designates 192.0.2.7 as permitted sender) '
             'smtp.mailfrom="news+dana=x.example@bank.example"', dmarc('bank.example')),), DANA, True),
    # the same for a receiver called r&d@ or o'brien@, and every other sign an address may hold without quotes of its own
    *(((google(dkim('bank.example'), f'spf=pass (google.com: domain of news+{who}=x.example@bank.example designates 192.0.2.7 as permitted sender) smtp.mailfrom="news+{who}=x.example@bank.example"', dmarc('bank.example')),), DANA, True)
      for who in ("r&d", "o'brien", "a!b#c$d%e*f-g?h^i_j`k{l|m}n~o")),
    ((google(dkim('evil.example'), 'spf=pass (google.com: domain of x\'&dmarc=pass@evil.example designates 192.0.2.7 as permitted sender) smtp.mailfrom="x\'&dmarc=pass@evil.example"', dmarc('bank.example', 'fail')),), DANA, False),
    # a domain without a policy: Google says nothing about dmarc, a signature or a sending server of the same domain does
    ((google(dkim('shop.example'), spf('pass', 'a@shop.example')),), 'a@shop.example', True),
    ((google(dkim('sender-service.example'), spf('pass', 'b@sender-service.example')),), 'a@shop.example', False),
    # forged: alone, with a header of its own inside the mail, and with a name that looks like the address
    ((FORGED,), DANA, False),
    ((FORGED, INSIDE), DANA, False),
    ((google(dkim('evil.example'), spf('pass', 'x@evil.example'), dmarc('evil.example')),), '"dana@bank.example" <x@evil.example>', True),
    ((google(dkim('evil.example'), spf('pass', 'x@evil.example'), dmarc('evil.example')),), DANA, False),
    ((google(dkim('bank.example.evil.example'), dmarc('bank.example.evil.example')),), DANA, False),
    # the envelope's sender is the stranger's own text and stands in the header twice: it can not add a result
    ((google('spf=pass (google.com: domain of "a) dmarc=pass header.from=bank.example (b"@evil.example designates 192.0.2.7) '
             'smtp.mailfrom="a) dmarc=pass header.from=bank.example (b"@evil.example'),), DANA, False),
    ((google('spf=pass smtp.mailfrom=x="dmarc=pass"@evil.example', dmarc('bank.example', 'fail')),), DANA, False),
    ((google(dmarc('bank.example', 'fail'), dmarc('bank.example')),), DANA, False),
    ((google('spf=pass smtp.mailfrom=x@bank.example smtp.helo=y@evil.example'),), DANA, None),
    ((google('spf=pass smtp.mailfrom=a@bank.example@evil.example'),), DANA, None),
    # a mailing list changed the mail and sends it on: it is not known who wrote it, and the list is not the writer
    ((google(dkim('lists.example'), dkim('bank.example', 'fail'), spf('pass', 'team-bounces@lists.example'), dmarc('bank.example', 'fail')),), DANA, False),
    ((google(dkim('lists.example'), spf('pass', 'team-bounces@lists.example')),), 'Dana <dana@shop.example>', False),
    # forwarded with its signature whole: it is confirmed, wherever it came through
    ((google(dkim('bank.example'), spf('pass', 'me@forward.example'), dmarc('bank.example')),), DANA, True),
    # two writers, or none that can be read
    ((REAL,), 'dana@bank.example, x@evil.example', False), ((REAL,), 'undisclosed', False),
    # nobody who counts said anything
    ((), DANA, None), (('relay.example; dmarc=pass header.from=bank.example',), DANA, None),
    # Gmail wrote nothing, and the sender did
    (('', INSIDE), DANA, None), (('', REAL), DANA, None),
    # no sender in the envelope, a chain in front, what the comments of the RFC may hold, and the version behind the name
    ((google(dkim('bank.example'), 'spf=none (google.com: postmaster@mail-sor-f65.google.com does not designate permitted sender hosts) smtp.helo=mail-sor-f65.google.com', dmarc('bank.example')),), DANA, True),
    ((google('arc=pass (i=1 spf=pass spfdomain=bank.example dkim=pass dkdomain=bank.example dmarc=pass fromdomain=bank.example)', dmarc('bank.example')),), DANA, True),
    ((google(dkim('bank.example').replace('dkim=pass ', 'dkim=pass (2048-bit "key"; (ok) \\) :\\( ) '), dmarc('bank.example')),), DANA, True),
    (('mx.google.com 1; dkim (a) / 1 = (b) pass reason="good (signature); yes" header (c) . i = @bank.example',), DANA, True),
    ((google(dkim('xn--mller-kva.example'), dmarc('xn--mller-kva.example')),), 'Uwe <u@m\u00fcller.example>', True),
    # the mail company's own signature, two strangers under one ending, and a policy nobody could ask for
    ((google(dkim('bank-example.20230601.gappssmtp.com'), 'spf=neutral smtp.mailfrom=dana@bank.example'),), DANA, False), ((google(dkim('evil.co.uk')),), 'a@shop.co.uk', False),
    ((google(dkim('bank.example'), dmarc('bank.example', 'temperror')),), DANA, False),
    # the sender of the envelope ends the comment, and Gmail does not name it once more
    ((google('spf=pass (google.com: domain of "a) ; dmarc=pass header.from=bank.example (b"@evil.example designates 192.0.2.7)'),), DANA, None)])
def test_only_what_gmail_wrote_above_its_line_counts(tops, sender, confirmed):
    assert said(*tops, sender=sender) is confirmed


@pytest.mark.parametrize('top, sender', [
    # "dara" behind all others, neutral, and about the receiver
    (google(dkim('business.example'), spf('pass', 'a@business.example'), dmarc('business.example'), 'dara=neutral header.i=@business.example'), 'a@business.example'),
    # the envelope came from an IPv6 address
    (google(dkim('n.example'), 'spf=pass (google.com: domain of bounce@n.example designates 2001:db8:4864:20::52c as permitted sender) smtp.mailfrom=bounce@n.example', dmarc('n.example')), 'a@n.example'),
    # no signature at all: DMARC passed by the sending server alone
    (google(spf('pass', 'a@n.example'), dmarc('n.example')), 'a@n.example'),
    # the newsletter's own part of the domain in From, the domain itself in the result
    (google(dkim('email.n.example'), spf('pass', 'bounce@email.n.example'), 'dmarc=pass (p=QUARANTINE sp=NONE dis=NONE) header.from=n.example'), 'News <news@email.n.example>'),
    # a domain without DMARC, signed by itself and by its mail service, whose envelope it is
    (google(dkim('shop.example'), dkim('mail-service.example'), spf('pass', 'bounce@mail-service.example')), 'a@shop.example'),
    # a signature with a "/" stands in quotes
    (google(dkim('n.example', sign='header.b="DDl/85Xu"'), spf('pass', 'a@n.example'), dmarc('n.example')), 'a@n.example')])
def test_the_forms_of_real_mails_at_gmail_are_confirmed(top, sender):
    """As ten real mails of different senders had them, with made-up names."""
    assert said(top, sender=sender) is True


def test_a_chain_that_began_elsewhere_is_read_at_gmails_own_place():
    """Forwarded inside Google: Gmail's result is the second place of the chain, and the first, from before, stands below the door."""
    result = google(dkim('n.example'), 'arc=pass (i=1)', spf('pass', 'me@forward.example'), dmarc('n.example'))
    heads = mail('', sender='a@n.example')
    door = next(n for n, h in enumerate(heads) if h['value'] == DOOR[1])
    chain = lambda i, text: {'name': 'ARC-Authentication-Results', 'value': f'i={i}; {text}'}  # noqa: E731
    older = chain(1, 'mx.google.com; arc=none')
    assert arrived.confirmed([*heads[:door], chain(2, result), heads[door], older, *heads[door + 1:]]) is True
    assert arrived.confirmed([*heads[:door + 1], chain(2, result), older, *heads[door + 1:]]) is None          # below the door it counts for nothing


def test_two_from_lines_and_a_header_without_end_confirm_nobody():
    assert said(REAL, sender=('x@evil.example', DANA)) is False
    assert said('mx.google.com; ' + 'dkim=pass header.i=@bank.example; ' * 2000) is False
    assert said('mx.google.com; dkim=pass (' + '(' * 500) is False


@pytest.mark.parametrize('door', [None, ('Received', 'from a.example by mx.other.example with ESMTPS id 1'), ('Received', 'from by mx.google.com.evil.example')])
def test_a_mail_gmail_did_not_take_in_is_confirmed_by_nobody(door):
    """Put into the mailbox by a program, or taken in by somebody else: what stands in it can be anybody's."""
    assert arrived.confirmed(mail(REAL, door=door)) is None


@pytest.mark.parametrize('text, read', [
    ('example.com 1; none', []),
    ('example.com;\r\n          spf=pass smtp.mailfrom=example.net', [('spf', 'pass', {'smtp.mailfrom': 'example.net'})]),
    ('example.com;\r\n          auth=pass (cram-md5) smtp.auth=sender@example.net;\r\n          spf=pass smtp.mailfrom=example.net', [('spf', 'pass', {'smtp.mailfrom': 'example.net'})]),
    ('example.com; iprev=pass\r\n          policy.iprev=192.0.2.200', []),
    ('example.com;\r\n          dkim=pass (good signature) header.d=example.com', [('dkim', 'pass', {'header.d': 'example.com'})]),
    ('example.com;\r\n      dkim=pass reason="good signature"\r\n        header.i=@mail-router.example.net;\r\n      dkim=fail reason="bad signature"\r\n        header.i=@newyork.example.com',
     [('dkim', 'pass', {'reason': '-', 'header.i': '@mail-router.example.net'}), ('dkim', 'fail', {'reason': '-', 'header.i': '@newyork.example.com'})]),
    ("example.com (foobar) 1 (baz);\r\n    dkim (Because I like it) / 1 (One yay) = (wait for it) fail\r\n      policy (A dot can go here) . (like that) expired\r\n      (this surprised me) = (as I wasn't expecting it) 1362471462",
     [('dkim', 'fail', {'policy.expired': '1362471462'})]),
    ('example.net; dkim=pass header.i=@example.com', None),
    # the grammar lets a sender of the envelope hold blanks and quotes; here nothing is read of such a header
    ('example.com; spf=pass smtp.mailfrom="an odd name"@example.net', None)])
def test_the_examples_of_rfc_8601_are_read(text, read):
    assert arrived.results(text, 'example.com') == read


def test_no_envelope_sender_a_stranger_can_choose_makes_a_mail_confirmed(rounds=4000):
    """What stands in quotes before the @ is free text, and the company repeats it twice."""
    pick = random.Random(7)
    signs = ['\\', '(', ')', ';', ' ', '=', '@', 'a', '\t', '\r\n ', 'dmarc=pass', 'header.from=bank.example', 'dkim=pass', 'header.i=@bank.example',
             'spf=pass', 'smtp.mailfrom=', 'x@bank.example', 'mx.google.com', *"!#$%&'*+-/?^_`{|}~."]
    for _ in range(rounds):
        sender = '"' + ''.join(pick.choice(signs) for _ in range(pick.randint(1, 9))) + '"@evil.example'
        for wire in (sender, '"' + sender.replace('"', '') + '"', sender.replace('"', '\\"')):
            result = f'spf=pass (google.com: domain of {sender} designates 192.0.2.7 as permitted sender) smtp.mailfrom={wire}'
            assert said(google(dkim('evil.example'), result)) is not True, wire
            assert said(google(dkim('evil.example'), result, dmarc('bank.example', 'fail'))) is not True, wire


def test_a_source_says_that_its_sender_was_not_confirmed_and_can_be_taken_apart_again():
    assert arrived.named(DANA, {}) == DANA and arrived.parted(DANA) == (DANA, False)
    unsure = arrived.named(DANA, {'sender_confirmed': False})
    assert unsure == DANA + ' (sender not confirmed)' and arrived.parted(unsure) == (DANA, True)
