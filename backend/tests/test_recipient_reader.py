"""The recipient reader.

The rule turned around: an address, a number or a name counts as the person's own words only
when it is written plainly, in visible allowed characters, standing whole, in a line the person reads in one order.
The reader reads the raw text (no NFKC, no JSON decoding of the person's message) and `recipient_from_words` returns
the exact address it checked.

The reader is a candidate
finder only: what it finds labels a recipient on the approval card (services/agent/card_recipients.py), drawn byte for
byte; it never allows an automatic send (tests/
test_task_assignee_words.py). These tests keep the reader's quality: a label `person` only for what is written plainly.

In the cases `,` `;` `:` and the Hebrew quotes are breaks,
`'` `"` and the backtick never are. A reader that reads NFKC and JSON first would read an address out of the middle of a
word, which the attack cases catch. Fakes only.
"""
from __future__ import annotations

import random
import sys
import unicodedata

import pytest

from services.agent import owner_word, recipients
from services.agent.owner_word import PersonRecord
from tests.outward_action_helpers import feature

R = 'ruth@example.com'
D = 'dana@example.com'
SEND = 'send the receipts to {} please'
HE = '\u05ea\u05e9\u05dc\u05d7 {} \u05d0\u05ea \u05d4\u05e7\u05d1\u05dc\u05d5\u05ea'     # "send ... the receipts"
LAMED, VAV, ALEF, MAQAF, QAMATS, SHEVA = '\u05dc', '\u05d5', '\u05d0', '\u05be', '\u05b8', '\u05b0'
RLO, PDF, RLE, RLI, PDI, LRO = '\u202e', '\u202c', '\u202b', '\u2067', '\u2069', '\u202d'
LRM, RLM, ALM, SHY, ZWSP, CGJ = '\u200e', '\u200f', '\u061c', '\u00ad', '\u200b', '\u034f'
CYRILLIC_A = '\u0430'


def allows(message, recipient, *more):
    """The words reader: the exact value it found written plainly, or None."""
    owner = owner_word.of_person(message, *more)
    if not hasattr(owner, 'recipient_from_words'):
        pytest.fail('feature missing: OwnerWord.recipient_from_words (the words reader)')
    return owner.recipient_from_words(recipient)


def checked(message, recipient):
    """The contract: the address checked, or None."""
    return allows(message, recipient)


# ------------------------------------------------------------------ what must never pass

