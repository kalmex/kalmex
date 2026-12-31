from tests.older_rows import envelope
from services.agent.release import ReleasedText
from services.ai.arguments import accept
from services.ai.sealed import ModelText
from tests.agent_fakes import scope_after
from tests.chat_record_fixtures import run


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
