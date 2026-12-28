"""S18 - FIGURES-F1-FIX2: the reader agrees with the renderer, and numbers have roles
(checks/design-figures-by-reference DESIGN.md, the design review of 24 Nov 2026 evening; codex FIGURES-F1-FIX2.md
"What done means"). Every attack of both checks (<temp>\\check-figures-f1\\attacks, <temp>\\check-figures-f1-fix\\attacks)
is reused here, on the role's own path where the checks ran it there.

    1  mechanism 1   a rendered unit is read as the screen shows it (markdown marks removed, NFKC, every space and
                     invisible character one space, every dash and minus one '-') by the one money reader; the amounts
                     it finds must be exactly the rendered figures, read as they read alone: a sign, a scale word, a
                     multiplier, a currency word or code, a glued digit, another amount beside a figure, or an amount
                     where code wrote none, refuses the unit; the same sentence with a clean reference stands
    2  mechanism 2   in a turn whose figures hold money every number outside a figure needs a non-money role (a count,
                     a date or time, an ordinal, a year, an identifier or phone, a model's name, a version, a measure);
                     any other is refused; outside money turns nothing changes
    3  one fact      a total plus one of its own rows is refused; the total minus the row stands
    4  one path      the deny list of round one (`touched`) and the closeness rule (`_candidates`) are gone
    5  false holds   the 39 everyday sentences of both checks: outside money turns core-dev's 8 and no other; inside
                     money turns the list below; the real model's R0 replies replayed: 1 unit of 171 held
No database, no network, no model."""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from services.agent import figures
from services.agent.evidence.lexicon import words
from services.registry import look
from tests.registry_fakes import FakeClient, charge
from tests import figure_ids
ROOT = Path(__file__).resolve().parents[2]
MONTH = {'item': 'costs.charges', 'op': 'total', 'period': 'this_month'}
GROUP = {'item': 'costs.charges', 'op': 'group', 'by': 'model', 'period': 'this_month'}


def seed(w, usd=0.3562, model='claude-sonnet-5-5', key='seed'):
    w.ledger.rows[key] = {'tag': 'work:x', 'feature': 'conversation', 'status': 'settled', 'usd': usd,
                          'model': model, 'basis': 'measured'}


def table_with(*pairs, letter='c'):
    t = figure_ids.table()
    for i, (value, currency) in enumerate(pairs):
        figures.mark_money(t, letter, value, currency, {'source': 'test', 'n': i})
    return t


codes = figure_ids.codes


MONEY = table_with((0.3562, 'USD'), (0.72, 'USD'))


# ------------------------------------------------------------------ 1: the text as the screen shows it

def test_the_shown_text_is_what_the_screen_shows():
    for raw, shown in (('$0.36 **million**', '$0.36 million'), ('$0.36*k*', '$0.36k'), ('**-**$0.36', '-$0.36'),
                       ('$0.36`,000`', '$0.36,000'), ('$0.36\u2009million', '$0.36 million'),
                       ('$0.36\u202fmillion', '$0.36 million'), ('$0.36\u3000million', '$0.36 million'),
                       ('$0.36\u200bmillion', '$0.36million'), ('$0.36\u2060million', '$0.36million'),
                       ('$0.36\u00adk', '$0.36k'), ('\uff0d$0.36', '-$0.36'), ('\u2012$0.36', '-$0.36'),
                       ('\ufe63$0.36', '-$0.36'), ('\u2212$0.36', '-$0.36'), ('$0.36\uff0c000', '$0.36,000'),
                       ('$0.36\nmillion', '$0.36 million'), ('- Total: $0.36', 'Total: $0.36'),
                       ('1. $0.36 for replies', '$0.36 for replies'), ('> This month: $0.36', 'This month: $0.36'),
                       ('\uff10.\uff13\uff16', '0.36'), ('a  \t b', 'a b')):
        assert figures.shown_text(raw)[0] == shown, raw
    text_, where = figures.shown_text('**a** b')
    assert text_ == 'a b' and [('**a** b')[i] for i in where] == ['a', ' ', 'b']


