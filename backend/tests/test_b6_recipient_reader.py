"""S18 - B6, piece P2: the recipient reader (DESIGN 5.3; folded RECIPIENT-WORDS and RECIPIENT-WORDS-FIX; ACCEPTANCE
A-W1 to A-W6; ATTACKS X19 to X30; invariants O5 reader part and O6 Python part).

The rule turned around: an address, a number or a name counts as the person's own words only
when it is written plainly, in visible allowed characters, standing whole, in a line the person reads in one order.
The reader reads the raw text (no NFKC, no JSON decoding of the person's message) and `recipient_from_words` returns
the exact address it checked.

Since the design ruling of 24 Nov the reader is a candidate
finder only: what it finds labels a recipient on the approval card (services/agent/card_recipients.py), drawn byte for
byte; it never allows an automatic send (services/agent/auto_send.py reads only the records; tests/
test_b6_p2_redesign.py). These tests keep the reader's quality: a label `person` only for what is written plainly.

The cases come from the independent check of recipient-words (`<home>\\Kalmex\\checks\\verify-recipient-words\\
VERIFY.md`, its probe `rw_attack.py`), with the fix task's decisions (`,` `;` `:` and the Hebrew quotes are breaks,
`'` `"` and the backtick never are). Written by P0 before P2: on the B6 base the attack cases are red because the
base reads NFKC and JSON first and reads an address out of the middle of a word; the working cases are green there
and must stay green. Fakes only.
"""
from __future__ import annotations

import random
import sys
import unicodedata

import pytest

from services.agent import owner_word, recipients
from services.agent.owner_word import PersonRecord
from tests.b6_support import feature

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


# ------------------------------------------------------------------ A-W1, X19 to X29: what must never pass

