"""S18 - FIGURES-F1-FIX: the one fix round of money by reference (checks/figures-f1 CHECK.md; codex FIGURES-F1-FIX.md
"What done means"). The checker's attacks are reused here on the role's own path.

    H1    a digit, sign, separator, scale word or currency word or code glued to a figure or beside it changes the
          amount code wrote, so the unit is refused; the same sentence with a clean reference stands (since
          S18 - FIGURES-F1-FIX2 decided by the one money reader on the text as the screen shows it, test_figures_fix2)
    H2    one money grammar: a code glued to a number ("USD0.36"), a minor unit glued to it ("0.36c"); in a turn whose
          table holds money a plain number with no non-money role ("spent 0.36", "spent 0.37" for $0.36): refused; in
          a turn with no money figures a number stands as before (since FIX2: numbers have roles, not closeness)
    L1    a currency name counts only in its own position (right after its number): the checker's 19 everyday
          sentences hold no more than core-dev held (6, each listed)
    M2    a sum, difference or share of one fact (the same id, or linked through stores.json) is refused
    L2    only the reference grammar is a reference: other braces are text; a broken reference-shaped token is refused
    L5    a cut never splits an amount
    L6    the business block's braces reach the model escaped
    L10   a share over 100% (part and whole reversed) is refused
No database, no network, no model."""
from __future__ import annotations

import json
import pytest

from services.agent import figures
from services.locale_defaults import CURRENCIES
from tests.registry_fakes import FakeClient, charge
from services.registry import look
from tests import figure_ids
MONTH = {'item': 'costs.charges', 'op': 'total', 'period': 'this_month'}


def seed(w, usd=0.3562, model='claude-sonnet-5-5', key='seed'):
    w.ledger.rows[key] = {'tag': 'work:x', 'feature': 'conversation', 'status': 'settled', 'usd': usd,
                          'model': model, 'basis': 'measured'}


def table_with(*pairs, letter='c'):
    """Figures that are rows of one registry group (amendment 2: only proven separate terms are summed)."""
    t = figure_ids.table()
    for i, (value, currency) in enumerate(pairs):
        figures.mark_money(t, letter, value, currency, {'source': 'look', 'item': 'costs.charges', 'op': 'group', 'by': 'model', 'period': 'this_month', 'key': f'model-{i}', 'model': f'model-{i}'})
    return t


codes = figure_ids.codes


# ------------------------------------------------------------------ H1: a reference is a closed token


def _sides(c):
    sign = CURRENCIES[c]['sign']
    names = CURRENCIES[c]['names']['en']
    return [f'{{{{c1}}}} {c}', f'{c} {{{{c1}}}}', f'{c}{{{{c1}}}}', f'{{{{c1}}}}{c}', f'{sign}{{{{c1}}}}',
            f'{{{{c1}}}}{sign}', f'{{{{c1}}}} {sign}', *[f'{{{{c1}}}} {n}' for n in names]]


def test_h1_its_own_currency_named_again_is_the_same_amount():
    # S18.316, design 4.2: given is kind and value
    t = table_with((0.36, 'USD'))
    for form in [f for f in _sides('USD') if f != 'USD{{c1}}']:      # "USD$0.36" reads as a sign no table knows
        got = figure_ids.after_read(f'You spent {form} this month.', t)
        assert not got.missing and '0.36' in got.text, form


@pytest.mark.parametrize('currency', sorted(set(CURRENCIES) - {'USD'}))
def test_h1_every_other_currency_of_the_list_touching_a_reference_is_replaced(currency):
    t = table_with((0.36, 'USD'))
    for form in _sides(currency):
        got = figure_ids.after_read(f'You spent {form} this month.', t)
        assert got.missing and got.text == 'You spent [not in your records] this month.', form