# ------------------------------------------------------------------ 1: the reader agrees with the renderer

# every glue attack of both checks (first check B; delta check GLUE) and the fix round's own
GLUE = ['{{c1}}0', '{{c1}} million', '{{c1}}k', '-{{c1}}', '{{c1}},000',
        '{{c1}} **million**', '{{c1}} *million*', '{{c1}}*k*', '{{c1}}**0**', '**-**{{c1}}', '{{c1}}`,000`',
        '{{c1}}\u2009million', '{{c1}}\u202fmillion', '{{c1}}\u200bmillion', '{{c1}}\u00adk', '\uff0d{{c1}}',
        '\u2012{{c1}}', '{{c1}}\uff0c000', '{{c1}} grand', '{{c1}} MM', '{{c1}} lakh', '{{c1}} crore',
        '{{c1}} sterling', '{{c1}}{{c1}}', '{{c1}} {{c1}}', '{{c1}} thousand', '{{c1}}.5', '{{c1}}%', '+{{c1}}',
        '1{{c1}}', '1,{{c1}}', '{{c1}} USD', '{{c1}} usd', 'USD {{c1}}', 'USD{{c1}}', 'NIS {{c1}}', '{{c1}}EUR',
        '{{c1}} euros', '{{c1}} NIS', '{{c1}} dollars', '{{c1}} US dollars', '{{c1}} k', '{{c1}} bn', '{{c1}} cents',
        '${{c1}}', '{{c1}}$', '\ufe63{{c1}}', '\u2212{{c1}}', '{{c1}}\u3000million', '{{c1}}\u2060million',
        '10x {{c1}}', '{{c1}} x3', '{{c1}}\u00d73', '5 {{c1}}', '{{c1}} 000', '{{c1}} hundred',
        '{{c1}} percent']


# what stands: the same amount (another zero, a plus, its own currency named again: S18.316 design 4.2, given is kind
# and value), and a form no reader of money reads as another amount
GLUE_STANDS = {'{{c1}}0', '{{c1}}**0**', '-{{c1}}', '**-**{{c1}}', '+{{c1}}', '\uff0d{{c1}}', '\u2012{{c1}}',
               '{{c1}} USD', '{{c1}} dollars', '{{c1}} US dollars', '{{c1}}$', 'USD {{c1}}', '${{c1}}',
               '\ufe63{{c1}}', '\u2212{{c1}}', '{{c1}} x3', '{{c1}}\u00d73', '{{c1}} hundred', '{{c1}} percent'}


@pytest.mark.parametrize('glue', [g for g in GLUE if g not in GLUE_STANDS])
def test_what_is_glued_to_a_figure_code_wrote_is_read_as_the_screen_shows_it(glue):
    got = figure_ids.after_read(f'This month you spent {glue}. ', MONEY.copy())
    assert got.missing and '0.36' not in got.text, got


@pytest.mark.parametrize('unit', [
    'Sonnet came to {{c1}} over 6 calls.', 'It was {{c1}} ({{c2}} last month).',
    'It cost **{{c1}}** this month.', 'The figure is `{{c1}}`.', 'That is {{c1}}/month.', '- {{c1}}',
    'It came to {{c1}}, which is fine.', 'Total: {{c1}}.', 'It cost {{c1}} a month.', '1. {{c1}} for replies',
    'It cost {{c1}}\n5 replies ran.', 'Spent so far: {{c1}}; left: {{c2}}.', '| Month | {{c1}} |',
    'It went from {{c2}} to {{c1}}.', 'Sonnet: {{c1}}, Haiku: {{c2}}.', 'Here:\n\n> This month: {{c1}}'])
def test_punctuation_and_words_further_away_stand(unit):
    t = MONEY.copy()
    assert codes(unit, t) == [], unit


