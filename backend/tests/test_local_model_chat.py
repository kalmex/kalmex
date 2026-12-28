"""Local model isolation and integrity of the saved result."""
from __future__ import annotations


import httpx
import pytest

from services.ai import local_check, local_models

WS = 'ws-memory'
PERSON = 'person-1'
MODEL = 'local:qwen3.5:2b'
DIGEST = 'sha256:aaaa1111'


class Split(httpx.AsyncBaseTransport):
    """The role's one http client: the person's own computer is reached for real, anything else is the strict cloud fake."""

    def __init__(self, cloud):
        self.cloud, self.local = cloud, httpx.AsyncHTTPTransport()
        self.cloud_calls = 0

    async def handle_async_request(self, request):
        if request.url.host in ('127.0.0.1', 'localhost'):
            return await self.local.handle_async_request(request)
        self.cloud_calls += 1
        return await self.cloud.handle_async_request(request)


def passed(where, **over):
    got = {'version': local_check.cases_version(), 'model': MODEL, 'address': where, 'passed': True,
           'digest': DIGEST, 'thinking': True}
    return {**got, **over}


def test_a_job_has_no_person_and_never_gets_the_local_model(monkeypatch):
    """A job with no person (a sweep, a script) reads no local setup and never gets the local model; a search never asks
    the local hook at all, whoever asks (S10.33 E6 point 6: work of a person on Everything has its own test)."""
    local_models.forget_facts()
    monkeypatch.setenv('KALMEX_SELF_HOSTED_LOCAL_MODELS', '1')
    monkeypatch.setattr(local_models, 'setup_of', lambda *a, **k: pytest.fail('a job read a local setup'))
    from services.ai import selection
    inputs = selection.Inputs.of({'role': 'owner', 'chat_author': False, 'chat': None, 'person': None, 'business': None,
                                  'allowance': None, 'keys': ['anthropic'], 'listed': [], 'lists': [],
                                  'answer_models': None})
    assert local_models.chat_choice(WS, None, inputs) is None
    assert local_models.job_choice(WS, None, inputs) is None
    read = lambda *_: {'role': 'owner', 'chat_author': False, 'chat': None, 'person': None, 'business': None,
                       'allowance': None, 'keys': ['anthropic'], 'listed': [], 'lists': [], 'answer_models': None}
    got = selection.resolve('jobs', read=read, local=lambda i: local_models.job_choice(WS, None, i))
    assert not str(got.model or '').startswith('local:')
    got = selection.resolve('search', read=read, local=lambda i: pytest.fail('a search asked for the local model'))
    assert not str(got.model or '').startswith('local:')


def test_the_pass_is_sealed_and_a_value_the_server_did_not_seal_opens_as_no_pass():
    assert local_models.opened_pass(WS, PERSON, {'address': 'x', 'passed': True}) is None
    assert local_models.opened_pass(WS, PERSON, {'ciphertext': 'AAAA', 'nonce': 'AAAA', 'key_id': 'k'}) is None


# ---- S10.33 E5 and E6: with no cloud model, a model on the person's own computer is a guide that can only talk -----------


def _notes(w, rid):
    got = w.record.answers.get(rid) or {}
    return [n for n in (got.get('notes') or (got.get('answer') or {}).get('notes') or ()) if isinstance(n, dict)]