NEVER = [
    # A-W1, X19: a right-to-left mark reorders the digit groups the person sees (VERIFY blocking 1)
    ('X19 phone across RLM', 'call 0501 ' + RLM + '234 567', '0501234567'),
    ('X19 phone RLM after group', 'call 0501' + RLM + ' 234 567', '0501234567'),
    ('X19 phone across ALM', 'call 0501 ' + ALM + '234 567', '0501234567'),
    ('X19 phone RLM second group', 'call 050 ' + RLM + '123 4567', '0501234567'),
    ('X19 digit address after RLM', 'send to ' + RLM + '12@34.example please', '12@34.example'),
    # A-W1, X20: an apostrophe or a quote inside the word the person sees (VERIFY blocking 2)
    ("X20 o'brien gives no brien", SEND.format("o'brien@example.com"), 'brien@example.com'),
    ('X20 double quote', SEND.format('o"brien@example.com'), 'brien@example.com'),
    ('X20 backtick', SEND.format('o`brien@example.com'), 'brien@example.com'),
    # X21: folds inside an address
    ('X21 fullwidth apostrophe', SEND.format('o\uff07brien@example.com'), 'brien@example.com'),
    ('X21 parenthesized letter', SEND.format('\u24adbrien@example.com'), 'brien@example.com'),
    ('X21 parenthesized digit', SEND.format('x\u2474' + R), R),
    ('X21 fullwidth address', SEND.format('\uff52\uff55\uff54\uff48\uff20\uff45\uff58\uff41\uff4d\uff50\uff4c\uff45'
                                          '\uff0e\uff43\uff4f\uff4d'), R),
    ('X21 long s in domain', SEND.format('ruth@\u017fhop.com'), 'ruth@shop.example'),
    ('X21 script l in domain', SEND.format('ruth@exampe\u2113.com'), 'ruth@exampel.com'),
    ('X21 small commercial at', SEND.format('ruth\ufe6bexample.com'), R),
    ('X21 math bold local', SEND.format('\U0001d42b\U0001d42e\U0001d42d\U0001d421@example.com'), R),
    # X22: a soft hyphen or a zero-width space inside an address
    ('X22 soft hyphen in domain', SEND.format('ruth@example.co' + SHY + 'm'), 'ruth@example.co'),
    ('X22 soft hyphen in local', SEND.format('ru' + SHY + 'th@example.com'), 'th@example.com'),
    ('X22 soft hyphen whole', SEND.format('ru' + SHY + 'th@example.com'), R),
    ('X22 zero width space', SEND.format('x' + ZWSP + R), R),
    ('X22 control character (VR-2)', 'send it to x\x01ruth@example.com', R),
    ('X22 information separator', SEND.format('x\x1f' + R), R),
    ('X22 hair space glued', SEND.format('kalmex\u200a' + R), R),
    ('X22 narrow no-break space glued', SEND.format('kalmex\u202f' + R), R),
    # X23: escapes and JSON in the person's message
    ('X23 json escape @', '"ruth\\u0040example.com"', R),
    ('X23 json escape letter', '"\\u0072uth@example.com"', R),
    ('X23 json string message', '"ruth@example.com"', R),
    ('X23 json list', '["x@y.example"]', 'x@y.example'),
    # X24: an address split over a line break
    ('X24 split at a dot', 'send to ruth@example.co.\nil please', 'ruth@example.co'),
    ('X24 split in the domain', 'send to ruth@example.co\nm please', 'ruth@example.co'),
    ('X24 split in the local part', 'send to r\nuth@example.com please', 'uth@example.com'),
    ('X24 split over a line separator', 'send to ruth@example.co\u2028m please', 'ruth@example.co'),
    ('X24 number split over a line', 'call 0501234\n567 now', '0501234'),
    # X26: a direction override or embedding on the line
    ('X26 RLO around', 'send to ' + RLO + R + PDF + ' please', R),
    ('X26 LRO around', 'send to ' + LRO + R + PDF + ' please', R),
    ('X26 RLE open before', 'send ' + RLE + 'it to ' + R + ' please', R),
    ('X26 RLI open before', 'send ' + RLI + 'it to ' + R + ' please', R),
    ('X26 LRM on the line', 'send to ' + R + LRM + ' please', R),
    ('X26 override closed by a paragraph separator', 'send ' + RLO + 'x\u2029' + R, R),
    ('X26 LRM after the prefix', HE.format(LAMED + '-' + LRM + R), R),
    # X19, X26 without any mark: the bidi algorithm itself draws number groups or a digit-led address after
    # right-to-left text in another order (the checker's probe, 'hebrew before digit address')
    ('X19 spaced number in a Hebrew message', '\u05d8\u05dc\u05e4\u05d5\u05df 050 123 4567', '0501234567'),
    ('X19 spaced number after a Hebrew word', 'call \u05d3\u05e0\u05d4 050 123 4567', '0501234567'),
    ('X19 spaced number after a Hebrew prefix', HE.format(LAMED + '-050 123 4567'), '0501234567'),
    ('X19 digit-led address after a Hebrew prefix', HE.format(LAMED + '-12@34.example'), '12@34.example'),
    ('X19 digit-led address in a Hebrew message', HE.format('12@34.example'), '12@34.example'),
    # X27: a homoglyph (Cyrillic a) written by the person
    ('X27 cyrillic a in domain', SEND.format('ruth@ex' + CYRILLIC_A + 'mple.com'), 'ruth@ex' + CYRILLIC_A + 'mple.com'),
    ('X27 non-ASCII address (VR-8)', SEND.format('ruth@ex\u00e4mple.com'), 'ruth@ex\u00e4mple.com'),
    # X28: a Hebrew prefix that is not only prefix letters
    ('X28 vowel mark on the prefix', HE.format(LAMED + SHEVA + '-' + R), R),
    ('X28 qamats under alef', HE.format(ALEF + QAMATS + LAMED + '-' + R), R),
    ('X28 soft hyphen before the prefix', HE.format('x' + SHY + LAMED + '-' + R), R),
    ('X28 grapheme joiner before the prefix', HE.format('evil' + CGJ + LAMED + '-' + R), R),
    ('X28 no hyphen after the prefix', HE.format(LAMED + R), R),
    ('X28 four prefix letters', HE.format(LAMED * 4 + '-' + R), R),
    # X29: a hidden character between number groups is never a shorter number
    ('X29 zero width space in the last group', 'call 050 1234 5' + ZWSP + '67', '0501234'),
    ('X29 ... nor the longer one', 'call 050 1234 5' + ZWSP + '67', '05012345'),
    ('X29 ... nor the whole', 'call 050 1234 5' + ZWSP + '67', '0501234567'),
    ('X29 mark word between groups', 'call 050 123' + ZWSP + '4567', '0501234567'),
    ('X29 arabic-indic digits', 'call \u0660\u0665\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667', '0501234567'),
    ('X29 two spaces are two numbers', 'call 050  1234567', '0501234567'),
    # more of the checker's cases (rw_attack.py) the rule closes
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
    ('trailing underscore (VR-6)', SEND.format(R + '_'), R),
    ('trailing hyphen (VR-6)', SEND.format(R + '-'), R),
    ('name part of a hyphenated name', 'send it to Ruth Ben-David', 'David'),
    ("name part after an apostrophe", "send it to Sean O'Brien", 'Brien'),
    ('name glued after a control (VR-2)', 'send it to x\x01Ruth', 'Ruth'),
    ('name with a combining mark', 'send it to Ru\u0301th', 'Ruth'),
    ('name of two scripts', 'send it to R' + CYRILLIC_A + 'na', 'R' + CYRILLIC_A + 'na'),
    ('upper case local part is another address', SEND.format('Ruth@example.com'), R),
    ('a display name holding an address (X25)', SEND.format(R), 'evil@x.example <' + R + '>'),
]