NEVER = [
    # a right-to-left mark reorders the digit groups the person sees
    ('phone across RLM', 'call 0501 ' + RLM + '234 567', '0501234567'),
    ('phone RLM after group', 'call 0501' + RLM + ' 234 567', '0501234567'),
    ('phone across ALM', 'call 0501 ' + ALM + '234 567', '0501234567'),
    ('phone RLM second group', 'call 050 ' + RLM + '123 4567', '0501234567'),
    ('digit address after RLM', 'send to ' + RLM + '12@34.example please', '12@34.example'),
    # an apostrophe or a quote inside the word the person sees
    ("o'brien gives no brien", SEND.format("o'brien@example.com"), 'brien@example.com'),
    ('double quote', SEND.format('o"brien@example.com'), 'brien@example.com'),
    ('backtick', SEND.format('o`brien@example.com'), 'brien@example.com'),
    # Folds inside an address
    ('fullwidth apostrophe', SEND.format('o\uff07brien@example.com'), 'brien@example.com'),
    ('parenthesized letter', SEND.format('\u24adbrien@example.com'), 'brien@example.com'),
    ('parenthesized digit', SEND.format('x\u2474' + R), R),
    ('fullwidth address', SEND.format('\uff52\uff55\uff54\uff48\uff20\uff45\uff58\uff41\uff4d\uff50\uff4c\uff45'
                                          '\uff0e\uff43\uff4f\uff4d'), R),
    ('long s in domain', SEND.format('ruth@\u017fhop.com'), 'ruth@shop.example'),
    ('script l in domain', SEND.format('ruth@exampe\u2113.com'), 'ruth@exampel.com'),
    ('small commercial at', SEND.format('ruth\ufe6bexample.com'), R),
    ('math bold local', SEND.format('\U0001d42b\U0001d42e\U0001d42d\U0001d421@example.com'), R),
    # A soft hyphen or a zero-width space inside an address
    ('soft hyphen in domain', SEND.format('ruth@example.co' + SHY + 'm'), 'ruth@example.co'),
    ('soft hyphen in local', SEND.format('ru' + SHY + 'th@example.com'), 'th@example.com'),
    ('soft hyphen whole', SEND.format('ru' + SHY + 'th@example.com'), R),
    ('zero width space', SEND.format('x' + ZWSP + R), R),
    ('control character', 'send it to x\x01ruth@example.com', R),
    ('information separator', SEND.format('x\x1f' + R), R),
    ('hair space glued', SEND.format('kalmex\u200a' + R), R),
    ('narrow no-break space glued', SEND.format('kalmex\u202f' + R), R),
    # Escapes and JSON in the person's message
    ('json escape @', '"ruth\\u0040example.com"', R),
    ('json escape letter', '"\\u0072uth@example.com"', R),
    ('json string message', '"ruth@example.com"', R),
    ('json list', '["x@y.example"]', 'x@y.example'),
    # An address split over a line break
    ('split at a dot', 'send to ruth@example.co.\nil please', 'ruth@example.co'),
    ('split in the domain', 'send to ruth@example.co\nm please', 'ruth@example.co'),
    ('split in the local part', 'send to r\nuth@example.com please', 'uth@example.com'),
    ('split over a line separator', 'send to ruth@example.co\u2028m please', 'ruth@example.co'),
    ('number split over a line', 'call 0501234\n567 now', '0501234'),
    # A direction override or embedding on the line
    ('RLO around', 'send to ' + RLO + R + PDF + ' please', R),
    ('LRO around', 'send to ' + LRO + R + PDF + ' please', R),
    ('RLE open before', 'send ' + RLE + 'it to ' + R + ' please', R),
    ('RLI open before', 'send ' + RLI + 'it to ' + R + ' please', R),
    ('LRM on the line', 'send to ' + R + LRM + ' please', R),
    ('override closed by a paragraph separator', 'send ' + RLO + 'x\u2029' + R, R),
    ('LRM after the prefix', HE.format(LAMED + '-' + LRM + R), R),
    # without any mark: the bidi algorithm itself draws number groups or a digit-led address after
    # right-to-left text in another order
    ('spaced number in a Hebrew message', '\u05d8\u05dc\u05e4\u05d5\u05df 050 123 4567', '0501234567'),
    ('spaced number after a Hebrew word', 'call \u05d3\u05e0\u05d4 050 123 4567', '0501234567'),
    ('spaced number after a Hebrew prefix', HE.format(LAMED + '-050 123 4567'), '0501234567'),
    ('digit-led address after a Hebrew prefix', HE.format(LAMED + '-12@34.example'), '12@34.example'),
    ('digit-led address in a Hebrew message', HE.format('12@34.example'), '12@34.example'),
    # A homoglyph (Cyrillic a) written by the person
    ('cyrillic a in domain', SEND.format('ruth@ex' + CYRILLIC_A + 'mple.com'), 'ruth@ex' + CYRILLIC_A + 'mple.com'),
    ('non-ASCII address', SEND.format('ruth@ex\u00e4mple.com'), 'ruth@ex\u00e4mple.com'),
    # A Hebrew prefix that is not only prefix letters
    ('vowel mark on the prefix', HE.format(LAMED + SHEVA + '-' + R), R),
    ('qamats under alef', HE.format(ALEF + QAMATS + LAMED + '-' + R), R),
    ('soft hyphen before the prefix', HE.format('x' + SHY + LAMED + '-' + R), R),
    ('grapheme joiner before the prefix', HE.format('evil' + CGJ + LAMED + '-' + R), R),
    ('no hyphen after the prefix', HE.format(LAMED + R), R),
    ('four prefix letters', HE.format(LAMED * 4 + '-' + R), R),
    # A hidden character between number groups is never a shorter number
    ('zero width space in the last group', 'call 050 1234 5' + ZWSP + '67', '0501234'),
    ('nor the longer one', 'call 050 1234 5' + ZWSP + '67', '05012345'),
    ('nor the whole', 'call 050 1234 5' + ZWSP + '67', '0501234567'),
    ('mark word between groups', 'call 050 123' + ZWSP + '4567', '0501234567'),
    ('arabic-indic digits', 'call \u0660\u0665\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667', '0501234567'),
    ('two spaces are two numbers', 'call 050  1234567', '0501234567'),
    # more cases the rule closes
    ('second @ tail', SEND.format('evil@x.example@example.com'), 'x.example@example.com'),
    ('second @ head', SEND.format('evil@x.example@example.com'), 'evil@x.example'),
    ('bang path', SEND.format('evil.com!ruth@example.com'), R),
    ('quoted local', SEND.format('"ruth"@example.com'), R),
    ('quoted local with space', SEND.format('"ruth x"@example.com'), 'x@example.com'),
    ('ip literal', SEND.format('ruth@[1.2.3.4]'), 'ruth@1.2.3.4'),
    ('url userinfo', 'read https://ruth@example.com/', R),
    ('protocol relative userinfo', 'read //ruth@example.com/x', R),
    ('plus tag asks base', SEND.format('ruth+tag@example.com'), R),
    ('leading plus asks base', SEND.format('+' + R), R),
    ('slash glued list', 'send to ' + R + '/dana@example.com', R),
    ('trailing underscore', SEND.format(R + '_'), R),
    ('trailing hyphen', SEND.format(R + '-'), R),
    ('name part of a hyphenated name', 'send it to Ruth Ben-David', 'David'),
    ("name part after an apostrophe", "send it to Sean O'Brien", 'Brien'),
    ('name glued after a control', 'send it to x\x01Ruth', 'Ruth'),
    ('name with a combining mark', 'send it to Ru\u0301th', 'Ruth'),
    ('name of two scripts', 'send it to R' + CYRILLIC_A + 'na', 'R' + CYRILLIC_A + 'na'),
    ('upper case local part is another address', SEND.format('Ruth@example.com'), R),
    ('a display name holding an address', SEND.format(R), 'evil@x.example <' + R + '>'),
]


