from types import SimpleNamespace


from tests.older_rows import envelope
from services.agent.release import ReleasedText
from services.ai.arguments import accept
from services.ai.sealed import ModelText
from tests.agent_fakes import scope_after
from tests.b5_support import run


LEDGER = envelope('get_payments', {'payments': [{'id': 'P-1', 'amount': 250, 'currency': 'USD'}]}, available=True)


def test_a_plan_cannot_save_an_unsupported_amount_as_a_step():
    from services.agent.release import release_field
    bad = 'Check the invoice for NOK 685.43.'
    assert run(release_field(bad, scope=scope_after('Please help with the stock count.', LEDGER))) is None


def test_outside_arguments_release_nested_text_and_keep_ordinary_numbers():
    args = {'criteria': [{'query': ModelText('Find 30 items.'), 'count': 30}]}
    accepted = run(accept('outside', args, question='Find 30 items.', outside=True,
                          scope=scope_after('Find 30 items.')))
    assert accepted == {'criteria': [{'query': 'Find 30 items.', 'count': 30}]}
    assert isinstance(accepted['criteria'][0]['query'], ReleasedText)
    bad = {'criteria': [{'query': ModelText('Look up EUR 891.42.'), 'count': 30}]}
    assert run(accept('outside', bad, question='Check 30 items.', outside=True,
                      scope=scope_after('Check 30 items.', LEDGER))) is None


def test_historical_pass_dry_run_counts_work_title_and_writes_nothing():
    """The one-time pass (scripts/correct_historical_figure_text.py) in its dry run: the stored work.created title is
    counted for correction, the clean step event is not, the item's title is covered by that correction, and no
    correction is written (the writer is never called)."""
    from scripts.correct_historical_figure_text import correct

    events = [{'id': 'e1', 'seq': 4, 'type': 'work.created', 'corrected': False,
               'data': {'title': 'Stock inspection for GBP 659.26', 'work_item_id': 'w1', 'item_number': 1}},
              {'id': 'e2', 'seq': 5, 'type': 'work.step', 'corrected': False,
               'data': {'work_item_id': 'w1', 'step': {'n': 1, 'title': 'Count the stock'}}}]
    items = [{'id': 'w1', 'title': 'Stock inspection for GBP 659.26', 'state': 'running'}]
    calls = []

    def execute(statement, params=()):
        calls.append(statement)
        if 'kalmex_private.request_event_correct' in statement:
            raise AssertionError('a dry run writes nothing')
        rows = items if 'kalmex_work_items' in statement else (events if len(calls) == 1 else [])
        return SimpleNamespace(fetchall=lambda: rows)

    counts = run(correct(SimpleNamespace(execute=execute), 'reviewed-workspace'))
    assert counts == {'events_read': 2, 'needs_correction': 1, 'clean': 1}, counts
    assert all(statement.startswith('select ') for statement in calls)
