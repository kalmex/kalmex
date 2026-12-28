"""S111: Telegram is not a built Kalmex feature (channels are plan S103).

No webhook route is mounted, and its settings are never listed, set, read or used to find a business (the
imported product's Telegram and notice modules are deleted: S111).
"""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

NAMES = ('TELEGRAM_BOT_TOKEN', 'TELEGRAM_OWNER_CHAT_ID', 'TELEGRAM_WEBHOOK_SECRET')


def test_no_telegram_route_is_mounted():
    from main import app
    paths = {getattr(r, 'path', '') for r in app.routes}
    assert not [p for p in paths if p.startswith('/telegram')], sorted(p for p in paths if 'telegram' in p)


def test_the_settings_are_never_read_even_when_the_server_holds_them(monkeypatch):
    from services import connections
    for name in NAMES:
        monkeypatch.setenv(name, 'a-value-left-on-the-server')
    monkeypatch.setattr(connections, '_environment_source', lambda: True)
    for name in NAMES:
        assert connections.connection(name) is None, name
    assert not connections.has_connection('TELEGRAM_BOT_TOKEN')
    assert not connections.holds_keys('TELEGRAM_BOT_TOKEN')
    assert connections.workspaces_with('TELEGRAM_BOT_TOKEN') == []
    assert connections.workspace_for_secret('TELEGRAM_WEBHOOK_SECRET', 'a-value-left-on-the-server') is None


def test_the_settings_cannot_be_set():
    from services import connections
    with pytest.raises(connections.UnknownConnection):
        connections.set_values({'TELEGRAM_BOT_TOKEN': '123:abc'}, workspace_id='ws-1')


