"""Old request events corrected by appending, never by editing (S18 - FIGURES-F1-OPTB-FIX3C, done line 3).

The historical board title and the work.created wire case of CHECK-OPTB-FIX2 pass through correction events: the
one-time pass writes a correction, the one reader shows it, the original event stays byte-identical, and a second run
writes nothing. The database half (the writer, the unique key, the insert-only rule, the person's read) is
db/tests/test_event_corrections_db.py.
"""
from __future__ import annotations

import json

import pytest

from services.brain import corrections, stream
from services.brain.record import RecordRefused
from tests.memory_record import MemoryRecord
from tests.b5_support import _running, run

BAD = 'Stock inspection for GBP 659.26'
OLD_STEP = 'Review stock for EUR of eighty-four'


def memory_pass(record: MemoryRecord, apply: bool = True) -> dict:
    events = [dict(e, corrected=e['seq'] in record.corrected) for e in record.log]
    write = (lambda event, data: record.correct_event(event['seq'], data)) if apply else None
    return dict(run(corrections.correct(events, write)))


def historical(record: MemoryRecord) -> str:
    wid = _running(record, BAD, clean=True)
    step = {'n': 1, 'title': OLD_STEP, 'summary': OLD_STEP, 'state': 'running'}
    record._append(None, 'plan.proposed', {'work_item_id': wid, 'plan': {'title': OLD_STEP, 'steps': [step]}})
    record._append(None, 'work.planned', {'work_item_id': wid, 'steps': [step]})
    record._append(None, 'work.step', {'work_item_id': wid, 'step': step})
    return wid


def test_work_created_and_plan_events_on_the_wire_through_correction():
    record = MemoryRecord()
    historical(record)
    stored = json.dumps(record.log, sort_keys=True)
    counts = memory_pass(record)
    assert counts['written'] == 4 and counts['needs_correction'] == 4, counts
    shown = stream._filled(record, record.events_after(0))
    # the person's own message (request.received, the fixture's "do <title>") is the person's words, not the model's
    text = json.dumps([e for e in shown if e['type'] != 'request.received'])
    assert BAD not in text and OLD_STEP not in text, text
    created = next(e for e in shown if e['type'] == 'work.created')
    assert created['data']['title'] == 'Work item'
    planned = next(e for e in shown if e['type'] == 'work.planned')
    assert planned['data']['steps'][0]['title'] == 'Prepare the result'
    # the originals stay as history, byte-identical
    assert json.dumps(record.log, sort_keys=True) == stored
    assert BAD in stored and OLD_STEP in stored


def test_a_second_run_writes_nothing():
    record = MemoryRecord()
    historical(record)
    first = memory_pass(record)
    written = dict(record.corrected)
    second = memory_pass(record)
    assert first['written'] == 4
    assert second.get('written', 0) == 0 and second['already_corrected'] == 4, second
    assert record.corrected == written


def test_a_correction_is_written_once_per_event():
    record = MemoryRecord()
    historical(record)
    seq = next(e['seq'] for e in record.log if e['type'] == 'work.created')
    assert record.correct_event(seq, {'title': 'Work item 1'}) is True
    assert record.correct_event(seq, {'title': 'Another title'}) is False
    assert record.corrections()[seq]['data'] == {'title': 'Work item 1'}


def test_only_the_corrected_types_take_a_correction():
    record = MemoryRecord()
    historical(record)
    seq = next(e['seq'] for e in record.log if e['type'] == 'request.received')
    with pytest.raises(RecordRefused):
        record.correct_event(seq, {'message': 'x'})


def test_a_clean_history_needs_no_correction():
    record = MemoryRecord()
    _running(record, 'Tender search', clean=True)
    counts = memory_pass(record)
    assert counts.get('needs_correction', 0) == 0 and not record.corrected, counts


def test_dry_run_counts_without_writing():
    record = MemoryRecord()
    historical(record)
    counts = memory_pass(record, apply=False)
    assert counts['needs_correction'] == 4 and 'written' not in counts and not record.corrected
