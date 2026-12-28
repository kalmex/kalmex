"""S15.30 - forget in the chat asks in Kalmex's own line and forgets after one yes (acceptance, offline).

Why it failed: deleting is "Ask first" by default and the chat's forget had no way to ask, so it refused and pointed to
another window. The general feature: an action that is "Ask first" has a way to be asked where it is asked for: Kalmex's
own question line under the answer, bound to the exact facts, and the person's yes read against the open question.
Fakes only (no model, no database): the real forget path runs against a fake client; the database proof is
db/tests/test_forget_in_chat_db.py.
"""
from __future__ import annotations

import json
import pytest

from services.stated_facts import chat as facts_chat
from tests.test_answer_rules import PERSON, _notes
from tests.test_brain_quality import fact

FID1 = 'aaaa1111-0000-0000-0000-000000000001'
FID2 = 'bbbb2222-0000-0000-0000-000000000002'
GATE = 'The gate code is 4411.'


def gate(fid=FID1, value='4411', quote='the gate code is 4411', subject='gate.code', by=PERSON, label='Gate code'):
    row = fact(fid, scope='business', subject=subject, label=label, value=value, category='fact', by=by, quote=quote)
    return {**row, 'user_id': 'ws'}


@pytest.fixture
def mode(monkeypatch, facts_in_chat):
    """Deleting is "Ask first" (the default); the pause switch reads off."""
    state = {'how': 'ask'}
    monkeypatch.setattr(facts_chat, '_delete_mode', lambda client, ws: state['how'])

    async def not_paused(ws, client=None):
        return state.get('paused', False)
    from services.agent import autonomy
    from services.stated_facts import forget as one_forget
    monkeypatch.setattr(autonomy, 'is_paused', not_paused)
    monkeypatch.setattr(one_forget, 'LIMIT', one_forget._HourLimit(50))
    return state


def short(fid):
    return fid.replace('-', '')[:8]


def lines_of(record, rid):
    return [n for n in _notes(record.answer_of(rid) or {}) if 'forget_confirm' in n]


# ------------------------------------------------------------------ the acceptance list


def test_no_old_dead_end_text_is_left():
    assert 'Forget in What Kalmex knows' not in json.dumps(facts_chat.WORDS)
    assert 'do not ask it yourself' in facts_chat.WORDS['ask']


# ------------------------------------------------------------------ rule 56 check of S18.398 (21 Dec)


@pytest.mark.parametrize('code, attempts', [('40001', 2), ('42501', 1)])
def test_change_retries_only_one_serialization_failure(code, attempts):
    import asyncio
    from services.stated_facts.forget import change

    class Busy(Exception):
        pass

    calls = []

    class Client:
        def rpc(self, name, params):
            calls.append(name)
            error = Busy()
            error.code = code
            raise error

    with pytest.raises(Busy):
        asyncio.run(change(Client(), 'kalmex_fact_restore', {}))
    assert len(calls) == attempts
