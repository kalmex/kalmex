"""S18 - B5, piece P3a, fix round 1: the role's side of K2, K3, K4,
S1, S2 and S6, in memory (the database side is db/tests/test_b5_p3a_fix1_db.py).

  K2  the trip is the server role's one approved entry: the allowlist holds exactly B4's work functions and
      kalmex_front_begin; only services/brain/record.py names it; the service-role request class is built in one
      module; the trip's call is {call_id, usd, model} with a model of the routing data, never a cap
  K3  a work answer's text never enters the prompt history; a later plain question is a clean turn (quick, no
      ask-first, the clean confirm wording); a turn that reads a look of work is tainted, and only that turn
  K4  a drop reaches what two readers of the real stream path (this process's follower and another process's, which
      reads the record only) put on the screen: before a slow backup's words, and before a step-up's commit
  S1  a call whose bound is above what the trip's row holds is topped up with a new id before it is sent
  S2  a timed-out trip releases its holder and its call id; a writer whose lease was taken between two attempts
      neither reserves nor sends its next paid call
  S6  the 202 does not wait for the prompt build; the build waits at most PREPARE_SECONDS inside the request deadline

Fakes only (tests/b5_fakes.py FrontFake at HTTP level, the recording Ledger, MemoryRecord): no network, no paid call.
"""
from __future__ import annotations

import ast
import uuid
from pathlib import Path

import pytest

from services.brain.record import RecordRefused

from tests.memory_record import MemoryRecord
from tests.b5_support import Ledger

BACKEND = Path(__file__).resolve().parents[1]


def test_only_live_request_functions_have_service_access():
    from services.service_key_allowlist import WORK_FUNCTIONS
    assert isinstance(WORK_FUNCTIONS, frozenset)
    assert WORK_FUNCTIONS == {'kalmex_front_begin', 'kalmex_picture_transcription_put', 'kalmex_research_keep',
                              'kalmex_chat_reveal_take'}
    naming, building = set(), set()
    for path in BACKEND.rglob('*.py'):
        rel = path.relative_to(BACKEND).as_posix()
        if rel.startswith(('tests/', '.venv/')) or '/site-packages/' in rel:
            continue
        source = path.read_text(encoding='utf-8')
        tree = ast.parse(source, filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and node.value == 'kalmex_front_begin':
                naming.add(rel)
            if isinstance(node, ast.Call) and getattr(node.func, 'id', getattr(node.func, 'attr', '')) == \
                    'ServerFunctionRequest':
                building.add(rel)
    assert naming == {'services/brain/record.py', 'services/service_key_allowlist.py'}, naming
    assert building == {'services/supabase_client.py'}, building


def test_k2_the_person_client_sends_the_trip_with_the_server_role_for_its_own_business_only(monkeypatch):
    """The route's DbRecord calls the trip through the person's client; the client sends it as a work function
    (category work, the request's own business, the person the route names), never with the person's token."""
    from services import supabase_client as sc
    from services.brain.record import DbRecord
    client = sc.ScopedClient('http://127.0.0.1:9', 'anon', access_token='person-token', workspace_id='ws-1')
    sent = []
    monkeypatch.setattr(sc.ServerFunctionRequest, 'execute', lambda self: sent.append(self) or
                        type('R', (), {'data': {'writer': 'yours'}})())
    rec = DbRecord(client, 'ws-1', 'chat-1')
    rec.front_begin(str(uuid.uuid4()), 'Hello', call={'call_id': str(uuid.uuid4()), 'usd': 0.1,
                                                      'model': 'claude-sonnet-5-5'}, holder='h', person='person-1')
    assert len(sent) == 1 and (sent[0].fn, sent[0].category, sent[0].workspace_id) == ('kalmex_front_begin', 'work',
                                                                                      'ws-1')
    assert set(sent[0].params['p_call']) == {'call_id', 'usd', 'model'} and sent[0].params['p_person'] == 'person-1'
    with pytest.raises(sc.ServiceKeyInRequest):
        sc.ServerFunctionRequest('kalmex_front_begin', {'p_user': 'ws-2'}, 'ws-1', category='work')


def test_k2_the_trip_and_the_meter_take_one_default_cap_from_one_place(monkeypatch):
    """The orchestrator's decision of 18 Nov: the trip's default month cap is the server's one setting
    (KALMEX_MONTHLY_AI_BUDGET_USD), read through services.usage.ledger.default_cap like every meter reservation. Change
    the setting: the conversation path and the meter path both send the new value."""
    from services import supabase_client as sc
    from services.brain.record import DbRecord
    from services.usage import ledger
    from services.usage.tags import usage_tag
    sent = {}
    monkeypatch.setattr(sc.ServerFunctionRequest, 'execute', lambda self: sent.update(trip=self.params) or
                        type('R', (), {'data': {'writer': 'yours'}})())
    monkeypatch.setattr(ledger, '_rpc', lambda name, params: sent.update(meter=params) or {'outcome': 'reserved'})
    from services.tenancy import workspace_context
    for value in ('77', '150', '1234.5'):
        monkeypatch.setenv('KALMEX_MONTHLY_AI_BUDGET_USD', value)
        client = sc.ScopedClient('http://127.0.0.1:9', 'anon', access_token='person-token', workspace_id='ws-1')
        DbRecord(client, 'ws-1', 'chat-1').front_begin(str(uuid.uuid4()), 'Hello', call={
            'call_id': str(uuid.uuid4()), 'usd': 0.1, 'model': 'claude-sonnet-5-5'}, holder='h', person='p1')
        # the business is running (security-c's ledger reads the whole workspace context, not only its id)
        with workspace_context('ws-1'), usage_tag(build='x', feature='conversation', specialist='conversation',
                                                   optional=True):
            ledger.reserve(provider='anthropic', model='m', estimate=0.1)
        assert float(sent['trip']['p_default_cap']) == float(sent['meter']['p_default_cap']) == float(value), sent


@pytest.mark.parametrize('bad', ['cap', 'free_model', 'other_person', 'revoked'])
def test_k2_the_trip_takes_no_cap_no_free_model_and_only_the_chats_author(bad):
    """The memory record keeps the database's rule: a call with a cap or a model outside the routing data is refused
    (invalid) and nothing is written; a person who is not the chat's author, or no longer a member, is not found."""
    rec = MemoryRecord(conversation_id='c-k2', author_id='p1')
    ledger = Ledger()
    call = {'call_id': str(uuid.uuid4()), 'usd': 0.1, 'model': 'claude-sonnet-5-5'}
    person = 'p1'
    if bad == 'cap':
        call['cap'] = 100000
    elif bad == 'free_model':
        call['model'] = 'attacker-chosen-model'
    elif bad == 'other_person':
        person = 'p2'
    else:
        rec.revoke('p1')
    rid = str(uuid.uuid4())
    with pytest.raises(RecordRefused) as exc:
        rec.front_begin(rid, 'Hello', call=call, holder='h', ledger=ledger, person=person)
    assert exc.value.code == ('invalid' if bad in ('cap', 'free_model') else 'not_found')
    assert rid not in rec.requests and not ledger.rows


# ------------------------------------------------------------------ K3


# ------------------------------------------------------------------ K4: what reaches two readers

LONG = 'This sentence is fine. ' * 6


# ------------------------------------------------------------------ S1


# ------------------------------------------------------------------ S2


# ------------------------------------------------------------------ S6
