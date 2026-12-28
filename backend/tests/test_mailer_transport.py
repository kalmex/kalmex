"""The security properties of the mail road, each pinned so that removing it fails a test:
TLS before login, the STARTTLS upgrade, certificate checks, no plain text to a remote host, escaping in notices."""
import base64
import json
import logging
import smtplib
import socket
import ssl
import threading

import pytest

from services import mailer
from tests import mail_queue
from services.email_templates import NOTIFICATIONS, notification_message

ADDRESS = 'person@example.test'


class AuthOfferingServer:
    """A plain SMTP server that OFFERS AUTH and no STARTTLS, and records every line it receives."""

    def __init__(self, offer_auth=True):
        self.lines, self.messages, self.offer_auth = [], 0, offer_auth
        self.sock = socket.socket()
        self.sock.bind(('127.0.0.1', 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._talk, args=(conn,), daemon=True).start()

    def _talk(self, conn):
        with conn, conn.makefile('rwb') as f:
            def say(line):
                f.write(line.encode() + b'\r\n'); f.flush()
            say('220 test ESMTP')
            while True:
                raw = f.readline()
                if not raw:
                    return
                self.lines.append(raw.decode(errors='replace').strip())
                cmd = self.lines[-1].upper()
                if cmd.startswith('EHLO'):
                    f.write(b'250-test\r\n'); f.write(b'250 AUTH PLAIN LOGIN\r\n' if self.offer_auth else b'250 8BITMIME\r\n'); f.flush()
                elif cmd == 'DATA':
                    say('354 go')
                    while (row := f.readline()) not in (b'.\r\n', b''):
                        pass
                    self.messages += 1
                    say('250 queued')
                elif cmd == 'QUIT':
                    say('221 bye'); return
                elif cmd.startswith('AUTH'):
                    say('235 ok')
                else:
                    say('250 ok')

    def close(self):
        self.sock.close()


@pytest.fixture
def server(monkeypatch):
    srv = AuthOfferingServer()
    monkeypatch.delenv('KALMEX_MAIL_CAPTURE_DIR', raising=False)
    monkeypatch.setenv('KALMEX_SMTP_HOST', '127.0.0.1')
    monkeypatch.setenv('KALMEX_SMTP_PORT', str(srv.port))
    monkeypatch.setenv('KALMEX_SMTP_FROM', 'kalmex@example.test')
    yield srv
    srv.close()


def test_a_server_that_offers_login_without_tls_gets_no_login_and_no_mail(server, monkeypatch):
    monkeypatch.setenv('KALMEX_SMTP_USER', 'resend')
    monkeypatch.setenv('KALMEX_SMTP_PASSWORD', 'pw-that-must-not-travel')
    result = mailer.send(ADDRESS, 'Subject', 'Body')
    assert result['delivered'] is False
    assert not any(line.upper().startswith('AUTH') for line in server.lines)
    assert not any('pw-that' in line for line in server.lines)
    assert server.messages == 0


class Recorder:
    """Stands in for smtplib.SMTP / SMTP_SSL: records the TLS context and what was done."""
    instances = []

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port, self.context, self.calls = host, port, context, []
        self.tls_context = None
        Recorder.instances.append(self)

    def __enter__(self): return self
    def __exit__(self, *a): return False
    def ehlo(self): self.calls.append('ehlo')
    def has_extn(self, name): return name == 'starttls' and self.offer_starttls
    def starttls(self, context=None): self.tls_context = context; self.calls.append('starttls')
    def login(self, user, password): self.calls.append('login')
    def send_message(self, message): self.calls.append('send')


def _recorder(monkeypatch, offer_starttls):
    Recorder.instances = []
    Recorder.offer_starttls = offer_starttls
    monkeypatch.setattr(smtplib, 'SMTP', Recorder)
    monkeypatch.setattr(smtplib, 'SMTP_SSL', Recorder)
    monkeypatch.delenv('KALMEX_MAIL_CAPTURE_DIR', raising=False)
    monkeypatch.setenv('KALMEX_SMTP_HOST', 'smtp.example.test')
    monkeypatch.setenv('KALMEX_SMTP_FROM', 'kalmex@example.test')


def _checks_certificates(context):
    return isinstance(context, ssl.SSLContext) and context.check_hostname is True and context.verify_mode == ssl.CERT_REQUIRED


def test_port_587_upgrades_with_starttls_and_a_certificate_checking_context(monkeypatch):
    _recorder(monkeypatch, offer_starttls=True)
    monkeypatch.setenv('KALMEX_SMTP_PORT', '587')
    monkeypatch.setenv('KALMEX_SMTP_USER', 'u'); monkeypatch.setenv('KALMEX_SMTP_PASSWORD', 'p')
    assert mailer.send(ADDRESS, 'S', 'B')['delivered'] == 'sent'
    client = Recorder.instances[0]
    assert client.calls.index('starttls') < client.calls.index('login') < client.calls.index('send')
    assert _checks_certificates(client.tls_context)


def test_port_465_is_implicit_tls_with_a_certificate_checking_context(monkeypatch):
    _recorder(monkeypatch, offer_starttls=False)
    monkeypatch.setenv('KALMEX_SMTP_PORT', '465')
    assert mailer.send(ADDRESS, 'S', 'B')['delivered'] == 'sent'
    assert _checks_certificates(Recorder.instances[0].context)


@pytest.mark.parametrize('port', ['587', '25', '2525'])
def test_a_remote_host_without_starttls_gets_nothing_in_plain_text_with_or_without_a_login(monkeypatch, port):
    for user in ('', 'u'):
        _recorder(monkeypatch, offer_starttls=False)
        monkeypatch.setenv('KALMEX_SMTP_PORT', port)
        monkeypatch.setenv('KALMEX_SMTP_USER', user); monkeypatch.setenv('KALMEX_SMTP_PASSWORD', 'p' if user else '')
        result = mailer.send(ADDRESS, 'S', 'B')
        assert result['delivered'] is False
        assert 'send' not in Recorder.instances[0].calls and 'login' not in Recorder.instances[0].calls


@pytest.mark.parametrize('host', ['127.0.0.1', 'localhost', '::1'])
def test_only_loopback_may_receive_plain_text_without_a_login(monkeypatch, host):
    _recorder(monkeypatch, offer_starttls=False)
    monkeypatch.setenv('KALMEX_SMTP_HOST', host)
    monkeypatch.setenv('KALMEX_SMTP_PORT', '1025')
    assert mailer.send(ADDRESS, 'S', 'B')['delivered'] == 'sent'
    assert 'send' in Recorder.instances[0].calls


def test_a_catcher_host_without_tls_is_refused_unless_the_setting_names_it_and_the_refusal_is_logged(monkeypatch, caplog):
    _recorder(monkeypatch, offer_starttls=False)
    monkeypatch.setenv('KALMEX_SMTP_HOST', 'mailpit')
    monkeypatch.setenv('KALMEX_SMTP_PORT', '1025')
    monkeypatch.delenv('KALMEX_SMTP_PLAIN_HOSTS', raising=False)
    with caplog.at_level('WARNING', logger='services.mailer'):
        refused = mailer.send(ADDRESS, 'S', 'B')
    assert refused['delivered'] is False and 'send' not in Recorder.instances[0].calls
    assert 'KALMEX_SMTP_PLAIN_HOSTS' in caplog.text and ADDRESS not in caplog.text    # not silent, and no address in the log
    _recorder(monkeypatch, offer_starttls=False)
    monkeypatch.setenv('KALMEX_SMTP_HOST', 'mailpit')
    monkeypatch.setenv('KALMEX_SMTP_PORT', '1025')
    monkeypatch.setenv('KALMEX_SMTP_PLAIN_HOSTS', 'other.test, MailPit')
    assert mailer.send(ADDRESS, 'S', 'B')['delivered'] == 'sent'


def test_a_listed_plain_host_never_gets_a_login(monkeypatch):
    _recorder(monkeypatch, offer_starttls=False)
    monkeypatch.setenv('KALMEX_SMTP_HOST', 'mailpit')
    monkeypatch.setenv('KALMEX_SMTP_PORT', '1025')
    monkeypatch.setenv('KALMEX_SMTP_PLAIN_HOSTS', 'mailpit')
    monkeypatch.setenv('KALMEX_SMTP_USER', 'u'); monkeypatch.setenv('KALMEX_SMTP_PASSWORD', 'p')
    assert mailer.send(ADDRESS, 'S', 'B')['delivered'] is False
    assert 'login' not in Recorder.instances[0].calls and 'send' not in Recorder.instances[0].calls


def test_the_list_is_exact_host_names_not_a_wildcard_or_a_substring(monkeypatch):
    for listed, host in (('*', 'smtp.example.test'), ('example.test', 'smtp.example.test'), ('smtp', 'smtp.example.test'), ('smtp.example.test.evil', 'smtp.example.test')):
        _recorder(monkeypatch, offer_starttls=False)
        monkeypatch.setenv('KALMEX_SMTP_HOST', host)
        monkeypatch.setenv('KALMEX_SMTP_PORT', '1025')
        monkeypatch.setenv('KALMEX_SMTP_PLAIN_HOSTS', listed)
        assert mailer.send(ADDRESS, 'S', 'B')['delivered'] is False, listed


def test_a_remote_host_that_offers_starttls_still_works(monkeypatch):
    _recorder(monkeypatch, offer_starttls=True)
    monkeypatch.setenv('KALMEX_SMTP_PORT', '587')
    assert mailer.send(ADDRESS, 'S', 'B')['delivered'] == 'sent'


HOSTILE_EMAIL = '"<img src=x onerror=alert(1)>"@evil.test'
HOSTILE_OLD = '"<script>alert(2)</script>"@evil.test'
HOSTILE_FACTOR = '<b>totp</b>'
HOSTILE_LABEL = '<script>alert(3)</script>'


@pytest.mark.parametrize('name', sorted(NOTIFICATIONS))
def test_hostile_address_and_factor_type_are_escaped_in_every_notice(name):
    subject, text, html = notification_message(name, email=HOSTILE_EMAIL, old_email=HOSTILE_OLD, factor_type=HOSTILE_FACTOR)
    for raw in ('<img src=x', '<script>', '<b>totp</b>', 'onerror=alert(1)>'):
        assert raw not in html
    assert '{{' not in html and '{{' not in text
    if '{{ .Email }}' in NOTIFICATIONS[name]['reason']:
        assert '&lt;img src=x onerror=alert(1)&gt;' in html
    if '{{ .FactorType }}' in NOTIFICATIONS[name]['reason']:
        assert '&lt;b&gt;totp&lt;/b&gt;' in html


def test_a_hostile_device_label_is_escaped_in_the_sign_in_alert(monkeypatch, tmp_path):
    monkeypatch.setenv('KALMEX_MAIL_CAPTURE_DIR', str(tmp_path))
    html = mail_queue.captured('no_app', ADDRESS, user_agent=HOSTILE_LABEL)['html']
    assert '<script>alert(3)' not in html and '&lt;script&gt;' in html


# ------------------------------------------------------------------ over the web

@pytest.fixture
def web(monkeypatch):
    """A mail service on this computer, in the shape of Resend's API: it keeps what it was given and answers `status`."""
    from http.server import BaseHTTPRequestHandler, HTTPServer
    got = []

    class Service(BaseHTTPRequestHandler):
        status, words = 200, b'{"id": "1"}'

        def do_POST(self):
            got.append((dict(self.headers), json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
            self.send_response(self.status)
            self.end_headers()
            self.wfile.write(self.words)

        def log_message(self, *args):
            pass
    server = HTTPServer(('127.0.0.1', 0), Service)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.delenv('KALMEX_MAIL_CAPTURE_DIR', raising=False)
    monkeypatch.setenv('KALMEX_MAIL_API_URL', f'http://127.0.0.1:{server.server_port}/emails')
    monkeypatch.setenv('KALMEX_MAIL_API_KEY', 'key-that-stays-secret')
    monkeypatch.setenv('KALMEX_SMTP_FROM', 'kalmex@example.test')
    monkeypatch.setenv('KALMEX_SMTP_HOST', '127.0.0.1')      # the web way wins where both are set
    monkeypatch.setenv('KALMEX_SMTP_PORT', '9')
    yield type('Web', (), {'got': got, 'service': Service})
    server.shutdown()
    server.server_close()


def test_a_mail_goes_over_the_web_with_its_pictures_and_a_key_that_makes_two_tries_one_mail(web):
    db = mail_queue.send('new_device', ADDRESS, user_agent='curl/8')
    (headers, body), = web.got
    assert headers['Authorization'] == 'Bearer key-that-stays-secret' and [headers['Idempotency-Key']] == db.done
    assert set(body) == {'from', 'to', 'subject', 'text', 'html', 'attachments'}
    assert body['from'] == 'Kalmex <kalmex@example.test>' and body['to'] == [ADDRESS] and '#alert=' in body['text']
    assert [a['content_id'] for a in body['attachments']] == ['kalmex-head', 'kalmex-button']
    for a in body['attachments']:
        assert base64.b64decode(a['content'])[:8] == b'\x89PNG\r\n\x1a\n' and 'cid:' + a['content_id'] in body['html']


def test_a_refusing_mail_service_keeps_the_mail_and_logs_the_reason_without_the_address(web, caplog):
    web.service.status, web.service.words = 403, b'{"message": "person@example.test is not allowed"}'
    with caplog.at_level(logging.DEBUG):
        assert mail_queue.send('new_device', ADDRESS).done == []
    assert 'sign-in-alert:new_device' in caplog.text and '403' in caplog.text
    assert ADDRESS not in caplog.text and 'key-that-stays-secret' not in caplog.text


def test_a_second_try_of_a_mail_the_service_already_took_counts_as_sent(web):
    web.service.status = 409
    assert len(mail_queue.send('new_device', ADDRESS, tries=2).done) == 1


def test_the_key_never_travels_unencrypted_to_another_computer(web, monkeypatch, caplog):
    monkeypatch.setenv('KALMEX_MAIL_API_URL', 'http://mail.example.test/emails')
    assert mailer.send(ADDRESS, 'Subject', 'Body')['delivered'] is False and 'must be https' in caplog.text and web.got == []