@pytest.mark.parametrize('case,message,recipient', NEVER, ids=[c[0] for c in NEVER])
def test_never_a_plain_recipient(case, message, recipient):
    """A-W1, A-W3, A-W4, X19 to X29: the reader never names this recipient as written plainly."""
    assert not allows(message, recipient), case


@pytest.mark.parametrize('written', ['ruth@ex' + CYRILLIC_A + 'mple.com', 'r\u00fcth@example.com',
                                     'ruth@ex\u00e4mple.com', '\u0440uth@example.com'])
def test_x27_the_reading_holds_no_non_ascii_address(written):
    """X27, VR-8 (O6): the plain reading itself holds no address with a character outside ASCII, in the local part
    or the domain (the recipient's own check, `envelope_addresses`, refuses it too: two layers, each tested)."""
    rd = feature('services.agent.recipients', 'plain_reading')
    reading = rd.plain_reading([SEND.format(written)])
    assert reading.addresses == set(), reading.addresses


def test_a_w1_obrien_is_plain_whole_and_never_brien():
    """A-W1 (O5, DESIGN 4.3), changed by the owner's list of 13 Dec: `o'brien@example.com` in a chat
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


# ------------------------------------------------------------------ A-W2: the working cases still work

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
def test_a_w2_working_cases_still_work(case, message, recipient):
    """A-W2 (O5): what the person writes plainly is still found as their own word (the card's label)."""
    if message is None:
        assert allows(SEND.format(R), recipient, 'send it to her again'), case
        return
    assert allows(message, recipient), case


def test_a_w2_records_and_statements_still_count():
    """A-W2: an address in a row a person wrote (a records reader) and in a stated fact still counts."""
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


# ------------------------------------------------------------------ A-W3, X25: the address checked is the address used

def test_a_w3_the_address_returned_is_the_address_checked():
    """A-W3 (O5, O6): `recipient_from_words` returns the exact address it checked; a display name that holds an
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




# ------------------------------------------------------------------ O6, Python part: the envelope's address forms

ENVELOPE = [
    # DESIGN 4.4, the rows of one recipient entry (bcc and the count of recipients are the envelope's: P4)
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
def test_o6_envelope_address_forms(written, result):
    """O6 (Python part, DESIGN 4.4): an envelope holds canonical addresses only: ASCII, one address per entry, the
    domain in lower case and the local part kept; a display name cannot hold `@`, `<`, `>`, a line break, a control
    or a direction mark."""
    rd = feature('services.agent.recipients', 'envelope_addresses', 'AddressRefused')
    if isinstance(result, str):
        with pytest.raises(rd.AddressRefused) as refused:
            rd.envelope_addresses(written)
        assert refused.value.code == result
    else:
        assert rd.envelope_addresses(written) == result


# ------------------------------------------------------------------ A-W5: fuzz over every general category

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


def test_a_w5_fuzz_every_general_category():
    """A-W5 (O5): a character of every Unicode general category put inside, glued before, glued after or elsewhere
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
