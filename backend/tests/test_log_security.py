"""Offline security regression tests. Every credential below is fake."""
import logging
from pathlib import Path
import sys
from urllib.parse import quote

import pytest

from services import log_redaction as privacy

SECRET = 'fake-private-value-1234567890'


@pytest.mark.parametrize('text', [
    f'https://graph.facebook.com/v21/me?access_token={SECRET}&fields=id',
    f'https://example.test/api?new_provider_auth={SECRET}',
    f'https://example.test/api#signed={SECRET}',
    f'access_token={SECRET}',
    f'{{"refresh_token": "{SECRET}"}}',
    f"{{'client_secret': '{SECRET}'}}",
    f'X-API-Key: {SECRET}',
    f'key={SECRET}',
    f'Authorization: Bearer {SECRET}',
    f'Authorization: Basic {SECRET}',
    f'Cookie: session=first; other={SECRET}',
    f'https://user:{SECRET}@database.test/db',
    f'https://api.telegram.org/bot{SECRET}/sendMessage',
    f'https://kalmex.test/commerce/download/{SECRET}',
    quote(quote(f'https://graph.facebook.com/me?access_token={SECRET}', safe=''), safe=''),
])
def test_unknown_credentials_by_context(text):
    assert SECRET not in privacy.redact(text)
    assert 'REDACTED' in privacy.redact(text)
    safe = privacy.redact(text)
    assert privacy.redact(safe) == safe


@pytest.mark.parametrize('name', ['OPENAI_API_KEY', 'ANTHROPIC_ADMIN_KEY', 'ADMIN_TOKEN',
                                'GCAL_REFRESH_TOKEN_PERSONAL', 'DATABASE_URL'])
def test_known_secrets_even_without_labels(monkeypatch, name):
    secret = SECRET if name != 'DATABASE_URL' else 'postgres://user:fakepass@host/db'
    monkeypatch.setenv(name, secret)
    assert secret not in privacy.redact('failure ' + secret)
    monkeypatch.setenv(name, secret + '-new')
    assert secret + '-new' not in privacy.redact('rotated ' + secret + '-new')


def test_encoded_and_multiline_known_secret(monkeypatch):
    secret = 'fake + / sensitive\nsecond-private-line'
    monkeypatch.setenv('FAKE_API_KEY', secret)
    for text in (secret, quote(secret, safe=''), 'second-private-line'):
        assert 'second-private-line' not in privacy.redact(text)
    monkeypatch.setenv('FAKE_API_KEY', 'fake%41encoded-password')
    assert 'encoded-password' not in privacy.redact('fake%41encoded-password')


def test_httpx_success_and_exception_file_log(tmp_path):
    import httpx
    privacy.install()
    path = tmp_path / 'output.log'
    handler = logging.FileHandler(path)
    handler.setFormatter(logging.Formatter('%(levelname)s %(message)s'))
    logger = logging.getLogger('privacy-test')
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    try:
        with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(400))) as client:
            try:
                client.get('https://example.test/me', params={'access_token': SECRET}).raise_for_status()
            except httpx.HTTPStatusError:
                logger.exception('provider failed')
        logger.info('fields %s', {'api_key': SECRET})
        handler.flush()
        output = path.read_text()
        assert SECRET not in output
        assert 'HTTPStatusError' in output
        assert '400' in output
        assert 'provider failed' in output
    finally:
        logger.removeHandler(handler)
        handler.close()


def test_fail_closed(monkeypatch):
    def fail():
        raise ValueError(SECRET)
    monkeypatch.setattr(privacy, '_environment_values', fail)
    assert privacy.redact(SECRET) == '[log omitted: privacy check failed]'


def test_safe_diagnostics_and_idempotence():
    text = '2026-10-17 INFO provider status=400 request_id=abc duration=12ms'
    assert privacy.redact(text) == text
    privacy.install()
    installed = logging.Formatter.format
    privacy.install()
    assert logging.Formatter.format is installed


def test_internal_error_history_redacts_before_truncating():
    from services import error_ring
    error_ring._RING.clear()
    try:
        raise ValueError('access_token=' + SECRET)
    except ValueError:
        record = logging.LogRecord('privacy-test', logging.ERROR, __file__, 1,
                                   'x' * 280 + ' access_token=' + SECRET, (), sys.exc_info())
    error_ring._RingHandler().emit(record)
    row = error_ring.recent_errors(1)[0]
    assert SECRET not in str(row)
    assert 'fake-private' not in str(row)
    assert 'ValueError' in row['error']
    error_ring._RING.clear()


def test_the_error_ring_records_the_exception_name(monkeypatch):
    from collections import deque
    from services import error_ring

    root = logging.getLogger()
    monkeypatch.setattr(root, 'handlers', root.handlers.copy())
    monkeypatch.setattr(error_ring, '_RING', deque(maxlen=50))
    error_ring.install()
    probe = logging.getLogger('tests.ring_probe')
    try:
        raise ValueError('the real cause')
    except ValueError:
        probe.exception('BRAIN DOWN while testing')
    rows = error_ring.recent_errors(1)
    assert rows and rows[0].get('error', '').startswith('ValueError: the real cause')


def test_the_redaction_is_installed_before_anything_else_is_imported():
    root = Path(__file__).resolve().parents[1]
    source = (root / 'main.py').read_text(encoding='utf-8')
    assert source.index('install_log_security()') < source.index('from fastapi')


def test_a_stored_key_of_any_length_is_redacted(monkeypatch):
    """Keys the vault decrypts are redacted whatever their length (values under 8
    characters included); a short one only where it stands as a whole word, so the words that merely
    contain it stay readable."""
    monkeypatch.setattr(privacy, '_registered', set())
    monkeypatch.setattr(privacy, '_env_snapshot', None)
    privacy.register_secret('q7Zx')                       # 4 characters
    privacy.register_secret('pin-93')                     # 6 characters
    privacy.register_secret('a-long-stored-key-1234')     # long: redacted anywhere
    line = 'sent with q7Zx to the bot; pin-93 used; xq7Zxy kept; prefix-a-long-stored-key-1234-suffix'
    out = privacy.redact(line)
    assert 'q7Zx ' not in out and 'pin-93' not in out and 'a-long-stored-key-1234' not in out, out
    assert 'xq7Zxy kept' in out, out                      # inside another word: not this key
    assert out.count(privacy.MASK) == 3, out
