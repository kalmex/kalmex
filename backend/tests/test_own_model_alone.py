"""An own model picked where nothing else can answer is switched on at once (a stranger's walk through a fresh installation, 27 Dec 2026: they
chose their model in the first setup, and their first message was told that Kalmex has no AI key)."""
import pytest

from routers import ai_models
from services.ai import local_models


@pytest.fixture
def saved(monkeypatch):
    seen = {'on': [], 'picks': [], 'keys': {'anthropic': False, 'openai': False, 'google': False}}

    def held(workspace):
        if isinstance(seen['keys'], Exception):
            raise seen['keys']
        return seen['keys']
    monkeypatch.setattr(ai_models.ai_router, '_held_keys', held)
    monkeypatch.setattr(local_models, 'set_switch', lambda ws, chat_on, person_id: seen['on'].append((ws, chat_on, person_id)))
    monkeypatch.setattr('routers.models.picks_follow_the_switch', lambda ws, person, everything: seen['picks'].append((ws, person, everything)))
    return seen


def test_alone_it_answers_at_once(saved):
    ai_models._on_when_alone('w', 'p')
    assert saved['on'] == [('w', True, 'p')] and saved['picks'] == [('w', 'p', True)]


def test_beside_a_key_the_person_says_which_one_answers(saved):
    saved['keys'] = {'google': True}
    ai_models._on_when_alone('w', 'p')
    assert saved['on'] == [] and saved['picks'] == []


def test_a_server_that_does_not_answer_leaves_it_off(saved, monkeypatch):
    def refused(*a, **k):
        raise local_models.Refused('local_failed', 'made up')
    monkeypatch.setattr(local_models, 'set_switch', refused)
    ai_models._on_when_alone('w', 'p')
    assert saved['picks'] == []
