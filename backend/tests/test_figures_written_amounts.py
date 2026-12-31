"""The money grammar of written amounts, and earlier faults of the release, through the conversation writer."""
import pytest

from tests.chat_record_fixtures import run
from tests import figure_ids

AFTER_A_LOOKUP = [
    'The amount was 12.40 in cad.', 'The amount was 12.40 of euros.', 'The charge was dollars\u200797.43.',
    'The total is {{u1}} of pounds sterling.', 'The deposit is million {{u1}}.', 'The charge was euros in\n12.40.',
    'The charge was 12.40\nin\ncad.', 'The charge was {{u1}}\nmillion.', 'The quote was euros 36.25.',
    'The deposit is {{u1}} in euros.', 'The deposit is {{u1}} Canadian dollars.', 'The invoice is Fr. 59.99.',
    'The invoice is 59.99 B/.', 'The price is US$ 555-0147.', 'The invoice was Canadian\ndollars 36.25.',
]

CHECK_STANDS = [
    ('The deposit is **{{u1}}**.', 'The deposit is **$36.25**.'),
    ('It had 2 million views.', 'It had 2 million views.'),
    ('The folder contains one million images.', 'The folder contains one million images.'),
    ('Give a rough estimate of 4K monitors shipped.', 'Give a rough estimate of 4K monitors shipped.'),
    ('See pages 8 to 12 in the manual.', 'See pages 8 to 12 in the manual.'),
    ('The invoice was U S D 36.25.', 'The invoice was U S D 36.25.'),
]


@pytest.mark.parametrize('reply', AFTER_A_LOOKUP)
def test_another_amount_in_any_form_is_replaced_after_a_lookup(reply):
    from services.agent import figures
    t = figure_ids.table()
    figures.mark_words('I recorded $36.25.', t)
    got = figure_ids.after_read(reply, t)
    assert got.missing and '[not in your records]' in got.text and not any(d.isdigit() for d in got.text), got


def test_release_renders_in_a_worker_thread():
    from threading import get_ident

    from services.agent.release import Release
    from services.agent.evidence import ladder

    async def check():
        caller = get_ident()
        threads = []

        def read(unit, before, written):
            threads.append(get_ident())
            return ladder.read_unit(unit, ladder.Scope(), before, written)

        release = Release()
        release.bind(read)
        await release.piece('The answer stands.')
        await release.close()
        assert threads and caller not in threads

    run(check())


def test_a_table_keeps_every_row_and_shows_the_missing_figure_in_its_cell():
    from services.agent.evidence.ladder import Scope, check_reply

    reply = '| Item | Amount |\n| --- | --- |\n| Price | $90 |\n| Trays | 4 |'
    got = check_reply(reply, Scope(sources=('{"trays": 4}',), business=True))
    assert got.said == ['| Item | Amount |', '| --- | --- |', '| Price | [not in your records] |', '| Trays | 4 |']
    # (this is the ladder's own reading, below the release: the release leaves a unit with such a figure out)
    assert got.missing == [('not_given_money', '$90')]
