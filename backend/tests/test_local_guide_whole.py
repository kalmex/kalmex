"""Talk-only conversation through the local adapter with a scripted HTTP server."""
from __future__ import annotations

import json
from pathlib import Path

from services.ai import local_guide as lg

ROOT = Path(__file__).resolve().parents[2]


def _system(chat) -> str:
    return next(m['content'] for m in chat['messages'] if m['role'] == 'system')


def test_the_instruction_is_one_fixed_text_with_every_screen_and_ability_under_the_cap():
    g = lg.guide()
    text = lg.instruction(lg.live_facts(set(), 'member'))
    assert len(text) / 4 <= lg.MAX_INSTRUCTION_TOKENS == 2500
    for v in g['screens'].values():
        assert f"- {v['name']}:" in text
    for v in g['abilities'].values():
        assert v['what'] in text
    assert 'use only the facts below' in text and 'always write the text' not in text
    assert text == lg.instruction(lg.live_facts(set(), 'member'))                   # fixed: the same for every question
    assert 'The person is a member. AI keys of this business: none.' in text
    assert 'Connected services' not in text                                          # never states what it did not read


def test_the_connections_entry_lists_the_services_the_code_can_connect():
    from services.connectors import registry
    live = [k for p in registry.ADAPTERS for k in registry.live_services(p)]
    names = lg.guide()['service_names']
    assert set(names) == set(live), 'a connectable service changed: name it in local_guide.json (service_names)'
    words = json.loads((ROOT / 'frontend/src/shell/i18n/locales/en.json').read_text(encoding='utf-8'))
    for key, name in names.items():
        assert words[f'ws.conn.service.{key}'] == name          # the names are the screen's own
    assert lg.connectable() == [names[k] for k in live]
    text = lg.instruction(lg.live_facts(set(), 'owner'))
    assert all(name in text for name in lg.connectable())
