"""Coverage for Core 0 in-account actions and its tool catalogue."""
from __future__ import annotations

from tests.work_items import WORK_MODELS  # noqa: E402,F401

import ast
import json
from pathlib import Path

import pytest

from services.agent import connectors, receipts
from services.agent.connectors import ActResult, Connectors
from services.agent.tools import BY_NAME
from tests.older_rows import by_rule

BACKEND = Path(__file__).resolve().parents[1]
R = 'ruth@example.com'
OWNER = 'owner'                                    # the person of the tests' World (tests/test_agent_runtime.py)
AUTHOR = 'author-1'
LEAVING = sorted(n for n, s in BY_NAME.items() if s.kind in ('send', 'post', 'pay', 'money'))
INSIDE = sorted(n for n, s in BY_NAME.items() if s.outward and s.kind not in ('send', 'post', 'pay', 'money'))


def approved(tool, content, *, by=AUTHOR, outcome='sent', status='done', rule=False):
    """A receipt row as the database keeps it (services/agent/receipts.py `seal`)."""
    allowed = by_rule('send') if rule else receipts.by_approval('a-' + tool, by)
    return {'status': status, 'detail': {'tool': tool, 'content': content, 'outcome': outcome, 'allowed_by': allowed}}


def args_for(tool, to=R):
    """Arguments of one call of a leaving tool, to `to`."""
    spec = BY_NAME[tool]
    out = {}
    for field in spec.content:
        if field in spec.recipients:
            out[field] = [to] if field in ('to', 'cc') and tool in ('send_email', 'send_calendar_invite') else to
        else:
            out[field] = {'amount': 40, 'currency': 'ILS'}.get(field, f'the {field}')
    if tool == 'send_email':
        out.pop('cc', None)
    return out


class Provider(Connectors):
    """A connection that sends everything it is asked to (no CANNOT_ACT): every `act` is counted."""
    name = 'records-everything'

    def __init__(self):
        self.acted: list[tuple] = []

    async def act(self, tool, content, key, ctx):
        self.acted.append((tool, json.dumps(content, sort_keys=True), key))
        return ActResult('sent' if BY_NAME[tool].kind in ('send', 'post', 'pay') else 'done', {'id': f'm{len(self.acted)}'})

    async def call(self, tool, args, ctx):
        # the records search finds Ruth: a records contact (the engine's old `_known` accepted her)
        return {'results': [{'name': 'Ruth Ben-David', 'email': R, 'phone': '050-123-4567'}]}


@pytest.fixture
def no_cannot_act(monkeypatch):
    """Line 3: the live connection's refusal list removed, so only the one gate can stop a send."""
    monkeypatch.setattr(connectors, 'CANNOT_ACT', {})
    return Provider()


# ================================================================== 1 and 3: the engine's leaving path


def test_the_one_leaving_tool_is_the_email_and_it_always_asks():
    from services.agent.tools import CATALOG
    assert [(s.name, s.kind) for s in CATALOG if s.kind in {'send', 'post', 'pay', 'money'}] == [('send_email', 'send')]
    from services.agent.kinds import ASK, effective_modes
    assert effective_modes({'send': 'auto'})['send'] == ASK


def test_the_action_path_has_no_send_gate_or_unknown_send_recipient_check():
    files = [*sorted((BACKEND / 'services/agent').glob('*.py')), BACKEND / 'services/mind/actions.py', BACKEND / 'services/mind/jobs.py']
    obsolete = {'Allowance', 'after_card', 'by_records', 'allowance'}
    for path in files:
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            symbol = (node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute)
                      else node.arg if isinstance(node, (ast.arg, ast.keyword)) else None)
            assert symbol not in obsolete, (path, symbol)
