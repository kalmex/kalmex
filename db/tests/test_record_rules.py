"""The rules of record_rules.py on rows, without a database: green on good rows, each red on its own fault."""
import pytest

from db.tests import record_rules as R

GOOD = dict(requests=[('q1', 'answered')], answers=[('q1', 'Hello!')], receipts=[], outputs=[],
            turns=[('q1', 'Hello!', 'done')])
FAULTS = {
    'answer-rows': ('record: at most one answer row per request', dict(answers=[('q1', 'Hello!'), ('q1', 'Hello again!')])),
    'answered-no-row': ('record: no request answered without an answer row',
                        dict(requests=[('q1', 'answered'), ('q2', 'answered')])),
    'receipts-hold-answers': ('record: no receipt of a request holds answer text',
                              dict(receipts=[('r1', 'tool', 'q1', True, 'Searched the web')])),
    'outputs': ('record: outputs of a request equal the documents its receipts made', dict(outputs=[('o1', 'q1')])),
    'mirror': ('record: the turn mirrors the request (reply = answer)',
               dict(turns=[('q1', 'Something else', 'done')])),
    # the stream, the order of events, a failure before any word
    'one-streamed-answer': ('record: at most one streamed answer per request',
                            dict(events=[('c1', 1, 'request.received', 'q1'), ('c1', 2, 'answer.committed', 'q1'),
                                         ('c1', 3, 'answer.committed', 'q1')])),
    'event-gap': ('record: the events of a chat have no gap in seq',
                  dict(events=[('c1', 1, 'request.received', 'q1'), ('c1', 3, 'answer.committed', 'q1')])),
    'failed-mirror': ('record: the turn mirrors the request (reply = answer)',
                      dict(requests=[('q1', 'answered'), ('q2', 'failed')], answers=[('q1', 'Done.')],
                           turns=[('q1', 'Done.', 'done'), ('q2', '', 'failed')])),
}


def by_name(rules):
    return {r['name']: r for r in rules}


def test_every_record_rule_is_green_on_good_rows():
    rules = by_name(R.rules(**GOOD))
    assert set(rules) == {name for name, _ in FAULTS.values()}
    assert all(r['held'] for r in rules.values()), rules
    # an answer with the document it made
    rules = by_name(R.rules(requests=[('q1', 'answered')], answers=[('q1', 'Done.')],
                             receipts=[('r1', 'tool', 'q1', False, 'Created a document: Tenders')],
                             outputs=[('o1', 'q1')], turns=[('q1', 'Done.', 'done')]))
    assert all(r['held'] for r in rules.values()), rules


@pytest.mark.parametrize('fault', sorted(FAULTS))
def test_every_record_rule_turns_red_on_its_fault(fault):
    name, rows = FAULTS[fault]
    rules = by_name(R.rules(**{**GOOD, **rows}))
    assert not rules[name]['held'] and rules[name]['offenders'], (fault, rules[name])