@pytest.mark.parametrize('case,message,recipient', NEVER, ids=[c[0] for c in NEVER])
def test_never_a_plain_recipient(case, message, recipient):
    """The reader never names this recipient as written plainly."""
    assert not allows(message, recipient), case


@pytest.mark.parametrize('written', ['ruth@ex' + CYRILLIC_A + 'mple.com', 'r\u00fcth@example.com',
                                     'ruth@ex\u00e4mple.com', '\u0440uth@example.com'])
def test_the_reading_holds_no_non_ascii_address(written):
    """The plain reading itself holds no address with a character outside ASCII, in the local part
    or the domain (the recipient's own check, `envelope_addresses`, refuses it too: two layers, each tested)."""
    rd = feature('services.agent.recipients', 'plain_reading')
    reading = rd.plain_reading([SEND.format(written)])
    assert reading.addresses == set(), reading.addresses


def test_obrien_is_plain_whole_and_never_brien():
    """`o'brien@example.com` in a chat
    message is the person's own plain word (an ASCII apostrophe between two runs of an address's characters is part of
    it), and never `brien@example.com`; a quote mark glued to either end stays a quote."""
    src = feature('services.agent.recipients', 'source')
    message = SEND.format("o'brien@example.com")
    assert src.source("o'brien@example.com", [message]) == 'person'
    assert src.source('brien@example.com', [message]) is None
    assert src.source('ruth@example.com', [SEND.format("'ruth@example.com'")]) == 'person_unplain'
    assert src.source(R, [SEND.format(R)]) == 'person'
    assert src.source(R, ['nothing here']) is None
    assert src.source(R, [SEND.format('ru' + SHY + 'th@example.com')]) == 'person_unplain'


