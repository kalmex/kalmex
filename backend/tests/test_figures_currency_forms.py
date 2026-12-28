"""The generated currency forms, as the one reading of a reply reads them after a lookup of the records."""
import pytest

from services.agent.evidence.currency_forms import noun_forms, standard
from tests import figure_ids

@pytest.mark.parametrize('code', tuple(standard()))
def test_generated_currency_forms_are_read_in_all_three_positions_after_a_lookup(code):
    row = standard()[code]
    forms = noun_forms(row['one'], 'en') | noun_forms(row['other'], 'en', pluralize=False) | {row['symbol']}
    for mark in sorted(forms):
        for wording in (f'{mark} 735', f'735 {mark}', f'735 in {mark}'):
            got = figure_ids.after_read(wording, figure_ids.table())
            assert got.missing and '735' not in got.text, (code, wording, got)


@pytest.mark.parametrize('mark', [
    'South African rands', 'rands', "rand's", 'rands\u2019', 'Polish z\u0142otys',
    'z\u0142otych', 'Czech korunas', 'Norwegian kroner', 'NICARAGUAN CO\u0301RDOBAS', 'Albanian lek\u00eb',
    'Macedonian denari\u2019', 'Venezuelan bol\u00edvares',
])
def test_inflections_are_read_after_a_lookup(mark):
    got = figure_ids.after_read(f'The invoice was 735 in {mark}. ', figure_ids.table())
    assert '735' not in got.text and '[not in your records]' in got.text


@pytest.mark.parametrize('word', ['BOB', 'PEN', 'TRY', 'CAD', 'BAM', 'TOP', 'MAD', 'CUP', 'MOP', 'GEL'])
def test_everyday_code_words_stand(word):
    sentence = f'The label reads {word}.'
    assert not figure_ids.reads_amount(sentence)


@pytest.mark.parametrize('sentence', ['Your sync is at 3 p.m. tomorrow.', 'Open from 9 a.m. to 5:30 p.m.', 'It starts at 3P.M.',
                                      'It is 3 p.m'])
def test_a_time_of_day_is_never_an_amount_in_pence(sentence):
    assert not figure_ids.reads_amount(sentence)


@pytest.mark.parametrize('sentence', ['It costs 50p.', 'It costs 50 p.', 'Only 50p a piece at 3 p.m.'])
def test_pence_beside_a_time_of_day_is_still_an_amount(sentence):
    assert figure_ids.reads_amount(sentence) == 'digits'
