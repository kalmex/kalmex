"""Task assignee grounding keeps the same record and owner-word semantics."""
import hashlib
import inspect
import textwrap
from services.agent import owner_word, recipients
from tests import b6_widen_fuzz

BASE_PIN = (12332, 2429, '4533d5a18c87611b2f35ee4dc835c26acb8cd433d2c1459fba546b4645c94d85')
# the source of the base's reading, as on f14c6f3f: the gate's refusal reads it until chat slice 3 deletes that gate
BASE_SOURCE = '98722a01c0ce92ccae1fae7c4ccdd279e2131fd0ad3af4c99b5611b8130ef570'


def _base_source() -> str:
    parts = [textwrap.dedent(inspect.getsource(owner_word.OwnerWord.allows_recipient))]
    for fn in (recipients.known, recipients.matches, recipients.email_of, recipients.phone_of, recipients.plain,
               recipients._values, recipients._nfkc):
        parts.append(inspect.getsource(fn))
    parts += [recipients.EMAIL.pattern, recipients.PHONE.pattern, recipients.DISPLAY.pattern, recipients.COUNTRY]
    return hashlib.sha256('\n'.join(parts).encode('utf-8')).hexdigest()


def test_3_the_gate_refuses_exactly_what_it_refused_on_f14c6f3f():
    """Over the checker's differential fuzz (12,332 recipients in 4,000 messages): the old flow's gate refuses the
    same ones, in the same order, as the code of f14c6f3f did. 1e2a52c3 refused 1,351 (it widened the gate: M2)."""
    bits = b6_widen_fuzz.refused_bits(lambda owner, r: bool(owner.allows_recipient(r)),
                                      lambda r, seen: recipients.matches(r, seen), recipients.known)
    assert (len(bits), bits.count('1'), hashlib.sha256(bits.encode()).hexdigest()) == BASE_PIN


def test_3_the_base_reading_is_the_code_of_f14c6f3f():
    """The reading the gate refuses with is byte for byte the base's (a change of it is a change of the old gate)."""
    assert _base_source() == BASE_SOURCE