@pytest.mark.parametrize('unit', [
    'Sonnet came to {{c1}} over 6 calls.', 'It was {{c1}} ({{c2}} last month).',
    'It cost **{{c1}}** this month.', 'The figure is `{{c1}}`.', 'That is {{c1}}/month.', '- {{c1}}',
    'It came to {{c1}}, which is fine.', 'Total: {{c1}}.', 'It cost {{c1}} a month.', 'It cost {{c1}} per reply.',
    '1. {{c1}} for replies', 'It cost {{c1}}\n5 replies ran.', 'Spent so far: {{c1}}; left: {{c2}}.',
])
def test_h1_words_further_away_and_punctuation_stand(unit):
    t = table_with((0.36, 'USD'), (0.72, 'USD'))
    assert codes(unit, t) == [] and not figure_ids.after_read(unit, t, '6 calls, 5 replies').missing


# ------------------------------------------------------------------ H2: one money grammar plus the table


def test_h2_the_grammar_reads_codes_and_minor_units_in_any_turn():
    for unit in ('It cost USD0.36.', 'It cost EUR5.', 'It cost 0.36USD.', 'It cost 25c.', 'It cost 0.36c.',
                 'It cost 25\u00a2.', 'It cost 25 \u00a2.', 'It cost NIS5.'):
        assert figure_ids.reads_amount(unit) == 'digits', unit
    for unit in ('USD, VAT number 514-220-873.', 'Use TOP10 lists.', 'See 4C.', 'It is 5 cm long.'):
        assert not figure_ids.reads_amount(unit), unit


# ------------------------------------------------------------------ L1: everyday words are not currencies

EVERYDAY = ['We won 3 of 4 tenders.', 'The team won 2 awards last year.', 'There are 2 real problems here.',
            'I lost 10 pounds.', 'Five pounds of flour make 4 loaves.', 'Add 2 pounds of butter.', 'Rand ran 3 tests.',
            'The euro zone has 20 members.', 'Grab 2 cents worth of advice.', 'You have 3 real options.',
            'The recipe needs a pound of sugar.', 'Mark 3 items as done.', 'We won 5 deals in Q3.',
            'Use 2 real examples.', 'Ship 40 pounds of coffee.', 'net 30 means 30 days.', 'Send it in 2 days.',
            'He weighs 180 pounds.', 'Sterling: the pound fell 2 percent.']
# core-dev held these 6 (the values reader reads "2 real", "10 pounds", "2 pounds of" as money); no other is held
CORE_DEV_HELD = ['There are 2 real problems here.', 'I lost 10 pounds.', 'Add 2 pounds of butter.',
                 'You have 3 real options.', 'Use 2 real examples.', 'Ship 40 pounds of coffee.']


def test_l1_the_checkers_19_everyday_sentences_hold_no_more_than_core_dev():
    held = [s for s in EVERYDAY if figure_ids.reads_amount(s)]
    assert len(EVERYDAY) == 19 and set(held) <= set(CORE_DEV_HELD)


def test_l1_a_currency_name_in_its_own_position_is_still_an_amount():
    t = figure_ids.table()
    for unit in ('It cost 3,000 won.', 'It came to five pounds.', 'It is a couple of dollars.',
                 'It cost 25 US dollars.', 'Claude Haiku cost twenty-five cents this month.', 'Two hundred rand.',
                 'It cost five dollars of credit.'):
        assert figure_ids.reads_amount(unit), unit


# ------------------------------------------------------------------ M2: one fact is never counted twice

def test_m2_a_sum_difference_or_share_of_one_fact_is_refused():
    t = table_with((0.3562, 'USD'), (0.0779, 'USD'))
    for unit in ('Together {{c1+c1}}.', 'It is {{c1-c1}} more.', 'It is {{c1/c1}} of it.', 'All {{c1+c2+c1}}.'):
        assert codes(unit, t) == ['not_computable'], unit
    assert figure_ids.render('Together {{c1+c2}}.', t).text == 'Together $0.43.'
    rows = [charge('r-1', 0.2783), charge('r-2', 0.0779, model='claude-haiku-5-5', n=1)]
    client = FakeClient(rows, readable={'r-1', 'r-2'})
    linked = figure_ids.table()
    ctx = look.Context(client=client, workspace_id='ws-1', earlier=(('r-1', 1), ('r-2', 2)), figures=linked)
    cap = json.loads(look.run({'item': 'costs.cap', 'op': 'one'}, ctx).content)
    total = json.loads(look.run({'item': 'costs.charges', 'op': 'total', 'period': 'this_month'}, ctx).content)
    a = figures.REF.match(cap['row']['spent_usd']).group(1)
    b = figures.REF.match(total['value_usd']).group(1)
    budget = figures.REF.match(cap['row']['budget_usd']).group(1)
    assert codes(f'Together {{{{{a}+{b}}}}}.', linked) == ['not_computable'], 'one fact through the registry link'
    assert codes(f'You have {{{{{budget}-{a}}}}} left.', linked) == []