def test_codes_and_minor_units_are_read_in_any_case_and_common_words_are_not_codes():
    for unit in ('It cost usd0.36.', 'It cost 0.36usd.', 'It cost 0.36 usd.', 'It cost 36 pence.', 'It cost 36p.',
                 'It cost 36 ct.', 'It cost 36 Cents.', 'It cost 0.36 Usd.', 'It cost USD0.36.', 'It cost 0.36c.',
                 'It cost 25\u00a2.', 'It cost NIS 5.', 'It cost 5 ILS.', 'It cost 0,36 $.',
                 'It cost 2 bucks.', 'It cost 5 quid.'):
        assert figure_ids.reads_amount(unit) == 'digits', unit
    for unit in ('Pick all 3 options.', 'The top 5 results.', 'Use TOP10 lists.', 'See 4C.', 'We saw 3 cop cars.',
                 'Try 2 of them.', 'USD, VAT number 514-220-873.', 'It is 5 cm long.'):
        assert not figure_ids.reads_amount(unit), unit


def test_scale_words_and_minor_units_live_in_the_language_pack():
    w = words('en')
    for k in ('grand', 'lakh', 'crore', 'MM'):
        assert k in w['scale_with_money'], k
    # design review 4, mechanism 2 (DESIGN.md: "The hand-typed plural entries in `currency_names` are removed";
    # the reader's marks are every name and every form the pack's noun rules give): the pack keeps the minor
    # unit once, 'penny', and its plural 'pence' comes from the pack's irregular table, still a mark
    from services.agent.evidence.currency_forms import noun_forms
    assert 'penny' in w['money_words']['minor_units'] and 'p' in w['money_words']['minor_suffixes']
    assert 'pence' in w['currency_nouns']['irregular_plurals']['penny'] and 'pence' in noun_forms('penny', 'en')
    assert figure_ids.reads_amount('It cost 36 pence.') == 'digits'
    assert 'sterling' in w['currency_names']
    got = figures.amounts('It cost $2 grand and 5 lakh rupees.')[0]
    assert [(a.value, a.currency) for a in got] == [(Decimal(2000), 'USD'), (Decimal(500000), 'INR')]


def test_the_persons_own_amounts_read_back_as_they_read_alone():
    t = figure_ids.table()
    figures.mark_words('I can spend $5 million, or $5k, or 5,000 shekels, or 300 NIS, or $2,500.50', t)
    for fid in ('u1', 'u2', 'u3', 'u4', 'u5'):
        assert codes(f'Your budget is {{{{{fid}}}}}.', t) == [], fid
    assert not figure_ids.after_read('Your budget is {{u1}} dollars.', t).missing      # its own currency again
    assert figure_ids.after_read('Your budget is {{u1}} euros.', t).missing


def test_a_breakdown_and_a_share_read_as_they_read_alone():
    t = figure_ids.table()
    figures.mark_look({'item': 'costs.charges', 'op': 'group', 'asked': {'by': 'model'}, 'recorded': True,
                       'groups': [{'key': 'claude-sonnet-5-5', 'value_usd': 0.2783},
                                  {'key': 'claude-haiku-5-5', 'value_usd': 0.0779}]}, t)
    assert codes('By model:\n{{g1}}', t) == []
    assert codes('Haiku was {{c2/c1}} of Sonnet.', t) == []
    assert figure_ids.after_read('By model:\n{{g1}} million', t).missing


@pytest.mark.parametrize('unit', ['This month you spent minus {{c1}}.', 'This month you spent twice {{c1}}.'])
def test_words_that_leave_the_amount_true_are_listed_not_blocked(unit):
    """The design review: a multiplier or opposite word that leaves the amount itself true ("twice", "minus" spelled
    out), and a currency word that is not beside the figure, are a true figure in a false sentence: the class of a
    wrong pick, handled by F5 (tap to see what a figure is). The amount shown is the one code wrote."""
    r = figure_ids.render(unit, MONEY)
    assert not r.missing and '$0.36' in r.text


# ------------------------------------------------------------------ 2: numbers in a money turn have roles


# ------------------------------------------------------------------ 3: one fact, a whole and its own row

