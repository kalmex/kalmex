"""S18.367 CHAT-MODELS: models.json is the one list of the models a chat may run on. The fake provider only records the
request the adapter builds; no real AI is called."""
import re

import pytest

from services.ai import catalog
from services.brain import record
from _ai_fakes import Capture, answer, call, run

NEW = ('claude-fable-5-2', 'claude-fable-5-1', 'claude-opus-4-5')


def test_the_three_models_are_priced_and_can_answer_a_chat():
    assert set(NEW) <= set(catalog.chat_models())
    prices = {m: catalog.prices(m) for m in NEW}
    assert (prices['claude-fable-5-2']['input'], prices['claude-fable-5-2']['output'],
            prices['claude-fable-5-2']['cache_read']) == (8.0, 40.0, 0.20)
    assert (prices['claude-opus-4-5']['input'], prices['claude-opus-4-5']['output'],
            prices['claude-opus-4-5']['cache_read']) == (5.0, 25.0, 0.50)
    for m in NEW:
        assert catalog.cannot(m, 'conversation') is None and catalog.model_info(m).entry['chat_first_token']['first_token'] > 0


def test_the_begin_trip_list_the_menu_and_the_database_list_follow_the_file():
    from services import main_brain_settings as mbs
    assert set(record.FRONT_MODELS) == set(catalog.chat_models())
    from db.tools import final_schema
    listed = re.search(r'\{([^}]+)\}', final_schema.rows('kalmex_private.front_settings')).group(1)
    assert set(listed.split(',')) == set(record.FRONT_MODELS)
    assert set(NEW) <= mbs.MENU_MODELS['anthropic']
    for m in NEW:
        provider, levels, incoming, outgoing = mbs.MODELS[m]
        assert (incoming, outgoing) == (catalog.prices(m)['input'], catalog.prices(m)['output'])
        assert mbs.validate({'model': m, 'effort': 'auto'}) and set(levels) == set(catalog.model_info(m).efforts)
    # the default does not change, and nothing but a person's choice picks Fable
    assert mbs.DEFAULT['model'] == 'claude-opus-5-5'
    assert not any('fable' in m for m in catalog.recommended('conversation'))
    assert not any('fable' in m for m in catalog.recommended('jobs'))


def test_a_model_that_is_not_in_the_file_is_not_a_chat_model():
    from services import main_brain_settings as mbs
    assert 'claude-unknown-9' not in record.FRONT_MODELS
    with pytest.raises(ValueError):
        mbs.validate({'model': 'claude-unknown-9', 'effort': 'auto'})


def _body(request):
    cap = Capture(lambda r: answer('anthropic', 'tool_call'))
    run(call(request, cap))
    return cap.bodies[0]


def test_a_model_listed_by_its_dated_name_only_is_the_one_of_the_catalogue():
    from services.ai.model_lists import normalise_anthropic as read
    ids = lambda *names: [r['model'] for r in read([{'id': n} for n in names])]
    assert ids('claude-opus-4-5-20251101', 'claude-opus-5-5') == ['claude-opus-4-5', 'claude-opus-5-5']
    assert ids('claude-opus-4-5-20251101', 'claude-opus-4-5') == ['claude-opus-4-5-20251101', 'claude-opus-4-5']
    assert ids('claude-unknown-9-20251101') == ['claude-unknown-9-20251101']
