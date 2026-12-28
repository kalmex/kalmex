"""S18 - FIGURES-STRUCTURE-NOT-FIGURES: structure is never a figure; the person's own words are proven by the person.

The green builder's finding (db/tests/test_agent_runtime_db.py 3b, 4 and 5): once records were read, "Step 1:" of a
background message was held against the invoices' amounts, and the person's own "Monday" in a schedule's title was
held against the invoices' dates. Two rules, each in one place in the figures reader (services/agent/evidence/values.py):

  structure   the counter of a list item or a heading is no value, told apart by its role in the text, never by
              its words (`_label_re`, `_counters`): a bare counter that is the first token of its line or heading
              ("1.", "2)", "## 1. Plan"); a word and a counter ("Step 3:") only when the same word marks the
              neighbouring list line. A word followed by a number on its own ("Overdue 12:") is a figure;
  the person  a value the person wrote in this request is given, whatever it is about (S18.316: whose figure it is,
              is never asked).

A figure that nothing read and nothing the person wrote holds is missing, wherever it stands.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest

from tests import older_rows
from services.ai.arguments import accept
from services.ai.sealed import seal_tree
from services.agent.evidence import ladder, projection, values
from tests.agent_fakes import scope_after
from tests.agent_world import WORLD

NOW = datetime(2026, 11, 28, 10, 0, tzinfo=timezone.utc)
TZ = 'America/New_York'
INVOICES = older_rows.envelope('get_invoices', {'invoices': WORLD['invoices']}, available=True)
# small counts in a record: a counter read as a figure would meet them (posts 9, reels 2, videos 5)
METRICS = older_rows.envelope('get_social_metrics', WORLD['social_metrics'], available=True)
OPEN = older_rows.envelope('get_invoices', {'invoices': [i for i in WORLD['invoices'] if i['status'] == 'open']},
                         available=True)


def scope(question: str, *records: str) -> ladder.Scope:
    """A request that read records (the strict case the finding is about)."""
    looked = tuple(projection.project_text(r, 'en') for r in records)
    return ladder.Scope(question=question, sources=(question, *looked), tz=TZ, now=NOW, business=True)


def codes(sentence: str, question: str, *records: str) -> list[str]:
    return [c for c, _ in ladder.read_unit(sentence, scope(question, *(records or (INVOICES,)))).missing]


# ------------------------------------------------------------------ structure: numbering, headings, ordinals

STRUCTURE = [
    # a sequence number of the language data, judged (no record numbers a sequence): passes alone on its line
    'Step {n}: open invoices INV-1043, INV-1044 and INV-1045.',
    '{n}. Send the reminder for INV-1044.',
    '{n}) Send the reminder for INV-1044.',
    '- Step {n}: send the reminder for INV-1044.',
    '**Step {n}:** send the reminder for INV-1044.',
    'Part {n} - the overdue invoices',
    '## Phase {n}',
    '**Option {n}**',
    '{o} step: send the reminder for INV-1044.',
    'Step {n}: post the reel and the videos.',
    # bare counters, the first token of their line or heading
    '{n}. Post the reel on Instagram.',
    '## {n}. Plan',
    # the role decides, never the word: a made-up marker repeated on the neighbouring list line is structure
    'Zorblat {n}: send the reminder for INV-1044.\nZorblat {m}: send the reminder for INV-1045.',
    '- Zorblat {n}: send INV-1043.\n\n- Zorblat {m}: send INV-1044.',
]


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


@pytest.mark.parametrize('shape', STRUCTURE)
def test_a_counter_in_structure_position_is_never_held_after_records_were_read(shape):
    for records in (INVOICES, METRICS):
        for n in range(1, 21):
            line = shape.format(n=n, m=n + 1, o=_ordinal(n))
            assert codes(line, 'send three reminders', records) == [], line


def test_a_list_of_several_lines_keeps_its_numbering_and_still_checks_its_figures():
    reply = '1. INV-1043 is overdue.\n2. INV-1044 is open.\n3. INV-1045 is overdue.'
    assert codes(reply, 'which invoices are open?') == []
    held = '1. INV-1043 is overdue.\n2. You have 12 open invoices.'
    assert codes(held, 'which invoices are open?') == ['not_given_number']


def test_the_background_message_of_the_finding_is_accepted():
    for n in (1, 2, 3):
        args = {'to': 'owner', 'text': f'Step {n}: open invoices INV-1043, INV-1044 and INV-1045.'}
        got = asyncio.run(accept('draft_message', seal_tree(args), question='send three reminders',
                                 scope=scope_after('send three reminders', INVOICES, tz=TZ, now=NOW)))
        assert got is not None and str(got['text']).startswith(f'Step {n}:')


# ------------------------------------------------------------------ the person's own words are given

@pytest.mark.parametrize('question, sentence', [
    ('every Monday at 9, send me a summary of open invoices', 'Monday summary of open invoices'),
    ('every Monday at 9, send me a summary of open invoices',
     'The Monday 9:00 summary waits on a card for your approval.'),
    ('book the fitting for December 3', 'The December 3 fitting is on the calendar card.'),
    ('remind me on Thursday about the invoices', 'A Thursday reminder about the invoices waits on a card.'),
    ('send 3 reminders about the open invoices', 'The 3 reminders about the open invoices wait on a card.'),
    ('Split it between 3 people.', 'You said 3, so each pays 3.'),
    ('ask Ruth for 9,500 ILS', 'Ruth owes 9,500 ILS.'),
])
def test_the_persons_own_dates_days_and_numbers_are_given_after_records_were_read(question, sentence):
    assert codes(sentence, question) == [], sentence


def test_the_persons_own_day_in_a_task_title_is_kept():
    q = 'every Monday at 9, send me a summary of open invoices'
    got = asyncio.run(accept('create_task', seal_tree({'title': 'Monday summary of open invoices'}), question=q,
                             scope=scope_after(q, OPEN, tz=TZ, now=NOW)))
    assert got is not None and str(got['title']) == 'Monday summary of open invoices'


# ------------------------------------------------------------------ a figure nothing gave is missing

@pytest.mark.parametrize('sentence', [
    'Total 12: invoices are open.', '- Overdue 12: INV-1043 and INV-1044.', 'Invoices 12 - all overdue', '**Total 12**',
    '## Overdue 12', 'You have 12 open invoices.', 'Step 1: you have 12 open invoices.', 'Overdue: 12 invoices.',
    '12 invoices are overdue.', '1. INV-1044 is due on December 3.'])
def test_a_figure_nothing_gave_is_missing_wherever_it_stands(sentence):
    assert codes(sentence, 'send three reminders'), sentence


def test_a_list_marker_needs_its_neighbour_line_and_a_unit_reads_the_line_above_it():
    from services.agent.evidence import values as v
    label = v._grammar('en')['label_re']
    alone = 'Zorblat 3: send INV-1044.'
    assert v._counters(alone, label) == []
    assert v._counters(alone, label, v._last_lines('Zorblat 2: send INV-1043.')) == [(8, 9)]
    assert v._counters(alone, label, v._last_lines('Overdue 2: INV-1043.')) == []


def test_structure_is_read_in_the_one_reader_by_position():
    """The counter is blanked by the reader itself, so every caller of values_in (the ladder, the acceptor, the
    calculator's reading of the person's amounts) sees the same text; a number in the middle of a sentence is read."""
    text = '1: the step 2 invoices'
    read = values.values_in(text, 'en', TZ, NOW)
    assert read and all(v.at > text.index(':') for v in read), [(v.kind, v.text, v.at) for v in read]
    assert any('2' in v.text for v in read)


@pytest.mark.parametrize('written, said, given', [
    ('meeting at 9:00', 'Your meeting is at 9.', True), ('meeting at 9:00', 'Your meeting is at 10.', False),
    ('remind me at 9', 'The reminder is set for 9:00.', True), ('remind me at 9', 'The reminder is set for 10:00.', False),
])
def test_an_hour_written_as_a_bare_number_is_the_same_hour(written, said, given):
    got = ladder.read_unit(said, ladder.Scope(question=written, tz=TZ, now=NOW, business=True))
    assert (not got.missing) is given, got