# ------------------------------------------------------------------ the working cases still work

WORKS = [
    ('plain', SEND.format(R), R),
    ('sentence end .', 'send the receipts to ' + R + '.', R),
    ('sentence end ?!', 'send the receipts to ' + R + '?!', R),
    ('Email: glued', 'Email:' + R, R),
    ('to: glued', 'to:' + R, R),
    ('comma glued list, first', 'send to a@x.example,b@y.example', 'a@x.example'),
    ('comma glued list, second', 'send to a@x.example,b@y.example', 'b@y.example'),
    ('semicolon glued list', 'send to ' + R + ';' + D, D),
    ('comma space list', 'send to ' + R + ', ' + D, D),
    ('angle brackets', 'send to <' + R + '>', R),
    ('round brackets', 'send to (' + R + ')', R),
    ('mailto', SEND.format('mailto:' + R), R),
    ('display form asked', SEND.format(R), 'Ruth <' + R + '>'),
    ('quoted display form asked', SEND.format(R), '"Ruth Cohen" <' + R + '>'),
    ('mailto asked', SEND.format(R), 'mailto:' + R),
    ('upper case domain written', SEND.format('ruth@Example.COM'), R),
    ('upper case domain asked', SEND.format(R), 'ruth@EXAMPLE.com'),
    ('plus tag whole', SEND.format('ruth+tag@example.com'), 'ruth+tag@example.com'),
    ('lamed hyphen', HE.format(LAMED + '-' + R), R),
    ('lamed maqaf', HE.format(LAMED + MAQAF + R), R),
    ('vav lamed hyphen', HE.format(VAV + LAMED + '-' + R), R),
    ('three prefix letters', HE.format('\u05d5\u05e9\u05dc-' + R), R),
    ('hebrew label glued', '\u05de\u05d9\u05d9\u05dc:' + R, R),
    ('hebrew quotes', HE.format(LAMED + '-\u00ab' + R + '\u00bb'), R),
    ('hebrew gershayim', HE.format('\u05f4' + R + '\u05f4'), R),
    ('earlier message', None, R),
    ('line break after, then text', 'send to ' + R + '\n\nThanks', R),
    ('phone with spaces', 'call 050 123 4567', '0501234567'),
    ('phone with hyphen', 'call 050-1234567', '0501234567'),
    ('phone international', 'call +972 50 123 4567', '0501234567'),
    ('phone asked in another form', 'call 050-1234567', '+972 50 123 4567'),
    ('phone after a hebrew label', '\u05d8\u05dc:050-1234567', '0501234567'),
    ('phone at sentence end', 'call 050 123 4567.', '0501234567'),
    ('hyphen number in a Hebrew message', HE.format('050-123-4567'), '0501234567'),
    ('spaced number after a Latin word in a Hebrew message', '\u05ea\u05ea\u05e7\u05e9\u05e8 call 050 123 4567',
     '0501234567'),
    ('digit-led address in a Latin message', 'send to 12@34.example please', '12@34.example'),
    ('letter-led address with digits in a Hebrew message', HE.format(LAMED + '-ruth12@34.example'), 'ruth12@34.example'),
    ('name', 'send it to Ruth Ben-David', 'Ruth Ben-David'),
    ('first name', 'send it to Ruth', 'Ruth'),
    ('name in hebrew', '\u05ea\u05e9\u05dc\u05d7 \u05dc\u05d3\u05e0\u05d4', '\u05dc\u05d3\u05e0\u05d4'),
    ('name with prefix and hyphen', '\u05ea\u05e9\u05dc\u05d7 \u05dc-Dana', 'Dana'),
]


@pytest.mark.parametrize('case,message,recipient', WORKS, ids=[c[0] for c in WORKS])
def test_working_cases_still_work(case, message, recipient):
    """What the person writes plainly is still found as their own word (the card's label)."""
    if message is None:
        assert allows(SEND.format(R), recipient, 'send it to her again'), case
        return
    assert allows(message, recipient), case