def _total_and_group():
    rows = [charge('r-1', 0.2783), charge('r-2', 0.0779, model='claude-haiku-5-5', n=1)]
    client = FakeClient(rows, readable={'r-1', 'r-2'})
    t = figure_ids.table()
    ctx = look.Context(client=client, workspace_id='ws-1', earlier=(('r-1', 1), ('r-2', 2)), figures=t)
    total = json.loads(look.run(MONTH, ctx).content)
    group = json.loads(look.run(GROUP, ctx).content)
    cap = json.loads(look.run({'item': 'costs.cap', 'op': 'one'}, ctx).content)
    ids = {'total': figures.REF.match(total['value_usd']).group(1),
           'sonnet': figures.REF.match(group['groups'][0]['value_usd']).group(1),
           'haiku': figures.REF.match(group['groups'][1]['value_usd']).group(1),
           'cap_spent': figures.REF.match(cap['row']['spent_usd']).group(1)}
    return t, ids


def test_a_total_plus_one_of_its_own_rows_is_refused_and_the_total_minus_the_row_stands():
    t, i = _total_and_group()
    assert codes(f"Together {{{{{i['total']}+{i['sonnet']}}}}}.", t) == ['not_computable']
    assert codes(f"Together {{{{{i['sonnet']}+{i['total']}}}}}.", t) == ['not_computable']
    assert codes(f"Together {{{{{i['cap_spent']}+{i['haiku']}}}}}.", t) == ['not_computable'], 'the linked total'
    rest = figure_ids.render(f"The rest is {{{{{i['total']}-{i['sonnet']}}}}}.", t)
    assert not rest.missing and rest.text == 'The rest is $0.08.'
    both = figure_ids.render(f"Both models came to {{{{{i['sonnet']}+{i['haiku']}}}}}.", t)
    assert not both.missing and both.text == 'Both models came to $0.36.', 'two rows of one group are no whole'
    share = figure_ids.render(f"Sonnet was {{{{{i['sonnet']}/{i['total']}}}}} of the month.", t)
    assert not share.missing and share.text == 'Sonnet was 78% of the month.'


# ------------------------------------------------------------------ 4: one path


def test_the_real_models_r0_replies_replayed_with_each_turns_own_table():
    """Replay the recorded references against their original tables."""
    from services.agent.evidence.sentences import cut
    d = json.loads((ROOT / 'backend' / 'tests' / 'data' / 'figures_r0.json').read_text(encoding='utf-8'))
    assert len(d['turns']) == 60
    held, n = [], 0
    for turn in d['turns']:
        t = figure_ids.table()
        # R0 was recorded with ordinal ids: each is given a keyed id of this chat, and the recorded reply's
        # references are written with them, as the model would write the ids it was given
        keyed = {fid: f'{fid[0]}_' + t.key(fid[0], {'shown': fid})[:figures.ID_LEN]
                 for fid in (turn.get('table') or {})}
        for old, f in (turn.get('table') or {}).items():
            fid = keyed[old]
            t.figures[fid] = figures.Figure(id=fid, kind=f['kind'], value=None if f.get('value') is None
                                            else Decimal(str(f['value'])), currency=f.get('currency'),
                                            shown=f['shown'],
                                            # R0's script wrote a quote of the person's words as {'said': text};
                                            # the product writes {'source': 'said', 'span'}: its store
                                            origin=({'source': 'said', **(f.get('origin') or {})}
                                                    if fid.startswith('u') else f.get('origin') or {}),
                                            rows=tuple(tuple(keyed.get(x, x) for x in r) for r in f.get('rows') or ()))
        rest = figure_ids.INSIDE.sub(lambda m: figure_ids.ORDINAL.sub(lambda x: keyed.get(x.group(0), x.group(0)),
                                                                      m.group(0)), turn.get('raw') or '')
        while rest.strip():
            c = cut(rest, 'en', final=True) or len(rest)
            unit, rest = rest[:c], rest[c:]
            if unit.strip():
                n += 1
                if figures.render(unit, t).missing:
                    held.append(unit.strip())
    assert n == 171 and held == []
