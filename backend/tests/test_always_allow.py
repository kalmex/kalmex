"""Always allow, without a database.

  the rule is one field of a kind and nothing else decides it; its words are in the translation file
  the card offers it only for what stays inside the business and came from the person's own words
  a press by somebody who may not give it, or for a card that does not offer it, is refused before anything is decided
  the one setting's function is the only way a mode is set; a failure says it was not saved
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from services.agent import autonomy, kinds
from services.mind import actions

ROOT = Path(__file__).resolve().parents[2]
WORDS = json.loads((ROOT / 'frontend/src/shell/i18n/locales/en.json').read_text(encoding='utf-8'))


def test_only_a_kind_that_stays_inside_the_business_may_be_always_allowed():
    standing = {k.key for k in kinds.KINDS.values() if k.standing}
    assert standing == {'record'}, 'a kind joins this list only by its own decision, field by field'
    for key in standing:
        assert kinds.KINDS[key].outward and kinds.AUTO in kinds.KINDS[key].modes
    # exactly what the words promise: tasks, calendar blocks and saved facts, nothing that sends, posts, pays or deletes
    assert set(actions.STANDING) == {'create_task', 'update_task', 'add_calendar_block', 'remember'}
    assert {actions.MODE.get(tool, 'record') for tool in actions.STANDING} == standing
    assert not kinds.KINDS['delete'].standing and 'delete' not in standing


def test_a_kind_declared_without_the_field_is_never_offered():
    """Another build adds the kind `send` in the same file: positional fields stay as they are, the new field has a default."""
    later = kinds.Kind('send', kinds.ASK, kinds.MODES, True, 'Send e-mails')
    assert later.standing is False


def card(tool, **payload):
    return {'id': 'a-1', 'status': 'pending', 'expires_at': '2099-01-01T00:00:00+00:00', 'decided_at': None, 'title': 'x',
            'payload': {'tool': tool, 'content': {'title': 'Order soap'}, 'zone': 'UTC', **payload}}


@pytest.mark.parametrize('tool, payload, offered', [
    ('create_task', {}, True), ('add_calendar_block', {}, True), ('remember', {}, True),
    ('create_task', {'outside': ['Dana <dana@example.com>']}, False),       # a part of it came from a mail
    ('create_task', {'read_outside': True}, False),                          # something was read for this message
    ('create_task', {'job_id': 'j-1'}, False),                               # asked by a job, not in the chat
    ('save_customer', {}, False), ('forget', {}, False), ('send_draft', {}, False), ('save_draft', {}, False), ('open_link', {}, False),
])
def test_the_card_offers_it_only_for_what_stays_inside_and_not_after_outside_text(tool, payload, offered):
    assert actions.view(card(tool, **payload))['always'] is offered


@pytest.mark.parametrize('role, tool, refused', [('member', 'create_task', 403), (None, 'create_task', 403), ('owner', 'send_draft', 422), ('owner', 'forget', 422)])
def test_always_is_refused_before_anything_is_decided(monkeypatch, role, tool, refused):
    """Only an owner or an admin may say it, and only for a card that offers it. The card stays as it was."""
    import asyncio
    from services import auth, chat_approvals
    row, decided = card(tool), []
    monkeypatch.setattr(actions, 'one', lambda client, ws, action_id: row)
    monkeypatch.setattr(auth, 'principal', lambda: role and auth.Principal('p-1', 'fake-session', 'ws', role))

    async def decide(*a, **k):
        decided.append(k)
    monkeypatch.setattr(chat_approvals, 'decide', decide)
    monkeypatch.setattr(autonomy, 'set_always', lambda *a: decided.append(a))
    with pytest.raises(actions.Refused) as caught:
        asyncio.run(actions.decide(object(), 'ws', 'a-1', True, seen=actions.view(row)['seen'], always=True))
    assert caught.value.status == refused and decided == []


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
    for key in ('always', 'alwaysCovers', 'alwaysOn', 'alwaysFailed'):
        assert WORDS[f'hud.chat2.many.{key}'].strip()
    covers = WORDS['hud.chat2.many.alwaysCovers']
    assert 'What Kalmex may do' in covers, 'the card says where to take it back'
    assert all(what in covers for what in ('tasks', 'calendar entries', 'facts', 'your own words')), 'what it covers is what STANDING holds'
    assert not any(ch in json.dumps(WORDS) for ch in '\u2013\u2014'), 'no em or en dash'
