"""The backend's mail through a mail server (KALMEX_SMTP_*), the same settings as the Auth server.
A small SMTP server runs inside the test; every security mail sends exactly one message through it."""
import email
import logging
import socket
import threading

import pytest

from services import mailer
from services.email_templates import COPY, NOTIFICATIONS
from tests import mail_queue

ADDRESS = 'person@example.test'


class SmtpServer:
    """Accepts plain SMTP (no STARTTLS, no AUTH) and keeps what it received."""

    def __init__(self):
        self.messages, self.sock = [], socket.socket()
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
            rcpt, data = [], None
            while True:
                line = f.readline()
                if not line:
                    return
                cmd = line.decode().strip().upper()
                if cmd.startswith('EHLO') or cmd.startswith('HELO'):
                    say('250 test')
                elif cmd.startswith('RCPT'):
                    rcpt.append(line.decode().split(':', 1)[1].strip(' <>\r\n')); say('250 ok')
                elif cmd == 'DATA':
                    say('354 go')
                    lines = []
                    while (row := f.readline()) not in (b'.\r\n', b''):
                        lines.append(row)
                    self.messages.append((rcpt, email.message_from_bytes(b''.join(lines))))
                    rcpt = []
                    say('250 queued')
                elif cmd == 'QUIT':
                    say('221 bye'); return
                else:
                    say('250 ok')

    def close(self):
        self.sock.close()

    def subjects(self):
        return [(r, m['Subject']) for r, m in self.messages]


@pytest.fixture
def smtp(monkeypatch):
    server = SmtpServer()
    monkeypatch.delenv('KALMEX_MAIL_CAPTURE_DIR', raising=False)
    monkeypatch.setenv('KALMEX_SMTP_HOST', '127.0.0.1')
    monkeypatch.setenv('KALMEX_SMTP_PORT', str(server.port))
    monkeypatch.setenv('KALMEX_SMTP_FROM', 'kalmex@example.test')
    monkeypatch.setenv('KALMEX_LINK_SECRET', 'test-link-secret')
    monkeypatch.setenv('KALMEX_APP_URL', 'https://app.example.test')
    monkeypatch.delenv('KALMEX_SMTP_USER', raising=False)
    monkeypatch.delenv('KALMEX_SMTP_PASSWORD', raising=False)
    yield server
    server.close()


ALERT = COPY['sign-in-alert']['title']


@pytest.mark.parametrize('kind,subject', [('new_device', ALERT), ('no_app', ALERT), ('recovery_code', ALERT),
                                          ('two-step-removed', NOTIFICATIONS['mfa-unenrolled']['subject']),
                                          ('email-changed', NOTIFICATIONS['email-changed']['subject'])])
def test_each_waiting_mail_goes_out_once_through_smtp(smtp, kind, subject):
    db = mail_queue.send(kind, ADDRESS)
    assert smtp.subjects() == [([ADDRESS], subject)] and len(db.done) == 1


def test_with_no_mail_way_nothing_waits_for_ever_and_no_address_is_logged(smtp, monkeypatch, caplog):
    monkeypatch.delenv('KALMEX_SMTP_HOST')
    with caplog.at_level(logging.DEBUG):
        db = mail_queue.send('new_device', ADDRESS)
    assert smtp.messages == [] and len(db.done) == 1 and 'no mail way' in caplog.text and ADDRESS not in caplog.text
    assert mailer.configured() is False


def test_a_refused_connection_keeps_the_mail_for_a_later_try_and_logs_no_address(smtp, monkeypatch, caplog):
    free = socket.socket(); free.bind(('127.0.0.1', 0)); port = free.getsockname()[1]; free.close()
    monkeypatch.setenv('KALMEX_SMTP_PORT', str(port))
    with caplog.at_level(logging.DEBUG):
        assert mail_queue.send('new_device', ADDRESS).done == []
        assert len(mail_queue.send('new_device', ADDRESS, tries=5).done) == 1      # the last try
    assert ADDRESS not in caplog.text and 'ConnectionRefusedError' in caplog.text and 'given up' in caplog.text


def test_a_login_is_never_sent_over_an_unencrypted_connection(smtp, monkeypatch, caplog):
    monkeypatch.setenv('KALMEX_SMTP_USER', 'resend')
    monkeypatch.setenv('KALMEX_SMTP_PASSWORD', 'pw-that-must-not-travel')
    with caplog.at_level(logging.DEBUG):
        result = mailer.send(ADDRESS, 'Subject', 'Body')
    assert result['delivered'] is False and smtp.messages == []
    assert 'pw-that' not in caplog.text and ADDRESS not in caplog.text


@pytest.mark.parametrize('env,refused', [
    ({'KALMEX_MAIL_CAPTURE_DIR': '/x', 'KALMEX_RELEASE': 'abc123', 'ALLOWED_ORIGIN': 'https://a.example', 'KALMEX_OPERATOR_ID': 'op'}, True),
    ({'KALMEX_MAIL_CAPTURE_DIR': '/x', 'KALMEX_ENVIRONMENT': 'production', 'ALLOWED_ORIGIN': 'https://a.example', 'KALMEX_OPERATOR_ID': 'op'}, True),
    ({'KALMEX_MAIL_CAPTURE_DIR': '/x', 'KALMEX_SELF_HOST': '1'}, True),
    ({'KALMEX_MAIL_CAPTURE_DIR': '/x', 'KALMEX_SMTP_HOST': 'smtp.example.test'}, True),
    ({'KALMEX_MAIL_CAPTURE_DIR': '/x', 'KALMEX_MAIL_API_URL': 'https://mail.example.test'}, True),
    ({'KALMEX_MAIL_CAPTURE_DIR': '/x'}, False),            # tests and throwaway local stacks
    ({'KALMEX_SMTP_HOST': 'smtp.example.test', 'KALMEX_SELF_HOST': '1'}, False),
])
def test_the_backend_refuses_to_start_with_the_mail_test_sink_where_real_mail_is_meant(env, refused):
    import security_rules
    if refused:
        with pytest.raises(RuntimeError, match='test sink'):
            security_rules.settings(dict(env))
    else:
        security_rules.settings(dict(env))


def test_plant_without_the_refusal_the_sink_check_fails(monkeypatch):
    import security_rules
    monkeypatch.setattr(security_rules, 'mail_sink', lambda env: None)
    security_rules.settings({'KALMEX_MAIL_CAPTURE_DIR': '/x', 'KALMEX_SELF_HOST': '1'})   # now accepted: the test above would fail
