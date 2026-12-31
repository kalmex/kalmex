"""A business can hold only the connection settings the program reads (services/connections.py CATALOG)."""
import re
from pathlib import Path

import pytest

from services import connections

BACKEND = Path(__file__).resolve().parents[1]


def test_every_setting_is_read_somewhere():
    program = '\n'.join(p.read_text(encoding='utf-8') for folder in ('services', 'routers') for p in (BACKEND / folder).rglob('*.py')
                        if p.name not in ('connections.py', 'runtime_settings.py'))
    unread = [name for name in connections.CATALOG if not re.search(rf"['\"]{name}['\"]", program)]
    assert not unread, f'settings a person can fill in and nothing reads: {unread}'


@pytest.mark.parametrize('name', ['TELEGRAM_BOT_TOKEN', 'SOMETHING_ELSE'])
def test_a_setting_the_program_does_not_know_is_neither_kept_nor_read(name):
    with pytest.raises(connections.UnknownConnection):
        connections.set_values({name: 'a value'}, workspace_id='ws-1')
    with pytest.raises(connections.UnknownConnection):
        connections.connection(name, workspace_id='ws-1')
