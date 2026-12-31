"""The guide names the services a person can connect, as the screens do."""
from __future__ import annotations

import json
from pathlib import Path

from services.ai import local_guide as lg

ROOT = Path(__file__).resolve().parents[2]


def test_the_connections_entry_lists_the_services_the_code_can_connect():
    from services.connectors import registry
    live = [k for p in registry.ADAPTERS for k in registry.live_services(p)]
    names = lg.guide()['service_names']
    assert set(names) == set(live), 'a connectable service changed: name it in local_guide.json (service_names)'
    words = json.loads((ROOT / 'frontend/src/shell/i18n/locales/en.json').read_text(encoding='utf-8'))
    for key, name in names.items():
        assert words[f'ws.conn.service.{key}'] == name          # the names are the screen's own
    assert lg.connectable() == [names[k] for k in live]
