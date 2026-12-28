"""A sum the reader sees is repeated by code: the line total of an invoice and the total under its rows need no
tool call; a wrong result still has no source. Real ladder, real value reader, no stand-in."""
import pytest

from services.agent import figures
from services.agent.evidence import ladder

ASK = 'Make an invoice for Maya Cohen: one cake at 140 dollars and 2 hours of delivery at 25 dollars an hour, with the total.'
TABLE = ('| Item | Qty | Rate | Amount |\n|---|---|---|---|\n| Cake | 1 | $140 | $140 |\n'
         '| Delivery | 2 hours | $25 | {line} |\n\n**Total due: {total}**')


def shown(text, question=ASK, sources=()):
    """The reply as the person sees it, and how many figures were left out."""
    scope = ladder.Scope(question=question, sources=tuple(sources), business=True, currency='USD')
    got = ladder.check_reply(text, scope)
    return got


def left_out(text, **kw):
    return str(shown(text, **kw)).count(figures.missing_words())


def test_an_invoice_line_and_its_total_stand():
    assert left_out(TABLE.format(line='$50', total='$190')) == 0


@pytest.mark.parametrize('line,total', [('$60', '$190'), ('$50', '$200'), ('$50', '$165')])
def test_a_wrong_line_or_total_is_left_out(line, total):
    assert left_out(TABLE.format(line=line, total=total)) >= 1


def test_a_wrong_line_takes_the_total_that_stands_on_it():
    assert left_out(TABLE.format(line='$60', total='$200')) == 2


@pytest.mark.parametrize('text,question', [
    ('250 kg at $1.85 a kilo comes to $462.50.', 'Order 250 kg at $1.85 a kilo'),
    ('18% of $2,500 is $450, so $2,950 in all.', 'what is $2,500 plus 18%'),
    ('$2,500 plus 18% is $2,950.', 'what is $2,500 plus 18%'),
    ('| Cake | 3 | $25 | $75 |', 'cakes at $25, $75 altogether'),
    ('$900 against $750 is $150 more.', 'compare $900 and $750'),
    ('- Flour: $140\n- Sugar: $50\n- Salt: $10\n\nTotal: $200', 'flour $140, sugar $50, salt $10'),
])
def test_exact_sums_beside_their_numbers_stand(text, question):
    assert left_out(text, question=question) == 0


@pytest.mark.parametrize('text,question', [
    ('250 kg at $1.85 a kilo comes to $465.', 'Order 250 kg at $1.85 a kilo'),
    ('250 kg at $1.85 a kilo comes to about $500.', 'Order 250 kg at $1.85 a kilo'),
    ('Last year you earned $462.50.', 'Order 250 kg at $1.85 a kilo'),                     # the numbers are not beside it
    ('$10 times $20 is $200.', 'I have $10 and $20'),                                       # money by money is no amount
    ('EUR 150 is what is left of $900 and $750.', 'compare $900 and $750'),                  # another currency
    ('- Flour: $140\n- Sugar: $50\n\nSome words between.\n\nTotal: $190', 'flour $140, sugar $50'),
])
def test_anything_else_stays_left_out(text, question):
    assert left_out(text, question=question) == 1


def by_reference(line, total):
    """The same invoice with the person's amounts as the references the model was given (what it really wrote on
    13 Dec: the 2 hours as {{u_b+u_b}}, the total as {{u_a+u_b+u_b}}, both refused before)."""
    table = figures.Table(figures.chat_scope('chat'))
    figures.mark_words(ASK, table, 'USD')
    cake, delivery = table.ids('u')
    placeholders = str.maketrans({'a': cake, 'b': delivery})

    def reference(expression):
        return '{{' + expression.translate(placeholders) + '}}'

    text = (
        '| Item | Qty | Rate | Amount |\n|---|---|---|---|\n'
        f'| Cake | 1 | {reference("a")} | {reference("a")} |\n'
        f'| Delivery | 2 hours | {reference("b")} | {reference(line)} |\n\n'
        f'**Total due: {reference(total)}**'
    )
    scope = ladder.Scope(question=ASK, business=True, currency='USD', table=table)
    return ladder.check_reply(text, scope)


@pytest.mark.parametrize('line,total', [('b+b', 'a+b+b'), ('b*2', 'a+b*2'), ('b/1*2', 'a+2*b')])
def test_a_sum_of_the_persons_own_references_stands_when_its_numbers_are_beside_it(line, total, monkeypatch):
    # Force both placeholder letters into the ids. Sequential replacement used to
    # substitute the second letter inside the first id for some process keys.
    original = figures.Table.key
    monkeypatch.setattr(figures.Table, 'key', lambda self, letter, fields: 'ba' + original(self, letter, fields))
    got = by_reference(line, total)
    assert not got.missing and '$50' in str(got.said) and '$190' in str(got.said)


@pytest.mark.parametrize('line,total,left', [('b+b+b', 'a+b+b', 1), ('b*3', 'a+b+b', 1), ('b/0', 'a+b+b', 1), ('b+b', 'a+b', 1), ('a+b', 'a+b+b', 1)])
def test_a_wrong_sum_of_references_is_left_out(line, total, left):
    assert len(by_reference(line, total).missing) >= left


@pytest.mark.parametrize('business', [True, False])
def test_a_sum_of_references_with_nothing_beside_it_is_left_out_in_every_answer(business):
    table = figures.Table(figures.chat_scope('chat'))
    import re
    said = 'My budget is $500, of which $300 is for ads. What is the total?'
    a, b = re.findall(r'\{\{(u_\w+)', figures.mark_words(said, table, 'USD'))
    scope = ladder.Scope(question=said, business=business, currency='USD', table=table)
    got = ladder.check_reply(f'Together that is {{{{{a}+{b}}}}}. Anything else?', scope)
    assert [code for code, _ in got.missing] == ['not_computable'] and '800' not in str(got.said)
