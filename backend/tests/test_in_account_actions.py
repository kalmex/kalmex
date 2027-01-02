"""What leaves the business is a mail alone, and it always asks."""
from __future__ import annotations

import ast
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


def test_the_one_thing_that_leaves_is_a_mail_and_it_always_asks():
    from services.agent.kinds import ASK, KINDS, effective_modes
    from services.mind import actions, tools
    assert {tool for tool, kind in actions.MODE.items() if kind == 'send'} == {'send_draft', 'save_draft'} <= set(tools.TOOLS)
    assert not {'post', 'pay', 'money'} & (set(KINDS) | set(actions.MODE.values()))
    assert effective_modes({'send': 'auto'})['send'] == ASK and not {'send_draft', 'save_draft'} & set(actions.STANDING)


def test_whatever_acts_stands_under_a_switch_or_is_asked_each_time():
    from services.mind import actions
    carried = set(actions.OWN) | {'add_calendar_block', 'save_customer'}
    assert carried == set(actions.MODE) | set(actions.ASKED) and not set(actions.MODE) & set(actions.ASKED)


def test_the_action_path_has_no_send_gate_or_unknown_send_recipient_check():
    files = [*sorted((BACKEND / 'services/agent').glob('*.py')), BACKEND / 'services/mind/actions.py', BACKEND / 'services/mind/jobs.py']
    obsolete = {'Allowance', 'after_card', 'by_records', 'allowance'}
    for path in files:
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            symbol = (node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute)
                      else node.arg if isinstance(node, (ast.arg, ast.keyword)) else None)
            assert symbol not in obsolete, (path, symbol)
