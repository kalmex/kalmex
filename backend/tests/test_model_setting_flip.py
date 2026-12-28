"""Model selection and reservation rates for stored work, search and pictures."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from tests.memory_record import MemoryRecord
import pytest

SONNET, HAIKU, OPUS, FABLE = 'claude-sonnet-5-5', 'claude-haiku-5-5', 'claude-opus-5-5', 'claude-fable-5-1'


class _Rpc:
    """A person's own client as the one reader uses it: kalmex_model_choice_inputs answered by the memory record's
    copy of the database's rules; and the storage of the business's files."""

    def __init__(self, record: MemoryRecord, person: str):
        self.record, self.person = record, person
        self.reads = []

    def rpc(self, fn, params):
        assert fn == 'kalmex_model_choice_inputs'
        self.reads.append(params['p_kind'])
        data = self.record.model_choice_inputs(params['p_kind'], params['p_chat'], params['p_models'],
                                               person=self.person)
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=data))

    @property
    def storage(self):
        return SimpleNamespace(from_=lambda bucket: SimpleNamespace(download=lambda path: b'\x89PNG fake'))


def _router_run(monkeypatch):
    from services.ai import router
    sent = []

    async def run_(kind, *, model, effort=None, chosen_by='default', **kw):
        sent.append({'kind': kind, 'model': model, 'effort': effort, 'chosen_by': chosen_by})
        return SimpleNamespace(text='A cat.', cost_usd=0.001,
                               response=SimpleNamespace(message=SimpleNamespace(native=None)))
    monkeypatch.setattr(router, 'run', run_)
    return sent


def _search(monkeypatch) -> list:
    from services import web_search
    sent = _router_run(monkeypatch)
    monkeypatch.setattr(web_search, 'anthropic_sources', lambda native: [])
    asyncio.run(web_search.AnthropicSearch().search('tenders in Europe', 'k'))
    return sent


def _picture(monkeypatch, client, chat) -> list:
    from services.agent.connectors import ToolContext
    from services.agent.source_transcription import read_twice
    from services.ai import router
    from services.ai.sealed import ModelText

    sent = []

    async def run_(kind, *, model, **kwargs):
        sent.append((kind, model))
        return SimpleNamespace(text=ModelText('{"fields":[],"tables":[],"text":["Menu"]}'), cost_usd=0.001,
                               response=SimpleNamespace(finish_reason='stop'))

    monkeypatch.setattr(router, 'run', run_)
    ctx = ToolContext(workspace_id='ws-m3', person_id='person-1', conversation_id=chat, client=client)
    assert asyncio.run(read_twice(ctx, object())).text == 'Menu'
    return sent


def test_search_outside_work(monkeypatch):
    """Outside work a search resolves now, through the one reader with the person's own client, for this chat: the
    person's default for search, else Kalmex's recommendation; nothing that can search here is no search."""
    from services import supabase_client, tenancy, web_search
    record = MemoryRecord(conversation_id='chat-s', author_id='person-1')
    client = _Rpc(record, 'person-1')
    monkeypatch.setattr(supabase_client, 'get_supabase', lambda *a, **k: client)
    monkeypatch.setattr(tenancy, 'current_workspace_id', lambda: 'ws-m3')
    record.set_model('person', 'search', HAIKU)
    token = web_search._search_chat.set('chat-s')
    try:
        assert [s['model'] for s in _search(monkeypatch)] == [HAIKU]
        record.set_model('person', 'search', None)
        assert [(s['model'], s['chosen_by']) for s in _search(monkeypatch)] == [(SONNET, 'default')]
        record.key_names = {'OPENAI_API_KEY'}
        with pytest.raises(web_search.SearchFailed):
            _search(monkeypatch)
    finally:
        web_search._search_chat.reset(token)
    assert client.reads.count('search') == 3


def test_pictures_outside_work(monkeypatch):
    """A transcription uses the same catalog model in every chat."""
    record = MemoryRecord(conversation_id='chat-p', author_id='person-1')
    client = _Rpc(record, 'person-1')
    record.set_model('chat', 'pictures', SONNET)
    record.set_model('business', 'pictures', OPUS)
    assert _picture(monkeypatch, client, 'chat-p') == [('pictures', HAIKU)] * 2
    assert _picture(monkeypatch, client, 'chat-other') == [('pictures', HAIKU)] * 2
    assert client.reads == []


def test_jobs_chat():
    from services.mind import jobs
    first = MemoryRecord(conversation_id='first', author_id='owner')
    other = MemoryRecord(conversation_id='other', author_id='owner')
    first.set_model('chat', 'conversation', HAIKU)
    other.model_settings.update(first.model_settings)
    chosen = jobs._choice(first, first.author_id)
    assert chosen.model == HAIKU                            # background work goes with the replies, so the chat's own pick counts
    assert jobs._choice(other, other.author_id).model != HAIKU


def test_jobs_allowance():
    from services.mind import jobs
    record = MemoryRecord(author_id='member')
    record.roles['member'] = 'member'
    record.set_model('chat', 'conversation', HAIKU)
    record.model_allowance['conversation'] = {'mode': 'only_default', 'models': []}
    denied = jobs._choice(record, record.author_id)
    assert denied.model != HAIKU                            # a member never gets more by asking for it in the background
    record.model_allowance['conversation'] = {'mode': 'any', 'models': []}
    assert jobs._choice(record, record.author_id).model != HAIKU        # free for replies alone says nothing about background work
    record.model_allowance['jobs'] = {'mode': 'any', 'models': []}
    assert jobs._choice(record, record.author_id).model == HAIKU