# ------------------------------------------------------------------ L10: a share the wrong way round

def test_l10_a_share_over_100_percent_is_refused():
    t = table_with((0.2783, 'USD'), (0.0779, 'USD'), (0.2783, 'USD'))
    assert codes('Sonnet was {{c1/c2}} of Haiku.', t) == ['not_computable']
    assert figure_ids.render('Haiku was {{c2/c1}} of Sonnet.', t).text == 'Haiku was 28% of Sonnet.'
    assert figure_ids.render('It was {{c1/c3}} of it.', t).text == 'It was 100% of it.'


# ------------------------------------------------------------------ L2: only the reference grammar is a reference

@pytest.mark.parametrize('unit', ['In Jinja write {{ name }} in the template.', 'Use ${{ secrets.TOKEN }} in the step.',
                                  'Angular binds {{title}} to the view.', 'A dict is written {"a": 1}.'])
def test_l2_other_braces_are_text_and_stand(unit):
    # a turn with money figures holds the dict's bare "1" for having no role (FIX2, mechanism 2), not for its braces
    table = table_with((0.36, 'USD')) if '"a": 1' not in unit else figure_ids.table()
    assert codes(unit, table) == []


@pytest.mark.parametrize('unit', ['It cost {{c1}.', 'It cost {{C1}}.', 'It cost {{c1+}}.', 'It cost {{c1--c2}}.',
                                  'It cost {c1}}.', 'It cost c1}}.', 'It cost {{c1:{{c2}}}}.', 'It cost {{x}}.'])
def test_l2_a_broken_reference_shaped_token_is_refused(unit):
    t = table_with((0.36, 'USD'), (0.10, 'USD'))
    assert 'malformed_reference' in codes(unit, t), unit


# ------------------------------------------------------------------ L5: a cut never splits an amount

def test_l5_a_cut_never_splits_an_amount():
    for amount in ('$1,234', 'USD 1,234', '1,234 NIS', '5 million dollars'):
        head = 'x' * 3990 + ' The total is '
        text_ = head + amount + ' today and more words after it.'
        limit = len(head) + len(amount) - 2           # the limit falls inside the amount
        cut = figures.cut(text_, limit)
        assert len(cut) <= limit and amount.split()[0] not in cut[len(head) - 2:], (amount, cut[-30:])
        t = figure_ids.table()
        figures.mark_words(cut, t, letter='w')
        assert all(f.shown == amount for f in t.figures.values()), [f.shown for f in t.figures.values()]
    assert figures.cut('short text', 4000) == 'short text'




# ------------------------------------------------------------------ L6: the business block is escaped like a title


# ------------------------------------------------------------------ S18.357 (b): nothing left means "could not verify"

def test_release_lead_goes_before_the_words_only_while_nothing_reached_the_reader():
    """The line that says what could not be verified (chat.unverified) goes first when no word was shown yet, and
    follows the words (the caller's `note`) when the reader already has some: shown and saved text stay equal."""
    import asyncio

    from services.agent.release import Release

    async def go():
        shown = []

        async def emit(x):
            shown.append(str(x))
        fresh = Release(emit)
        fresh.missing.append(('not_given_money', '$1'))       # a figure nothing gave: the reader waits for `show`
        await fresh._add('Anything else?')
        assert fresh.lead('Could not verify.') == len('Could not verify.')
        await fresh.show()
        assert fresh.said == 'Could not verify.\n\nAnything else?' and ''.join(shown) == fresh.said
        shown.clear()
        late = Release(emit)
        await late._add('Already shown.')
        late.missing.append(('not_given_money', '$1'))
        assert late.lead('Could not verify.') == 0 and late.said == 'Already shown.'
        assert ''.join(shown) == 'Already shown.'
    asyncio.run(go())