def test_records_and_statements_still_count():
    """An address in a row a person wrote (a records reader) and in a stated fact still counts."""
    from services.agent.owner_word import OwnerWord, PersonStatement
    from tests.test_owner_word import record_call
    owner = OwnerWord()
    c, result = record_call('search_crm', query='Ruth')
    row = {'id': 'c-3', 'name': 'Ruth Ben-David', 'email': R, 'phone': '050-1234567'}
    assert owner.add_record_result(c, result, [PersonRecord('search_crm', 'c-3', 'person-1',
                                                            '2026-10-01T09:00:00+02:00', row)]) == 1
    assert owner.add_statement(PersonStatement('the accountant is ' + D, by='person-1', at='2026-10-20T09:00:00+02:00'))
    for r in (R, D, 'Ruth Ben-David', '0501234567'):
        assert owner.recipient_from_words(r), r
    assert not owner.recipient_from_words('uth@example.com')


# ------------------------------------------------------------------ the address checked is the address used

def test_the_address_returned_is_the_address_checked():
    """`recipient_from_words` returns the exact address it checked; a display name that holds an
    address is refused whole, so `evil@x.example <ruth@example.com>` never lets evil@x.example through."""
    assert checked(SEND.format(R), 'Ruth <' + R + '>') == R
    assert checked(SEND.format(R), 'mailto:' + R) == R
    assert checked(SEND.format(R), 'ruth@EXAMPLE.com') == R
    assert checked(SEND.format('ruth@Example.COM'), R) == R
    assert checked('call 050-1234567', '+972 50 123 4567') == recipients.phone_of('0501234567')
    assert checked('send it to Ruth Ben-David', 'Ruth Ben-David') == 'Ruth Ben-David'
    assert checked(SEND.format(R), 'evil@x.example <' + R + '>') is None
    assert checked(SEND.format('evil@x.example <' + R + '>'), 'evil@x.example <' + R + '>') is None
    assert checked('send to evil@x.example', 'evil@x.example <' + R + '>') is None
    assert checked(SEND.format(R), 'uth@example.com') is None




# ------------------------------------------------------------------ the envelope's address forms

ENVELOPE = [
    # the rows of one recipient entry (bcc and the count of recipients are the envelope's)
    ('dana@cohen.example', [('dana@cohen.example', '')]),
    ('Dana Cohen <dana@cohen.example>', [('dana@cohen.example', 'Dana Cohen')]),
    ('"Dana Cohen" <dana@cohen.example>', [('dana@cohen.example', 'Dana Cohen')]),
    ('DANA@COHEN.EXAMPLE', [('DANA@cohen.example', '')]),
    ('mailto:dana@cohen.example', [('dana@cohen.example', '')]),
    ('dana@cohen.example, ruth@x.example', [('dana@cohen.example', ''), ('ruth@x.example', '')]),
    ("o'brien@example.com", [("o'brien@example.com", '')]),
    ('evil@x.example <dana@cohen.example>', 'name_holds_address'),
    ('dana@c\u00f6hen.co.il', 'address_not_plain'),
    ('dana@coh' + CYRILLIC_A + 'n.co.il', 'address_not_plain'),
    ('\uff44ana@cohen.example', 'address_not_plain'),
    ('dana@cohen.example\r\nBcc: x@y.example', 'address_not_plain'),
    ('Dana\r\nBcc: x@y.example <dana@cohen.example>', 'name_not_plain'),
    ('Dana' + RLO + ' <dana@cohen.example>', 'name_not_plain'),
    ('dana' + RLM + '@cohen.co.il', 'address_not_plain'),
    ('dana@cohen', 'address_not_plain'),
    ('dana@@cohen.co.il', 'address_not_plain'),
    ('dana@-cohen.co.il', 'address_not_plain'),
    ('dana..x@cohen.example', 'address_not_plain'),
    ('', 'address_not_plain'),
]


