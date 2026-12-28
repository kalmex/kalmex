"""Offline security regression tests. Every credential below is fake."""
import io
import logging
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import quote

import pytest

from voice_worker import log_security as privacy
try:
    from voice_worker.safe_logs import forward, MAX_LINE
except ImportError:   # the hosted voice worker's wrapper; its tests are marked needs_source
    forward = MAX_LINE = None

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


@pytest.mark.needs_source('backend/voice_worker/safe_logs.py')
def test_large_lines_and_private_key_blocks():
    data = ('x' * (MAX_LINE + 5) + SECRET + '\n'
            '-----BEGIN PRIVATE KEY-----\n' + SECRET + '\n'
            '-----END PRIVATE KEY-----\nhealthy operation\n')
    out = io.StringIO()
    forward(io.BytesIO(data.encode()), out)
    assert SECRET not in out.getvalue()
    assert 'healthy operation' in out.getvalue()
    assert 'oversized' in out.getvalue()


@pytest.mark.needs_source('backend/voice_worker/safe_logs.py')
def test_output_boundary_catches_all_writers_and_preserves_exit():
    code = '''
import os, sys, logging, subprocess
secret = os.environ['FAKE_API_KEY']
print('plain ' + secret)
sys.stderr.write('stderr ' + secret + '\\n')
os.write(1, ('native ' + secret + '\\n').encode())
sys.stdout.buffer.write(('binary ' + secret + '\\n').encode())
sys.stdout.write('access_to'); sys.stdout.flush()
sys.stdout.write('ken=unknown-dynamic-secret\\n'); sys.stdout.flush()
subprocess.run([sys.executable, '-c', "import os; print(os.environ['FAKE_API_KEY'])"])
logging.error('provider key=%s', secret)
try:
    raise ValueError('access_token=' + secret)
except Exception:
    logging.exception('expected failure')
print('healthy operation')
sys.exit(7)
'''
    result = subprocess.run([sys.executable, '-m', 'voice_worker.safe_logs', '--', sys.executable, '-c', code],
                            env=dict(os.environ, FAKE_API_KEY=SECRET), capture_output=True, text=True,
                            cwd=Path(__file__).resolve().parents[1], timeout=20)
    output = result.stdout + result.stderr
    assert result.returncode == 7
    assert SECRET not in output
    assert 'unknown-dynamic-secret' not in output
    assert 'healthy operation' in output
    assert 'ValueError' in output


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


@pytest.mark.needs_source('backend/Procfile')
def test_deployment_entrypoints_protected():
    root = Path(__file__).resolve().parents[1]
    for filename in ('Procfile', 'railpack.json'):
        assert 'python -m voice_worker.safe_logs --' in (root / filename).read_text()
    source = (root / 'main.py').read_text(encoding='utf-8')
    assert source.index('install_log_security()') < source.index('from fastapi')


def test_a_stored_key_of_any_length_is_redacted(monkeypatch):
    """Keys the vault decrypts are redacted whatever their length (S08 verification: values under 8
    characters were not); a short one only where it stands as a whole word, so the words that merely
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
