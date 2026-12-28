"""MONEY-GATE-AFTER-LANDING fix round 1, rule 2: an approval amount (the most a work may spend) is its own kind,
`approval:<currency>`, shown with the one round-up format wherever it is shown or handed to the model, never below the
approval.

The places are found from data, not kept here: every registry field read from a database column that holds an approval
(services/brain/data/figures.json `approvals.columns`) must be declared the kind, and the model is handed each one
rounded up; every event field that carries one (`approvals.events`) is one the backend sends, and the chat screen walks
the same list (frontend/src/hud/chat2/screen.test.mjs 12d). A new registry field on an approval column without the kind
fails; a new place on the screen that shows a listed field below the approval fails there.

Offline: no model, no database.
"""
from __future__ import annotations

import json
import re
import pytest

from services.agent import figures
from services.brain import events

APPROVAL = 0.823716          # rounded half up $0.82 (below the approval), rounded up $0.83
BELOW, SHOWN = '$0.82', '$0.83'
DATA = figures.data()['approvals']


def _registry_approvals() -> list[tuple[str, str]]:
    """Every (item, field) of the registry read from an approval column."""
    columns = set(DATA['columns'])
    return sorted((key, field) for key, item in figures.registry()['items'].items()
                  for field, column in (item.get('store') or {}).items() if column in columns)


def test_the_round_up_format_is_the_web_apps_ceiling():
    """locale_format.fmt_ceiling, the server twin of format.js `ceiling` (Intl roundingMode 'ceil'): up to the cent on the
    shortest decimal form, never below; an amount already in cents stays."""
    from services import locale_format
    cases = {APPROVAL: SHOWN, 0.83: '$0.83', 0.8300001: '$0.84', 0.82: '$0.82', 2.675: '$2.68', 0.001: '$0.01',
             1: '$1.00', 0: '$0.00', 1234.5: '$1,234.50', 1234.501: '$1,234.51'}
    for value, want in cases.items():
        assert locale_format.fmt_ceiling(value, 'USD', language='en') == want, value
    assert figures.show_approval(figures._decimal(APPROVAL), 'USD') == SHOWN
    assert figures.show_cost(figures._decimal(APPROVAL), 'USD') == BELOW        # the cost format would show it below


def test_every_registry_field_on_an_approval_column_is_declared_an_approval():
    """A field read from an approval column is declared approval:<currency>, and the kind means that column only (a
    field declared an approval reads one). Every column of the list is read by some field."""
    reg = figures.registry()
    places = _registry_approvals()
    assert figures.kind_of(reg['items']['work.items']['kinds']['cost_usd']) == ('cost', 'USD')
    for key, field in places:
        name, currency = figures.kind_of(reg['items'][key]['kinds'][field])
        assert (name, bool(currency)) == ('approval', True), f'{key}.{field} reads an approval and is declared {name}'
    declared = sorted((key, field) for key, item in reg['items'].items()
                      for field, kind in (item.get('kinds') or {}).items() if figures.kind_of(kind)[0] == 'approval')
    assert declared == places
    read = {column for item in reg['items'].values() for column in (item.get('store') or {}).values()}
    assert set(DATA['columns']) - read == {'kalmex_mind_jobs.limit_usd'}  # shown by the Job card only


@pytest.mark.parametrize('key,field', _registry_approvals())
def test_the_model_is_handed_every_approval_rounded_up(key, field):
    """The registry's answer as the model reads it (figures.mark_look) and as the reply shows it (figures.render): the
    approval rounded up, never the money format's half up."""
    table = figures.Table(figures.chat_scope('approvals'))
    marked = figures.mark_look({'item': key, 'op': 'list', 'asked': {}, 'rows': [{field: APPROVAL}]}, table)
    text = json.dumps(marked, ensure_ascii=False)
    assert SHOWN in text and BELOW not in text, text
    ref = re.search(r'\{\{(\w+):', text)[1]
    assert figures.render('{{' + ref + '}}', table).text == SHOWN


def test_every_event_field_of_the_list_is_one_the_backend_sends():
    """The screen walks the event fields of the list: each is a field its event carries (a stale path fails)."""
    sent = {
        'work.created': events.work_created(work_item_id='w', kind='long', title='t', executor='inline',
                                            budget_usd=APPROVAL),
        'work.state': events.work_state(work_item_id='w', state='running', stopping=False, reason_code=None,
                                        spent_usd=0.1, budget_usd=APPROVAL, executor='inline'),
    }
    for kind, paths in DATA['events'].items():
        assert kind in events.DURABLE, kind
        for path in paths:
            if kind in sent:
                assert path.split('.')[0] in sent[kind], (kind, path)
            else:
                assert path.startswith('plan.'), (kind, path)       # the plan the database writes (work_plan_data)