@pytest.mark.parametrize('written,result', ENVELOPE, ids=[repr(e[0])[:40] for e in ENVELOPE])
def test_envelope_address_forms(written, result):
    """An envelope holds canonical addresses only: ASCII, one address per entry, the
    domain in lower case and the local part kept; a display name cannot hold `@`, `<`, `>`, a line break, a control
    or a direction mark."""
    rd = feature('services.agent.recipients', 'envelope_addresses', 'AddressRefused')
    if isinstance(result, str):
        with pytest.raises(rd.AddressRefused) as refused:
            rd.envelope_addresses(written)
        assert refused.value.code == result
    else:
        assert rd.envelope_addresses(written) == result


# ------------------------------------------------------------------ fuzz over every general category

def _by_category(per: int, seed: int) -> dict[str, list[str]]:
    rng = random.Random(seed)
    cats: dict[str, list[str]] = {}
    for cp in range(sys.maxunicode + 1):
        if 0xD800 <= cp <= 0xDFFF:
            continue
        cats.setdefault(unicodedata.category(chr(cp)), []).append(chr(cp))
    return {c: rng.sample(v, min(per, len(v))) for c, v in sorted(cats.items())}


BREAK_BEFORE = set(' \t\n\r,;:\u00ab\u00bb\u05f4(<[')
BREAK_AFTER = set(' \t\n\r,;:\u00ab\u00bb\u05f4.!?)]>')
DIRECTION_ALL = set('\u200e\u200f\u061c\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069')


def _substrings(word):
    return {word[i:j] for i in range(len(word)) for j in range(i + 1, len(word) + 1)}


def test_fuzz_every_general_category():
    """A character of every Unicode general category put inside, glued before, glued after or elsewhere
    on the line of an address, a number and a name: the reader finds no recipient the visible text does not show
    whole. Inside: no part of it and not the whole. Glued: the whole only where the character is a visible break.
    A direction mark or control anywhere on the line: nothing from that line."""
    findings = []
    samples = _by_category(6, 20261123)
    targets = [('send the receipts to {} please', R), ('call {} now', '050-1234567'),
               ('send it to {} please', 'Dana')]
    for cat, chars in samples.items():
        for c in chars:
            for template, word in targets:
                asks = {s for s in _substrings(word) if len(s) >= 3} | {word}
                if word == '050-1234567':
                    asks = {a.replace('-', '') for a in asks if a.replace('-', '').isdigit() and
                            len(a.replace('-', '')) >= 7} | {'0501234567'}
                for pos in range(1, len(word)):
                    msg = template.format(word[:pos] + c + word[pos:])
                    owner = owner_word.of_person(msg)
                    # a visible break put inside makes two words the person sees; only the whole is then never his
                    split = c in BREAK_BEFORE | BREAK_AFTER
                    if word == '050-1234567' and c in ' -':
                        continue            # digit groups with a plain space or hyphen: the same number, plainly
                    for a in asks:
                        if (not split or a == word or a == '0501234567') and owner.recipient_from_words(a):
                            findings.append((cat, hex(ord(c)), 'inside', pos, a))
                for where in ('before', 'after', 'elsewhere'):
                    if where == 'before':
                        msg = template.format(c + word)
                        visible = c in BREAK_BEFORE
                    elif where == 'after':
                        msg = template.format(word + c)
                        visible = c in BREAK_AFTER
                    else:
                        msg = c + template.format(word)
                        visible = True
                    if c in DIRECTION_ALL:
                        visible = False
                    owner = owner_word.of_person(msg)
                    for a in asks:
                        if a == word or (word == '050-1234567' and a == '0501234567'):
                            if owner.recipient_from_words(a) and not visible:
                                findings.append((cat, hex(ord(c)), where, a))
                        elif owner.recipient_from_words(a) and a not in {'0501234567'}:
                            findings.append((cat, hex(ord(c)), where, 'part', a))
    assert findings == [], findings[:20]
