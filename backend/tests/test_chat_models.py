"""models.json is the one list of the models a chat may run on. The fake provider only records the
request the adapter builds; no real AI is called."""
import re

from services.ai import catalog, selection
from tests import model_rules

NEW = ('claude-fable-5-2', 'claude-fable-5-1', 'claude-opus-4-5')


def test_the_three_models_are_priced_and_can_answer_a_chat():
    assert set(NEW) <= set(model_rules.chat_models(catalog.default()))
    prices = {m: catalog.prices(m) for m in NEW}
    assert (prices['claude-fable-5-2']['input'], prices['claude-fable-5-2']['output'],
            prices['claude-fable-5-2']['cache_read']) == (8.0, 40.0, 0.20)
    assert (prices['claude-opus-4-5']['input'], prices['claude-opus-4-5']['output'],
            prices['claude-opus-4-5']['cache_read']) == (5.0, 25.0, 0.50)
    for m in NEW:
        assert catalog.default().cannot(m, 'conversation') is None


def test_the_list_of_the_database_follows_the_file_and_only_a_persons_choice_picks_fable():
    from db.tools import final_schema
    listed = re.search(r'\{([^}]+)\}', final_schema.rows('kalmex_private.front_settings')).group(1)
    assert set(listed.split(',')) == set(model_rules.chat_models(catalog.default()))
    for kind in ('conversation', 'jobs'):
        assert catalog.recommended(kind) and not any('fable' in m for m in catalog.recommended(kind)), kind


def test_a_model_that_is_not_in_the_file_is_not_a_chat_model():
    from tests.test_model_selection import inputs
    assert 'claude-unknown-9' not in model_rules.chat_models(catalog.default())
    for level in ('chat', 'person', 'business'):
        assert selection.refusal('conversation', 'claude-unknown-9', level, inputs()) in ('cannot_do', 'cannot_run'), level


def test_a_model_listed_by_its_dated_name_only_is_the_one_of_the_catalogue():
    from services.ai.model_lists import normalise_anthropic as read
    ids = lambda *names: [r['model'] for r in read([{'id': n} for n in names])]
    assert ids('claude-opus-4-5-20251101', 'claude-opus-5-5') == ['claude-opus-4-5', 'claude-opus-5-5']
    assert ids('claude-opus-4-5-20251101', 'claude-opus-4-5') == ['claude-opus-4-5-20251101', 'claude-opus-4-5']
    assert ids('claude-unknown-9-20251101') == ['claude-unknown-9-20251101']
