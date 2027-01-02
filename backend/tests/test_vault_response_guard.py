"""An answer is masked with the keys of the business it belongs to, and never broken by what somebody saved.

Offline: the database is a stand-in that accepts every write.
"""
import asyncio
import base64
from collections import OrderedDict
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from services import supabase_client, vault
from services import log_redaction as log_security

A, B = '00000000-0000-4000-8000-00000000000a', '00000000-0000-4000-8000-00000000000b'
KEY = 'a-long-stored-key-1234'


@pytest.fixture(autouse=True)
def server(monkeypatch):
    monkeypatch.setenv('KALMEX_VAULT_KEYS', 'k1:' + base64.b64encode(b'k' * 32).decode())
    monkeypatch.setattr(supabase_client, 'get_supabase', lambda *a, **k: MagicMock())
    monkeypatch.setattr(vault, '_known', type(vault._known)())
    monkeypatch.setattr(vault, '_patterns', {}, raising=False)
    monkeypatch.setattr(vault, '_recent', OrderedDict())
    monkeypatch.setattr(log_security, 'register_secret', lambda value: None)      # these words stay out of other tests' logs


def answer(body: str, workspace=None) -> str:
    """What leaves the server when a route further in answers `body` to a person of `workspace` (None: nobody known)."""
    sent = []

    async def app(scope, receive, send):
        if workspace:
            scope.setdefault('state', {})['principal'] = SimpleNamespace(workspace_id=workspace)
        await send({'type': 'http.response.start', 'status': 200, 'headers': []})
        await send({'type': 'http.response.body', 'body': body.encode()})

    async def send(message):
        sent.append(message.get('body', b''))
    asyncio.run(vault.SecretScrubber(app)({'type': 'http'}, None, send))
    return b''.join(sent).decode()


@pytest.mark.parametrize('word', ['access_token', 'workspace', 'true', '1234'])
def test_an_ordinary_word_saved_as_a_key_breaks_no_answer(word):
    vault.put('SOME_KEY', word, A)
    body = '{"access_token": "x", "workspace": 1234, "ok": true}'
    assert [answer(body, who) for who in (A, B, None)] == [body] * 3


def test_a_key_is_masked_for_its_own_business_only_and_the_length_stays():
    vault.put('SOME_KEY', KEY, A)
    body = f'{{"detail": "prefix-{KEY}-suffix"}}'
    assert answer(body, A) == body.replace(KEY, '*' * len(KEY))
    assert answer(body, B) == body and answer(body) == body


def test_a_replaced_and_a_removed_key_leave_the_list():
    vault.put('SOME_KEY', KEY, A)
    assert KEY not in answer(KEY, A)
    vault.put('SOME_KEY', 'another-stored-key-5678', A)
    assert answer(KEY, A) == KEY
    vault.remove('SOME_KEY', A)
    assert answer('another-stored-key-5678', A) == 'another-stored-key-5678'


def test_a_key_the_database_refused_changes_nothing(monkeypatch):
    vault.put('SOME_KEY', KEY, A)
    refusing = MagicMock()
    refusing.rpc.side_effect = RuntimeError('refused')
    monkeypatch.setattr(supabase_client, 'get_supabase', lambda *a, **k: refusing)
    with pytest.raises(RuntimeError):
        vault.put('SOME_KEY', 'another-stored-key-5678', A)
    assert KEY not in answer(KEY, A) and answer('another-stored-key-5678', A) == 'another-stored-key-5678'


def test_the_key_of_a_persons_own_model_server_takes_the_same_path(monkeypatch):
    from services.ai import local_models
    monkeypatch.setattr(local_models, 'setup_of', lambda *a: object())
    local_models.set_key(A, '1234', 'p-1')
    assert answer('{"n": 1234}', A) == '{"n": 1234}'
    local_models.set_key(A, KEY, 'p-1')
    assert KEY not in answer(KEY, A) and answer(KEY, B) == KEY
    vault.load(A, force=True)                       # reading the shared keys does not forget the person's own
    assert KEY not in answer(KEY, A)
    local_models.remove_key(A, 'p-1')
    assert answer(KEY, A) == KEY


def test_a_key_removed_through_another_server_process_leaves_with_the_next_read(monkeypatch):
    vault.put('SOME_KEY', KEY, A)
    monkeypatch.setattr(vault, '_rows', lambda ws, names=None: [])
    vault.load(A, force=True)
    assert answer(KEY, A) == KEY
