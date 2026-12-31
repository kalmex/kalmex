"""One choice of the model that answers, the last one made (seen in use, 27 Dec 2026: Gemini had the tick and qwen went on answering)."""
from types import SimpleNamespace

import pytest

from services.ai import local_models, selection

OWN = 'local:qwen3.5:9b'


@pytest.fixture
def own(monkeypatch):
    """The person's own model, its switch as each test sets it."""
    state = SimpleNamespace(on=True)
    monkeypatch.setattr(local_models, 'self_hosted', lambda: True)
    monkeypatch.setattr(local_models, 'setup_of', lambda ws, person: SimpleNamespace(model=OWN, chat_on=state.on, allowed=True, address='x'))
    monkeypatch.setattr(local_models, 'facts', lambda *a, **k: SimpleNamespace(reachable=True, locked=False))
    monkeypatch.setattr(local_models, 'Ready', type('Ready', (), {'__init__': lambda self, setup, *a: setattr(self, 'model', setup.model)}))
    return state


def answers(chat=None, person=None):
    inputs = selection.Inputs(role='owner', chat_author=True, values={'chat': chat, 'person': person, 'business': None})
    got = local_models.chat_choice('w', 'p', inputs)
    return got.model if got is not None else 'the picked one'


def test_a_chat_keeps_its_own_pick_whatever_the_switch_says(own):
    assert answers(chat='gemini-4-hydrogen', person='gemini-4-hydrogen') == 'the picked one'
    own.on = False
    assert answers(chat=OWN) == OWN


def test_a_chat_without_a_pick_gets_the_last_choice(own):
    assert answers() == OWN
    own.on = False
    assert answers(person='gemini-4-hydrogen') == 'the picked one'


def test_the_own_model_never_reads_as_one_that_can_not_be_used(own):
    inputs = selection.Inputs(role='owner', chat_author=True, values={'chat': OWN, 'person': OWN, 'business': None})
    assert not [d for d in selection.decide('conversation', inputs).dropped if str(d[1]).startswith('local:')]


@pytest.mark.parametrize('gone', ['no admin any more', 'removed'])
def test_a_chat_whose_own_model_is_gone_says_which_model_took_its_place(own, monkeypatch, gone):
    """It went to a paid model without a word (security reading, 27 Dec 2026)."""
    setup = SimpleNamespace(model=OWN, chat_on=True, allowed=False, address='x') if gone == 'no admin any more' else None
    monkeypatch.setattr(local_models, 'setup_of', lambda ws, person: setup)
    ask = lambda chat: selection.resolve('conversation', paused=frozenset(), local=lambda i: local_models.chat_choice('w', 'p', i), read=lambda *_: {      # noqa: E731
        'role': 'owner', 'chat_author': True, 'chat': chat, 'keys': ['ANTHROPIC_API_KEY']})
    got = ask(OWN)
    assert got.model and not got.model.startswith('local:') and got.dropped[0] == ('person', OWN, 'cannot_run')
    assert ask(None).model == got.model and not ask(None).dropped
