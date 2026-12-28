"""S18.332 ALWAYS-ALLOW, the unit layer (the run path is db/tests/test_always_allow_db.py).

  the rule is one field of a kind and nothing else decides it; its words are in the translation file
  the route refuses what cannot be always allowed before it decides anything
  the one setting's function is the only way a mode is set; a failure says it was not saved
  a receipt names the standing permission and who gave it
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace as N

import pytest
from pydantic import ValidationError

from services.agent import autonomy, kinds
from services.agent.tools import CATALOG

ROOT = Path(__file__).resolve().parents[2]
WORDS = json.loads((ROOT / 'frontend/src/hud/chat2/locales/en.json').read_text(encoding='utf-8'))


def test_only_a_kind_that_stays_inside_the_business_may_be_always_allowed():
    standing = {k.key for k in kinds.KINDS.values() if k.standing}
    assert standing == {'record'}, 'a kind joins this list only by its own decision, field by field'
    for key in standing:
        assert kinds.KINDS[key].outward and kinds.AUTO in kinds.KINDS[key].modes
        assert f'hud.chat2.always.{key}' in WORDS, 'the card names it in the translation file, or does not offer it'
    # exactly what the words promise: tasks, calendar blocks and saved customers, nothing that sends, posts, pays or deletes
    assert {t.name for t in CATALOG if t.kind in standing} == {'add_calendar_block', 'create_task', 'save_customer'}
    assert not kinds.KINDS['delete'].standing and 'delete' not in standing


def test_a_kind_declared_without_the_field_is_never_offered():
    """Another build adds the kind `send` in the same file: positional fields stay as they are, the new field has a default."""
    later = kinds.Kind('send', kinds.ASK, kinds.MODES, True, 'Send e-mails')
    assert later.standing is False


def test_the_decision_takes_always_only_with_an_approval():
    from routers.brain_v2 import Decision
    assert Decision(approve=True, always=True).always is True
    assert Decision(approve=True).always is False
    with pytest.raises(ValidationError):
        Decision(approve=False, always=True)


class Rows:
    def __init__(self, rows):
        self.rows = rows
        self.filters = {}

    def table(self, _name):
        return self

    def select(self, *_):
        return self

    def eq(self, key, value):
        self.filters[key] = value
        return self

    def limit(self, *_):
        return self

    def execute(self):
        return N(data=self.rows)


@pytest.mark.parametrize('tool,payload_extra,expected', [
    ('create_task', {}, 'record'),
    ('add_calendar_block', {}, 'record'),
    ('create_task', {'outside': [{'source': 'e-mail', 'from': 'x@example.com'}]}, None),   # prepared after outside text
    ('delete_email', {}, None),
    ('forget', {}, None),
    ('draft_message', {}, None),
    ('not_a_tool', {}, None),
])
def test_the_card_may_offer_it_only_for_a_standing_kind_not_after_outside_text(tool, payload_extra, expected):
    from routers.brain_v2 import standing_kind
    row = {'kind': 'work.act', 'payload': {'tool': tool, **payload_extra}}
    assert standing_kind(Rows([row]), 'ws', 'aid') == expected
    assert standing_kind(Rows([]), 'ws', 'aid') is None


def test_always_allow_writes_the_one_setting_once_and_says_when_it_was_not_saved(monkeypatch):
    writes = []
    monkeypatch.setattr(autonomy, '_read_settings', lambda c, w: {'modes': {}})
    monkeypatch.setattr(autonomy, 'set_mode', lambda c, w, key, mode: writes.append((key, mode)))
    assert autonomy.set_always(object(), 'ws', 'record') is True and writes == [('record', 'auto')]
    monkeypatch.setattr(autonomy, '_read_settings', lambda c, w: {'modes': {'record': 'auto'}})
    assert autonomy.set_always(object(), 'ws', 'record') is True and len(writes) == 1, 'already automatic: no second write'

    def refuse(*_):
        raise RuntimeError('row rules refused it')
    monkeypatch.setattr(autonomy, '_read_settings', lambda c, w: {'modes': {}})
    monkeypatch.setattr(autonomy, 'set_mode', refuse)
    assert autonomy.set_always(object(), 'ws', 'record') is False
    for key in ('delete', 'read', 'nothing'):
        with pytest.raises(ValueError):
            autonomy.set_always(object(), 'ws', key)


def test_every_text_of_the_card_is_in_the_translation_file():
    for key in ('hud.chat2.alwaysAllow', 'hud.chat2.alwaysSaved', 'hud.chat2.alwaysNotSaved', 'hud.chat2.doneByRule',
                'hud.chat2.always.record'):
        assert key in WORDS and WORDS[key].strip()
    assert 'What Kalmex may do' in WORDS['hud.chat2.alwaysSaved'], 'the confirmation says where to take it back'
    assert not any(ch in json.dumps(WORDS) for ch in '\u2013\u2014'), 'no em or en dash'
